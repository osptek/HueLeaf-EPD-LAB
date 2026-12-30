"""Temporal regression, isolation of evaluation data and portable CLI round trips."""
from __future__ import annotations

import copy
import csv
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Engine"))
import trainer
import model_store


def sample(items, header="episode"):
    out = io.StringIO(newline="")
    f = csv.writer(out, lineterminator="\n")
    f.writerow([header, "scan", "slot", "dL", "da", "db", "valid", "area", "x", "y"])
    for name, slots, target in items:
        for t, c in enumerate(slots, 1):
            vals = target(t)
            f.writerow(
                [
                    name,
                    t,
                    c,
                    *(vals if vals is not None else ("", "", "")),
                    int(vals is not None),
                    1.0,
                    118,
                    118,
                ]
            )
    return out.getvalue().encode("utf-8")


def label(t):
    return t, 0.5 * t, 1 - t


class Fit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = trainer.demo_csv()
        cls.model, cls.report = trainer.train(cls.data, "Synthetic")

    def test_example_is_synthetic_and_reproducible(self):
        self.assertEqual(trainer.demo_csv(), self.data)
        self.assertEqual(self.report["csvSHA256"], sha256(self.data).hexdigest())
        self.assertEqual(self.report["labelSource"], "synthetic")
        self.assertEqual(self.report["trajectories"], 48)
        self.assertEqual(self.report["trainTrajectories"], 38)
        self.assertEqual(self.report["testTrajectories"], 10)
        self.assertEqual(self.report["trainEpisodes"], 76)
        self.assertEqual(self.report["testEpisodes"], 20)
        self.assertEqual(self.report["validSamples"], 6612)
        self.assertEqual(self.report["samples"], 6912)
        self.assertEqual(self.report["testSamples"], 1379)
        self.assertLess(self.report["meanDE"], 3)
        self.assertGreater(self.report["meanDE"], 0.01)
        self.assertGreater(self.report["p95DE"], self.report["medianDE"])
        self.assertEqual(trainer.evaluate(self.model, self.data), self.report)
        restored = json.loads(json.dumps(self.model, allow_nan=False))
        self.assertEqual(trainer.evaluate(restored, self.data), self.report)

    def test_repeated_slots_cannot_create_a_split(self):
        with self.assertRaises(ValueError):
            trainer.train(sample([("a", "33031", label), ("b", "33031", label)]), "x")
        with self.assertRaises(ValueError):
            trainer.train(sample([("a", "33031", label), ("b", "30001", lambda _: None)]), "x")

    def test_holdout_never_changes_parameters(self):
        # Two environments and positions per sequence in the demonstration. Changing all
        # labels outside the training keys must leave the fitted matrix unchanged.
        rows = list(csv.DictReader(io.StringIO(self.data.decode())))
        codes = {}
        for r in rows:
            name = r["episode"]
            codes[name] = codes.get(name, "") + r["slot"]
        holdout = {
            k
            for k, v in codes.items()
            if sha256(v.encode()).hexdigest() not in self.model["trainDigests"]
        }
        self.assertEqual(len(holdout), 20)
        altered = io.StringIO(newline="")
        writer = csv.DictWriter(altered, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        for r in rows:
            if r["episode"] in holdout:
                r["dL"], r["da"], r["db"] = "350", "350", "350"
            writer.writerow(r)
        model, report = trainer.train(altered.getvalue().encode(), "edited")
        np.testing.assert_allclose(model["weights"], self.model["weights"], rtol=1e-11, atol=1e-11)
        self.assertGreater(report["meanDE"], 500)

    def test_masked_labels_do_not_change_fit(self):
        src = sample(
            [
                ("a", "206430", lambda t: None if t == 2 else label(t)),
                ("b", "635720", lambda t: None if t == 2 else label(t)),
            ]
        )
        changed = src.replace(b",,,,0,1.0", b",42,-42,70,0,1.0")
        self.assertNotEqual(src, changed)
        ma, ra = trainer.train(src, "a")
        mb, rb = trainer.train(changed, "b")
        self.assertEqual(ma["weights"], mb["weights"])
        self.assertEqual(ra["meanDE"], rb["meanDE"])
        self.assertEqual(ra["testSamples"], 5)
        self.assertEqual(ra["trainSamples"], 5)

    def test_masked_inputs_still_change_subsequent_state(self):
        # With a missing camera sample at t=2, t=3 must still see the pulse at t=2.
        def masked(t):
            return None if t == 2 else label(t)

        all_rows = [("a", "30733", masked), ("b", "32733", masked)]
        data = sample(all_rows)
        model, _ = trainer.train(data, "masked")
        test = next(
            code
            for _, code, _ in all_rows
            if sha256(code.encode()).hexdigest() not in model["trainDigests"]
        )
        training = next(code for _, code, _ in all_rows if code != test)
        obs = trainer.predict(model, training)
        without = training[:1] + training[2:]
        self.assertFalse(np.allclose(obs[2], trainer.predict(model, without)[1]))
        # Evaluate the exact held-out sequence from the full timeline, omitting only missing labels.
        truth = next(fn for _, code, fn in all_rows if code == test)
        scored = [
            np.linalg.norm(np.array(guess) - truth(t))
            for t, guess in enumerate(trainer.predict(model, test), 1)
            if truth(t) is not None
        ]
        self.assertAlmostEqual(
            float(np.mean(scored)), trainer.evaluate(model, data)["meanDE"], places=10
        )

    def test_retake_weighting_and_order(self):
        paths = [("a", "301231", label), ("b", "103213", label), ("c", "0563", label)]
        ma, _ = trainer.train(sample(paths), "original")
        training = next(v for v in paths if sha256(v[1].encode()).hexdigest() in ma["trainDigests"])
        mb, _ = trainer.train(sample(paths + [("retake", *training[1:])]), "repeat")
        np.testing.assert_allclose(ma["weights"], mb["weights"], rtol=1e-10, atol=1e-10)
        original = sample(paths, header="sequence").splitlines()
        shuffled = b"\xef\xbb\xbf" + b"\n".join(original[:1] + original[1:][::-1])
        mc, _ = trainer.train(shuffled, "shuffled")
        np.testing.assert_allclose(ma["weights"], mc["weights"], rtol=1e-10, atol=1e-10)

    def test_external_score_known_delta(self):
        truth = trainer.predict(self.model, "333754444")
        rows = sample(
            [
                (
                    "separate",
                    "333754444",
                    lambda t: None
                    if t == 2
                    else (truth[t - 1][0] + 3, truth[t - 1][1] + 4, truth[t - 1][2]),
                )
            ]
        )
        r = trainer.evaluate(self.model, rows)
        self.assertEqual(r["evaluation"], "external")
        self.assertEqual(r["testSamples"], 8)
        for field in ("meanDE", "medianDE", "maxDE", "p95DE", "perTrajectoryMeanDE"):
            self.assertAlmostEqual(r[field], 5.0, places=10)
        with self.assertRaises(ValueError):
            trainer.evaluate(self.model, self.data + b"\n")

    def test_causal_across_chunks(self):
        prefix = "3333377432" * 103
        full = trainer.predict(self.model, prefix + "676761")
        np.testing.assert_allclose(
            full[: len(prefix)], trainer.predict(self.model, prefix), rtol=1e-10, atol=1e-10
        )
        self.assertFalse(np.allclose(full[1024], trainer.predict(self.model, prefix[1024])[0]))
        self.assertFalse(
            np.allclose(trainer.predict(self.model, "0013")[-1], trainer.predict(self.model, "7713")[-1])
        )

    def test_install_reload_and_predict(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp)
            store = model_store.Store(archive)
            blob = model_store.pack("合成示例", self.model)
            saved = store.install(blob)
            key = saved["id"]
            self.assertEqual(store.catalog()["active"], key)
            reopened = model_store.Store(archive)
            self.assertEqual(reopened.blob(key), blob)
            code = "33330124567333"
            y = model_store.predict(reopened.load(key), code, 0.4, [118, 118])
            self.assertEqual(y, trainer.predict(self.model, code, 0.4, [118, 118]))
            with self.assertRaises(ValueError):
                model_store.unpack(blob[:-1])
            reopened.remove(key)
            self.assertIsNone(reopened.catalog()["active"])

    def test_schema_and_numeric_guards(self):
        for key, bad in (
            ("weights", []),
            ("weights", [[0, 0, 0]] * 99999),
            ("kind", "unknown"),
            ("seed", True),
            ("ridge", float("inf")),
            ("trainDigests", ["a" * 64] * 2),
            ("csvSHA256", "xyz"),
            ("command", "x"),
        ):
            with self.subTest(key=key), self.assertRaises(ValueError):
                trainer.validate({**self.model, key: bad})
        for bad in [None, "1.0", True, 1e30, float("nan"), float("inf"), -float("inf")]:
            obj = copy.deepcopy(self.model)
            obj["weights"][0][1] = bad
            with self.subTest(value=bad), self.assertRaises(ValueError):
                trainer.validate(obj)
        for slots, area, point in [
            ("", 1, None),
            ("0 2", 1, None),
            ("9", 1, None),
            ("3" * 65537, 1, None),
            ("3", -1, None),
            ("3", float("nan"), None),
            ("3", 1, [240, 20]),
            ("3", 1, [False, 17]),
            ("3", 1, [1]),
        ]:
            with self.assertRaises(ValueError):
                trainer.predict(self.model, slots, area, point)

    def test_bad_input_rejected(self):
        for data in [
            b"",
            b"\x00",
            b"\xff",
            b"episode,slot",
            b"x" * (trainer.MAX_CSV_BYTES + 1),
            b"episode,scan,slot,dL,da,db,db\n",
            b"episode,scan,slot,dL,da,db\na,1,8,1,0,0\n",
            b"episode,scan,slot,dL,da,db\na,1,0,nan,0,0\n",
            b"episode,scan,slot,dL,da,db\na,1,1,0,0,0\na,3,2,0,0,0\nb,1,1,0,0,0\n",
            b"episode,scan,slot,dL,da,db\na,1,1,0,0,0\na,1,2,0,0,0\nb,1,1,0,0,0\n",
            b"episode,scan,slot,dL,da,db,area\na,1,1,0,0,0,0.2\na,2,1,0,0,0,0.5\nb,1,0,0,0,0,1\n",
            b"episode,scan,slot,dL,da,db,x\na,1,1,0,0,0,500\nb,1,0,0,0,0,1\n",
        ]:
            with self.assertRaises(ValueError):
                trainer.train(data, "bad")
        for bad_name in ["", "x" * 73, " leading", "trailing ", "device/ABC", "\x00"]:
            with self.assertRaises(ValueError):
                trainer.train(self.data, bad_name)
        for options in [dict(seed=-1), dict(seed=1.5), dict(ridge=0), dict(ridge=1e6)]:
            with self.assertRaises(ValueError):
                trainer.train(self.data, "bad", **options)


class CommandLine(unittest.TestCase):
    def test_cli_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)

            def run(file, *args, valid=True):
                done = subprocess.run(
                    [sys.executable, "-I", "-B", "-X", "utf8", ROOT / file, *args],
                    capture_output=True,
                    cwd=work,
                    timeout=40,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                self.assertEqual(
                    done.returncode == 0, valid, done.stderr.decode("utf-8", errors="replace")[:600]
                )
                return done.stdout

            run("examples/make_training_data.py", "--output", "示例.csv")
            self.assertEqual((work / "示例.csv").read_bytes(), trainer.demo_csv())
            cli = "tools/train.py"
            fitted = json.loads(
                run(
                    cli,
                    "fit",
                    "示例.csv",
                    "--name",
                    "test",
                    "--output",
                    "test.hlmodel",
                    "--report",
                    "训练.json",
                )
            )
            self.assertEqual(fitted, json.loads((work / "训练.json").read_bytes()))
            self.assertEqual(
                fitted, json.loads(run(cli, "evaluate", "示例.csv", "--model", "test.hlmodel"))
            )
            result = json.loads(
                run(
                    cli,
                    "predict",
                    "--slots",
                    "333555",
                    "--model",
                    "test.hlmodel",
                    "--point",
                    "10",
                    "60",
                    "--area",
                    "0.2",
                )
            )
            self.assertEqual(np.shape(result["lab"]), (6, 3))
            original = (work / "test.hlmodel").read_bytes()
            run(cli, "fit", "示例.csv", "--output", "test.hlmodel", valid=False)
            self.assertEqual((work / "test.hlmodel").read_bytes(), original)
            (work / "broken.hlmodel").write_bytes(b"invalid file")
            run(cli, "predict", "--slots", "111", "--model", "broken.hlmodel", valid=False)


if __name__ == "__main__":
    unittest.main()
