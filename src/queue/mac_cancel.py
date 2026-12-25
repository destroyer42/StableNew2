# Subsystem: Queue
# Role: Cancel of the Mac's own job while each computer may have one (FARM-2C-1).

"""What a Cancel can do for a job of the Mac.

Not sent: it is cancelled, and can no longer be sent. Sent: StableNew has no way to stop the Mac, so the PC only stops
waiting. The job stays open and keeps the Mac's slot until its result is read or the owner releases it.

With one slot nothing here is used; a Cancel then does what it always did.
"""

from __future__ import annotations

from typing import Any

from src.queue.job_model import Job, JobStatus
from src.queue.serial_attempt import AttemptConflict, worker_of_job
from src.queue.serial_attempt_repository import cancel_unsent, owns_serial_attempt
from src.queue.serial_attempt_runtime import refresh_serial_projection
from src.queue.two_slots import MAC


def both_at_work(queue: Any) -> bool:
    ask = getattr(queue, "two_at_work", None)
    return callable(ask) and ask() is True


def own_cancel(queue: Any, job: Any) -> bool:
    """Whether this is the Mac's job and has a Cancel of its own."""
    return both_at_work(queue) and worker_of_job(job) == MAC


def cancel_unsent_job(queue: Any, job_id: str, reason: str) -> Job | None:
    """Cancel it if nothing was sent, and show the queue the row. ``None``: it was sent (or nobody can tell), or ended."""
    with queue.repository.defer_emissions(), queue._transition_lock:
        try:
            committed = cancel_unsent(queue.repository, job_id, reason)
        except AttemptConflict:  # an unreadable record: only the owner's forced release ends it
            return None
        if committed is None:
            return None
        with queue._lock:
            job: Job = queue._jobs.get(job_id) or committed
        refresh_serial_projection(queue)  # shows the row too when it had an attempt
        with queue._lock:
            if job.status is JobStatus.RUNNING:
                queue._project_locked(job, committed)
    queue._notify_status(job, JobStatus.CANCELLED)
    queue._notify_state_listeners()
    return job


def cancel_mac_job(service: Any, job_id: str) -> None:
    """The Mac's Cancel. The caller tells the runner to drop the job when it was not sent."""
    queue = service.job_queue
    if cancel_unsent_job(queue, job_id, "cancel_requested") is not None:
        service.runner.cancel_current(job_id=job_id)
    elif owns_serial_attempt(queue.repository, job_id):
        service.runner.stop_waiting(job_id)


__all__ = ["both_at_work", "cancel_mac_job", "cancel_unsent_job", "own_cancel"]
