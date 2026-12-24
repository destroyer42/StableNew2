"""FARM-6A: the open Mac job on the phone, with the PC's own two actions for it.

"Check again" and the release call the functions the Mac pilot window calls. Neither cancels or sends anything to the
Mac, and neither runs without the owner.
"""

from __future__ import annotations

from typing import Any

from src.queue.mac_hold_watch import MacHold
from src.queue.serial_attempt import IMAGE_TARGET, AttemptConflict
from src.services.serial_pilot import (
    RELEASE_QUESTION,
    UNREADABLE_QUESTION,
    held_mac_jobs,
    release_mac_job,
    unreadable_mac_job,
)

#: ``mac_release_unreadable`` is the second confirmation: ``mac_release`` never ends a job with an unreadable record.
MAC_OPS = frozenset({"mac_check", "mac_release", "mac_release_unreadable"})


class MacHoldRefused(Exception):
    """The desk said no, or nobody can look for this job."""


def open_hold(queue: Any, job_id: str = "") -> MacHold | None:
    """The open Mac job (there is one slot), or this one if it still is open. Reads the projection only."""
    holds = queue.serial_routes.watch.holds()
    return next((hold for hold in holds if job_id in ("", hold.job_id)), None)


def _desk(app: Any, queue: Any, job_id: str) -> Any:
    """The desk of the job's own route, or ``None`` when the Mac pilot could not start with the app."""
    first = getattr(app, "mac_pilot_desk", None)
    for desk in (first, getattr(first, "picture", None)):
        if desk is not None and job_id in held_mac_jobs(queue, desk.target):
            return desk
    return None


def reason_of(app: Any, queue: Any, hold: MacHold) -> str:
    desk = None if hold.unreadable else _desk(app, queue, hold.job_id)
    known = desk.last_reason(hold.job_id) if desk is not None else ""
    parts = [part for part in (hold.late, known) if part]
    return ". ".join(
        part.strip().rstrip(".") for part in parts or ["The Mac has not returned a result yet"]
    )


def questions(app: Any, queue: Any, hold: MacHold, *, second: bool) -> tuple[str, ...]:
    """The PC window's own question, a sentence a line."""
    text = UNREADABLE_QUESTION if second else RELEASE_QUESTION
    desk = _desk(app, queue, hold.job_id)
    if not second and desk is not None and desk.target == IMAGE_TARGET:
        text = text.replace("clip", "picture")
    text = text.replace("Yes records", "Releasing records").replace("\n\n", "|")
    return tuple(text.replace(". ", ".|").split("|"))


def check_again(app: Any, queue: Any, job_id: str) -> None:
    """One more read of the Mac by the queue worker."""
    desk = _desk(app, queue, job_id)
    if desk is None:
        raise MacHoldRefused
    try:
        desk.check_again()
    except AttemptConflict as error:
        raise MacHoldRefused from error


def release(queue: Any, job_id: str, *, unreadable: bool) -> None:
    try:
        release_mac_job(queue, job_id, confirmed=True, unreadable=unreadable)
    except AttemptConflict as error:
        raise MacHoldRefused from error


def is_unreadable(queue: Any, job_id: str) -> bool:
    return unreadable_mac_job(queue, job_id)
