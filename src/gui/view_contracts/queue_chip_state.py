"""PHONE-QUEUE-REORDER: the queue chip's words for the application's state as it is now (no Tk calls).

One reader for the two places that show the chip: the main window's navigation bar (``queue_status_chip_v2``) and the
phone's Queue tab (``phone_control.sections_queue``), so that both say the same thing of the same queue. It reads the
in-memory ``AppStateV2`` and the duration stats' in-memory cache and never queries the database.
"""

from __future__ import annotations

from typing import Any

from src.gui.view_contracts.job_summary_contract import elapsed_since, estimate_queue
from src.gui.view_contracts.queue_chip_contract import QueueChipView, build_queue_chip
from src.gui.view_contracts.running_jobs import running_jobs_of


def _status_of(job: Any) -> str:
    value = getattr(job, "status", "")
    return str(getattr(value, "value", value)).strip().lower()


def queue_chip_of(state: Any, stats: Any, *, clock: bool = True) -> QueueChipView:
    """The chip for ``state``; ``clock=False`` leaves out the running job's elapsed time (the phone counts its own)."""

    rows = running_jobs_of(state)
    running = rows[0] if rows else None
    elapsed = elapsed_since(getattr(running, "started_at", None))
    queued = [
        job for job in (getattr(state, "queue_jobs", None) or []) if _status_of(job) == "queued"
    ]
    remaining: float | None = None
    complete = False
    if running is not None or queued:
        try:
            total = estimate_queue(stats, queued, running, elapsed)
            remaining, complete = total.seconds, not total.rough
        except (
            AttributeError,
            TypeError,
            ValueError,
            ArithmeticError,
        ):  # an unreadable estimate shows "time unknown", never a guess
            remaining, complete = None, False
    return build_queue_chip(
        is_paused=bool(getattr(state, "is_queue_paused", False))
        or str(getattr(state, "queue_status", "")) == "paused",
        running=running is not None,
        running_count=len(rows),
        elapsed=elapsed if clock else None,
        queued_count=len(queued),
        remaining=remaining,
        complete=complete,
        dispatch_hold=str(getattr(state, "queue_dispatch_hold", "") or ""),
    )


__all__ = ["queue_chip_of"]
