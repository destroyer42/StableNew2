"""Queue jobs for the two workers, this PC and the Mac. Fakes only: no route here can reach a Mac."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from src.queue.job_model import Job
from src.queue.job_queue import JobQueue
from src.queue.serial_attempt import CONSENT_KEY
from tests.helpers.njr_factory import make_queue_job


def mac_job(job_id: str, target: str = "mac_image", **fields: Any) -> Job:
    """A queue job whose stored record names the Mac."""
    consent = {CONSENT_KEY: {"target": target, "job_id": job_id}}
    return make_queue_job(job_id, extra_metadata=consent, **fields)


def run_on_mac(queue: JobQueue, job: Job) -> Job:
    """Submit a Mac job and put it in RUNNING, without an attempt. The fake route is on only for that step."""
    target = job._normalized_record.extra_metadata[CONSENT_KEY]["target"]
    queue.serial_routes.switch(
        target, SimpleNamespace(target_id=target, accepts=lambda _record: True)
    )
    try:
        queue.submit(job)
        running = queue.mark_running(job.job_id)
    finally:
        queue.serial_routes.switch(target, None)
    assert running is not None
    return running
