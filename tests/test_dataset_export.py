"""Entirely synthetic protocol fixtures. No field data, firmware, ports or network."""
from __future__ import annotations

import base64
import csv
from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

HOME = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HOME / "Engine"))

import core
import dataset_export
import desktop_dispatch
import desktop_receipts
import hardware
import model_tools
import motion_profiles
import optics
import trainer


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def read(path):
    return json.loads(path.read_bytes())


def dump_lines(path, records):
    path.write_text("".join(json.dumps(v) + "\n" for v in records), encoding="utf-8")


def digest_tree(root):
    return {
        p.relative_to(root): sha256(p.read_bytes()).hexdigest() for p in root.rglob("*") if p.is_file()
    }


def project(*codes, cycles=1, mode="parallel"):
    groups = []
    for i, sequence in enumerate(codes):
        phases = [[lev, 1] for n in sequence for lev in motion_profiles.SLOTS[int(n)].split("·")]
        groups.append({"name": f"fixture-{i}", "wave": phases})
    return dict(name="Fixture", pll=7, ticks=2, groups=groups, mode=mode, cycles=cycles)


# Deliberately artificial tones, not an E6 colour model. Save a few JPEG variants
# in memory and reuse them for the synthetic capture.
def image(regions=None, level=190, kind="JPEG"):
    frame = Image.new("RGB", (1920, 1080), (level,) * 3)
    draw = ImageDraw.Draw(frame)
    for j, r in enumerate(regions or []):
        x, y = 4 * r["x"], 4 * r["y"]
        draw.rectangle((x, y, x + 4 * r["w"] - 1, y + 4 * r["h"] - 1), fill=(63 + 2 * j, 115, 153))
    dest = io.BytesIO()
    frame.save(dest, kind, quality=92)
    return dest.getvalue()


