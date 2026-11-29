"""One-time backfill (DATA-HOLES): the job of video review decisions, and the results of finished re-works.

Reads the evidence file and the job repository (read-only). Without ``--apply`` it only prints what it would record.
With ``--apply`` it appends one ``review_job_link`` row per proven clip and one ``review_rework_result`` row per
finished re-work of a decided picture; it never rewrites a row or touches a media file, and running it again adds
nothing. Run it from the checkout the app runs from (recorded output paths are relative to it), and ``--apply`` with
the app closed: another process rewriting the evidence file at the same moment could drop a row::

    python tools/backfill_review_video_jobs.py            # report only
    python tools/backfill_review_video_jobs.py --apply
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def main(argv: list[str] | None = None) -> int:
    from src.queue.job_repository import JobRepository
    from src.review.clip_job import apply_job_links, plan_job_links
    from src.review.rework_results import record_missing_rework_results

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--app-root", type=Path, default=REPO_ROOT, help="the app's checkout")
    parser.add_argument("--records", type=Path, help="default data/learning/learning_records.jsonl")
    parser.add_argument("--repository", type=Path, help="default state/jobs.sqlite3")
    parser.add_argument("--apply", action="store_true", help="append the link rows")
    args = parser.parse_args(argv)

    root = args.app_root.resolve()
    records = (args.records or root / "data" / "learning" / "learning_records.jsonl").resolve()
    database = (args.repository or root / "state" / "jobs.sqlite3").resolve()
    if not records.is_file() or not database.is_file():
        print(f"Missing evidence file or job repository: {records}, {database}")
        return 1
    previous = Path.cwd()
    os.chdir(root)
    try:
        repository = JobRepository.open_read_only(database)
        try:
            plan = plan_job_links(records, repository=repository)
            reworks = record_missing_rework_results(records, repository, apply=args.apply)
        finally:
            repository.close()
        print(f"Clips with a decision: {plan.clips}; already joined: {plan.joined}.")
        print(f"Provable now: {len(plan.links)}.")
        for reason, count in sorted(plan.skipped.items()):
            print(f"Left unknown ({reason}): {count}.")
        if args.apply:
            print(f"Appended {apply_job_links(records, plan)} link rows.")
        verb = "Appended" if args.apply else "Provable now:"
        print(f"{verb} {reworks} re-work result rows.")
        if not args.apply:
            print("Report only; run again with --apply to record them.")
    finally:
        os.chdir(previous)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
