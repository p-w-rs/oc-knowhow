"""Check that a disk image holds a file's bytes at an offset: e.g. what a system wrote through its block driver.

  python check_disk.py build/disk.img --offset 1048576 --file data.txt --name blk
prints where the bytes were found and "<name>: OK", or "<name>: FAILED: …" with the first differing byte; exit
status 0 or 1.
"""

import argparse
import os
import sys


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("image")
    p.add_argument("--offset", type=lambda s: int(s, 0), required=True, help="byte offset in the image")
    p.add_argument("--file", required=True, help="the bytes that must be there")
    p.add_argument("--name", default="disk")
    a = p.parse_args()

    with open(a.file, "rb") as f:
        want = f.read()
    with open(a.image, "rb") as f:
        f.seek(a.offset)
        got = f.read(len(want))
    image, wanted = os.path.basename(a.image), os.path.basename(a.file)
    if got != want:
        at = next((i for i, (x, y) in enumerate(zip(got, want)) if x != y), min(len(got), len(want)))
        print(f"{a.name}: FAILED: {image} differs from {wanted} at byte {a.offset + at} (offset {a.offset} + {at})")
        return 1
    print(f"{a.name}: the {len(want)} bytes of {wanted} are in {image} at byte {a.offset}")
    print(f"{a.name}: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
