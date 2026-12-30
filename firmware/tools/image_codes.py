"""Check the demonstration tables or emit a local user's C image-code mask."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODES = {"e6n4": 2, "e6f4": 9, "e6q6": 13, "e6f6": 3}
NATIVE = {0:[0,0,0], 1:[255,255,255], 2:[255,255,0], 3:[255,0,0], 5:[0,0,255], 6:[0,255,0]}


def read(path):
    if not path.is_file() or path.stat().st_size > 256 * 1024:
        raise ValueError("expected a local palette JSON, at most 256 KiB")
    table = json.loads(path.read_text(encoding="utf-8-sig"))
    mode = table["mode"]
    if mode not in MODES or table.get("schema", "hueleaf.community.palette/1") != "hueleaf.community.palette/1":
        raise ValueError("invalid schema or mode")
    n = 6 if mode.endswith("4") else 48
    if len(table["rows"]) != n:
        raise ValueError(f"{mode}: expected {n} entries")
    result = {}
    for item in table["rows"]:
        code, rgb = item["code"], item["rgb"]
        if type(code) is not int or not 0 <= code < 64 or code in result:
            raise ValueError(f"{mode}: duplicate or out-of-range code")
        if not isinstance(rgb,list) or len(rgb) != 3 or any(type(x) is not int or not 0 <= x <= 255 for x in rgb):
            raise ValueError(f"{mode}: invalid RGB")
        result[code] = rgb
    if n == 6 and set(result) != set(NATIVE):
        raise ValueError("native code map mismatch")
    return mode, result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("table", type=Path, nargs="?", help="print a mask for this user table without writing files")
    args = cli.parse_args()
    if args.table:
        key, rows = read(args.table)
        mask = sum(1 << code for code in rows)
        print(f"{key} format {MODES[key]}: UINT64_C(0x{mask:016x})")
        return
    cube = {n: [round((n//12)*255/3), round((n//4%3)*255/2), round((n%4)*255/3)] for n in range(48)}
    for mode in MODES:
        key, rows = read(ROOT / "Engine" / "palettes" / f"{mode}.json")
        if key != mode or rows != (NATIVE if mode.endswith("4") else cube):
            raise ValueError(f"{mode}: expected only the mathematical demonstration set")
    print("Four illustrative colour sets verified.")


if __name__ == "__main__":
    main()
