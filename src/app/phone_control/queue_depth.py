"""How many jobs wait in the queue, for a phone summary's "runs before N queued jobs" line.

Read only, and only extra information: the gateway modules may not import the queue (RG-100 invariant 6), so the one
place that names a job status for the phone is here."""

from __future__ import annotations

from typing import Any

from src.queue.job_model import JobStatus


def queued_jobs(repository: Any) -> int | None:
    """The jobs waiting to run now (not the one running), or ``None`` when the repository cannot say."""

    try:
        return int(repository.count({JobStatus.QUEUED}))
    except Exception:  # noqa: BLE001 - extra information; the phone request does not need it
        return None
