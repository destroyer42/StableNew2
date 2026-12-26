"""OUTPUT-COPY-RESTORE: one pass of the copy of kept pictures and clips to the off-PC folder, by hand.

    python -m tools.copy_kept_outputs --share <off-PC backup folder> --records <learning_records.jsonl>
        --database <job database>

The rules are those of the app's own pass (``src/app/kept_output_copy.py``); its setting is not looked at or changed. It
copies only while the open app's queue answers that it is not paused and runs no job, and stops when that changes. The
database is only named, to refuse this PC's own backup folder; it is never opened.
"""

from __future__ import annotations

import argparse
import time
from collections.abc import Sequence
from pathlib import Path

from src.app.kept_output_copy import KeptOutcome, copy_kept_outputs_off_pc
from tools.queue_control import NotRunning, call, running_jobs


def queue_is_taken() -> bool:
    """Whether a job runs or the queue is paused (a GPU session pauses it); no clear answer counts as taken."""

    try:
        code, status = call("GET", "status", caller="copy-kept-outputs")
        return code != 200 or bool(status["paused"]) or bool(running_jobs(status))
    except (NotRunning, OSError, ValueError, KeyError):
        return True


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Copy the kept pictures and clips once.")
    parser.add_argument("--share", type=Path, required=True, help="the off-PC backup folder")
    parser.add_argument("--records", type=Path, required=True, help="learning_records.jsonl")
    parser.add_argument("--database", type=Path, required=True, help="named only, never opened")
    args = parser.parse_args(argv)

    started = time.monotonic()
    outcome = copy_kept_outputs_off_pc(
        args.database, str(args.share), args.records, job_running=queue_is_taken
    )
    print(
        f"{outcome.status} after {time.monotonic() - started:.0f} s: {outcome.detail or 'no remarks'}"
    )
    if isinstance(outcome, KeptOutcome) and outcome.filling_up:
        print(outcome.filling_up)
    return 0 if outcome.status in ("made", "recent") else 1


if __name__ == "__main__":
    raise SystemExit(main())
