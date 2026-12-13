"""Turn a startup log from ``python -X importtime -m src.main`` into a ranked table.

The log is the program's stderr: the interpreter's ``import time:`` lines, with the app's own log lines among them.

    python tools/startup_report.py path/to/startup.log
"""

from __future__ import annotations

import argparse
import codecs
import re
import sys
from collections import Counter
from pathlib import Path

SLOWEST_COUNT = 30
PACKAGE_COUNT = 20

_IMPORT = re.compile(r"import time:\s*(\d+)\s*\|\s*(\d+)\s*\|\s*(\S+)")
_TIMING = re.compile(r"Startup timing: (window shown|first idle) after (\d+) ms")


def read_log(path: Path) -> str:
    """Read a log written by cmd, Start-Process (bytes as sent) or a PowerShell 5.1 redirect (UTF-16)."""

    data = path.read_bytes()
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16", errors="replace")
    return data.decode("utf-8-sig", errors="replace")


def build_report(text: str) -> str:
    modules: list[tuple[str, int, int]] = []
    timings: dict[str, int] = {}
    before_window_us: int | None = None
    self_total_us = 0
    for line in text.splitlines():
        for match in _IMPORT.finditer(line):
            self_us, cumulative_us, name = int(match[1]), int(match[2]), match[3]
            modules.append((name, self_us, cumulative_us))
            self_total_us += self_us
        timing = _TIMING.search(line)
        if timing:
            timings[timing[1]] = int(timing[2])
            if timing[1] == "window shown":
                before_window_us = self_total_us
    if not modules:
        raise ValueError("no 'import time:' lines found; start the app with python -X importtime")

    out = ["StableNew startup report", ""]
    for label in ("window shown", "first idle"):
        value = f"{timings[label]} ms" if label in timings else "not in this log"
        out.append(f"Process start to {label}: {value}")
    out.append(f"Total import time: {self_total_us / 1000:.0f} ms over {len(modules)} modules")
    if before_window_us is not None:
        out.append(
            f"  of which logged before the window was shown: {before_window_us / 1000:.0f} ms"
        )

    out += [
        "",
        f"{SLOWEST_COUNT} slowest modules by cumulative time (includes what each one imports)",
    ]
    out.append(f"{'rank':>4} {'cumulative ms':>14} {'self ms':>9}  module")
    slowest = sorted(modules, key=lambda item: item[2], reverse=True)[:SLOWEST_COUNT]
    for rank, (name, self_us, cumulative_us) in enumerate(slowest, 1):
        out.append(f"{rank:>4} {cumulative_us / 1000:>14.1f} {self_us / 1000:>9.1f}  {name}")

    packages: Counter[str] = Counter()
    for name, self_us, _ in modules:
        packages[name.split(".")[0]] += self_us
    out += ["", "Time by top-level package (self time, so the rows add up to the total)"]
    out.append(f"{'rank':>4} {'ms':>9} {'share':>6}  package")
    ranked = packages.most_common()
    for rank, (name, self_us) in enumerate(ranked[:PACKAGE_COUNT], 1):
        share = 100 * self_us / self_total_us if self_total_us else 0.0
        out.append(f"{rank:>4} {self_us / 1000:>9.1f} {share:>5.1f}%  {name}")
    rest = ranked[PACKAGE_COUNT:]
    if rest:
        out.append(
            f"     {sum(us for _, us in rest) / 1000:>9.1f}         ({len(rest)} more packages)"
        )
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("log", type=Path, help="stderr of python -X importtime -m src.main")
    args = parser.parse_args(argv)
    try:
        report = build_report(read_log(args.log))
    except (OSError, ValueError) as error:
        print(f"startup_report: {error}", file=sys.stderr)
        return 1
    print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
