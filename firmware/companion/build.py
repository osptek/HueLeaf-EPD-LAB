"""Build and check a community H2 application in an activated ESP-IDF shell."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_image import inspect, sha, PROJECT


def main():
    root = Path(__file__).resolve().parent
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("-B", "--out", type=Path, default=root / "build",
                     help="dedicated build directory (default: companion/build)")
    cli.add_argument("-j", "--jobs", type=int, default=4)
    args = cli.parse_args()
    sdk = os.environ.get("IDF_PATH")
    if not sdk or not (Path(sdk) / "tools" / "cmake" / "project.cmake").is_file():
        cli.error("activate the ESP-IDF 5.5.4 environment first")
    for tool in ("cmake", "ninja", "riscv32-esp-elf-gcc"):
        if not shutil.which(tool):
            cli.error(f"{tool} missing from the ESP-IDF environment")
    if not 1 <= args.jobs <= 64:
        cli.error("choose 1 to 64 parallel jobs")
    build = args.out.resolve()
    if build == root or build in root.parents:
        cli.error("choose a dedicated build directory outside the source root")
    if build.exists() and any(build.iterdir()):
        cache = build / "CMakeCache.txt"
        if not cache.is_file() or not any(
            line.startswith("CMAKE_HOME_DIRECTORY:INTERNAL=") and
            Path(line.split("=", 1)[1]).resolve() == root
            for line in cache.read_text(encoding="utf-8").splitlines()
        ):
            cli.error("output directory belongs to another project or is not empty")
    build.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, IDF_COMPONENT_MANAGER="0", IDF_CCACHE_ENABLE="0",
               PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
    subprocess.run(["cmake", "-S", str(root), "-B", str(build), "-G", "Ninja",
                    f"-DPYTHON={Path(sys.executable).as_posix()}", "-DIDF_TARGET=esp32h2",
                    f"-DSDKCONFIG={(build / 'sdkconfig').as_posix()}"], env=env, check=True)
    subprocess.run(["cmake", "--build", str(build), "-j", str(args.jobs)], env=env, check=True)
    app = build / (PROJECT + ".bin")
    info = inspect(app.read_bytes())
    if info["elfSHA256"] != sha(app.with_suffix(".elf").read_bytes()):
        raise ValueError("application descriptor does not match the linked ELF")
    report = json.dumps(info, indent=2) + "\n"
    (build / "image-info.json").write_text(report, encoding="utf-8")
    print(report)
    print(f"Application only: {app}")
    print("No serial port opened. Check the board and partition layout before use.")


if __name__ == "__main__":
    main()
