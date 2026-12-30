"""Round-trip the desktop compiler's synthetic planes through the C decoder."""
from pathlib import Path
import json
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "Engine"))
import dw

EXE = Path(sys.argv[1]).resolve()


def run(*args, data=None, accept=True, cwd=None):
    proc = subprocess.run([str(EXE), *args], input=data, capture_output=True,
                          timeout=15, cwd=cwd)
    if proc.returncode != (0 if accept else 1):
        raise RuntimeError(f"{args}: {proc.returncode}, {proc.stderr!r}")
    if accept:
        return json.loads(proc.stdout)


def pixels(frame):
    if "pixels" in frame:
        return bytes(ord(c)-48 for row in frame["pixels"] for c in row)
    out = bytearray([3] * 57600)
    for x, y, w, h, slot in frame["rects"]:
        for top in range(y, y + h):
            start = top * 240 + x
            out[start:start+w] = bytes([slot]) * w
    return out


def bank(units):
    return {"slots": [[["0", units]] for _ in range(8)]}


def packet(banks, frames, pll=7):
    blob, info = dw.compile_program(dict(banks=banks, frames=frames, pll=pll))
    actual = run("-", data=blob)
    block = b"".join(pixels(f) * f.get("repeat", 1) for f in frames)
    expected = {k: info[k] for k in ("bytes", "fnv", "estimatedMs", "scans")}
    expected.update(format=blob[:3].decode("ascii"), banks=len(banks), pll=pll,
                    planeFnv=f"{dw.fnv(block):08x}")
    if actual != expected:
        raise ValueError((actual, expected))
    return blob


def main():
    empty = {"bank": 0, "rects": []}
    overlap = {"bank": 0, "rects": [[0, 0, 240, 240, 6], [3, 8, 33, 17, 1],
                                   [239, 239, 1, 1, 4], [4, 11, 8, 5, 3]]}
    a = packet([bank(2)], [empty, overlap])
    b = packet([bank(2)], [{"bank": 0, "pixels": ["01234567" * 30] * 240}])
    c = packet([bank(2)], [{"bank": 0, "pixels": ["3"*240]*12 +
                           ["6" * 31 + "1" * 32 + "4"*177] * 228}, overlap])
    if b[24] != 255 or c[24] != 254:
        raise ValueError("missing raw or run-length coverage")
    packet([bank(1), bank(7)], [dict(empty, repeat=2), dict(overlap, bank=1),
                                 dict(empty, repeat=3)], pll=4)
    packet([bank(1)], [dict(empty, repeat=210)])
    packet([bank(83)], [empty])
    for blob in (a, b, c):
        run("-", data=blob[:-1], accept=False)
        run("-", data=blob + b"\0", accept=False)
    with tempfile.TemporaryDirectory() as folder:
        files = []
        for index, packet_data in enumerate((a,b,c)):
            name = f"part-{index}.dw"
            path = Path(folder)/name
            path.write_bytes(packet_data)
            files.append(name)
        checked = run("--stream", "5", *files, cwd=folder)
        if checked["scans"] != 5 or checked["bytes"] != len(a+b+c):
            raise ValueError(checked)
        run("--stream", "6", *files, cwd=folder, accept=False)
    tables = Path(__file__).resolve().parents[2] / "Engine" / "palettes"
    for key, fmt, length in [("e6n4",2,28800),("e6f4",9,28800),("e6q6",13,43200),("e6f6",3,43200)]:
        bits = 4 if length == 28800 else 6
        rows = json.loads((tables / f"{key}.json").read_bytes())["rows"]
        codes = [r["code"] for r in rows]
        period = "".join(f"{code:0{bits}b}" for code in codes)
        payload = int(period, 2).to_bytes(len(period)//8, "big") * (57600//len(codes))
        info = run("--image", str(fmt), "-", data=payload)
        if info != {"image": fmt, "bytes": length, "fnv": f"{dw.fnv(payload):08x}"}:
            raise ValueError(info)
        for forbidden in set(range(1<<bits))-set(codes):
            last = payload[-1] & ~((1<<bits)-1) | forbidden
            run("--image",str(fmt),"-",data=payload[:-1]+bytes([last]),accept=False)
    for fmt in (5,8):
        run("--image",str(fmt),"-",data=payload,accept=False)
    print("DW1, DW2, raw, RLE, overlapping rectangles, multi-bank timing, stream and images passed")


if __name__ == "__main__":
    main()
