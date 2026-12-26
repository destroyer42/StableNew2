"""Apply the difference a failed golden-file test printed in a downloaded CI log to the golden JSON file.

python tools/orchestrator/golden_from_log.py <job log> <golden file>

Read the changed lines afterwards: this copies what the run produced, right or wrong.
"""

from __future__ import annotations

import argparse
import json
import re
from collections.abc import Sequence
from pathlib import Path

LOG_LINE = re.compile(r"^\S+Z E   ?(.*)$")


def diff_rows(log: str) -> list[str]:
    """The ndiff rows that follow pytest's "Skipping ..." line, without their common indent."""

    rows: list[str] = []
    on = False
    for raw in log.split("\n"):
        found = LOG_LINE.match(raw.rstrip("\r"))
        if not found:
            if on and rows:
                break
            continue
        text = found.group(1)
        if "Skipping" in text:
            on = True
        elif on:
            rows.append(text)
    marked = [r for r in rows if r.lstrip(" ")[:2] in ("- ", "+ ", "? ")]
    if not marked:
        raise ValueError("no golden difference found in the log")
    pad = min(len(r) - len(r.lstrip(" ")) for r in marked)
    return [r[pad:] for r in rows if r[pad : pad + 1] != "?"]


def apply(stored: str, rows: list[str]) -> str:
    """``stored`` with the old block replaced by the new one; ValueError when that is not certain."""

    old = "\n".join(r[2:] for r in rows if r[:1] in (" ", "-", "")).strip("\n")
    new = "\n".join(r[2:] for r in rows if r[:1] in (" ", "+", "")).strip("\n")
    if stored.count(old) != 1:
        raise ValueError(f"the old block is in the golden file {stored.count(old)} times")
    out = stored.replace(old, new)
    if json.dumps(json.loads(out), indent=1, sort_keys=True) + "\n" != out:
        raise ValueError("the result is not in the golden file's format")
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("log", nargs="?", type=Path)
    parser.add_argument("golden", nargs="?", type=Path)
    args = parser.parse_args(argv)
    if args.log is None or args.golden is None:
        parser.print_help()
        return 0
    data = args.golden.read_bytes()
    crlf = b"\r\n" in data
    stored = data.decode("utf-8").replace("\r\n", "\n")
    out = apply(stored, diff_rows(args.log.read_text(encoding="utf-8", errors="replace")))
    changed = sum(a != b for a, b in zip(stored.split("\n"), out.split("\n"), strict=False))
    print("changed lines", changed)
    args.golden.write_bytes((out.replace("\n", "\r\n") if crlf else out).encode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
