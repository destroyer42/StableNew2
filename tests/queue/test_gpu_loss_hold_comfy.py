"""GPU-LOSS-HOLD: a lost GPU holds queued ComfyUI video jobs instead of failing them one after another.

Replays the 2026-12-09 incident offline on the real queue, runner and both containment coordinators: the running clip
loses ``GET /history`` and every later one finds the managed ComfyUI exiting at start-up. Only the job body (it raises
what the video backend raises) and the host GPU probe are fakes; nothing contacts a backend or touches a GPU.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from src.api.http_transport import EndpointUnavailable
from src.api.webui_failure_evidence import METADATA_KEY, build_failure_evidence
from src.app.phone_control.sections_queue import _held
from src.controller.app_controller_services.dispatch_hold_status import format_dispatch_hold
from src.controller.gpu_loss_coordinator import GpuLossCoordinator
from src.controller.job_service import JobService
from src.controller.job_service_outage import bind_webui_outage_containment
from src.queue.job_model import JobStatus
from src.services.queue_idle_report import idle_reason
from src.utils.gpu_device_health import HostGpuState
from src.video.comfy_healthcheck import ComfyHealthCheckTimeout
from src.video.comfy_process_manager import ComfyLaunchFailed, ComfyProcessExited, ComfyStartupError
from tests.queue.test_gpu_loss_containment_180 import HEALTHY, LOST, HostGpu
from tests.queue.test_webui_outage_containment_171 import (
    Backend,
    FakeManager,
    Stack,
    comfy,
    settle,
    wait_for,
)

UNAVAILABLE = (HostGpuState.UNAVAILABLE, "probe_failed")
JOBS = [f"clip-{index:02d}" for index in range(20)]
NO_CONNECTION = "GET /history/abc: could not connect to the server"
NOT_READY = (
    "Managed ComfyUI did not become ready (pid=1, process=exited (return code 1), "
    "endpoint=http://127.0.0.1:8000, timeout_seconds=180.0)"
)


def lost_connection() -> BaseException:
    return EndpointUnavailable(NO_CONNECTION)


def not_ready() -> BaseException:
    return ComfyLaunchFailed(NOT_READY)


def failed_with(exc: BaseException, **metadata: Any) -> dict[str, Any]:
    """The unsuccessful result ``PipelineRunner.run_njr`` returns for a raised backend error."""

    return {
        "success": False,
        "error": str(exc),
        "metadata": {METADATA_KEY: build_failure_evidence(exc), **metadata},
    }


class Videos:
    """Queued ComfyUI clips; ``script`` yields what each successive dispatch meets (``None`` = success)."""

    def __init__(self, tmp_path: Path, host_state, script, *, jobs=JOBS, raised=False) -> None:
        self.host = HostGpu(host_state)
        self.script = list(script)

        def behavior(job: Any) -> Any:
            step = self.script.pop(0) if self.script else not_ready
            if step is None:
                return {"success": True, "variants": [{"path": f"{job.job_id}.mp4"}]}
            if isinstance(step, dict):
                return step
            exc = step()
            return exc if raised else failed_with(exc)

        self.stack = Stack(tmp_path, behavior=behavior, manager=FakeManager(Backend(up=True)))
        self.gpu = GpuLossCoordinator(self.stack.queue, probe=self.host.probe)
        self.service = JobService(self.stack.queue, runner=self.stack.runner)
        bind_webui_outage_containment(
            self.service, coordinator=self.stack.coordinator, gpu_loss=self.gpu
        )
        self.service.auto_run_enabled = True
        self.jobs = list(jobs)
        self.stack.submit(*[comfy(job_id) for job_id in self.jobs])

    @property
    def queue(self):
        return self.stack.queue

    def drain(self) -> None:
        """Run the auto-run worker until nothing is running and nothing may be claimed."""

        self.stack.start()
        wait_for(
            lambda: self.stack.runner.current_job is None
            and not self.with_status(JobStatus.RUNNING)
            and self.queue.peek_next_dispatch_candidate() is None
        )
        settle()

    def with_status(self, status: JobStatus) -> list[str]:
        return [job_id for job_id in self.jobs if self.stack.status(job_id) is status]

    def assert_only_first_failed(self) -> None:
        assert self.with_status(JobStatus.FAILED) == self.jobs[:1]
        assert self.stack.queued_order() == self.jobs[1:]


@pytest.fixture
def videos(tmp_path: Path):
    built: list[Videos] = []

    def factory(*args: Any, **kwargs: Any) -> Videos:
        built.append(Videos(tmp_path, *args, **kwargs))
        return built[-1]

    yield factory
    for scenario in built:
        scenario.stack.close()


@pytest.mark.parametrize("raised", [False, True])
def test_incident_with_host_proof_quarantines_after_the_in_flight_failure(videos, raised) -> None:
    run = videos(LOST, [lost_connection], raised=raised)

    run.drain()

    run.assert_only_first_failed()
    assert run.queue.is_gpu_quarantined()
    assert run.stack.calls == run.jobs[:1]
    summary = run.queue.dispatch_summary()
    assert "GPU" in format_dispatch_hold(summary)
    assert _held(run.queue, runtime=True) == "gpu"


@pytest.mark.parametrize("host_state", [UNAVAILABLE, HEALTHY])
@pytest.mark.parametrize("raised", [False, True])
def test_incident_without_host_proof_holds_at_the_first_failed_start(
    videos, host_state, raised
) -> None:
    run = videos(host_state, [lost_connection], raised=raised)

    run.drain()

    run.assert_only_first_failed()
    assert run.stack.calls == run.jobs[:2]  # the second was returned, not failed
    assert not run.queue.is_gpu_quarantined()
    assert run.queue.admission_hold_info()["until_restart"] is True


def test_gpu_lost_between_jobs_fails_nothing(videos) -> None:
    run = videos(LOST, [not_ready])

    run.drain()

    assert run.with_status(JobStatus.FAILED) == []
    assert run.stack.queued_order() == run.jobs
    assert run.queue.is_gpu_quarantined()


def test_two_failed_starts_hold_even_with_no_job_in_flight_before(videos) -> None:
    run = videos(UNAVAILABLE, [lambda: ComfyHealthCheckTimeout("not ready"), not_ready])

    run.drain()

    assert (
        run.with_status(JobStatus.FAILED) == []
    )  # COMFY-START-RETURN-FIRST: the first start costs no job
    assert run.stack.queued_order() == run.jobs
    assert run.stack.calls == [run.jobs[0]] * 2  # one retry, then the hold
    assert run.queue.admission_hold_info()["until_restart"] is True


def test_a_success_between_failures_does_not_hold(videos) -> None:
    run = videos(HEALTHY, [not_ready, None, not_ready, None, None, None], jobs=JOBS[:4])

    run.drain()

    # Each failed start returned its own job, whose second start worked.
    assert run.stack.calls == [JOBS[0], JOBS[0], JOBS[1], JOBS[1], JOBS[2], JOBS[3]]
    assert run.with_status(JobStatus.COMPLETED) == JOBS[:4]
    assert run.queue.admission_hold_info() is None


def test_a_first_failed_start_after_finished_segments_fails_its_job(videos) -> None:
    partial = failed_with(not_ready(), sequence_artifact={"completed_segments": 2})
    run = videos(HEALTHY, [partial, None], jobs=JOBS[:2])

    run.drain()

    assert run.stack.calls == JOBS[:2]
    assert run.with_status(JobStatus.FAILED) == JOBS[:1]


def test_a_job_is_returned_only_once_for_a_first_failed_start(videos) -> None:
    refusal = lambda: ComfyStartupError("not a failed start")  # noqa: E731
    run = videos(HEALTHY, [None], jobs=JOBS[:1])
    hold = run.stack.coordinator._video
    job = run.queue.get_job(JOBS[0])

    assert hold.assess(job, exc=not_ready()) is not None
    assert hold.assess(job, exc=refusal()) is None  # not a second failure in a row
    assert hold.assess(job, exc=not_ready()) is None  # its return is used
    assert run.queue.admission_hold_info() is None


def test_ordinary_video_failures_neither_probe_nor_hold(videos) -> None:
    broken = {"success": False, "error": "decode failed", "metadata": {}}
    run = videos(LOST, [broken, broken, broken], jobs=JOBS[:3])

    run.drain()

    assert run.with_status(JobStatus.FAILED) == JOBS[:3]
    assert run.host.probes == 0
    assert run.queue.admission_hold_info() is None


def test_repeated_prompt_crashes_alone_do_not_hold(videos) -> None:
    crash = lambda: ComfyProcessExited("ComfyUI exited while running prompt_id 'a'")  # noqa: E731
    run = videos(HEALTHY, [crash, crash], jobs=JOBS[:2])

    run.drain()

    assert run.with_status(JobStatus.FAILED) == JOBS[:2]
    assert run.queue.admission_hold_info() is None


def test_refusals_of_single_jobs_do_not_hold(videos) -> None:
    refusal = lambda: ComfyStartupError("This workflow requires a StableNew-owned ComfyUI")  # noqa: E731
    run = videos(HEALTHY, [refusal, refusal, refusal], jobs=JOBS[:3])

    run.drain()

    assert run.with_status(JobStatus.FAILED) == JOBS[:3]
    assert run.queue.admission_hold_info() is None


def test_a_job_with_finished_segments_is_failed_and_the_rest_still_held(videos) -> None:
    partial = failed_with(not_ready(), sequence_artifact={"completed_segments": 2})
    run = videos(HEALTHY, [lost_connection, partial])

    run.drain()

    assert run.with_status(JobStatus.FAILED) == run.jobs[:2]
    assert run.stack.queued_order() == run.jobs[2:]
    assert run.queue.admission_hold_info()["until_restart"] is True


def test_hold_is_shown_and_no_webui_check_releases_it(videos) -> None:
    run = videos(UNAVAILABLE, [lost_connection])
    run.drain()

    summary = run.queue.dispatch_summary()
    sentence = format_dispatch_hold(summary)
    assert "ComfyUI is failing" in sentence
    assert "close and reopen StableNew" in sentence
    assert "ComfyUI is failing" in idle_reason(run.service)
    assert _held(run.queue, runtime=True) == "gpu"

    assert run.stack.coordinator.maybe_release(force=True) is False
    assert run.queue.release_admission_dispatch() is False
    assert run.queue.hold_admission_dispatch(reason="image runtime") is True  # its own hold
    assert run.queue.release_admission_dispatch() is True
    run.drain()
    run.assert_only_first_failed()


def test_a_restart_clears_the_hold(videos, tmp_path: Path) -> None:
    run = videos(UNAVAILABLE, [lost_connection])
    run.drain()
    run.stack.close()

    restarted = Stack(tmp_path, behavior=lambda job: None, manager=FakeManager(Backend(up=True)))
    try:
        assert restarted.queue.admission_hold_info() is None
        assert restarted.queued_order() == run.jobs[1:]
    finally:
        restarted.close()
