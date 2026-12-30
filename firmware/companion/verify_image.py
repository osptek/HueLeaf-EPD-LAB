"""Offline ESP32-H2 application checker. No SDK dependency or serial access."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import sys

VERSION = "2.0.0-ce.1"
PROJECT = "HueLeaf-CE-H2"
FACTORY_BYTES = 0x1B9000


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def inspect(data):
    n = len(data)
    require(320 <= n <= FACTORY_BYTES and n % 16 == 0, "wrong application length")
    require(data[0] == 0xE9 and 1 <= data[1] <= 16, "invalid ESP image header")
    require(data[3] >> 4 == 2, "expected 4 MiB flash configuration")
    require(data[12:14] == b"\x10\x00", "only ESP32-H2 is supported")
    require(data[23] == 1 and hashlib.sha256(data[:-32]).digest() == data[-32:],
            "missing or incorrect appended image hash")
    end, checksum = 24, 0xEF
    for index in range(data[1]):
        require(end + 8 <= n - 33, "short segment header")
        _, size = struct.unpack_from("<II", data, end)
        end += 8
        require(size % 4 == 0 and end + size <= n - 33, "bad segment size")
        require(index != 0 or size >= 256, "missing application descriptor")
        for byte in data[end:end + size]:
            checksum ^= byte
        end += size
    require(end <= n - 33 < end + 16 and not any(data[end:-33]), "unexpected trailer")
    require(checksum == data[-33], "incorrect image checksum")
    require(data[32:36] == b"\x32\x54\xcd\xab", "invalid application magic")

    def field(offset):
        return data[offset:offset + 32].split(b"\0", 1)[0].decode("ascii")

    require(field(48) == VERSION and field(80) == PROJECT, "not the matching companion application")
    elf_digest = data[176:208].hex()
    require(len(set(elf_digest)) > 1, "missing ELF fingerprint")
    return dict(project=PROJECT, version=VERSION, chip="ESP32-H2", sdk=field(144),
                bytes=n, applicationSHA256=sha(data), elfSHA256=elf_digest,
                imageChecksum=f"{checksum:02x}", appendedSHA256=data[-32:].hex())


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("image", type=Path, nargs="?", default=Path(__file__).with_name(PROJECT + ".bin"))
    ap.add_argument("--elf", type=Path, help="compare the originating local ELF")
    ap.add_argument("--sha256", help="expected hash of the entire application BIN")
    ap.add_argument("--elf-sha256", help="expected HELLO elf= fingerprint")
    args = ap.parse_args()
    try:
        require(args.image.stat().st_size <= FACTORY_BYTES, "oversized image")
        info = inspect(args.image.read_bytes())
        if args.elf:
            require(info["elfSHA256"] == sha(args.elf.read_bytes()), "originating ELF mismatch")
        for key, expected in (("applicationSHA256", args.sha256), ("elfSHA256", args.elf_sha256)):
            if expected is not None:
                require(info[key] == expected.lower(), f"mismatched {key}")
        print(json.dumps(info, indent=2))
    except (OSError, ValueError) as exc:
        print(f"Verification failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
