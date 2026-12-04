"""LEARN-LOOP LOOP-5a: close the finished, never-rated Learning experiments in one reviewed step.

    python -m tools.learning_close_finished                      # dry run: lists what it would close, writes nothing
    python -m tools.learning_close_finished --apply --plan-id ID  # closes exactly that plan

The default is read-only. The dry run lists every saved experiment with the reason it is or is not closed and prints
the plan's id; ``--apply`` refuses unless it is given that id and the plan is still the same. The rules are
``src/learning/phone_experiment.py`` (``bulk_close_plan``, ``apply_bulk_close``): an experiment is closed as
"insufficient evidence, closed by operator" (owner decision OD-1) only when its jobs ended, it is open, its study is
an ordinary or local one, it still awaits ratings and it was last saved more than ``--older-than-days`` days ago
(default 7; 0 offers the recent ones too). The only write is each session's ``closure`` block, the one the Close
button writes; Reopen in the Experiment Library undoes any of them. No job, picture, rating or index is touched.

The Learning store's lock is process-local, so apply it while no one is working in the Learning tab (the app being
closed is safest); a close is a small atomic file replace and the app's own saves carry a stored closure forward.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

from src.learning import phone_experiment as phone


def _line(entry: phone.CloseEntry) -> str:
    verdict = "close" if entry.close else "keep "
    why = "" if entry.close else f"  ({entry.reason})"
    return f"  {verdict} {entry.experiment_id}  {entry.study or '?'}  {entry.unrated} unrated  saved {entry.updated_at[:10]}{why}"


def main(argv: Sequence[str] | None = None) -> int:
    from src.learning.experiment_store import LearningExperimentStore
    from src.learning.learning_paths import get_learning_experiments_root, get_learning_records_path

    parser = argparse.ArgumentParser(
        prog="learning_close_finished", description=__doc__.split("\n\n")[0]
    )
    parser.add_argument(
        "--root", type=Path, help="the Experiment Library folder (default: the app's)"
    )
    parser.add_argument(
        "--records", type=Path, help="the Learning records file (default: the app's)"
    )
    parser.add_argument("--older-than-days", type=float, default=phone.STALE_DAYS)
    parser.add_argument(
        "--apply", action="store_true", help="close what the plan lists (needs --plan-id)"
    )
    parser.add_argument("--plan-id", default="", help="the id the dry run printed")
    args = parser.parse_args(argv)

    root = args.root or get_learning_experiments_root(create=False)
    records = args.records or get_learning_records_path(create_parent=False)
    if not Path(root).is_dir():
        print(f"No Experiment Library at {root}; nothing was read or written.", file=sys.stderr)
        return 2
    if args.apply and not args.plan_id:
        print("--apply needs --plan-id from a dry run. Nothing was closed.", file=sys.stderr)
        return 2

    store = LearningExperimentStore(root)
    entries = phone.bulk_close_plan(store, records, older_than_days=args.older_than_days)
    closing = [entry for entry in entries if entry.close]
    identity = phone.plan_id(entries)
    if not args.apply:
        print(
            f"Dry run: nothing is written. {len(entries)} saved experiments, {len(closing)} would be closed."
        )
        for entry in sorted(entries, key=lambda e: (not e.close, e.experiment_id)):
            print(_line(entry))
        kept = Counter(entry.reason for entry in entries if not entry.close)
        for reason, count in kept.most_common():
            print(f"  kept {count}: {reason}")
        print(f"Plan id: {identity}")
        print(
            f"To close these {len(closing)}: python -m tools.learning_close_finished --apply --plan-id {identity}"
        )
        return 0
    try:
        result = phone.apply_bulk_close(store, records, entries, args.plan_id)
    except phone.BulkCloseRefused as refused:
        print(str(refused), file=sys.stderr)
        return 2
    print(f"Closed {len(result.closed)} experiments as insufficient evidence, closed by operator.")
    for identity_closed in result.closed:
        print(f"  closed {identity_closed}")
    for identity_skipped, why in result.skipped:
        print(f"  skipped {identity_skipped}: {why}")
    return 1 if result.skipped else 0


if __name__ == "__main__":
    raise SystemExit(main())
