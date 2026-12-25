"""The phone's Cancel of a running job (PHONE-CONTROL P8; FARM-2C-1: it names its job).

The confirm looks again: a job that has ended in between, or was handed to the Mac, is not cancelled, and neither is the
job that runs in its place.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from src.app.phone_control import mac_hold
from src.app.phone_control.plan import ActionRefused
from src.app.phone_control.sections_queue import running_rows
from src.queue.job_model import Job
from src.queue.mac_cancel import both_at_work
from src.queue.serial_attempt_runtime import is_mac_attempt, mac_picture_words

#: The title, the lines, the state the summary holds, and what the confirm does on the window's thread.
Plan = tuple[str, tuple[str, ...], tuple[str, ...], Callable[[], None]]


def _row(service: Any, job_id: str) -> tuple[Job | None, bool]:
    rows = running_rows(service, service.job_queue.list_active_jobs_ordered())
    return next((row for row in rows if row[0].job_id == job_id), (None, False))


def running_cancel(
    app: Any, service: Any, job_id: str, label_of: Callable[[Job], str]
) -> Plan | None:
    """The cancel of this running job, or ``None`` when it does not run."""
    queue = service.job_queue
    job, stopping = _row(service, job_id)
    if job is None:
        return None
    if stopping:
        raise ActionRefused("no_change")  # already cancelled; the backend is still stopping
    on_mac = is_mac_attempt(queue, job_id)

    def refuse() -> None:
        raise ActionRefused("operation_unsupported")

    def stop() -> None:
        current, ending = _row(service, job_id)
        if current is None or ending:
            raise ActionRefused("choice_unavailable")
        if is_mac_attempt(queue, job_id) != on_mac:
            refuse()  # it was handed to the Mac in the meantime
        app.on_cancel_current_job(job_id)

    lines: tuple[str, ...]
    if not on_mac:
        lines = (label_of(job), "It is stopped now. What it has not finished is lost.")
        return "Cancel the running job?", lines, (job_id, "running"), stop
    words = mac_picture_words(queue, job_id)
    if both_at_work(queue):
        lines = (label_of(job), *mac_hold.stop_waiting_lines(words))
        return "Stop waiting for this job?", lines, (job_id, "mac", "wait"), stop
    # Cancel cannot stop a job on the Mac: say so and what to press, and change nothing.
    lines = (label_of(job), *mac_hold.cancel_lines(words))
    return "This job cannot be cancelled here", lines, (job_id, "mac"), refuse


__all__ = ["running_cancel"]
