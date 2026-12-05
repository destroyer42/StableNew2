"""LEARN-PAIR P1b backfill: link earlier clips to the picture they were made from, while the proof still exists.

Walks completed Video Workflow jobs in the job repository (opened ``mode=ro``; nothing in it is ever changed), joins
each clip to its source picture with the P1a join (``src/learning/clip_pairs.py``) and plans one ``clip_pair_link`` row
per clip file whose picture joins. Without ``--apply`` it only prints counts (no prompt text, no paths) and writes
nothing. With ``--apply`` it appends the planned rows to the evidence file; it never rewrites a row or touches a media
file, a picture or clip whose bytes changed since the report is refused, and running it again adds nothing. It also
catches a clip that finished while the app was closing (its completion handler never ran)::

    python -m tools.backfill_clip_pair_links --app-root C:/path/to/app            # report only
    python -m tools.backfill_clip_pair_links --app-root C:/path/to/app --apply    # with the app closed

Run ``--apply`` with the app closed: the evidence file's lock is per process, so the app writing the file at the same
moment could interleave. Design: ``docs/work_packages/LEARN-PAIR_picture_to_clip_preference_design.md`` section 3.2.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import TYPE_CHECKING

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

if TYPE_CHECKING:
    from src.learning.clip_pair_links import BackfillPlan, BackfillResult


def report_lines(plan: BackfillPlan, applied: BackfillResult | None) -> list[str]:
    """Counts and closed reasons only: no prompt text and no file paths."""

    lines = [
        f"Completed clip jobs read: {plan.clips}.",
        f"Clip files already linked: {plan.already}.",
        f"Links provable now: {len(plan.links)} "
        f"({sum(1 for item in plan.links if item.link.verified)} verified, "
        f"{sum(1 for item in plan.links if not item.link.verified)} by path).",
    ]
    lines.extend(
        f"Left without a link ({reason}): {count}."
        for reason, count in sorted(plan.skipped.items())
    )
    if applied is not None:
        lines.append(f"Appended {applied.appended} link rows.")
        lines.extend(
            f"Refused ({reason}): {count}." for reason, count in sorted(applied.refused.items())
        )
    else:
        lines.append("Report only; run again with --apply (app closed) to record them.")
    return lines


def main(argv: list[str] | None = None) -> int:
    from src.learning.clip_pair_links import (
        BackfillResult,
        apply_backfill,
        plan_backfill,
        read_links,
    )
    from src.learning.clip_pair_sources import RepositorySources
    from src.learning.decision_rates import read_current_decisions

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument(
        "--app-root", type=Path, default=REPO_ROOT, help="the checkout the app runs from"
    )
    parser.add_argument("--repository", type=Path, help="default <app-root>/state/jobs.sqlite3")
    parser.add_argument(
        "--records", type=Path, help="default <app-root>/data/learning/learning_records.jsonl"
    )
    parser.add_argument("--apply", action="store_true", help="append the link rows (app closed)")
    args = parser.parse_args(argv)

    root = args.app_root.resolve()
    database = (args.repository or root / "state" / "jobs.sqlite3").resolve()
    records = (args.records or root / "data" / "learning" / "learning_records.jsonl").resolve()
    if not database.is_file():
        print(f"No job repository at {database}")
        return 1
    if args.apply and not records.parent.is_dir():
        print(f"No evidence folder at {records.parent}")
        return 1
    decisions = read_current_decisions(records) if records.is_file() else []
    applied: BackfillResult | None = None
    with RepositorySources(database, app_root=root, decisions=decisions) as sources:
        plan = plan_backfill(sources, read_links(records))
        if args.apply:
            applied = (
                apply_backfill(records, plan, sources) if plan.links else BackfillResult(0, {})
            )
    print("\n".join(report_lines(plan, applied)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
