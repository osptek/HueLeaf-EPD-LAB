"""Community media checks, using synthetic inputs without USB, ADB or display access."""
import os
import base64
import io
import json
from pathlib import Path
import random
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Engine"))
import dw
import motion
import motion_profiles as profiles
import optics
import palette


class MediaTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "新工作区"
        self.root.mkdir()
        original = palette._root
        self.addCleanup(setattr, palette, "_root", original)
        palette.configure(self.root)

    def test_clean_startup(self):
        with patch("subprocess.run", side_effect=AssertionError("unexpected subprocess")):
            with patch("subprocess.Popen", side_effect=AssertionError("unexpected subprocess")):
                self.assertEqual(palette.catalog()["codes"], 108)
                self.assertFalse(optics.camera("status")["opened"])
                self.assertTrue(profiles.catalog()["profiles"][0]["previewOnly"])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_four_formats_and_pages(self):
        self.assertEqual(palette.FORMATS, {"e6n4":(2,4),"e6f4":(9,4),"e6q6":(13,6),"e6f6":(3,6)})
        for mode, (fmt, bits) in palette.FORMATS.items():
            meta = palette.table(mode)
            self.assertEqual(meta["source"], "logical")
            self.assertEqual(meta["count"],6 if bits==4 else 48)
            self.assertEqual(meta["pages"],1)
            self.assertEqual(len({tuple(r["rgb"]) for r in meta["rows"]}),meta["count"])
            if bits == 4:
                self.assertEqual((meta["whiteCode"],meta["darkCode"]),(1,0))
            else:
                self.assertEqual([r['code'] for r in meta['rows']],list(range(48)))
                for n,r in enumerate(meta["rows"]):
                    self.assertEqual(r["rgb"],[round(n//12*255/3),round(n//4%3*255/2),round(n%4*255/3)])
                ranked = sorted(meta["rows"],key=lambda row:optics._rgb_lab(row["rgb"])[0])
                self.assertEqual((meta["whiteCode"],meta["darkCode"]),
                                 (ranked[-1]["code"],ranked[0]["code"]))
            self.assertFalse(meta["calibrated"])
            self.assertEqual(meta["format"], fmt)
            seen = set()
            for page in range(meta["pages"]):
                raw, chart = palette.chart(mode, page)
                other, rev = palette.chart(mode, page, repeat=1)
                self.assertEqual(len(raw), 240 * 240 * bits // 8)
                self.assertEqual(set(palette.unpack(raw, mode)),{r["code"] for r in meta["rows"]})
                self.assertEqual(palette.unpack(raw, mode)[0],meta["whiteCode"])
                self.assertEqual(palette.pack(palette.unpack(raw, mode), mode), raw)
                self.assertEqual([r[0] for r in rev["tiles"]], [r[0] for r in chart["tiles"]][::-1])
                self.assertNotEqual(raw, other)
                self.assertFalse(chart["verified"])
                seen.update(v[0] for v in chart["tiles"])
            self.assertEqual(sorted(seen), [r["code"] for r in meta["rows"]])

    def test_msb_encoding(self):
        for mode, (_, bits) in palette.FORMATS.items():
            codes = palette._valid(mode)
            leading = (codes*2)[:8]
            raw = palette.pack(leading + [codes[-1]] * (palette.PIXELS-8), mode)
            self.assertEqual("".join(f"{v:08b}" for v in raw[:bits]),
                             "".join(f"{i:0{bits}b}" for i in leading))

    def test_code_boundaries(self):
        red = palette.table("e6n4",3)["rows"][0]["rgb"]
        self.assertEqual(palette.pick("e6n4", red)["code"], 3)
        self.assertEqual(profiles.SLOTS[3], "0·0")
        for mode, (_, bits) in palette.FORMATS.items():
            self.assertRaises(ValueError, palette.unpack, b"", mode)
            self.assertRaises(ValueError, palette.pack, [1 << bits], mode)
            self.assertRaises(ValueError, palette.chart, mode, 4)
        self.assertRaises(ValueError, palette.unpack, b"\x44" * 28800, "e6n4")

    def test_each_six_bit_code_and_offset(self):
        for key in ("e6q6","e6f6"):
            accepted = set(palette._valid(key))
            for code in set(range(1 << 6))-accepted:
                self.assertRaises(ValueError,palette.pack,[code],key)
                self.assertRaises(ValueError,palette.table,key,code)
                for offset in range(4):
                    group = [min(accepted)]*4
                    group[offset] = code
                    triple = sum(c << (18-i*6) for i,c in enumerate(group))
                    raw = triple.to_bytes(3,"big") * (palette.PIXELS//4)
                    self.assertRaises(ValueError,palette.from_bin,raw,key)
            bad = palette.table(key)["rows"]
            bad[0]["code"] = 64
            self.assertRaises(ValueError,palette.set_table,key,bad)
            bad[0]["code"] = -1
            self.assertRaises(ValueError,palette.set_table,key,bad)
            bad[0]["code"] = bad[1]["code"]
            self.assertRaises(ValueError,palette.set_table,key,bad)
            self.assertRaises(ValueError,palette.set_table,key,bad[:-1])
            self.assertRaises(ValueError,palette.table,key,True)
            self.assertRaises(ValueError,palette.validate_wire,bytes(43200),key,2)
            for other in ("e6q6","e6f6"):
                extra = set(palette._valid(other))-accepted
                if extra:
                    raw = palette.pack([min(extra)]*palette.PIXELS,other)
                    self.assertRaises(ValueError,palette.validate_wire,raw,key,palette.FORMATS[key][0])
        for unsupported in (5,8,"unsupported"):
            self.assertRaises(ValueError,palette.table,unsupported)

    def test_quantizer_preserves_device_codes(self):
        for key in ("e6q6","e6f6"):
            codes = palette._valid(key)
            ref = palette.table(key)
            for item in ref["rows"]:
                candidate=palette.pick(key,item["rgb"])
                self.assertTrue(candidate["exact"])
                self.assertIn(candidate["code"],codes)
            for dither in (False,True):
                src = Image.linear_gradient("L").convert("RGB")
                raw,meta = palette.quantize(src,key,dither=dither)
                self.assertLessEqual(set(palette.unpack(raw,key)),set(codes))
                self.assertEqual(meta["bytes"],43200)

    def test_user_table_ownership(self):
        key = "e6n4"
        rows = palette.table(key)["rows"]
        rows[1]["rgb"] = [225, 180, 200]
        custom = palette.set_table(key, rows)
        self.assertEqual(custom["source"], "user")
        self.assertEqual(palette.pick(key, [225, 180, 200])["code"], 1)
        self.assertRaises(ValueError, palette.set_table, key, list(reversed(rows)))
        self.assertEqual(palette.table(key), custom)
        self.assertEqual(palette.table("e6f4")["source"], "logical")
        f = self.root / "palettes" / (key+".json")
        f.write_text("{}", encoding="utf8")
        self.assertRaises(ValueError, palette.table, key)

    def test_six_color_measurement_layout(self):
        for repeat in [0, 1]:
            _, info = palette.chart("e6n4", repeat=repeat)
            photo = Image.open(io.BytesIO(base64.b64decode(info["preview"])))
            expected = palette._valid("e6n4")
            if repeat:
                expected.reverse()
            zones = [dict(name=str(code), x=19+i%3*74, y=28+i//3*112, w=50, h=70)
                     for i, code in enumerate(expected)]
            result = optics.palette(photo, [[0,0],[240,0],[240,240],[0,240]], zones)
            self.assertEqual([p["rgb"] for p in result["patches"]],
                             [palette.table("e6n4",i)["rows"][0]["rgb"] for i in expected])

    def test_invalid_tables_rejected(self):
        for code, rgb in [(4, [0, 0, 0]), (1, [2, 3, 4]), (0, [-1, 2, 3]),
                          (0, [True, 1, 2]), (0, [1, 2]), (0, [1, 2, 999])]:
            rows = palette.table("e6n4")["rows"]
            rows[0] = {"code": code, "rgb": rgb}
            self.assertRaises(ValueError, palette.set_table, "e6n4", rows)
        self.assertRaises(ValueError, palette.set_table, "bad", [])
        self.assertFalse((self.root / "palettes").exists())

    def test_nearest_rgb_matches_direct_search(self):
        rnd = random.Random(45)
        codes = palette._valid("e6q6")
        mapping = {i: {"rgb": [rnd.randrange(256) for _ in range(3)]} for i in codes}
        mapping[codes[2]] = mapping[codes[1]].copy()
        closest = palette._lookup(mapping)
        self.assertEqual(closest(tuple(mapping[codes[1]]["rgb"])), codes[1])
        for _ in range(100):
            pix = tuple(rnd.randrange(256) for _ in range(3))
            self.assertEqual(closest(pix), min(mapping,
                key=lambda code: sum((x-y)**2 for x,y in zip(pix, mapping[code]["rgb"]))))

    def test_alpha_and_dither(self):
        blank = Image.new("RGBA", (20, 12), (0, 0, 0, 0))
        for fit in ("contain", "cover", "stretch"):
            raw, info = palette.quantize(blank, "e6n4", fit, True)
            self.assertEqual(raw, b"\x11" * 28800)
            self.assertEqual(info["source"], "logical")

    def test_default_movie_no_drive(self):
        for pattern in ["lanes", "phase"]:
            movie = motion.build(pattern=pattern, frames=24, block=8)
            summary = movie["summary"]
            self.assertTrue(summary["previewOnly"])
            self.assertFalse(summary["streamable"])
            self.assertFalse(summary["opticalVerified"])
            self.assertEqual(summary["slots"],["0·0"]*8)
            for wire in movie["wires"]:
                self.assertEqual(wire[7:23],bytes(16))
                self.assertEqual(motion._wire_bank(wire),motion.BANK)
                for plane in motion._decoded_planes(wire):
                    self.assertEqual(plane, b"\x03" * 57600)
            with zipfile.ZipFile(io.BytesIO(motion.export_zip(movie))) as bundle:
                self.assertIsNone(bundle.testzip())
                self.assertTrue(json.loads(bundle.read("profile.json"))["previewOnly"])
                exported = json.loads(bundle.read("projects/01.json"))
                self.assertEqual(exported["banks"],[motion.BANK])
                self.assertEqual(dw.compile_program(exported)[0],movie["wires"][0])

    def test_custom_movie_packet_roundtrip(self):
        # Transport fixture only. No generated packet is sent to a physical device.
        recipe = {"form":{"K":"0"}, "exit":{"K":"2"}}
        m = motion.build(profile=recipe, frames=22)
        self.assertFalse(m["summary"]["previewOnly"])
        for slot,pair in enumerate(m["summary"]["slots"]):
            self.assertEqual(pair,profiles.SLOTS[slot] if slot in (0,2) else "0·0")
        with zipfile.ZipFile(io.BytesIO(motion.export_zip(m))) as f:
            for i, wire in enumerate(m["wires"], 1):
                project = json.loads(f.read(f"projects/{i:02}.json"))
                repacked, _ = dw.compile_program(project)
                self.assertEqual(wire, repacked)
        white = self.root / "white.png"
        Image.new("RGB", (24, 24), "white").save(white)
        white_movie = motion.build(white, profile=recipe)
        self.assertTrue(white_movie["summary"]["previewOnly"])
        self.assertFalse(white_movie["summary"]["streamable"])
        self.assertTrue(all(wire[7:23]==bytes(16) for wire in white_movie["wires"]))

    def test_default_raster_is_inert_for_arbitrary_images(self):
        rnd = random.Random(2)
        src=self.root/"synthetic.png"
        Image.frombytes("RGB",(240,240),rnd.randbytes(240*240*3)).save(src)
        for block in (1,2,4,8):
            movie = motion.build(src, block=block)
            for wire in movie["wires"]:
                self.assertEqual(wire[7:23],bytes(16))
                self.assertTrue(all(set(plane)=={3} for plane in motion._decoded_planes(wire)))

    def test_track_guard(self):
        for p in ({"id": "x"}, {"form": {"K": "0"}}, {"form": {"W": "3"}},
                  {"form": {"G": "-1"}}, {"exit": {"R": "3"*25}},
                  {"schedule": {"rules":[{"color":"K", "form":"0"}]}}):
            self.assertRaises(ValueError, profiles.resolve, p)
        a = profiles.resolve({"previewOnly":False,"custom":True, "opticalVerified":True})
        self.assertTrue(a["previewOnly"])
        self.assertFalse(a["opticalVerified"])
        self.assertFalse(a["custom"])
        self.assertEqual(profiles.loads(profiles.dumps(a)), a)

    def test_schedule_preserves_duration(self):
        for name, color in (("white", "white"), ("black", (18, 18, 22))):
            Image.new("RGB", (20, 20), color).save(self.root/(name+".png"))
        frames = [self.root/(name+".png") for name in ["white","white","black","black","white"]]
        # Synthetic, offline-only schedule: shift the entering action to a preceding white frame.
        p = {"form": {"K":"0"}, "exit":{"K":"2"}}
        a = motion.build(frames, profile=p, block=8)
        p["schedule"] = {"rules": [{"color":"K","lead":1}]}
        b = motion.build(frames, profile=p, block=8)
        self.assertEqual(a["summary"]["scans"], b["summary"]["scans"])
        self.assertNotEqual(a["summary"]["wireSha256"], b["summary"]["wireSha256"])
        self.assertEqual(b["summary"]["schedule"]["applied"], 57600)

    def test_missing_video_extra(self):
        f = self.root / "fixture.mp4"
        f.write_bytes(b"")
        with patch("importlib.util.find_spec", return_value=None):
            with self.assertRaisesRegex(ValueError, "PyAV"):
                motion.build(f)

    def test_photo_relative_and_corners(self):
        corners = [[0,0],[240,0],[240,240],[0,240]]
        image = Image.new("RGB", (240,240), (163,137,109))
        region = [[100,100,40,40]]
        measured = optics.measure(image, corners, region, white=image)
        self.assertEqual(measured["rows"][0]["dE"], 0)
        self.assertEqual(measured["rows"][0]["rgb"], [163,137,109])
        self.assertRaises(ValueError, optics.measure, image, corners[::-1], region)
        self.assertRaises(ValueError, optics.measure, image, corners, [[238,239,10,10]])
        self.assertEqual(optics.measure(image, corners, region)["mode"], "raw")

    def test_camera_absent(self):
        with patch.dict(os.environ, {"HUELEAF_CE_CAMERA":str(self.root)}):
            with patch("subprocess.run", side_effect=AssertionError("unexpected ADB call")):
                self.assertEqual(optics.devices()["devices"], [])
                self.assertIn("error", optics.devices())
        self.assertLessEqual(optics.archive_capacity(60, 1 << 40), 384)

    def test_trace_leaves_missing_frame_empty(self):
        corners = [[0,0],[240,0],[240,240],[0,240]]
        im = Image.new("RGB",(240,240), (148,139,145))
        im.save(self.root / "000000.jpg")
        start = 2000000000
        fields = [dict(file=f"{j:06}.jpg", received_ns=start + 1000*k, pts_us=k)
                  for j,k in enumerate((10000, 20000))]
        (self.root/"index.jsonl").write_text("".join(json.dumps(f)+"\n" for f in fields), encoding="utf8")
        run = dict(poweredHostNs=start, timing=[
            dict(scan=1, start_us=0, elapsed_us=10000),
            dict(scan=2, start_us=10000, elapsed_us=10000)])
        r = optics.trace(self.root, corners, [[70,70,32,32]], [15,15,30,30], run, 2, 1)
        self.assertEqual(r["missingPoints"], 1)
        self.assertIsNone(r["rows"][0]["dE"])
        self.assertIsNotNone(r["rows"][0]["formedDE"])


if __name__ == "__main__":
    unittest.main()
