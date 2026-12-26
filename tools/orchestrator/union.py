"""Keep both sides (ours first) of every conflict in the named files; line endings stay as they were.

python tools/orchestrator/union.py <file> [<file> ...]

Only for lists where both sides only added entries. Read the result before committing it.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path


def keep_both(data: bytes) -> tuple[bytes, int]:
    """The text without its conflict markers and the number of conflicts; ValueError when unclear."""

    crlf = b"\r\n" in data
    out: list[str] = []
    state, conflicts = "", 0
    for line in data.decode("utf-8").replace("\r\n", "\n").split("\n"):
        if line.startswith("<<<<<<< ") and not state:
            state = "ours"
        elif line == "=======" and state == "ours":
            state = "theirs"
        elif line.startswith(">>>>>>> ") and state == "theirs":
            state, conflicts = "", conflicts + 1
        elif line.startswith("||||||| ") and state == "ours":
            raise ValueError("diff3 conflict: resolve it by hand")
        else:
            out.append(line)
    if state or not conflicts:
        raise ValueError("no complete conflict found")
    text = "\n".join(out)
    return (text.replace("\n", "\r\n") if crlf else text).encode("utf-8"), conflicts


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("files", nargs="*", type=Path)
    args = parser.parse_args(argv)
    if not args.files:
        parser.print_help()
    for path in args.files:
        data, conflicts = keep_both(path.read_bytes())
        path.write_bytes(data)
        print(path, conflicts)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
