# Subsystem: Queue
# Role: Puts the Mac's unsent job back in the queue while each computer may have one (FARM-2C-2).

"""The way back for a job of the Mac that was never sent: the application's close, and "Cancel and return to queue".

The row goes back in the transaction that also drops an attempt without a send mark, so a job that is queued again can
no longer be sent by the run that lost it. A job that was sent is never touched here.

With one slot nothing here is used; a close and a return then do what they always did.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from src.queue.app_close import _worker_came_back
from src.queue.job_history_store import APP_CLOSE_REQUEUE_CONTROL_ACTION
from src.queue.job_model import Job, JobStatus
from src.queue.mac_cancel import both_at_work
from src.queue.serial_attempt import AttemptConflict, worker_of_job
from src.queue.serial_attempt_repository import owns_serial_attempt, requeue_unsent
from src.queue.serial_attempt_runtime import refresh_serial_projection
from src.queue.two_slots import MAC

logger = logging.getLogger(__name__)


def closes_own_way(queue: Any, job: Any) -> bool:
    """Whether this is the Mac's job beside one of this PC, which the same close may have put back already."""
    if worker_of_job(job) != MAC:
        return False
    put_back = getattr(queue, "_requeued_on_close", {})
    return both_at_work(queue) or any(job_id != job.job_id for job_id in put_back)


def _put_back(
    queue: Any, job_id: str, action: str, *, closing: bool, keep_place: bool
) -> Job | None:
    """``None``: it was sent (or nobody can tell), or it is not running. The caller holds the transition lock."""
    try:
        committed = requeue_unsent(queue.repository, job_id, action, closing=closing)
    except AttemptConflict:  # an unreadable record: only the owner's forced release ends it
        return None
    if committed is None:
        return None
    with queue._lock:
        job: Job = queue._jobs.get(job_id) or committed
        counter = queue._claimed_counters.get(job_id) if keep_place else None
    refresh_serial_projection(queue)  # shows the row too when it had an attempt
    with queue._lock:
        queue._project_locked(job, committed, counter=counter, adopt_checkpoints=True)
    return job


def _announce(queue: Any, job: Job) -> None:
    queue._notify_status(job, JobStatus.QUEUED)
    queue._notify_state_listeners()


def return_on_close(
    queue: Any, job_id: str, *, worker_inside: Callable[[], bool] = lambda: False
) -> Job | None:
    """Put it back in its old place for the next start.

    While its worker is still inside, the row says ``closing``: a process that ends before ``worker_left`` makes the
    next start count an interruption, as for a job of this PC.
    """
    with queue.repository.defer_emissions(), queue._transition_lock:
        job = _put_back(
            queue,
            job_id,
            APP_CLOSE_REQUEUE_CONTROL_ACTION,
            closing=worker_inside(),
            keep_place=True,
        )
    if job is None:
        return None
    logger.info(
        "QUEUE_JOB_REQUEUED_ON_CLOSE | %s was not sent to the Mac and will run on the next start",
        job_id,
    )
    _announce(queue, job)
    return job


def left_for_close(queue: Any, job: Job) -> bool:
    """Its run ended because the application closes, before a send: that is no failure, so it goes back."""
    return (
        queue.is_dispatch_fenced()
        and closes_own_way(queue, job)
        and return_on_close(queue, job.job_id) is not None
    )


def worker_left(queue: Any, job: Job) -> None:
    """The Mac's thread let go of ``job``. During a close it is put back now, or its ``closing`` mark is cleared."""
    if not queue.is_dispatch_fenced() or not closes_own_way(queue, job):
        return
    if return_on_close(queue, job.job_id) is None:
        with queue.repository.defer_emissions(), queue._transition_lock:
            _worker_came_back(queue, job.job_id)


def return_mac_job(service: Any, job_id: str) -> None:
    """The Mac's "Cancel and return to queue". For a sent job the PC only stops waiting, as with Cancel."""
    queue, runner = service.job_queue, service.runner
    with queue.repository.defer_emissions(), queue._transition_lock:
        job = _put_back(queue, job_id, "return_to_queue", closing=False, keep_place=False)
        # Under the lock nothing can claim the job again, so this signal cannot reach its next run.
        if job is not None and any(held.job_id == job_id for held in runner.running_jobs()):
            runner.cancel_current(return_to_queue=True, job_id=job_id)
    if job is not None:
        _announce(queue, job)
    elif owns_serial_attempt(queue.repository, job_id):
        runner.stop_waiting(job_id)


__all__ = [
    "closes_own_way",
    "left_for_close",
    "return_mac_job",
    "return_on_close",
    "worker_left",
]