def make_fixture(app, number, p=None, *, only=None, white=False):
    """Build a mock hardware-shaped archive to test the positive read path.

    The source marker in the CSV tests denotes the parser branch under test.
    It must never be presented as a real camera measurement.
    """
    rid = f"20000101-000000-000000-{number:06x}"
    run = app.runs / rid
    run.mkdir()
    p = p or project("3331024567", "3332200333")
    jobs = [([blob], plan) for blob, plan in core.plan(p, only)]
    ver = "1.1.1"
    flags = [
        hardware.IDENT,
        "dashboard-v1",
        "dashboard-ram24",
        "dashboard-rect28",
        "dashboard-stream-v1",
        "dashboard-scans210",
        "scan-timer-us",
        "mem-v1",
        "stop-can",
        f"version={ver}",
        "elf=" + hardware.SUPPORTED_FIRMWARE[ver],
    ]
    device = dict(serial="FIXTURE", firmware=hardware.IDENT, flags=flags)
    cam = dict(
        serial="FIXTURE-CAMERA",
        fps=60,
        zoom=2.0,
        latency=95,
        desktopCalibrated=True,
        corners=[[0, 0], [960, 0], [960, 960], [0, 960]],
        white="blank.png" if white else "",
    )
    if white:
        (app.files / cam["white"]).write_bytes(image(kind="PNG"))
    write(run / "document.json", dict(project=p, rev=4, camera=cam))
    fingerprint = desktop_dispatch.fingerprint(jobs)
    batches = []
    period = 16_667
    dt = period * 2
    white_bytes = image()
    for index, (packets, plan) in enumerate(jobs, 1):
        dest = run / f"{index:02d}"
        frames = dest / "frames"
        frames.mkdir(parents=True)
        (dest / "packet-01.dw1").write_bytes(packets[0])
        write(dest / "plan.json", plan)
        powered = index * 10_000_000_000
        scans = plan["scans"]
        clock = [
            dict(
                scan=j + 1,
                bank=plan["bankIndex"][j % plan["steps"]],
                busy_us=20_000,
                start_us=j * dt,
                elapsed_us=dt,
            )
            for j in range(scans)
        ]
        timing = dict(
            confirmedIdle=dict(stage="idle"),
            timing=clock,
            completed=scans,
            elapsedUs=scans * dt,
            poweredHostNs=powered,
        )
        write(dest / "timing.json", timing)
        lines = [
            "HLUT/1 DLOADED " + plan["fnv"],
            "HLUT/1 START e6 workbench",
            f"E6 DASH phase=powered ram_mhz=24 frames={scans} pll={p['pll']}",
        ]
        logs = [dict(ns=powered - 2 + i, text=line) for i, line in enumerate(lines)]
        for row in clock:
            logs.append(
                dict(
                    ns=powered + row["scan"] * dt * 1000,
                    text="E6 DASH " + " ".join(f"{k}={v}" for k, v in row.items()),
                )
            )
        end = powered + scans * dt * 1000
        for msg in (
            f"E6 DASH phase=stopped scans={scans}/{scans} elapsed_us={scans*dt}",
            "E6 POF: ESP_OK",
            "HLUT/1 DONE e6 workbench ESP_OK",
        ):
            logs.append(dict(ns=end + 1, text=msg))
        dump_lines(dest / "serial.jsonl", logs)
        start = powered + 95_000_000 - 18 * period * 1000
        count = 24 + scans * 2
        stamps = [
            dict(
                n=j,
                file=f"{j:06d}.jpg",
                pts_us=j * period,
                frame=j + 5,
                received_ns=start + j * period * 1000,
            )
            for j in range(count)
        ]
        dump_lines(frames / "index.jsonl", stamps)
        marks = image(plan["regions"])
        for j, row in enumerate(stamps):
            (frames / row["file"]).write_bytes(white_bytes if j < 26 else marks)
        capture = dict(
            recording=False,
            writerComplete=True,
            frames=count,
            dropped=0,
            serial=cam["serial"],
            fps=60,
            zoom=2.0,
            width=1920,
            height=1080,
            started_ns=start - 1,
            stopped_ns=stamps[-1]["received_ns"] + 1,
            index="index.jsonl",
        )
        write(frames / "capture.json", capture)
        batches.append(dict(plan=plan, timing=timing, recording=capture))
    total = sum(b["plan"]["scans"] for b in batches)
    result = dict(
        id=rid,
        kind="groups",
        source="GUI",
        device=device,
        mode="hardware",
        rev=4,
        capture=True,
        status="completed",
        error="",
        batches=batches,
        batch=len(batches),
        count=len(batches),
        confirmedWire=fingerprint,
        done=total,
        scans=total,
    )
    write(run / "result.json", result)
    renew(run)
    return rid


def renew(folder):
    result = read(folder / "result.json")
    ticket = dict(
        kind=result["kind"],
        runId=folder.name,
        serial=result["device"]["serial"],
        wireSha256=result["confirmedWire"],
        status="needs_review",
    )
    write(folder / "receipt.json", desktop_receipts._verify(folder, ticket))


