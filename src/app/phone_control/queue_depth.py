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


def jobs_running(repository: Any) -> bool:
    """Whether a job is running now. CLIP-REVIEW CR-4: a frame is not extracted from a clip during one. A repository
    that cannot say is taken to be busy, so the work waits rather than competes with a generation."""

    try:
        return bool(repository.count({JobStatus.RUNNING}))
    except Exception:  # noqa: BLE001 - the work waits and is asked again
        return True
