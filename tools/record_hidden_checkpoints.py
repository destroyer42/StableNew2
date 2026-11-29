"""Record which checkpoints never worked, so pickers hide them (DATA-HOLES).

Reads the job repository (read-only). Without ``--apply`` or ``--show`` it only prints what would be hidden::

    python tools/record_hidden_checkpoints.py                  # report only
    python tools/record_hidden_checkpoints.py --apply          # record the list
    python tools/record_hidden_checkpoints.py --show NAME      # show one again (repeatable)
    python tools/record_hidden_checkpoints.py --hide NAME      # hide one yourself (repeatable)

Stored jobs are not touched and still replay.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def main(argv: list[str] | None = None) -> int:
    from src.assets.hidden_checkpoints import (
        hidden_list_path,
        load_hidden,
        never_worked,
        save_hidden,
    )
    from src.learning.model_run_history import read_run_history
    from src.queue.job_repository import JobRepository
    from src.utils.checkpoint_identity import checkpoint_key

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--repository", type=Path, default=REPO_ROOT / "state" / "jobs.sqlite3")
    parser.add_argument("--list", type=Path, help="default: the per-user settings folder")
    parser.add_argument(
        "--apply", action="store_true", help="record the checkpoints that never worked"
    )
    parser.add_argument("--show", action="append", default=[], help="show this checkpoint again")
    parser.add_argument("--hide", action="append", default=[], help="hide this checkpoint")
    args = parser.parse_args(argv)

    path = args.list or hidden_list_path()
    found = load_hidden(path)
    if args.show or args.hide:
        hidden = dict(found.hidden)
        shown = set(found.shown)
        for name in args.show:
            shown.add(checkpoint_key(name))
        for name in args.hide:
            key = checkpoint_key(name)
            shown.discard(key)
            hidden[key] = "hidden by the operator"
        save_hidden(replace(found, hidden=hidden, shown=frozenset(shown)), path)
        print(f"Saved {path}")
        return 0

    if not args.repository.is_file():
        print(f"Missing job repository: {args.repository}")
        return 1
    repository = JobRepository.open_read_only(args.repository)
    try:
        failed = never_worked(read_run_history(repository))
    finally:
        repository.close()
    for key, reason in sorted(failed.items()):
        state = " (kept shown)" if key in found.shown else ""
        print(f"{key}: {reason}{state}")
    print(f"{len(failed)} checkpoints never worked.")
    if args.apply:
        save_hidden(replace(found, hidden={**found.hidden, **failed}), path)
        print(f"Saved {path}")
    else:
        print("Report only; run again with --apply to hide them.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
