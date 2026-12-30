"""Offline transcript test. No serial devices, camera, run archives or model data."""
import hashlib
import re
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import threading
from collections import deque

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "Engine"))
import desktop_receipts as receipts
import dw
import hardware
import library
import palette


def check(ok, detail):
    if not ok:
        raise AssertionError(detail)


def line(command):
    return f"HLUT/1 {command}\n".encode("ascii")


def packets(count=1, scans=2, units=2, pll=7, kind="rect"):
    # Every logical level is HOLD. The geometry exercises packing only.
    bank = {"slots": [[["0", units]] for _ in range(8)]}
    frame = dict(bank=0, rects=[[11, 24, 73, 148, 0], [17, 11, 25, 228, 7]], repeat=scans)
    if kind in ("raw", "rle"):
        row = "".join(str(i % 8) for i in range(240)) if kind == "raw" else "3" * 240
        frame = dict(bank=0, pixels=[row] * 240)
    program = dict(pll=pll, banks=[bank], frames=[frame])
    if kind == "switch":
        program["banks"].append(bank)
        program["frames"].append(dict(frame, bank=1))
    return [dw.compile_program(program)[0]] * count


def transfers(job, rate, image):
    data = job[0]
    h = f"{dw.fnv(data):08x}"
    yield line("HELLO")
    if image:
        yield line(f"ILOAD 2 {len(data)} {h}")
        for offset in range(0, len(data), 3072):
            yield data[offset:offset+3072]
        yield line(f"IPLAY {h}")
    elif len(job) == 1:
        yield line(f"DLOAD {len(data)} {h}")
        yield data
        yield line(f"DPLAY {h}" + (" 24" if rate == 24 else ""))
    else:
        yield line(f"DSTREAM {len(job)} {sum(v[5] for v in job)}")
        for i, blob in enumerate(job, 1):
            yield struct.pack("<HHI", i, len(blob), dw.fnv(blob)) + blob[:3072]
            for offset in range(3072, len(blob), 3072):
                yield blob[offset:offset+3072]
    yield line("PROBE")


def execute(requests, fail="normal"):
    raw = b"".join(struct.pack("<H", len(q)) + q for q in requests)
    elf = hardware.SUPPORTED_FIRMWARE[hardware.COMMUNITY_VERSION]
    out = subprocess.run([sys.argv[1], elf, fail], input=raw, stdout=subprocess.PIPE,
                         timeout=30, check=True).stdout.decode("ascii").splitlines()
    check(out[-1].startswith("TEST "), out[-1])
    observed = dict(re.findall(r"(\w+)=(\w+)", out.pop()))
    replies = [s.split(" ", 1)[1] for s in out]
    check(int(observed["guard_us"]) < 5_000_000, "starved PMU service")
    check(replies[0].startswith("HLUT/1 CAPS e6 240 240 "), replies[0])
    return replies, observed


class Replay:
    # Re-run the real desktop sender against the captured protocol. Verify
    # every host write, including headers, credits and image boundaries.
    def __init__(self, expected, replies):
        self.expected = deque(expected)
        self.replies = deque((v + "\n").encode("ascii") for v in replies)

    def write(self, data):
        check(self.expected.popleft() == bytes(data), "host and transcript differ")
        return len(data)

    @property
    def in_waiting(self):
        return len(self.replies[0]) if self.replies else 0

    def read(self, n):
        raw = self.replies.popleft()
        if len(raw) > n:
            self.replies.appendleft(raw[n:])
        return raw[:n]

    def close(self):
        pass


def success(job, rate=24, image=False, uploads=1):
    tx = list(transfers(job, rate, image))
    reply, physical = execute(tx)
    flags = reply[0].split()[5:]
    check(hardware.image_formats(flags) == [2], "unexpected modes")
    check(physical["idle"] == physical["otp"] == "1", physical)
    check(physical["pon"] == physical["pof"] == ("1" if image else "2"), physical)
    check(physical["uploads"] == str(uploads), physical)
    expected = job[0]
    if not image:
        slots = library.slot_frame(library.unpack_wire(job[-1])["frames"][-1])
        expected = bytes(a * 16 + b for a, b in zip(slots[::2], slots[1::2]))
    check(physical["ram"] == f"{dw.fnv(expected):08x}", "panel RAM mismatch")
    link = Replay(tx[1:], reply[1:])
    device = hardware.Device()
    device.info = {"flags": flags}
    device.link = link
    log = []

    def record(text, ns):
        log.append(dict(text=text, ns=ns))

    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        if image:
            data = job[0]
            _, plan = palette.from_bin(data, "e6n4")
            plan.update(native="image", fnv=f"{dw.fnv(data):08x}", scans=1, countUnit="refresh")
            (path / "image-e6n4.bin").write_bytes(data)
            timing = device.native(data, plan, record, threading.Event())
            receipts._image(path, plan, timing, log, hashlib.sha256(), flags)
        else:
            plan = library.inspect_packets(job, rate)
            for i, data in enumerate(job, 1):
                (path / f"packet-{i:02d}.dw{chr(data[2])}").write_bytes(data)
            timing = device.play(job, record, threading.Event(), rate)
            receipts._wire(path, plan, timing, log, hashlib.sha256())
            check(int(physical["scans"]) == plan["scans"], "DRF count")
        receipts.companion_order([row["text"] for row in log])
        check(device.probe()["stage"] == "idle", "no idle after completion")
        check(not link.replies and not link.expected, "incomplete replay")


def main():
    success([bytes([0x01, 0x23, 0x56]) * 9600], image=True, uploads=0)
    success(packets(kind="switch", pll=4), rate=12, uploads=2)
    success(packets(kind="raw"))
    success(packets(kind="rle"))
    success(packets(count=3, scans=5, units=1))
    success(packets(count=2, scans=8) + packets(kind="raw"))
    success(packets(count=16, scans=210))
    for mode, status in (("silent", "ESP_FAIL"), ("power", "POWER_UNKNOWN"),
                         ("cancel", "ESP_ERR_NOT_FINISHED")):
        lines, observed = execute(list(transfers(packets(), 24, False)), mode)
        check("HLUT/1 DONE e6 workbench " + status in lines, lines[-6:])
        check(observed["idle"] == ("0" if mode == "power" else "1"), observed)
        check(not any(s.startswith("HLUT/1 MEM stage=idle ") for s in lines), "missing lock")
        if mode == "power":
            check(not any("POF: ESP_OK" in s for s in lines), "unconfirmed POF")
        else:
            check(observed["scans"] == "1", observed)
    for fmt, n in ((9, 28800), (13, 43200), (3, 43200)):
        lines, observed = execute([line("HELLO"), line(f"ILOAD {fmt} {n} 00000000")])
        check(lines[-1] == "HLUT/1 ERR IMAGE_FORMAT" and observed["pon"] == "0", lines)
    print("13 offline cases passed; no device, scan archive or optical labels created")


if __name__ == "__main__":
    main()
