"""POISON-HOLD: a runtime-level admission refusal holds the queue instead of failing every queued job.

Incident 2026-12-03 05:33: an extra process tree made runtime admission report ``duplicate_process`` and all 27 jobs of
one pack failed within a second. Real ``JobQueue`` / SQLite ``JobRepository`` / ``SingleNodeJobRunner`` and the real
``RuntimeAdmission``; only the process-risk reading, the WebUI client, the readiness probe and generation are fakes.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.api.webui_failure_evidence import build_failure_evidence
from src.controller.webui_outage_coordinator import ProbeResult, WebUIOutageCoordinator
from src.pipeline.runtime_admission import RuntimeAdmission
from src.queue.job_model import JobStatus
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from src.queue.single_node_runner import SingleNodeJobRunner
from tests.helpers.njr_factory import make_queue_job

URL = "http://127.0.0.1:7871"
DEADLINE = 8.0
JOB_IDS = [f"job-{index}" for index in range(1, 6)]


class _HealthyClient:
    def check_connection(self, timeout: float | None = None) -> bool:
        return True


class Runtime:
    """The machine as admission and the readiness probe see it."""

    def __init__(self) -> None:
        self.extra_process = True
        self.up = True
        self.rechecks = 0

    def risk(self) -> dict[str, Any]:
        return {
            "status": "critical" if self.extra_process else "normal",
            "significant_main_tree_count": 1,
            "webui_runtime_tree_count": 2 if self.extra_process else 1,
            "suspicious_processes": [],
        }

    def probe(self) -> ProbeResult:
        return ProbeResult(self.up, "ready" if self.up else "endpoint_free", URL, "forge_webui")

    def admission(self) -> RuntimeAdmission:
        return RuntimeAdmission(
            client=lambda: _HealthyClient(),
            image_performance=lambda: None,
            job_id=lambda: None,
            remaining_stages=list,
            recover=lambda **_: False,
            process_manager=lambda: None,
            gpu_snapshot=lambda: None,
            process_risk=self.risk,
        )

    def recheck(self, *, runtime_up: bool) -> dict[str, Any]:
        self.rechecks += 1
        return self.admission().assess_runtime_state(stage_name="queue_recheck")

    def generate(self, job: Any) -> dict[str, Any]:
        """As ``PipelineRunner`` reports it: a refused admission becomes a failed result carrying its evidence."""

        try:
            self.admission().ensure_runtime_admissible(stage_name="txt2img")
        except Exception as exc:  # noqa: BLE001 - mirrors the runner's own failure result
            return {
                "success": False,
                "error": str(exc),
                "metadata": {"failure_evidence": build_failure_evidence(exc)},
            }
        return {"success": True}


class Stack:
    def __init__(
        self, tmp_path: Path, behavior: Callable[[Runtime, Any], Any] | None = None
    ) -> None:
        self.runtime = Runtime()
        self.queue = JobQueue(repository=JobRepository(tmp_path / "queue.db"))
        self.calls: list[str] = []
        self.behavior = behavior or (lambda runtime, job: runtime.generate(job))
        self.coordinator = WebUIOutageCoordinator(
            self.queue,
            probe=self.runtime.probe,
            manager_getter=lambda: None,
            release_interval_s=0.0,
            admission_assess=self.runtime.recheck,
        )
        self.runner = SingleNodeJobRunner(
            self.queue,
            self._run,
            poll_interval=0.005,
            held_poll_interval=0.02,
            outage_observer=self.coordinator,
        )

    def _run(self, job: Any) -> Any:
        self.calls.append(job.job_id)
        return self.behavior(self.runtime, job)

    def submit(self, *job_ids: str) -> None:
        for job_id in job_ids:
            self.queue.submit(make_queue_job(job_id))

    def status(self, job_id: str) -> JobStatus:
        job = self.queue.get_job(job_id)
        assert job is not None, job_id
        return job.status

    def queued_order(self) -> list[str]:
        return [
            j.job_id for j in self.queue.list_active_jobs_ordered() if j.status is JobStatus.QUEUED
        ]


@pytest.fixture
def make_stack(tmp_path: Path):
    stacks: list[Stack] = []

    def factory(*args: Any) -> Stack:
        stacks.append(Stack(tmp_path, *args))
        return stacks[-1]

    yield factory
    for stack in stacks:
        stack.runner.stop(timeout=3)


def wait_for(predicate: Callable[[], bool]) -> None:
    end = time.monotonic() + DEADLINE
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("condition not reached before the deadline")


def settle() -> None:
    threading.Event().wait(0.25)


@pytest.mark.parametrize("raised", [False, True], ids=["failed-result", "raised"])
def test_refused_admission_holds_the_queue_and_releases_when_it_passes(
    make_stack, raised: bool
) -> None:
    def raising(runtime: Runtime, job: Any) -> dict[str, Any]:
        runtime.admission().ensure_runtime_admissible(stage_name="txt2img")
        return {"success": True}

    stack = make_stack(raising) if raised else make_stack()
    stack.submit(*JOB_IDS)
    stack.runner.start()
    wait_for(lambda: stack.queue.is_admission_held() and stack.queued_order() == JOB_IDS)
    wait_for(
        lambda: stack.runtime.rechecks >= 3
    )  # re-checked while the extra process is still there

    assert [stack.status(job_id) for job_id in JOB_IDS] == [JobStatus.QUEUED] * len(JOB_IDS)
    assert stack.calls == ["job-1"]  # nothing else was claimed while the hold stood
    info = stack.queue.admission_hold_info()
    assert info is not None and "WebUI process trees" in info["reason"]
    summary = stack.queue.dispatch_summary()
    assert summary["held_admission"] == len(JOB_IDS) and summary["eligible"] == 0
    assert stack.queue.peek_next_dispatch_candidate() is None

    stack.runtime.extra_process = False
    wait_for(
        lambda: len(stack.calls) == len(JOB_IDS) + 1 and not stack.queue.list_active_jobs_ordered()
    )

    assert not stack.queue.is_admission_held()
    assert stack.calls == ["job-1", *JOB_IDS]
    finished = {job.job_id: job.status for job in stack.queue.repository.list_recent_jobs(limit=20)}
    assert finished == dict.fromkeys(JOB_IDS, JobStatus.COMPLETED)


def test_queued_jobs_can_be_cancelled_while_held(make_stack) -> None:
    stack = make_stack()
    stack.submit(*JOB_IDS)
    stack.runner.start()
    wait_for(lambda: stack.queue.is_admission_held() and stack.queued_order() == JOB_IDS)

    stack.queue.remove("job-1")  # the job that hit the refusal
    stack.queue.remove("job-3")

    assert stack.queued_order() == ["job-2", "job-4", "job-5"]
    assert stack.calls == ["job-1"]
    stack.runtime.extra_process = False
    wait_for(lambda: len(stack.calls) == 4)
    assert stack.calls == ["job-1", "job-2", "job-4", "job-5"]


def test_a_fault_of_the_job_still_fails_that_job_only(make_stack) -> None:
    def broken_first(runtime: Runtime, job: Any) -> dict[str, Any]:
        if job.job_id == "job-1":
            return {"success": False, "error": "bad prompt"}
        return {"success": True}

    stack = make_stack(broken_first)
    stack.runtime.extra_process = False
    stack.submit("job-1", "job-2")
    stack.runner.start()
    wait_for(lambda: len(stack.calls) == 2 and not stack.queue.list_active_jobs_ordered())

    finished = {job.job_id: job.status for job in stack.queue.repository.list_recent_jobs(limit=20)}
    assert finished == {"job-1": JobStatus.FAILED, "job-2": JobStatus.COMPLETED}
    assert not stack.queue.is_admission_held()


def test_a_refusal_after_completed_work_fails_that_job_but_still_holds_the_rest(make_stack) -> None:
    def refused_late(runtime: Runtime, job: Any) -> dict[str, Any]:
        result = runtime.generate(job)
        if not result["success"]:
            result["metadata"]["completed_output_paths"] = ["first-stage.png"]
        return result

    stack = make_stack(refused_late)
    stack.submit("job-1", "job-2")
    stack.runner.start()
    wait_for(lambda: stack.queue.is_admission_held() and stack.queued_order() == ["job-2"])
    settle()

    assert stack.calls == ["job-1"]  # finished output is never replayed
    finished = {job.job_id: job.status for job in stack.queue.repository.list_recent_jobs(limit=20)}
    assert finished["job-1"] is JobStatus.FAILED


def test_a_runtime_that_is_down_stays_with_the_webui_outage_hold(make_stack) -> None:
    stack = make_stack()
    stack.runtime.extra_process = False
    stack.runtime.up = False

    def connection_dead(runtime: Runtime, job: Any) -> dict[str, Any]:
        runtime.extra_process = True
        result = runtime.generate(job)
        runtime.extra_process = False
        return result

    stack.behavior = connection_dead
    stack.submit("job-1", "job-2")
    stack.runner.start()
    wait_for(lambda: stack.queue.is_webui_held() and stack.queued_order() == ["job-1", "job-2"])

    assert not stack.queue.is_admission_held()
    assert stack.calls == ["job-1"]


def test_a_hold_does_not_outlive_a_runtime_that_has_since_stopped(make_stack) -> None:
    """Otherwise the hold would also block the pre-claim step that launches the runtime again."""

    stack = make_stack()
    stack.submit("job-1")
    stack.runner.start()
    wait_for(lambda: stack.queue.is_admission_held())
    stack.runtime.up = False
    stack.runtime.extra_process = False
    stack.behavior = lambda runtime, job: {"success": True}

    wait_for(lambda: not stack.queue.list_active_jobs_ordered())
    assert not stack.queue.is_admission_held()


def test_an_older_gateway_is_told_paused_instead_of_held() -> None:
    from src.app.review_gateway_sync import QUEUE_RUNTIME_HOLD_FEATURE, ReviewGatewaySync

    sent: list[str] = []
    client = SimpleNamespace(
        send_pc_status=lambda payload: sent.append(payload["queue"]["state"]) or True
    )
    sync = object.__new__(ReviewGatewaySync)
    sync._status_source = lambda: {"queue": {"state": "held", "queued": 2}}
    sync._monotonic = lambda: 0.0
    sync._status_retry_at, sync._last_status, sync._last_status_at = 0.0, None, 0.0

    sync._gateway_features = frozenset()
    sync._send_status(client)
    sync._gateway_features = frozenset({QUEUE_RUNTIME_HOLD_FEATURE})
    sync._send_status(client)

    assert sent == ["paused", "held"]


def test_the_default_recheck_reads_the_executors_own_admission(monkeypatch) -> None:
    from src.controller.runtime_admission_hold import RuntimeAdmissionCheck

    monkeypatch.setattr(
        "src.utils.process_inspector_v2.collect_process_risk_snapshot",
        lambda: {"status": "critical", "significant_main_tree_count": 2},
    )
    check = RuntimeAdmissionCheck()

    state = check(runtime_up=False)  # no request leaves the process

    assert any(cause["code"] == "duplicate_process" for cause in state["runtime_causes"])
    assert check._webui_client().base_url.startswith("http://")  # built, never called
