from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

from src.controller.app_controller import AppController
from src.controller.job_service import JobService
from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.queue.job_model import Job, JobStatus
from src.queue.job_repository import JobRepository
from src.queue.serial_attempt_runtime import SerialRoutes
from tests.helpers.njr_factory import make_pipeline_njr


class FakeJobService:
    """Lightweight stand-in for JobService used in controller integration tests."""

    EVENT_QUEUE_UPDATED = JobService.EVENT_QUEUE_UPDATED
    EVENT_QUEUE_STATUS = JobService.EVENT_QUEUE_STATUS

    def __init__(self) -> None:
        self._listeners: dict[str, list[Callable[..., Any]]] = {}
        self._state_listeners: list[Callable[[], None]] = []
        self.enqueue_calls = 0
        self.run_now_calls = 0
        self.pause_calls = 0
        self.resume_calls = 0
        self.cancel_calls = 0
        self.cancel_return_calls = 0
        self.last_job = None
        self._jobs: list[Job] = []
        self._paused = False
        self.queue = self
        # The serial Mac pilot is off unless the runtime wires one, as on the real queue.
        self.serial_routes = SerialRoutes()
        # Queue authority contract: every queue is backed by one JobRepository.
        self.repository = JobRepository(":memory:")

    def register_callback(self, event: str, callback: callable) -> None:
        self._listeners.setdefault(event, []).append(callback)

    def enqueue(self, job) -> None:
        self.enqueue_calls += 1
        self.last_job = job
        for listener in self._state_listeners:
            listener()

    def run_now(self, job) -> None:
        self.run_now_calls += 1
        self.last_job = job
        for listener in self._state_listeners:
            listener()

    def register_state_listener(self, callback: Callable[[], None]) -> None:
        self._state_listeners.append(callback)

    def pause(self) -> None:
        self.pause_calls += 1
        self._paused = True

    def resume(self) -> None:
        self.resume_calls += 1
        self._paused = False

    def is_paused(self) -> bool:
        # The fake also stands in for the queue (persisted via JobExecutionController).
        return self._paused

    def cancel_current(self, *, return_to_queue: bool = False) -> None:
        self.cancel_calls += 1
        if return_to_queue:
            self.cancel_return_calls += 1

    def emit(self, event: str, *args) -> None:
        for callback in self._listeners.get(event, []):
            callback(*args)

    def list_jobs(self) -> list[Job]:
        return list(self._jobs)

    def set_jobs(self, jobs: list[Job]) -> None:
        self._jobs = list(jobs)
        for listener in self._state_listeners:
            listener()


def _build_controller() -> tuple[AppController, FakeJobService]:
    fake_service = FakeJobService()
    # Use the controller-owned AppState: the projection sink is bound to it at construction.
    controller = AppController(None, threaded=False, job_service=fake_service)
    return controller, fake_service


def _make_njr(job_id: str = "job-1") -> NormalizedJobRecord:
    return make_pipeline_njr(
        job_id=job_id,
        config={"prompt": "portrait"},
        positive_prompt="portrait",
        seed=123,
        prompt_pack_id="pack-1",
        prompt_pack_name="Pack 1",
        prompt_pack_row_index=0,
    )


def test_on_add_job_to_queue_v2_submits_the_preview_and_queue_updates_refresh_state() -> None:
    controller, fake_service = _build_controller()
    record = _make_njr()
    controller.app_state.set_preview_jobs([record])
    submitted: list[Any] = []
    controller.pipeline_controller.submit_preview_jobs_to_queue = lambda **kwargs: (
        submitted.extend(kwargs["records"]) or len(kwargs["records"])
    )
    controller._spawn_tracked_thread = lambda *, target, args=(), **_: target(*args)

    controller.on_add_job_to_queue_v2()
    assert submitted == [record]

    job = Job(job_id="job-alpha")
    job.status = JobStatus.QUEUED
    fake_service.set_jobs([job])
    fake_service.emit(FakeJobService.EVENT_QUEUE_UPDATED, ["job-summary"])
    assert controller.app_state.queue_jobs
    assert controller.app_state.queue_jobs[0].job_id == "job-alpha"


def test_on_run_job_now_v2_starts_a_queue_run_and_status_events_reach_app_state() -> None:
    controller, fake_service = _build_controller()
    run_configs: list[dict[str, Any]] = []
    controller.pipeline_controller = SimpleNamespace(
        start_pipeline=lambda *, run_config: run_configs.append(run_config) or True
    )

    controller.on_run_job_now_v2()
    assert [config["source"] for config in run_configs] == ["run_now"]

    fake_service.emit(FakeJobService.EVENT_QUEUE_STATUS, "running")
    assert controller.app_state.queue_status == "running"


def test_queue_controls_delegate_and_update_ui_state() -> None:
    controller, fake_service = _build_controller()

    controller.on_pause_queue_v2()
    assert fake_service.is_paused() is True
    assert controller.app_state.is_queue_paused is True
    controller.on_resume_queue_v2()
    assert fake_service.is_paused() is False
    assert controller.app_state.is_queue_paused is False
    controller.on_cancel_current_job()

    assert fake_service.cancel_calls == 1

    fake_service.emit(FakeJobService.EVENT_QUEUE_STATUS, "paused")
    assert controller.app_state.queue_status == "paused"

    fake_service.emit(FakeJobService.EVENT_QUEUE_STATUS, "idle")
    assert controller.app_state.queue_status == "idle"


def test_cancel_and_return_uses_job_service_contract() -> None:
    controller, fake_service = _build_controller()

    controller.on_cancel_job_and_return_v2()

    assert fake_service.cancel_calls == 1
    assert fake_service.cancel_return_calls == 1


def test_running_job_summary_uses_live_job_status() -> None:
    controller, _fake_service = _build_controller()
    job = Job(job_id="job-running")
    job.status = JobStatus.RUNNING
    job._normalized_record = _make_njr(job.job_id)  # type: ignore[attr-defined]

    controller._set_running_job(job)

    assert controller.app_state.running_job is not None
    assert controller.app_state.running_job.status == "RUNNING"


def test_queue_refresh_uses_live_status_for_njr_jobs() -> None:
    controller, fake_service = _build_controller()
    job = Job(job_id="job-running")
    job.status = JobStatus.RUNNING
    job._normalized_record = _make_njr(job.job_id)  # type: ignore[attr-defined]
    fake_service.set_jobs([job])

    controller._refresh_app_state_queue()

    assert controller.app_state.queue_jobs
    assert controller.app_state.queue_jobs[0].status == "RUNNING"


def test_job_finish_clears_runtime_status() -> None:
    controller, _fake_service = _build_controller()
    controller.app_state.set_runtime_status(object())  # type: ignore[arg-type]

    controller._on_job_finished(Job(job_id="job-done"))

    assert controller.app_state.runtime_status is None
