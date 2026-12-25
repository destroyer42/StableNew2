"""Mark the old picture jobs nobody kept or deleted as "not decided". A dry run unless ``--apply`` is given.

    python -m tools.learning_mark_not_decided --before 2026-12-01            # the default: counts, writes nothing
    python -m tools.learning_mark_not_decided --before 2026-12-01 --apply    # appends one mark
    python -m tools.learning_mark_not_decided --undo <mark id>               # takes that mark back

The mark is one line in ``not_decided_jobs.jsonl`` beside the Learning records. No job, picture or rating changes, and
running it again marks nothing twice.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from src.learning import not_decided


def main(argv: Sequence[str] | None = None) -> int:
    from src.learning.learning_paths import get_learning_records_path

    parser = argparse.ArgumentParser(
        prog="learning_mark_not_decided", description=__doc__.split("\n\n")[0]
    )
    parser.add_argument("--before", type=date.fromisoformat, help="only jobs from before this day")
    parser.add_argument(
        "--records", type=Path, help="the Learning records file (default: the app's)"
    )
    parser.add_argument("--jobs-db", type=Path, help="the job History file (default: the app's)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="count only (the default)")
    mode.add_argument("--apply", action="store_true", help="append the mark")
    mode.add_argument("--undo", metavar="MARK", help="take a mark back")
    args = parser.parse_args(argv)

    records = args.records or get_learning_records_path(create_parent=False)
    if args.undo:
        count = not_decided.undo(records, args.undo)
        print(
            f"Took back the mark on {count} job(s)." if count else "No such mark; nothing changed."
        )
        return 0 if count else 1
    if args.before is None:
        parser.error("--before YYYY-MM-DD is needed")
    database = args.jobs_db
    if database is None:
        from src.state import workspace_paths

        database = workspace_paths.workspace_paths.job_repository()
    try:
        jobs = not_decided.undecided_jobs(Path(database), Path(records), args.before)
    except (OSError, sqlite3.Error) as error:
        print(f"The job History could not be read ({error}); nothing is marked.", file=sys.stderr)
        return 2
    print(f"{len(jobs)} picture job(s) from before {args.before} have no Keep or Delete.")
    if not args.apply:
        print("Dry run: nothing is written. Add --apply to mark them.")
        return 0
    if not jobs:
        print("Nothing to mark.")
        return 0
    identity = not_decided.mark(Path(records), jobs, args.before)
    print(f"Marked {len(jobs)} as not decided. To take it back: --undo {identity}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
