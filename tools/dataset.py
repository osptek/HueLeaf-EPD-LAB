"""Read local Community group runs and create a new CSV without operating any device."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Engine"))
for key in ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "OMP_NUM_THREADS"):
    os.environ[key] = "1"

import dataset_export


def _workspace(folder, role):
    path = folder.absolute()
    if path.as_posix().startswith("//") or path.resolve() != path or not path.is_dir():
        raise ValueError("Choose a local Community directory without redirected paths")
    marker = path / (".hueleaf-community-" + role)
    if (
        marker.resolve() != marker
        or not marker.is_file()
        or marker.stat().st_size > 96
        or marker.read_bytes() != f"HueLeaf Community {role} 1\n".encode("ascii")
    ):
        raise ValueError(f"Expected the Community {role} directory from Settings")
    return path


def run(args):
    archive = _workspace(args.archive, "archive")
    assets = _workspace(args.results, "results") / "assets" if args.results else None
    protected = [archive] + ([assets] if assets else [])
    targets = [p.absolute() for p in (args.output, args.report) if p is not None]
    if len(set(targets)) != len(targets):
        raise ValueError("Use different output paths")
    for path in targets:
        if (
            path.as_posix().startswith("//")
            or path.resolve() != path
            or not path.parent.is_dir()
            or path.exists()
            or path.is_symlink()
            or any(path.is_relative_to(p) for p in protected)
        ):
            raise ValueError("Choose a new local file outside the archive and assets directories")
    app = SimpleNamespace(runs=archive / "runs", files=assets)
    raw, summary = dataset_export.export_csv(app, args.run)
    report = (json.dumps(summary, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode()
    with args.output.open("xb") as f:
        f.write(raw)
    if args.report:
        with args.report.open("xb") as f:
            f.write(report)
    sys.stdout.buffer.write(report)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--archive", required=True, type=Path, help="Community archive directory")
    cli.add_argument(
        "--results", type=Path, help="Community results directory containing saved white images"
    )
    cli.add_argument(
        "--run", action="append", required=True, help="Run ID, repeat for each run (up to 64)"
    )
    cli.add_argument("--output", type=Path, required=True, help="New UTF-8 CSV")
    cli.add_argument("--report", type=Path, help="Optional new JSON summary")
    try:
        run(cli.parse_args())
    except (ValueError, OSError, RuntimeError) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    main()
