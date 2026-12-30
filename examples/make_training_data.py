"""Generate the same deterministic, synthetic CSV as the desktop training example."""
import argparse
from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Engine"))
import trainer


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, required=True, help="New UTF-8 CSV file")
    args = cli.parse_args()
    sample = trainer.demo_csv()
    try:
        with args.output.open("xb") as f:
            f.write(sample)
    except OSError as exc:
        cli.error(str(exc))
    print(f"Generated {len(sample)} bytes of synthetic data.")
