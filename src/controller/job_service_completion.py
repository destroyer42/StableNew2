"""Tells the completion handlers that a job has ended, one job at a time."""

from __future__ import annotations

import logging
from contextlib import nullcontext
from typing import TYPE_CHECKING, Any

from src.queue.job_model import Job
from src.utils import LogContext, log_with_ctx

if TYPE_CHECKING:
    from src.controller.job_service import JobService

logger = logging.getLogger("src.controller.job_service")


def notify_completion(service: JobService, job: Job, result: Any) -> None:
    """Call each handler on this thread; a handler that fails never stops the next one.

    Some handlers append to files. When both computers finish a job at the same moment, the runner's two threads take
    turns here (``completion_turn``).
    """
    with service._callback_lock:  # noqa: SLF001 - JobService state owned by this boundary
        handlers = list(service._completion_handlers)  # noqa: SLF001
    turn = getattr(service.runner, "completion_turn", None)
    with turn() if callable(turn) else nullcontext():
        for handler in handlers:
            try:
                handler(job, result)
            except Exception:  # noqa: BLE001 - isolate a bad handler
                log_with_ctx(
                    logger,
                    logging.ERROR,
                    "Completion handler raised exception",
                    ctx=LogContext(job_id=job.job_id, subsystem="job_service"),
                )
