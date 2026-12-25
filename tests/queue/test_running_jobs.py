"""FARM-2A-1: the queue core names a list of running jobs, and the old one-job names answer as before."""

from __future__ import annotations

import inspect
import threading
from pathlib import Path
from typing import Any

import pytest

from src.controller.job_service import JobService
from src.queue.job_model import Job, JobStatus
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from src.queue.serial_attempt import CONSENT_KEY, pc_first, worker_of_job
from src.queue.single_node_runner import SingleNodeJobRunner
from src.queue.stub_runner import StubRunner
from tests.helpers.njr_factory import make_pipeline_njr, make_queue_job
from tests.helpers.two_workers import mac_job, run_on_mac


@pytest.fixture
def queue(tmp_path: Path):
    repository = JobRepository(tmp_path / "queue.db")
    yield JobQueue(repository=repository)
    repository.close()


def _on_mac(job: Job) -> Job:
    """The same queue job, with a record that names the Mac."""
    consent = {"target": "mac_image", "job_id": job.job_id}
    job._normalized_record = make_pipeline_njr(
        job_id=job.job_id, extra_metadata={CONSENT_KEY: consent}
    )
    return job


def _run(queue: JobQueue, job_id: str) -> Job:
    queue.submit(make_queue_job(job_id))
    job = queue.mark_running(job_id)
    assert job is not None
    return job


def _ids(jobs: Any) -> list[str]:
    return [job.job_id for job in jobs]


def _old_first(jobs: list[Job]) -> Job | None:
    """How every reader found the running job before this change."""
    return next((job for job in jobs if job.status == JobStatus.RUNNING), None)


def test_the_worker_of_a_queue_job() -> None:
    assert worker_of_job(make_queue_job("a")) == "local"
    assert worker_of_job(_on_mac(make_queue_job("b"))) == "mac"
    copied = make_queue_job("c")
    copied._normalized_record = _on_mac(make_queue_job("b"))._normalized_record
    copied._normalized_record = make_pipeline_njr(
        job_id="c", extra_metadata=dict(copied._normalized_record.extra_metadata)
    )
    assert worker_of_job(copied) == "unreadable"
    assert worker_of_job(object()) == "local"


def test_pc_jobs_come_first_and_keep_their_order() -> None:
    jobs = [_on_mac(make_queue_job("m1")), make_queue_job("a"), make_queue_job("b")]
    assert _ids(pc_first(jobs)) == ["a", "b", "m1"]
    assert pc_first([]) == []


@pytest.mark.parametrize("mac", [False, True])
def test_old_and_new_readers_agree_at_every_step_of_a_job(queue: JobQueue, mac: bool) -> None:
    service = JobService(queue, runner=StubRunner(queue))
    seen: list[list[str]] = []

    def compare() -> None:
        old = _old_first(queue.list_jobs())
        expected = [] if old is None else [old]
        assert queue.running_jobs() == service.running_jobs() == expected
        assert queue.pause_running_job() is old and queue.is_paused()
        assert queue.resume_running_job() is old and not queue.is_paused()
        assert queue.list_active_jobs_ordered()[: len(expected)] == expected
        seen.append(_ids(expected))

    compare()
    queue.submit(make_queue_job("waiting"))
    compare()
    job = _run(queue, "a")
    if mac:
        _on_mac(job)
    compare()
    queue.mark_completed("a", {"success": True})
    compare()
    assert seen == [[], [], ["a"], []]


def test_two_running_rows_list_the_pc_first(queue: JobQueue) -> None:
    run_on_mac(queue, mac_job("mac"))
    _run(queue, "pc")
    service = JobService(queue, runner=StubRunner(queue))
    assert _ids(queue.running_jobs()) == _ids(service.running_jobs()) == ["pc", "mac"]
    paused = queue.pause_running_job()
    assert paused is not None and paused.job_id == "pc"


@pytest.mark.parametrize(("named", "stays"), [("mac", "pc"), ("pc", "mac"), (None, "mac")])
def test_a_cancel_by_id_leaves_the_other_job_alone(
    queue: JobQueue, named: str | None, stays: str
) -> None:
    run_on_mac(queue, mac_job("mac"))
    _run(queue, "pc")
    service = JobService(queue, runner=StubRunner(queue))
    cancelled = service.cancel_current(job_id=named)
    assert cancelled is not None and cancelled.status is JobStatus.CANCELLED
    assert _ids(queue.running_jobs()) == [stays]


@pytest.mark.parametrize("closing", [False, True])
def test_a_cancel_of_a_job_that_does_not_run_does_nothing(queue: JobQueue, closing: bool) -> None:
    _run(queue, "a")
    queue.submit(make_queue_job("waiting"))
    runner = StubRunner(queue)
    signals: list[Any] = []
    runner.cancel_current = lambda **kwargs: signals.append(kwargs)  # type: ignore[method-assign]
    service = JobService(queue, runner=runner)
    if closing:
        service.request_shutdown()
    before = list(signals)
    for job_id in ("waiting", "unknown"):
        assert service.cancel_current(job_id=job_id) is None
    assert signals == before
    assert _ids(queue.running_jobs()) == ["a"]


def test_the_runner_lists_the_job_it_executes(queue: JobQueue) -> None:
    entered, go = threading.Event(), threading.Event()

    def run(_job: Any) -> dict[str, Any]:
        entered.set()
        assert go.wait(5)
        return {"success": True}

    runner = SingleNodeJobRunner(queue, run, poll_interval=0.005)
    assert runner.running_jobs() == [] and runner.current_job is None
    queue.submit(make_queue_job("a"))
    runner.start()
    try:
        assert entered.wait(5)
        assert runner.running_jobs() == [runner.current_job]
        assert _ids(runner.running_jobs()) == [runner.current_job_id] == ["a"]
    finally:
        go.set()
        assert runner.stop(timeout=5)
    assert runner.running_jobs() == [] and runner.current_job is None


def test_the_stub_offers_the_same_surface(queue: JobQueue) -> None:
    def names(runner: type) -> list[str]:
        return list(inspect.signature(runner.cancel_current).parameters)  # type: ignore[attr-defined]

    assert names(StubRunner) == names(SingleNodeJobRunner)
    stub = StubRunner(queue)
    assert stub.running_jobs() == []
    stub._current_job = job = make_queue_job("a")
    stub.cancel_current(job_id="b")
    assert stub.running_jobs() == [job]
    stub.cancel_current(job_id="a")
    assert stub.running_jobs() == []
