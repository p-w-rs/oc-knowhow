"""Run the Microkit tool on system descriptions and check that it accepts or rejects each one as the file says.

Each case is a .system file whose XML comments say what to expect:
  <!-- expect: <text> -->        text that must appear in the tool's output (repeatable; stdout and stderr together)
  <!-- exit: <status> -->        the tool's exit status (default 1: rejected)
  <!-- boards: <board> ... -->   check it only for these boards (default: every board)
The tool runs from the case's folder with --search-path for the protection domains' ELF files; its image and report go
to --out. One line per case, then "sdf_check: OK (<n> cases, <s> s)" or "sdf_check: FAILED (...)"; exit status 0 when
every case behaved as expected, 1 otherwise, 2 for bad arguments.
  python sdf_check.py --microkit <sdk>/bin/microkit --board qemu_virt_aarch64 --config debug \\
      --search-path build --out build/cases cases/*.system
"""

import argparse
import os
import re
import subprocess
import sys
import time

DIRECTIVE = re.compile(r"<!--\s*(expect|exit|boards):\s*(.*?)\s*-->", re.S)


def directives(path):
    expect, status, boards = [], 1, None
    with open(path, encoding="utf-8") as f:
        text = f.read()
    for key, value in DIRECTIVE.findall(text):
        value = " ".join(value.split())
        if key == "expect":
            expect.append(value)
        elif key == "exit":
            status = int(value)
        else:
            boards = value.split()
    return expect, status, boards


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--microkit", required=True, help="the Microkit tool (<sdk>/bin/microkit)")
    p.add_argument("--board", required=True)
    p.add_argument("--config", default="debug")
    p.add_argument("--search-path", required=True, help="folder with the protection domains' ELF files")
    p.add_argument("--out", required=True, help="folder for the images and reports")
    p.add_argument("cases", nargs="+", help=".system files")
    a = p.parse_args()

    os.makedirs(a.out, exist_ok=True)
    start = time.monotonic()
    checked, skipped, failed = 0, 0, []
    for case in a.cases:
        name = os.path.splitext(os.path.basename(case))[0]
        expect, status, boards = directives(case)
        if boards and a.board not in boards:
            skipped += 1
            print(f"sdf_check: skip {name} (only {', '.join(boards)})")
            continue
        if not expect:
            failed.append(name)
            print(f"sdf_check: FAIL {name}: no <!-- expect: … --> line")
            continue
        # The case by its file name (the tool runs in its folder), so that messages show "<case>.system:<line>:<col>"
        command = [a.microkit, os.path.basename(case), "--search-path", os.path.abspath(a.search_path),
                   "--board", a.board, "--config", a.config, "-o", os.path.abspath(os.path.join(a.out, name + ".img")),
                   "-r", os.path.abspath(os.path.join(a.out, name + ".txt"))]
        r = subprocess.run(command, cwd=os.path.dirname(os.path.abspath(case)), capture_output=True, text=True)
        output = (r.stdout + r.stderr).replace("\r", "")
        missing = [t for t in expect if t not in " ".join(output.split())]
        checked += 1
        if r.returncode != status or missing:
            failed.append(name)
            why = [f"exit status {r.returncode}, expected {status}"] if r.returncode != status else []
            why += [f"missing {t!r}" for t in missing]
            print(f"sdf_check: FAIL {name}: {'; '.join(why)}")
            print("    " + "\n    ".join(output.rstrip("\n").split("\n")))
            continue
        lines = [line for line in output.split("\n") if line.strip()]
        shown = next((line for line in lines if expect[0][:40] in " ".join(line.split())), lines[0] if lines else "")
        print(f"sdf_check: ok   {name} (exit {r.returncode}): {shown.strip()[:160]}")

    elapsed = time.monotonic() - start
    note = f", {skipped} not for {a.board}" if skipped else ""
    if failed:
        print(f"sdf_check: FAILED ({len(failed)} of {checked} cases: {', '.join(failed)}{note}; {elapsed:.1f} s)")
        return 1
    print(f"sdf_check: OK ({checked} cases{note}, {elapsed:.1f} s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
