"""PC-QUEUE-STATUS: the words of the queue status chip in the main window's navigation bar (no Tk calls).

Two stacked lines. Line 1 is the state: ``Running · 1:36`` (elapsed time of the current job), ``Paused``, ``Held``,
``Waiting`` or ``Idle``; while more than one job runs ``2 running``, with the first one's time. Line 2 is ``121 left ·
about 1 h 36 min``, or ``time unknown`` when the history behind the estimate is empty. The state names come from
``queue_status_contract`` (the Queue panel's own severities); the time estimate is
``job_summary_contract.estimate_queue``, read from the in-memory duration stats (no database query per tick);
a job with no history adds nothing and is never given a default stage time. The elapsed time is the running job's real start.
"""

from __future__ import annotations

from dataclasses import dataclass

SEVERITY_RUNNING = "running"
SEVERITY_PAUSED = "paused"
SEVERITY_HELD = "held"
SEVERITY_PENDING = "pending"
SEVERITY_IDLE = "idle"

TIME_UNKNOWN = "time unknown"
_STATE_TEXT = {
    SEVERITY_RUNNING: "Running",
    SEVERITY_PAUSED: "Paused",
    SEVERITY_HELD: "Held",
    SEVERITY_PENDING: "Waiting",
    SEVERITY_IDLE: "Idle",
}
_NOTHING_QUEUED = "nothing queued"


@dataclass(frozen=True)
class QueueChipView:
    line1: str
    line2: str
    severity: str
    tooltip: str = ""


def format_elapsed(seconds: float | None) -> str:
    """``m:ss`` (``h:mm:ss`` from an hour); empty when the start is unknown."""

    if seconds is None or seconds < 0:
        return ""
    total = int(seconds)
    minutes, secs = divmod(total, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def format_remaining(seconds: float) -> str:
    """``about 36 min``, ``about 1 h 36 min``, ``about 1 d 3 h`` (a day or more); under a minute is ``under 1 min``."""

    total = max(0, int(round(seconds)))
    if total < 60:
        return "under 1 min"
    minutes = (total + 30) // 60
    if minutes < 60:
        return f"about {minutes} min"
    hours, minutes = divmod(minutes, 60)
    if hours < 24:
        return f"about {hours} h {minutes} min" if minutes else f"about {hours} h"
    days, hours = divmod(hours, 24)
    return f"about {days} d {hours} h" if hours else f"about {days} d"


def build_queue_chip(
    *,
    is_paused: bool,
    running: bool,
    elapsed: float | None,
    queued_count: int,
    remaining: float | None,
    complete: bool = True,
    dispatch_hold: str = "",
    running_count: int = 1,
) -> QueueChipView:
    """The chip's two lines for the queue as it is now."""

    count = max(0, int(queued_count))
    hold = str(dispatch_hold or "").strip()
    if running:
        severity = SEVERITY_RUNNING
    elif hold and count > 0:
        severity = SEVERITY_HELD
    elif is_paused:
        severity = SEVERITY_PAUSED
    elif count > 0:
        severity = SEVERITY_PENDING
    else:
        severity = SEVERITY_IDLE
    line1 = _STATE_TEXT[severity]
    if severity == SEVERITY_RUNNING:
        if running_count > 1:
            line1 = f"{running_count} running"
        stamp = format_elapsed(elapsed)
        if stamp:
            line1 = f"{line1} · {stamp}"
        if is_paused:
            line1 += " (pausing)"
    elif severity == SEVERITY_HELD and is_paused:
        line1 += " (paused)"
    if count == 0 and not running:
        return QueueChipView(line1, _NOTHING_QUEUED, severity, hold)
    left = f"{count} left"
    if count == 0:
        left = "last job"
    if remaining is None:
        time_text = TIME_UNKNOWN
    else:
        time_text = format_remaining(remaining)
        if not complete:
            time_text += " (rough)"
    return QueueChipView(line1, f"{left} · {time_text}", severity, hold)


__all__ = [
    "QueueChipView",
    "TIME_UNKNOWN",
    "build_queue_chip",
    "format_elapsed",
    "format_remaining",
]
