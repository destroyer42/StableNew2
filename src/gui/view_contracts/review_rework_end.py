"""REWORK-FAILED-STUCK: the words for a re-work that ended without a result, in Review and its lanes. No Tk."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from src.queue.job_model import JobStatus

if TYPE_CHECKING:
    from src.gui.view_contracts.review_workspace_contract import ItemFacts
    from src.review.review_lineage import ReviewChild


def rework_end_text(end: Mapping[str, str]) -> str:
    """``{outcome, reason?}`` in words."""

    if end.get("outcome") == JobStatus.CANCELLED.value:
        return "re-work cancelled"
    reason = end.get("reason") or ""
    return f"re-work failed: {reason}" if reason else "re-work failed"


def latest_rework(facts: ItemFacts) -> ReviewChild | None:
    """The newest job made from the image since its last decision."""

    since = [
        child
        for child in facts.children
        if facts.decided_at is None or child.created_at > facts.decided_at
    ]
    return max(since, key=lambda child: child.created_at, default=None)


def ended_note(facts: ItemFacts, undecided: str, *, marked: bool) -> str:
    """Why an undecided image's re-work brought nothing back, for its row; empty when none ended that way.

    ``marked``: the row's state already says that it failed or was cancelled, so only ``undecided`` and the reason.
    A job that names only the image's job, not its exact file, says nothing about an image that was never marked.
    """

    latest = latest_rework(facts)
    if latest is None or latest.status not in (JobStatus.FAILED, JobStatus.CANCELLED):
        return ""
    if marked:
        return f" · {undecided}{': ' + latest.failure if latest.failure else ''}"
    if not latest.verified:
        return ""
    return f" · {rework_end_text({'outcome': latest.status.value, 'reason': latest.failure})}"
