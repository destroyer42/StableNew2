"""The running jobs a controller knows of: at most one per worker, this PC's first (FARM-2A-2).

The start and finish events of a job reach the controllers one at a time. While only one job could run, any start
replaced the shown row and any finish cleared it. With a second worker that would let the Mac's finish clear the PC's
row, so each worker has its own place here. With one job at a time every answer is the same as before.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterable
from dataclasses import replace
from typing import Any

from src.pipeline.job_models_v2 import UnifiedJobSummary
from src.queue.serial_attempt import pc_first, worker_of_job

logger = logging.getLogger(__name__)


def jobs_in_runner(runner: Any) -> list[Any]:
    """The jobs ``runner`` executes now, this PC's first. A runner without the list has its one current job.

    Both runners of the application have the list. The fallback stays for the runners that tests and tools pass in: they
    have a ``current_job`` only, and without it "is anything running" would answer no for them.
    """
    listed = getattr(runner, "running_jobs", None)
    jobs = listed() if callable(listed) else None
    if isinstance(jobs, list):
        return pc_first(jobs)
    job = getattr(runner, "current_job", None)
    return [] if job is None else [job]


def running_id_facts(service: Any) -> dict[str, Any]:
    """The diagnostics entries: the runner's one job, as ever, and every job the queue says is running."""
    current = [getattr(job, "job_id", None) for job in jobs_in_runner(service.runner)]
    return {
        "current_job_id": current[0] if current else None,
        "running_job_ids": [job.job_id for job in service.running_jobs()],
    }


def running_summary(job: Any) -> UnifiedJobSummary | None:
    """The row of a running job as ``PipelineController`` shows it; ``None`` (logged) when it has no readable record."""
    record = getattr(job, "_normalized_record", None)
    if not record:
        logger.warning("Running job %s missing NJR, cannot display in GUI", job.job_id)
        return None
    try:
        summary = UnifiedJobSummary.from_normalized_record(record)
        status = getattr(job, "status", None)
        text = str(getattr(status, "value", status) or "").strip()
        if text:
            started = getattr(job, "started_at", None)
            summary = replace(summary, status=text.upper(), started_at=started)
        return summary
    except (AttributeError, LookupError, TypeError, ValueError) as exc:
        # A row that cannot be shown must not stop the job's own events.
        logger.warning("Failed to convert running job %s to UnifiedJobSummary: %s", job.job_id, exc)
        return None


class RunningRows:
    """One place per worker. A start takes its worker's place; a finish frees it."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, Any] = {}

    def started(self, job: Any) -> None:
        with self._lock:
            self._jobs[worker_of_job(job)] = job

    def ended(self, job: Any | None) -> None:
        """Free the place that shows ``job``, or every place when no job is named."""
        with self._lock:
            if job is None:
                self._jobs.clear()
            else:
                self._jobs = {
                    worker: shown
                    for worker, shown in self._jobs.items()
                    if shown.job_id != job.job_id
                }

    def end_shows(self, job: Any | None) -> bool:
        """Whether the end of ``job`` changes the display: not when other jobs run and it has no row of its own.

        A waiting job that is cancelled ends without ever having run.
        """
        shown = self.ids()
        return job is None or not shown or job.job_id in shown

    def replace(self, jobs: Iterable[Any]) -> None:
        with self._lock:
            self._jobs = {worker_of_job(job): job for job in jobs}

    def update(self, job: Any | None, ended: Any | None = None) -> Any | None:
        """Note a start (``job``) or an end (``None``, with the job that ``ended``); return the one row to show."""
        if job is None:
            self.ended(ended)
        else:
            self.started(job)
        return self.shown()

    def jobs(self) -> list[Any]:
        with self._lock:
            return pc_first(self._jobs.values())

    def shown(self) -> Any | None:
        """The row for a screen that has room for one: the PC's when it has one."""
        for job in self.jobs():
            return job
        return None

    def ids(self) -> list[str]:
        return [job.job_id for job in self.jobs()]

    def ids_elsewhere(self) -> list[str]:
        """The rows of other computers."""
        return [job.job_id for job in self.jobs() if worker_of_job(job) != "local"]

    def owns_progress(self, job: Any | None) -> bool:
        """The shown progress is the PC's. Another worker's job may only reset it while the PC has no job."""
        if job is None or worker_of_job(job) == "local":
            return True
        with self._lock:
            return "local" not in self._jobs


def show_rows(state: Any, rows: RunningRows, job: Any | None, ended: Any | None) -> None:
    """Note a start or an end in ``rows`` and show them in the application's ``state``."""
    if job is None and not rows.end_shows(ended):
        return
    progress_over = job is None and rows.owns_progress(ended)
    rows.update(job, ended)
    running = rows.jobs()
    if not running:
        state.set_running_job(None)
    if progress_over and hasattr(state, "set_runtime_status"):
        state.set_runtime_status(None)
    summaries = [row for job in running if (row := running_summary(job)) is not None]
    if summaries:
        state.set_running_jobs(summaries)


def _rows(controller: Any) -> RunningRows | None:
    rows = getattr(getattr(controller, "_runtime_projection_coordinator", None), "rows", None)
    return rows if isinstance(rows, RunningRows) else None


def shows_running(controller: Any, job_id: str) -> bool:
    """Whether ``job_id`` is the shown running row, or one that waits behind it."""
    shown = getattr(getattr(controller, "app_state", None), "running_job", None)
    rows = _rows(controller)
    return getattr(shown, "job_id", None) == job_id or (rows is not None and job_id in rows.ids())


def pc_row(controller: Any) -> Any | None:
    """The shown running row, unless it is another computer's: progress made here must never land on that one."""
    shown = getattr(getattr(controller, "app_state", None), "running_job", None)
    rows = _rows(controller)
    if rows is not None and getattr(shown, "job_id", None) in rows.ids_elsewhere():
        return None
    return shown


def pc_stage_labels(controller: Any) -> list[Any]:
    labels = getattr(pc_row(controller), "stage_chain_labels", None)
    return list(labels) if isinstance(labels, (list, tuple)) else []
