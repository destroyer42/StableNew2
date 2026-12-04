"""One-time prune of the phone sync ledger's rows for a pass's temporary video frames (SYNC-SPEED-3).

    python -m tools.review_gateway_prune_temp_rows                 # count only: changes nothing
    python -m tools.review_gateway_prune_temp_rows --apply         # delete those rows
    python -m tools.review_gateway_prune_temp_rows --ledger PATH   # another ledger file (a copy, a test)

Before this fix the publisher recorded a ledger row for every file in a pass's temporary folders (RIFE and upscale work
folders, ``.ffmpeg_frames_*`` and ``.asm_*``), most of them as ``missing`` once the pass had removed them: tens of
thousands of rows a day that mean nothing. A row is removed only when its path is in such a folder
(``review_gateway_sources.is_temporary_path``) **and** it is not a ``published`` row, so nothing that is on the phone
is touched. Nothing is printed but counts, and no file is read or deleted: only ledger rows.

Run it with the app closed when it can be: a write while the sync worker is committing waits for it (30 s at most,
then the tool stops with nothing deleted from that batch). Deleting publish rows is counted by the ledger's own
trigger, so a running app drops what it remembered of its last look at the publish window.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

from src.app.review_gateway_sources import is_temporary_path

#: Rows deleted per transaction.
BATCH = 1000
_BUSY_SECONDS = 30


def default_ledger() -> Path:
    from src.app.review_gateway_store import SyncLedger

    return SyncLedger().path  # not opened here: only its default location is asked for


def temporary_rows(db: sqlite3.Connection) -> tuple[list[str], Counter[str]]:
    """``(library ids, count by state)`` of the rows to remove."""

    keys: list[str] = []
    states: Counter[str] = Counter()
    for library_id, rel_path, state in db.execute(
        "SELECT library_id, rel_path, state FROM published WHERE state <> 'published'"
    ):
        if is_temporary_path(str(rel_path)):
            keys.append(str(library_id))
            states[str(state)] += 1
    return keys, states


def prune(ledger: Path, *, apply: bool) -> dict[str, object]:
    """Count (or, with ``apply``, delete) the temporary-folder rows; returns what was found and removed."""

    if not ledger.is_file():
        raise FileNotFoundError("no ledger at that path")
    mode = "rw" if apply else "ro"
    db = sqlite3.connect(
        f"{ledger.resolve().as_uri()}?mode={mode}", uri=True, timeout=_BUSY_SECONDS
    )
    try:
        before = int(db.execute("SELECT count(*) FROM published").fetchone()[0])
        keys, states = temporary_rows(db)
        removed = 0
        if apply:
            for start in range(0, len(keys), BATCH):
                chunk = keys[start : start + BATCH]
                marks = ",".join("?" * len(chunk))
                with db:  # one transaction a batch; the state check is repeated in case a row was published since
                    removed += db.execute(
                        f"DELETE FROM published WHERE state <> 'published' AND library_id IN ({marks})",  # noqa: S608
                        chunk,
                    ).rowcount
    finally:
        db.close()
    return {
        "rows_before": before,
        "temporary_rows": len(keys),
        "by_state": dict(sorted(states.items())),
        "removed": removed,
        "applied": apply,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--ledger", type=Path, help="the sync ledger (default: the app's own)")
    parser.add_argument(
        "--apply", action="store_true", help="delete the rows (default: count only)"
    )
    args = parser.parse_args(argv)
    try:
        report = prune(args.ledger or default_ledger(), apply=args.apply)
    except (OSError, sqlite3.Error) as error:
        print(f"Nothing changed: {error}", file=sys.stderr)
        return 1
    print(
        f"{report['temporary_rows']} of {report['rows_before']} ledger rows are for temporary frames "
        f"{report['by_state']}."
    )
    if args.apply:
        print(f"Removed {report['removed']}.")
    else:
        print("Counted only. Run again with --apply to remove them.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
