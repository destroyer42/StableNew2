"""LEARNED-1: close the Learning experiments whose generation never finished and has no live job, as abandoned.

    python -m tools.learning_close_stale --dry-run   # the default: lists what it would close, writes nothing
    python -m tools.learning_close_stale --apply     # closes exactly those, one closure block each

An experiment is listed when its saved plan still holds a variant that is not finished (queued, running, needs
attention) and History (``state/jobs.sqlite3``, opened read-only) holds no queued or running job for any such variant.
It is closed with the same block the phone's and the PC's "Close as abandoned" write: ``abandoned``, the reason and the
evidence it rested on. Nothing else is written: no job, picture, rating or index. Reopen in the Experiment Library (or
Undo under Closed from the phone) takes any of them back.

Idempotent: an experiment already closed is not listed again, so a second ``--apply`` closes nothing. If History cannot
be read nothing is listed (an unreadable History proves nothing). The Learning store's lock is process-local, so apply it
while no one is working in the Learning tab; a close is a small atomic file replace.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from src.learning import experiment_abandon as abandon
from src.learning import phone_open as work


def stale_items(store, records, lookup) -> list[work.OpenItem]:
    """The experiments this tool would close (reads only)."""

    ids = [handle.experiment_id for handle in store.list_handles()]
    return work.stuck_items(store, records, ids, lookup)


def main(argv: Sequence[str] | None = None) -> int:
    from src.learning.experiment_store import LearningExperimentStore
    from src.learning.learning_paths import get_learning_experiments_root, get_learning_records_path

    parser = argparse.ArgumentParser(
        prog="learning_close_stale", description=__doc__.split("\n\n")[0]
    )
    parser.add_argument(
        "--root", type=Path, help="the Experiment Library folder (default: the app's)"
    )
    parser.add_argument(
        "--records", type=Path, help="the Learning records file (default: the app's)"
    )
    parser.add_argument(
        "--jobs-db", type=Path, help="the job History file (default: state/jobs.sqlite3)"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="list only (the default)")
    mode.add_argument("--apply", action="store_true", help="close what the dry run lists")
    args = parser.parse_args(argv)

    root = args.root or get_learning_experiments_root(create=False)
    records = args.records or get_learning_records_path(create_parent=False)
    if not Path(root).is_dir():
        print(f"No Experiment Library at {root}; nothing was read or written.", file=sys.stderr)
        return 2
    lookup = abandon.history_statuses(args.jobs_db)
    if lookup([]) is None:
        print("The job History could not be read; nothing is listed or closed.", file=sys.stderr)
        return 2
    store = LearningExperimentStore(root)
    items = stale_items(store, records, lookup)
    verb = "Closing" if args.apply else "Dry run: nothing is written."
    print(f"{verb} {len(items)} never-finished experiment(s) with no live job.")
    for item in items:
        print(f"  {item.experiment_id}  {item.study or '?'}  {item.name}")
    if not args.apply:
        print("To close them: python -m tools.learning_close_stale --apply")
        return 0
    result = work.abandon_stuck(store, records, [item.experiment_id for item in items], lookup)
    print(f"Closed {len(result.closed)} as abandoned; {len(result.already)} already closed.")
    for identity, why in result.skipped:
        print(f"  skipped {identity}: {why}")
    return 1 if result.skipped else 0


if __name__ == "__main__":
    raise SystemExit(main())
