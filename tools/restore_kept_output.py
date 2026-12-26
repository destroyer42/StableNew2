"""OUTPUT-COPY-RESTORE: bring one kept picture or clip back from the off-PC folder.

    python -m tools.restore_kept_output --share <off-PC backup folder> find <part of the old path or SHA-256>
    python -m tools.restore_kept_output --share <off-PC backup folder> restore <SHA-256> [--to <full file path>]

``restore`` checks the file's SHA-256 and never writes over a file that is there. The share is only read.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

from src.app.kept_output_copy import KEPT_FOLDER_NAME, LIST_NAME, find_kept, restore_kept

SHOWN = 20


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Bring one kept picture or clip back.")
    parser.add_argument("--share", type=Path, required=True, help="the off-PC backup folder")
    commands = parser.add_subparsers(dest="command", required=True)
    find = commands.add_parser("find", help="list files by a part of their old path or SHA-256")
    find.add_argument("text")
    restore = commands.add_parser("restore", help="bring one file back")
    restore.add_argument("sha256")
    restore.add_argument("--to", type=Path, help="another full file path than the old one")
    args = parser.parse_args(argv)

    target = args.share / KEPT_FOLDER_NAME
    try:
        if not (target / LIST_NAME).is_file():
            raise OSError(f"there is no {LIST_NAME} in {target}")
        if args.command == "find":
            found = find_kept(target, args.text)
            for digest, entry in found[:SHOWN]:
                print(f"{digest}  {entry.get('mark') or 'no longer marked'}  {entry.get('path')}")
            print(f"{len(found)} found" + (f", {SHOWN} shown" if len(found) > SHOWN else ""))
            return 0 if found else 1
        print(f"Restored to {restore_kept(target, args.sha256.lower(), args.to)}")
    except KeyError:
        print("Not restored: no file with that SHA-256 is in the list")
        return 1
    except (OSError, ValueError) as exc:
        print(f"Not done: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
