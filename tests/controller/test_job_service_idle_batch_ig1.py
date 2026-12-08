"""IDLE-GPU-100 IG-1 through ``JobService``: idle-batch (LOW) eligibility on the service's own queue.

``JobService`` gains no method for this (its controller-surface ceiling); callers use ``job_service.job_queue``.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock

from src.controller.job_service import JobService
from src.queue.idle_batch_eligibility import DEFER_PHONE_CONFIRM
from src.queue.job_model import JobPriority, JobStatus
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from src.services.queue_idle_report import idle_reason
from tests.queue.test_idle_batch_eligibility_ig1 import batch_token, batch_video


def service_on(path: Path) -> tuple[JobService, JobRepository]:
    repository = JobRepository(path)
    runner = Mock(is_running=lambda: True)
    return JobService(JobQueue(repository=repository), runner=runner), repository


def claim_all(service: JobService) -> list[str]:
    order: list[str] = []
    queue = service.job_queue
    while (job := queue.claim_next_job()) is not None:
        order.append(job.job_id)
        queue.mark_completed(job.job_id)
    return order


def test_the_service_queue_runs_owner_work_first_and_keeps_a_held_batch_across_a_restart(tmp_path):
    path = tmp_path / "jobs.sqlite3"
    service, repository = service_on(path)
    service.enqueue(batch_video("l1", "keep", 0))
    service.enqueue(batch_video("l2", "hold", 0))
    service.enqueue(batch_video("n1", "owner", 0, priority=JobPriority.NORMAL))
    assert service.job_queue.hold_batch(batch_token("hold")) is True
    repository.close()

    service, repository = service_on(path)
    try:
        assert service.job_queue.held_batches() == (batch_token("hold"),)
        assert claim_all(service) == ["n1", "l1"]
        assert idle_reason(service) == "only held batches are waiting"
        assert service.job_queue.get_job("l2").status is JobStatus.QUEUED

        service.job_queue.release_batch(batch_token("hold"))
        assert claim_all(service) == ["l2"]
    finally:
        repository.close()


def test_a_phone_confirm_in_flight_is_named_as_the_idle_reason(tmp_path):
    service, repository = service_on(tmp_path / "jobs.sqlite3")
    try:
        service.enqueue(batch_video("l1", "b1", 0))
        with service.job_queue.priority_admission("rec-1"):
            assert service.job_queue.claim_next_job() is None
            assert DEFER_PHONE_CONFIRM in idle_reason(service)
        assert claim_all(service) == ["l1"]
    finally:
        repository.close()
