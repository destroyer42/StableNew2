"""SMART-REVIEW-200: how often the worker's AI look agrees with the owner's Keep, Delete and inspection records.

Read-only: it opens the evidence file for reading, prints counts and percentages, and writes nothing. It never prints a
picture, path, digest or prompt. Accuracy comes from held-back answers only; answers the owner could see first are
reported apart, as usefulness. No number here qualifies a model (the gate values, OD-5, are the owner's to set)::

    python -m tools.ai_look_report --app-root C:/path/to/app

Design: ``docs/work_packages/SMART-REVIEW-200_vision_review_preview.md`` section 5.3.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

if TYPE_CHECKING:
    from src.review.ai_look_join import ArmReport

_WIDTH = 24


def share(part: int, total: int) -> str:
    """``12 of 40, 30% (18-45%)`` with the 95% Wilson interval; ``none yet`` without a sample."""

    from tools.qualification.vl242.stats import wilson

    interval = wilson(part, total)
    if interval is None:
        return "none yet"
    low, high = interval
    return f"{part} of {total}, {part / total:.0%} ({low:.0%}-{high:.0%})"


def _arm_lines(report: ArmReport) -> list[str]:
    from src.review.ai_look_join import ANY_DEFECT
    from src.review.ai_looks import OUTCOME_DECLINED, OUTCOME_SUGGESTION, OUTCOMES

    lines = [f"Model arm: {report.arm}", f"  Pictures asked about: {report.asked}"]
    if not report.asked:
        return lines
    lines += [f"    {name:<{_WIDTH}}{report.outcomes[name]}" for name in OUTCOMES]
    lines.append(f"  Declined: {share(report.outcomes[OUTCOME_DECLINED], report.asked)}")
    lines.append(f"  Answered: {share(report.outcomes[OUTCOME_SUGGESTION], report.asked)}")
    median, slow = report.latency(50), report.latency(95)
    if median is not None and slow is not None:
        lines.append(
            f"  Time per answer: median {median / 1000:.1f} s, 95% within {slow / 1000:.1f} s"
        )

    lines += [
        "  Accuracy (held-back answers only)",
        f"    Held back {report.held_back}; compared {report.held_back_compared}; not rated yet"
        f" {report.held_back_unrated}; taste or no defect named {report.held_back_taste}; star-rated first"
        f" {report.held_back_seen}",
        f"    {report.held_back_inspected} of the compared use a saved inspection, which may have been made after the"
        " answer became readable",
    ]
    for category, score in report.accuracy.items():
        if not score.compared:
            continue
        lines.append(f"    {category}")
        lines.append(f"      agreed with you: {share(score.agreed, score.compared)}")
        what = "a defect" if category == ANY_DEFECT else "it"
        lines.append(
            f"      right when it named {what}: {share(score.both_defect, score.ai_named)}"
        )
        lines.append(
            f"      found when you named {what}: {share(score.both_defect, score.owner_named)}"
        )

    lines += [
        "  Usefulness (answers that were not held back; not a measure of accuracy)",
        "    Pictures with a named defect that you decided later and agreed on:"
        f" {share(report.shown_pictures_followed, report.shown_pictures)}",
    ]
    lines += [
        f"    {category}: {share(report.shown_followed[category], named)}"
        for category, named in sorted(report.shown_named.items())
    ]
    return lines


def render(reports: Iterable[ArmReport]) -> str:
    lines = ["AI look report", ""]
    for report in reports:
        lines += [*_arm_lines(report), ""]
    lines.append(
        "These answers are unverified suggestions. No figure here marks a model as qualified."
    )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--app-root", type=Path, help="the checkout the app runs from")
    parser.add_argument(
        "--records", type=Path, help="default <app-root>/data/learning/learning_records.jsonl"
    )
    args = parser.parse_args(argv)
    if args.records is None and args.app_root is None:
        parser.error("give --app-root or --records")
    records = args.records or args.app_root / "data" / "learning" / "learning_records.jsonl"
    if not records.is_file():
        print("No evidence file was found there.")
        return 1

    from src.review.ai_look_join import build_reports

    try:
        reports = build_reports(records)
    except OSError as error:
        print(f"The evidence file could not be read ({type(error).__name__}).")
        return 1
    print(render(reports), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
