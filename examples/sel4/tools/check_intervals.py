"""Check that numbers a system printed are evenly spaced: e.g. the timestamps of 1-second timeouts.

  python check_intervals.py console.log --pattern 'The time \\(in nanoseconds\\) was: (\\d+)' --count 6 \\
      --interval 1e9 --tolerance 0.05 --name timer
reads the console log (tools/qemu_run.py --log), takes the first --count matches of the pattern's first group, and
checks that every difference between consecutive values is within --tolerance (a fraction) of --interval. Prints the
differences and "<name>: OK" or "<name>: FAILED: …"; exit status 0 or 1.
"""

import argparse
import re
import sys


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("log")
    p.add_argument("--pattern", required=True, help="regular expression whose first group is the number")
    p.add_argument("--count", type=int, required=True, help="how many values to compare (at least 2)")
    p.add_argument("--interval", type=float, required=True, help="the expected difference")
    p.add_argument("--tolerance", type=float, default=0.05, help="allowed deviation as a fraction (default 0.05)")
    p.add_argument("--name", default="intervals")
    a = p.parse_args()

    with open(a.log, encoding="utf-8", errors="replace") as f:
        values = [int(m.group(1)) for m in re.finditer(a.pattern, f.read())][: a.count]
    if len(values) < max(a.count, 2):
        print(f"{a.name}: FAILED: {len(values)} values in {a.log}, expected {a.count}")
        return 1
    deltas = [b - c for c, b in zip(values, values[1:])]
    worst = max(abs(d - a.interval) / a.interval for d in deltas)
    print(f"{a.name}: differences {', '.join(str(d) for d in deltas)} (largest deviation {worst:.2%})")
    if worst > a.tolerance:
        print(f"{a.name}: FAILED: a difference deviates more than {a.tolerance:.0%} from {a.interval:g}")
        return 1
    print(f"{a.name}: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
