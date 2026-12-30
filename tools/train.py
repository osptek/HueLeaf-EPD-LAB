"""Train, evaluate or run a data-only Community model. Never connects hardware."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Engine"))
for key in ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "OMP_NUM_THREADS"):
    os.environ[key] = "1"

import model_store
import trainer


def read_bytes(path, limit):
    if not path.is_file() or not 0 < path.stat().st_size <= limit:
        raise ValueError(f"Expected a non-empty file of at most {limit:,} bytes: {path}")
    with path.open("rb") as f:
        raw = f.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("File grew while reading")
    return raw


def out_paths(args):
    targets = [
        p.absolute()
        for p in (getattr(args, "output", None), getattr(args, "report", None))
        if p is not None
    ]
    if len({p.resolve() for p in targets}) != len(targets):
        raise ValueError("Choose different paths for model and report")
    for target in targets:
        if target.exists() or target.is_symlink():
            raise ValueError(f"Output already exists: {target}")
        if not target.parent.is_dir():
            raise ValueError(f"Create the output directory first: {target.parent}")


def write_bytes(path, data):
    with path.open("xb") as f:
        f.write(data)


def run(args):
    out_paths(args)
    if args.action in ("fit", "evaluate"):
        csv_bytes = read_bytes(args.csv, trainer.MAX_CSV_BYTES)
    if args.action == "fit":
        name = args.name or args.output.stem
        model, result = trainer.train(csv_bytes, name, seed=args.seed, ridge=args.ridge)
        blob = model_store.pack(name, model)
        # Read back the exact container that a desktop user will import.
        restored = model_store.unpack(blob)
        if restored["model"] != model:
            raise ValueError("Model parameters changed during packing")
        write_bytes(args.output, blob)
    else:
        blob = read_bytes(args.model, model_store.ENCODED_LIMIT)
        doc = model_store.unpack(blob)
        if args.action == "evaluate":
            result = trainer.evaluate(doc["model"], csv_bytes)
        else:
            values = model_store.predict(doc, args.slots, args.area, args.point)
            result = {
                "quantity": "relative Lab",
                "point": args.point,
                "area": args.area,
                "slots": args.slots,
                "lab": values,
            }
    text = json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    if args.report:
        write_bytes(args.report, text.encode("utf-8"))
    sys.stdout.buffer.write(text.encode("utf-8"))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="action", required=True)
    fit = sub.add_parser("fit", help="Fit a regression and score unseen slot trajectories")
    fit.add_argument("csv", type=Path)
    fit.add_argument("--name", help="Display name, defaults to output file stem")
    fit.add_argument("--output", type=Path, required=True, help="Path to a new .hlmodel file")
    fit.add_argument("--seed", type=int, default=2026)
    fit.add_argument("--ridge", type=float, default=0.01)
    score = sub.add_parser("evaluate", help="Reproduce the holdout or score a separate CSV")
    score.add_argument("csv", type=Path)
    predict = sub.add_parser("predict", help="Predict one episode starting from zero history")
    predict.add_argument("--slots", required=True)
    predict.add_argument("--area", type=float, default=1.0)
    predict.add_argument("--point", type=int, nargs=2, default=[118, 118], metavar=("X", "Y"))
    for cmd in (score, predict):
        cmd.add_argument("--model", type=Path, required=True, help="Community .hlmodel input file")
    for cmd in (fit, score, predict):
        cmd.add_argument("--report", type=Path, help="Also write UTF-8 JSON to a new file")
    try:
        run(cli.parse_args())
    except (ValueError, OSError, TypeError, KeyError, OverflowError, UnicodeError) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    main()
