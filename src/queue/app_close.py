"""Normal-close settlement on the existing queue transition protocol."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from src.queue.job_history_store import APP_CLOSE_REQUEUE_CONTROL_ACTION
from src.queue.job_model import Job, JobStatus
from src.queue.job_repository import JobStatusChanged
from src.queue.serial_attempt_repository import owns_serial_attempt

if TYPE_CHECKING:
    from src.queue.job_queue import JobQueue

logger = logging.getLogger(__name__)


def requeue_for_app_close(
    self: JobQueue, job_id: str, *, worker_returned: bool = False
) -> Job | None:
    """Requeue local work whole; detach marked attempts without changing their row.

    ``worker_returned`` is the job's own worker settling it. Until that call the row says ``closing``: when the process
    ends without it, the worker hung, and the next start counts the job as interrupted (``interrupted_recovery``).
    """
    with self._repository.defer_emissions(), self._transition_lock:
        if owns_serial_attempt(self._repository, job_id):
            return None  # detach: keep durable ownership, no cancellation or whole-job replay
        if worker_returned:
            _worker_came_back(self, job_id)
        with self._lock:
            job = self._running_locked(job_id)
            if job is None:
                return None
            front = min((counter for _p, counter, _j in self._queue), default=self._counter) - 1
            as_running = self._candidate(job)
            candidate = self._candidate(
                job,
                progress=0.0,
                eta_seconds=None,
                error_message=None,
                error_envelope=None,
                result=None,
            )
        candidate.execution_metadata.last_control_action = APP_CLOSE_REQUEUE_CONTROL_ACTION
        candidate.execution_metadata.return_to_queue_count += 1
        candidate.execution_metadata.stage_checkpoints = []
        if candidate.execution_metadata.interrupt is not None:
            candidate.execution_metadata.interrupt.closing = not worker_returned
        try:
            self._commit_transition(
                job,
                candidate,
                JobStatus.QUEUED,
                counter=front,
                adopt_checkpoints=True,
                expected_status=JobStatus.RUNNING,
                to_queue_front=True,
            )
        except JobStatusChanged:
            return None
        self._requeued_on_close[job_id] = as_running
    logger.info(
        "QUEUE_JOB_REQUEUED_ON_CLOSE | %s was interrupted and will run again on the next start",
        job_id,
    )
    self._notify_status(job, JobStatus.QUEUED)
    self._notify_state_listeners()
    return job


def _worker_came_back(self: JobQueue, job_id: str) -> None:
    """The close had already put the job back; its worker did not hang after all, so this was a normal close."""
    job = self._jobs.get(job_id)
    marks = job.execution_metadata.interrupt if job is not None else None
    if job is None or marks is None or not marks.closing or job.status is not JobStatus.QUEUED:
        return
    marks.closing = False
    self._repository.persist_runtime_state(job)
