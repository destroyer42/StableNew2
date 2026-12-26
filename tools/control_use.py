"""CONTROL-USE-COUNT: how often each control was used.

    python -m tools.control_use report --days 30

Reads ``state/control_use.json`` of the checkout it runs in (``--file`` names another) and prints the controls sorted by
use, then the known controls never used. It writes nothing.
"""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Sequence
from datetime import date, timedelta
from pathlib import Path

from src.help_wiki import all_pages
from src.services.control_use import PC, PHONE, ControlUseFile, default_file, phone_names


def known_controls() -> set[str]:
    """Every PC Help id, and every phone name written on a line that makes a control."""

    pc = {PC + row.id for page in all_pages() for row in (page.entry, *page.settings)}
    return pc | {PHONE + name for name in phone_names().controls}


def report(file: ControlUseFile, days: int, today: date | None = None) -> str:
    first = ((today or date.today()) - timedelta(days=days - 1)).isoformat()
    found, _batches = file.read()
    total: Counter[str] = Counter()
    for day, names in found.items():
        if day >= first:
            total.update(names)
    counted = sorted(day for day in found if day >= first)
    since = f"first counted day {counted[0]}" if counted else "nothing counted yet"
    lines = [f"Control use, last {days} days ({since})", "", "Used:"]
    lines += [
        f"{count:>8}  {name}"
        for name, count in sorted(total.items(), key=lambda one: (-one[1], one[0]))
    ]
    unused = sorted(known_controls() - set(total))
    lines += ["", f"Never used ({len(unused)}):"]
    lines += [f"          {name}" for name in unused]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="How often each control was used.")
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("report", help="the controls sorted by use, and those never used")
    one.add_argument("--days", type=int, default=30, choices=range(1, 91), metavar="1-90")
    one.add_argument("--file", type=Path, help="a control_use.json to read")
    args = parser.parse_args(argv)
    file = ControlUseFile(args.file) if args.file else default_file()
    print(report(file, args.days))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
