"""AUDIT-01: a RUNNING job's progress is live in memory on every report and written to its row at most once per interval.

Every transition out of RUNNING writes its own progress/ETA (a reset), so a throttled value never outlives the run.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from src.queue import job_queue
from src.queue.job_model import Job, JobStatus
from src.queue.job_queue import PROGRESS_WRITE_INTERVAL_S, JobQueue
from src.queue.job_repository import JobRepository
from tests.helpers.njr_factory import make_queue_job
from tests.helpers.queue_choreography import assert_three_way_agreement

JOB = "job-1"


@pytest.fixture
def stack(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(job_queue, "time", SimpleNamespace(monotonic=lambda: clock.now))
    repository = JobRepository(tmp_path / "jobs.sqlite3")
    writes: list[float] = []
    update_progress = repository.update_progress

    def counted(job_id: str, progress: float, eta_seconds: float | None) -> bool:
        writes.append(progress)
        return update_progress(job_id, progress, eta_seconds)

    monkeypatch.setattr(repository, "update_progress", counted)
    queue = JobQueue(repository=repository)
    queue.submit(make_queue_job(JOB))
    yield SimpleNamespace(repository=repository, queue=queue, writes=writes, clock=clock)
    repository.close()


def _claimed(stack) -> Job:
    job = stack.queue.claim_next_job()
    assert job is not None
    return job


def _row(stack) -> tuple[float, float | None]:
    row = stack.repository.get_job_model(JOB)
    return row.progress, row.eta_seconds


def test_a_burst_of_reports_makes_one_durable_write_per_interval(stack):
    live = _claimed(stack)
    for step in range(1, 9):
        assert stack.queue.record_progress(JOB, step / 10, 10.0 - step) is live

    assert stack.writes == [0.1]
    assert (live.progress, live.eta_seconds) == (0.8, 2.0)
    assert _row(stack) == (0.1, 9.0)

    stack.clock.now += PROGRESS_WRITE_INTERVAL_S - 0.01
    stack.queue.record_progress(JOB, 0.85, 1.5)
    assert stack.writes == [0.1]

    stack.clock.now += 0.01
    stack.queue.record_progress(JOB, 0.9, 1.0)
    assert stack.writes == [0.1, 0.9]
    assert _row(stack) == (0.9, 1.0)


@pytest.mark.parametrize(
    "leave",
    [
        lambda queue: queue.mark_completed(JOB, {"success": True}),
        lambda queue: queue.mark_failed(JOB, "boom"),
        lambda queue: queue.mark_cancelled(JOB),
        lambda queue: queue.requeue_for_app_close(JOB),
    ],
    ids=["completed", "failed", "cancelled", "returned"],
)
def test_leaving_running_replaces_the_throttled_value_and_ends_reporting(stack, leave):
    live = _claimed(stack)
    stack.queue.record_progress(JOB, 0.1, 9.0)
    stack.queue.record_progress(JOB, 0.8, 2.0)  # inside the interval: memory only

    leave(stack.queue)

    assert _row(stack) == (0.0, None)
    assert (live.progress, live.eta_seconds) == (0.0, None)
    assert (
        stack.queue.record_progress(JOB, 0.9, 1.0) is None
    )  # refused without waiting for the interval
    assert stack.writes == [0.1]
    assert_three_way_agreement(stack.repository, stack.queue, JOB)


def test_a_returned_job_writes_its_first_report_when_it_runs_again(stack):
    _claimed(stack)
    stack.queue.record_progress(JOB, 0.5, 5.0)
    stack.queue.requeue_for_app_close(JOB)

    _claimed(stack)
    stack.queue.record_progress(JOB, 0.2, 8.0)

    assert stack.writes == [0.5, 0.2]
    assert _row(stack) == (0.2, 8.0)


def test_later_durable_writes_carry_the_last_reported_progress(stack, monkeypatch):
    live = _claimed(stack)
    stack.queue.record_progress(JOB, 0.1, 9.0)
    stack.queue.record_progress(JOB, 0.8, 2.0)

    stack.queue.persist_runtime_state(live)
    assert _row(stack) == (0.8, 2.0)

    stack.queue.record_progress(JOB, 0.9, 1.0)
    candidates: list[tuple[float, float | None]] = []
    transition_job = stack.repository.transition_job

    def seen(job: Job, status: JobStatus, **kwargs):
        candidates.append((job.progress, job.eta_seconds))
        return transition_job(job, status, **kwargs)

    monkeypatch.setattr(stack.repository, "transition_job", seen)
    stack.queue.mark_completed(JOB, {"success": True})
    assert candidates == [(0.9, 1.0)]