class Dataset(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.app = SimpleNamespace(
            runs=self.root / "历史" / "runs",
            files=self.root / "成果" / "assets",
            active=False,
            preparing=False,
            busy=False,
        )
        for path, role in ((self.app.runs, "archive"), (self.app.files, "results")):
            path.mkdir(parents=True)
            (path.parent / (".hueleaf-community-" + role)).write_bytes(
                f"HueLeaf Community {role} 1\n".encode("ascii")
            )
        for module, name in (
            (hardware, "ports"),
            (hardware.Device, "connect"),
            (hardware.Device, "send"),
            (optics, "camera"),
            (optics, "devices"),
            (desktop_receipts, "audit"),
            (desktop_receipts, "reconcile"),
        ):
            p = patch.object(module, name, side_effect=AssertionError("No device calls or writes"))
            p.start()
            self.addCleanup(p.stop)

    def export(self, *ids):
        raw, report = dataset_export.export_csv(self.app, list(ids))
        rows = list(csv.DictReader(io.StringIO(raw.decode())))
        self.assertEqual(report["csvSHA256"], sha256(raw).hexdigest())
        self.assertEqual(report["samples"], len(rows))
        self.assertEqual(report["invalidSamples"], sum(report["invalidReasons"].values()))
        self.assertEqual(report["validSamples"], sum(v["valid"] == "1" for v in rows))
        self.assertNotIn(b"FIXTURE", raw)
        self.assertTrue(all(v["source"] == "camera" for v in rows))
        return rows, report, raw

    def test_recompile_readonly_all_slots_measurement_and_training(self):
        rid = make_fixture(self.app, 1)
        before = digest_tree(self.root)
        rows, report, raw = self.export(rid)
        self.assertEqual(digest_tree(self.root), before)
        self.assertEqual(report["whiteSources"], {"hold": 1})
        self.assertEqual(report["validSamples"], 20)
        self.assertEqual(report["trajectories"], 2)
        self.assertTrue(report["trainable"])
        self.assertEqual("".join(r["slot"] for r in rows), "33310245673332200333")
        self.assertEqual([int(r["scan"]) for r in rows[:10]], list(range(1, 11)))
        folder = self.app.runs / rid
        cam = read(folder / "document.json")["camera"]
        plan = read(folder / "01" / "plan.json")
        frames = folder / "01" / "frames"
        reference = optics.measure(
            frames / "000026.jpg",
            cam["corners"],
            plan["regions"],
            white=frames / "000020.jpg",
            reference=plan["white"],
        )
        self.assertEqual([float(rows[3][k]) for k in ("dL", "da", "db")], reference["rows"][0]["delta"])
        r = plan["regions"][0]
        self.assertEqual(float(rows[3]["area"]), r["w"] * r["h"] / 57600)
        self.assertEqual(
            [int(rows[3][c]) for c in ("x", "y")], [r["x"] + r["w"] // 2, r["y"] + r["h"] // 2]
        )
        self.assertEqual(rows[0]["dL"], "0.0")
        model, stats = trainer.train(raw, "Fixture")
        self.assertEqual(trainer.evaluate(model, raw), stats)
        self.assertEqual((stats["testTrajectories"], stats["trainTrajectories"]), (1, 1))
        rpc = model_tools.invoke(None, self.app, "training_dataset", {"runIds": [rid]})
        self.assertEqual(base64.b64decode(rpc["data"]), raw)
        self.assertEqual(rpc["summary"], report)

    def test_runs_batches_only_padding_cycles(self):
        p = project("33367", "3335003", cycles=2)
        a = make_fixture(self.app, 1, p)
        b = make_fixture(self.app, 2, p, only=1)
        c = make_fixture(self.app, 3, project("3330", "3332", mode="abba"))
        rows, report, raw = self.export(a, b, c)
        self.assertEqual((report["runs"], report["batches"], report["episodes"]), (3, 6, 7))
        paths = {}
        for row in rows:
            paths.setdefault(row["episode"], []).append(row["slot"])
        self.assertEqual(
            ["".join(p) for p in paths.values()],
            ["3336733" * 2, "3335003" * 2, "3335003" * 2, "3330", "3332", "3332", "3330"],
        )
        self.assertEqual(len(trainer._read(raw)[0]), 7)

    def test_missing_frame_and_unusable_images_are_masked(self):
        rid = make_fixture(self.app, 1)
        folder = self.app.runs / rid / "01" / "frames"
        (folder / "000026.jpg").unlink()
        (folder / "000028.jpg").write_bytes(b"not a JPEG")
        (folder / "000030.jpg").write_bytes(image(level=80))
        rows, report, _ = self.export(rid)
        self.assertEqual(report["invalidReasons"], {"missing": 2, "unreadable": 2, "drift": 2})
        self.assertEqual("".join(v["slot"] for v in rows[:10]), "3331024567")
        for r in rows[3:6]:
            self.assertEqual((r["valid"], r["dL"], r["da"], r["db"]), ("0", "", "", ""))
        self.assertEqual(rows[6]["valid"], "1")

    def test_timing_gap_no_interpolation(self):
        rid = make_fixture(self.app, 1)
        f = self.app.runs / rid / "01" / "frames" / "index.jsonl"
        data = [json.loads(s) for s in f.read_text().splitlines()]
        for r in data[26:]:
            r["pts_us"] += 16667
            r["received_ns"] += 16667000
        cap = self.app.runs / rid / "01" / "frames" / "capture.json"
        capdata = read(cap)
        capdata["stopped_ns"] += 16667000
        write(cap, capdata)
        result = read(self.app.runs / rid / "result.json")
        result["batches"][0]["recording"] = capdata
        write(self.app.runs / rid / "result.json", result)
        renew(self.app.runs / rid)
        dump_lines(f, data)
        rows, report, _ = self.export(rid)
        self.assertEqual(rows[3]["valid"], "0")
        self.assertEqual(report["invalidReasons"], {"timing": 2})

    def test_one_photo_at_most_once_and_bad_clock(self):
        rid = make_fixture(self.app, 1)
        root = self.app.runs / rid
        cam = read(root / "document.json")["camera"]
        folder = root / "01" / "frames"
        batch = read(root / "result.json")["batches"][0]
        # Both targets land on frame 20. Only the closer one may label a scan.
        batch["timing"]["timing"] = [
            dict(start_us=0, elapsed_us=31334),
            dict(start_us=31334, elapsed_us=3000),
        ]
        matched, reasons, _, _ = dataset_export._timeline(folder, batch, cam)
        self.assertEqual(reasons, ["repeat", ""])
        self.assertEqual(matched, [None, folder / "000020.jpg"])
        index = folder / "index.jsonl"
        stamps = [json.loads(line) for line in index.read_text().splitlines()]
        stamps[20]["received_ns"] += 13_000_000
        dump_lines(index, stamps)
        self.assertEqual(dataset_export._timeline(folder, batch, cam)[1], ["timing", "timing"])
        stamps[20]["pts_us"] = stamps[19]["pts_us"]
        dump_lines(index, stamps)
        with self.assertRaisesRegex(ValueError, "索引"):
            self.export(rid)

    def test_region_mask_does_not_discard_other_cells(self):
        rid = make_fixture(self.app, 1)
        root = self.app.runs / rid
        plan = read(root / "01" / "plan.json")
        r = plan["regions"][0]
        im = Image.new("RGB", (1920, 1080), (190, 190, 190))
        ImageDraw.Draw(im).rectangle(
            (4 * r["x"], 4 * r["y"], 4 * (r["x"] + r["w"]), 4 * (r["y"] + r["h"])), fill=(255, 255, 255)
        )
        im.save(root / "01" / "frames" / "000026.jpg", quality=92)
        rows, report, _ = self.export(rid)
        self.assertEqual(report["invalidReasons"], {"region": 1})
        self.assertEqual((rows[3]["valid"], rows[13]["valid"]), ("0", "1"))

    def test_trace_metadata_consistency(self):
        rid = make_fixture(self.app, 1, white=True)
        folder = self.app.runs / rid
        doc = read(folder / "document.json")
        result = read(folder / "result.json")
        entry = result["batches"][0]
        plan = entry["plan"]
        entry["trace"] = optics.trace(
            folder / "01" / "frames",
            doc["camera"]["corners"],
            plan["regions"],
            plan["white"],
            entry["timing"],
            plan["steps"],
            plan["cycles"],
            latency_ms=95,
            white=self.app.files / "blank.png",
        )
        write(folder / "result.json", result)
        renew(folder)
        rows, _, _ = self.export(rid)
        row = entry["trace"]["rows"][0]
        self.assertEqual(float(rows[row["formedScan"] - 1]["dL"]), row["formedDL"])
        doc["camera"]["latency"] = 0
        write(folder / "document.json", doc)
        with self.assertRaisesRegex(ValueError, "光学报告"):
            self.export(rid)

    def test_white_required_and_explicit_reference(self):
        x = project("0102")
        rid = make_fixture(self.app, 1, x)
        with self.assertRaisesRegex(ValueError, "白底"):
            self.export(rid)
        rid = make_fixture(self.app, 2, x, white=True)
        rows, report, raw = self.export(rid)
        self.assertFalse(report["trainable"])
        self.assertEqual(report["whiteSources"], {"asset": 1})
        self.assertEqual(len(rows), 4)
        with self.assertRaisesRegex(ValueError, "至少需要"):
            trainer.train(raw, "Fixture")

    def test_invalid_metadata_and_receipt(self):
        rid = make_fixture(self.app, 1)
        folder = self.app.runs / rid
        file = folder / "result.json"
        saved = read(file)
        for changes in (
            dict(kind="image"),
            dict(kind="advanced"),
            dict(mode="offline"),
            dict(status="failed"),
            dict(capture=False),
            dict(cameraError="drop"),
            dict(status="stopped"),
            dict(source="synthetic"),
            dict(synthetic=True),
            dict(previewOnly=True),
            dict(labelSource="synthetic"),
        ):
            with self.subTest(changes=changes):
                write(file, dict(saved, **changes))
                with self.assertRaises(ValueError):
                    self.export(rid)
        write(file, saved)
        side = folder / "receipt.json"
        original = read(side)
        for changes in (
            dict(status="gap_recorded"),
            dict(status="needs_review"),
            dict(wireSha256="0" * 64),
            dict(receiptSHA="0" * 64),
            dict(evidenceSHA="0" * 64),
            dict(serial="OTHER-SERIAL"),
        ):
            with self.subTest(changes=changes):
                write(side, dict(original, **changes))
                with self.assertRaises(ValueError):
                    self.export(rid)
        side.unlink()
        with self.assertRaises(ValueError):
            self.export(rid)

    def test_inconsistent_wire_and_timing(self):
        rid = make_fixture(self.app, 1)
        folder = self.app.runs / rid
        for name in (
            "document.json",
            "01/packet-01.dw1",
            "01/serial.jsonl",
            "01/plan.json",
            "01/timing.json",
            "01/frames/index.jsonl",
            "01/frames/capture.json",
        ):
            with self.subTest(name=name):
                file = folder / name
                original = file.read_bytes()
                if name.endswith("dw1"):
                    file.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
                elif name.endswith("serial.jsonl"):
                    file.write_bytes(original.replace(b"POF:", b"BAD:"))
                elif name.endswith("index.jsonl"):
                    file.write_bytes(original.replace(b"000026.jpg", b"../outside.jpg"))
                else:
                    d = read(file)
                    if name.endswith("timing.json"):
                        d["timing"][0]["elapsed_us"] += 1
                    if name.endswith("plan.json"):
                        d["bankIndex"][0] = 5
                    if name == "document.json":
                        d["project"]["groups"][0]["wave"][0][0] = "SK"
                    if name.endswith("capture.json"):
                        d["dropped"] = 1
                    write(file, d)
                before = digest_tree(self.root)
                with self.assertRaises(ValueError):
                    self.export(rid)
                self.assertEqual(digest_tree(self.root), before)
                file.write_bytes(original)

    def test_rejects_bad_setup_even_with_intact_receipt(self):
        rid = make_fixture(self.app, 1)
        f = self.app.runs / rid / "document.json"
        original = read(f)
        for change in (
            dict(desktopCalibrated=False),
            dict(latency=9999),
            dict(white="../bad.png"),
            dict(serial="UNKNOWN"),
            dict(zoom=4),
            dict(fps=30),
            dict(corners=[]),
        ):
            write(f, dict(original, camera=dict(original["camera"], **change)))
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.export(rid)
        write(f, original)
        cap = self.app.runs / rid / "01" / "frames" / "capture.json"
        r = self.app.runs / rid / "result.json"
        clean = read(cap)
        for change in (
            dict(writerComplete=False),
            dict(dropped=1),
            dict(simulated=True),
            dict(index="../index.jsonl"),
            dict(error="capture error"),
            dict(frames=100),
        ):
            bad = dict(clean, **change)
            item = read(r)
            item["batches"][0]["recording"] = bad
            write(r, item)
            write(cap, bad)
            renew(self.app.runs / rid)
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.export(rid)

    def test_unsupported_formats_and_pairs(self):
        p = project("333100")
        p["groups"][0]["wave"][7][0] = "W"
        for settings, reason in ((p, "电平对"), (dict(p, pll=4), "PLL"), (dict(p, ticks=1), "PLL")):
            rid = make_fixture(self.app, len(list(self.app.runs.iterdir())) + 1, settings)
            with self.subTest(settings=settings), self.assertRaisesRegex(ValueError, reason):
                self.export(rid)

    def test_bad_reference_and_zero_usable_labels(self):
        rid = make_fixture(self.app, 1)
        folder = self.app.runs / rid / "01" / "frames"
        (folder / "000020.jpg").write_bytes(image(level=5))
        with self.assertRaisesRegex(ValueError, "白底"):
            self.export(rid)
        key = make_fixture(self.app, 2, project("111"), white=True)
        for f in (self.app.runs / key / "01" / "frames").glob("*.jpg"):
            f.unlink()
        with self.assertRaisesRegex(ValueError, "没有有效光学"):
            self.export(key)

    def test_invalid_run_ids_busy_and_capacity(self):
        rid = make_fixture(self.app, 1)
        for raw in (None, "not-a-list", [], ["../" + rid], [rid, rid], [1], ["/tmp"], ["x"] * 65):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                dataset_export.export_csv(self.app, raw)
        self.app.active = True
        with self.assertRaises(ValueError):
            self.export(rid)
        self.app.active = False
        for key in ("MAX_ROWS", "MAX_CSV_BYTES", "MAX_EPISODES", "MAX_TRAJECTORIES"):
            with patch.object(trainer, key, 1), self.subTest(key=key), self.assertRaises(ValueError):
                self.export(rid)

    def test_cli_and_no_clobber(self):
        rid = make_fixture(self.app, 1, white=True)
        csv_path = self.root / "用户记录.csv"
        report_path = self.root / "提取摘要.json"
        cmd = [
            sys.executable,
            "-B",
            "-I",
            str(HOME / "tools" / "dataset.py"),
            "--archive",
            str(self.app.runs.parent),
            "--results",
            str(self.app.files.parent),
            "--run",
            rid,
            "--output",
            str(csv_path),
            "--report",
            str(report_path),
        ]

        def invoke(args):
            return subprocess.run(
                args,
                capture_output=True,
                timeout=30,
                cwd=self.root,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )

        done = invoke(cmd)
        self.assertEqual(done.returncode, 0, done.stderr)
        _, expected, raw = self.export(rid)
        self.assertEqual(json.loads(done.stdout), expected)
        self.assertEqual(read(report_path), expected)
        self.assertEqual(csv_path.read_bytes(), raw)
        self.assertNotEqual(invoke(cmd).returncode, 0)
        self.assertEqual(csv_path.read_bytes(), raw)
        rejected = self.app.runs.parent / "forbidden.csv"
        self.assertNotEqual(invoke([*cmd[:-4], "--output", str(rejected)]).returncode, 0)
        self.assertFalse(rejected.exists())


if __name__ == "__main__":
    unittest.main()
