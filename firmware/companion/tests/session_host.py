"""Native companion test with a scripted panel and the desktop's byte parser.

The only connected peer is a local subprocess. Test fixtures never enumerate
USB ports, open a serial device, or import a captured transmission.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time

sys.dont_write_bytecode = True


def check(condition, message):
    if not condition:
        raise AssertionError(message)


class Endpoint:
    """Respond to the mock's read requests, with fragmentation like a byte link."""

    def __init__(self, executable, digest):
        self.peer = subprocess.Popen(
            [str(executable), "--peer", digest],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.in_waiting = 4096
        self.queue = bytearray()
        self.events = []
        self.cancel_on_start = None
        self.timer = threading.Timer(30, self.peer.kill)
        self.timer.daemon = True
        self.timer.start()

    def close(self):
        self.timer.cancel()
        if not self.peer.stdin.closed:
            self.peer.stdin.close()
        try:
            check(self.peer.wait(5) == 0, "native endpoint failed")
        except subprocess.TimeoutExpired:
            self.peer.kill()
            self.peer.wait(5)
            raise
        finally:
            self.peer.stdout.close()

    def write(self, data):
        self.queue.extend(data)
        return len(data)

    def read(self, size):
        while True:
            line = self.peer.stdout.readline()
            check(line, "native endpoint stopped before replying")
            if line.startswith(b"?RX "):
                # This framing is local to session_mock. The board has no
                # corresponding text command. CAN stays in the byte stream.
                limit = min(769, int(line.split()[1]))
                data = self.queue[:limit]
                del self.queue[:limit]
                self.peer.stdin.write(str(len(data)).encode("ascii") + b"\n" + data)
                self.peer.stdin.flush()
                continue
            check(len(line) <= size, "unexpectedly small host read")
            self.events.append(line.decode("ascii").strip())
            if self.cancel_on_start is not None and line.startswith(b"HLUT/1 START "):
                self.cancel_on_start.set()
            return line


def run(executable, engine):
    sys.path.insert(0, str(engine))
    import desktop_receipts
    import dw
    import hardware
    import palette

    # Use the host's configured identity to exercise the supported-build path.
    # It only applies to this in-memory test peer, not the firmware image.
    digest = hardware.SUPPORTED_FIRMWARE[hardware.COMMUNITY_VERSION]
    endpoint = Endpoint(executable, digest)
    device = hardware.Device()
    device.link = endpoint
    stop = threading.Event()
    log = []

    def record(text, stamp):
        check(type(stamp) is int and stamp > 0, "expected host timestamp")
        log.append(text)

    def verify(mode, outcome, n):
        desktop_receipts.companion_order(log)
        check(log[-1] == f"HLUT/1 DONE e6 {mode} ESP_OK", "missing DONE")
        check(outcome["completed"] == n, "incomplete job")
        check(outcome["elapsedUs"] > 0, "missing elapsed time")
        if mode != "image":
            check([q["scan"] for q in outcome["timing"]] == list(range(1,n+1)), "scan order")
        check(device.probe()["stage"] == "idle", "idle probe failed")
        check(not endpoint.queue, "unsent host bytes")
        log.clear()

    def packet(units, scans, dense=False):
        # Slot codes exercise the encoding; every electrical track is zero.
        bank = dict(align="start", slots=[[["0", units]] for _ in range(8)])
        frames = [dict(bank=0, rects=[[24,24,24,24,1]], repeat=scans)]
        if dense:
            row = "01234567" * 30
            frames.append(dict(bank=0, pixels=[row] * 240))
        return dw.compile_program(dict(pll=7, banks=[bank], frames=frames))[0]

    try:
        device.send(b"HLUT/1 HELLO\n")
        caps = next(device.lines(3))
        check(caps.startswith("HLUT/1 CAPS e6 240 240 "), "no CAPS")
        flags = caps.split()[5:]
        check(hardware.validate_firmware(flags) == hardware.COMMUNITY_VERSION, "capability mismatch")
        check(hardware.image_formats(flags) == [2], "only the native full refresh may be enabled")
        device.info = dict(firmware=hardware.IDENT, flags=flags)
        check(device.probe()["stage"] == "idle", "initial probe")
        device.send(b"HLUT/1 DCLEAR\n")
        check(next(device.lines(2)) == "HLUT/1 DCLEARED", "clear")

        for rate in (12,24):
            p=packet(2,4,rate==24)
            report=device.play([p],record,stop,rate)
            verify("workbench",report,p[5])
        for units in (1,2):
            packets=[packet(units,20),packet(units,22),packet(units,4,True),packet(units,3)]
            expected=sum(p[5] for p in packets)
            report=device.play(packets,record,stop)
            check(any(s.startswith("HLUT/1 SCREDIT 3 ") for s in log),"no continuation credit")
            verify("stream",report,expected)

        with tempfile.TemporaryDirectory() as scratch:
            palette.configure(Path(scratch).resolve())
            raw,meta=palette.chart("e6n4")
            meta.update(native="image",fnv=f"{dw.fnv(raw):08x}")
            report=device.native(raw,meta,record,stop)
            verify("image",report,1)
            device.sleep_image()

        endpoint.cancel_on_start=stop
        try:
            device.play([packet(2,2)],record,stop)
        except hardware.Halt:
            check(stop.is_set() and log[-1].endswith("ESP_ERR_NOT_FINISHED"), "stop acknowledgment")
            check(not endpoint.queue,"cancellation byte not consumed")
            check(device.info is None and device.link is None, "cancel must require a new HELLO")
        else:
            raise AssertionError("unexpected execution after CAN")
        print("Desktop parser matched CE handshake, 12/24 MHz, DW1/DW2, two streams, image and CAN.")
    finally:
        endpoint.close()


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable",type=Path)
    parser.add_argument("--engine",type=Path,default=Path(__file__).resolve().parents[3]/"Engine")
    opts=parser.parse_args()
    run(opts.executable.resolve(),opts.engine.resolve())
