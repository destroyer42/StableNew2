"""QUEUE-CANCEL-AND-BRAKE: a cancel stops only the job it names, and one broken engine cannot fail a whole batch."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest

from src.controller import engine_failure_brake as brake
from src.controller.app_controller_services.dispatch_hold_status import format_dispatch_hold
from src.controller.job_service import JobService
from src.controller.video_backend_hold import NOT_HELD, TRIED
from src.queue.job_model import JobStatus
from tests.queue.test_webui_outage_containment_171 import (
    Stack,
    comfy,
    failed,
    image,
    settle,
    wait_for,
)

CLIP = "txt2img error: AssertionError: You do not have CLIP state dict!"
DONE = {"success": True, "variants": [{"path": "out/a.png"}]}


def engine_error(text: str = CLIP, **fields: Any) -> dict[str, Any]:
    return {**failed(**{"http_status": 500, **fields}), "error": text}


@pytest.fixture
def make(tmp_path: Path):
    stacks: list[Stack] = []

    def build(behavior) -> Stack:
        stacks.append(Stack(tmp_path, behavior, up=True))
        return stacks[-1]

    yield build
    for stack in stacks:
        stack.close()


# --- the cancel names its job ------------------------------------------------------------------------------------------


def test_a_late_cancel_of_a_finished_job_leaves_the_current_one_running(make) -> None:
    entered, go = threading.Event(), threading.Event()

    def run(job: Any) -> dict[str, Any]:
        if job.job_id == "b":
            entered.set()
            assert go.wait(5)
        return DONE

    stack = make(run)
    stack.submit(image("a"), image("b"))
    stack.start()
    assert entered.wait(5)

    stack.runner.cancel_current(job_id="a")
    assert not stack.runner.is_cancel_requested()
    go.set()
    wait_for(lambda: stack.status("b") is JobStatus.COMPLETED)


@pytest.mark.parametrize(
    ("target", "status"), [("a", JobStatus.COMPLETED), ("b", JobStatus.CANCELLED)]
)
def test_a_cancel_while_b_is_being_claimed_stops_b_only_when_it_names_b(
    make, target: str, status: JobStatus
) -> None:
    stack = make(lambda _job: DONE)
    claim = stack.queue.claim_next_job

    def claim_then_cancel() -> Any:
        job = claim()
        if job is not None:
            stack.runner.cancel_current(job_id=target)
        return job

    stack.queue.claim_next_job = claim_then_cancel
    stack.submit(image("b"))
    stack.start()
    wait_for(lambda: stack.status("b") is status)
    assert stack.calls == ([] if target == "b" else ["b"])


def test_run_next_keeps_a_cancel_that_lands_before_its_worker_starts(make) -> None:
    stack = make(lambda _job: DONE)
    stack.submit(image("b"))
    job = stack.queue.claim_next_job()
    stack.runner.cancel_current(job_id="b")
    stack.runner.run_once(job)
    assert stack.calls == [] and stack.status("b") is JobStatus.CANCELLED


def test_the_service_names_the_job_it_cancelled_even_when_the_worker_moved_on(make) -> None:
    entered, go = threading.Event(), threading.Event()

    def run(job: Any) -> dict[str, Any]:
        (entered if job.job_id == "b" else first).set()
        assert (go if job.job_id == "b" else first_go).wait(5)
        return DONE

    first, first_go = threading.Event(), threading.Event()
    stack = make(run)
    service = JobService(stack.queue, runner=stack.runner)
    service.auto_run_enabled = True
    stack.submit(image("a"), image("b"))
    stack.start()
    assert first.wait(5)
    cancel_job = service.cancel_job

    def slow_cancel(job_id: str, **kwargs: Any) -> None:
        cancel_job(
            job_id, **kwargs
        )  # A is durably cancelled, then the worker reaches B before the signal
        first_go.set()
        assert entered.wait(5)

    service.cancel_job = slow_cancel
    service.cancel_current()
    go.set()
    wait_for(lambda: stack.status("b") is JobStatus.COMPLETED)
    assert stack.status("a") is JobStatus.CANCELLED


def test_a_job_that_finished_while_being_cancelled_keeps_its_result(make) -> None:
    def run(job: Any) -> dict[str, Any]:
        stack.runner.cancel_current(job_id=job.job_id, return_to_queue=True)
        return DONE

    stack = make(run)
    stack.submit(image("a"))
    stack.start()
    wait_for(lambda: stack.status("a") is JobStatus.COMPLETED)
    assert stack.queue.get_job("a").result["variants"][0]["path"] == "out/a.png"
    assert stack.calls == ["a"]


# --- the brake ---------------------------------------------------------------------------------------------------------


def test_the_forge_burst_holds_forge_returns_the_third_job_and_lets_video_run(make) -> None:
    broken = True

    def run(job: Any) -> dict[str, Any]:
        return engine_error() if broken and job.job_id.startswith("f") else DONE

    stack = make(run)
    stack.submit(*(image(f"f{n}") for n in range(18)), comfy("v"))
    stack.start()
    wait_for(lambda: stack.status("v") is JobStatus.COMPLETED)
    settle(0.1)

    assert stack.calls == ["f0", "f1", "f2", "v"]
    assert stack.queued_order() == [f"f{n}" for n in range(2, 18)]
    shown = brake.engine_hold_info(stack.queue)
    assert shown["engine"] == "Forge" and "You do not have CLIP state dict!" in shown["reason"]
    assert "one model keeps failing" in format_dispatch_hold(stack.queue.dispatch_summary())

    # A trial that fails the same way puts the hold straight back; one that works drains the queue.
    assert stack.coordinator.try_video_backend_again() == TRIED
    wait_for(lambda: len(stack.calls) == 5 and stack.status("f2") is JobStatus.QUEUED)
    assert stack.queue.is_admission_held()
    broken = False
    assert stack.coordinator.try_video_backend_again() == TRIED
    wait_for(lambda: stack.status("f17") is JobStatus.COMPLETED)
    assert stack.coordinator.try_video_backend_again() == NOT_HELD


def test_a_comfyui_execution_error_holds_only_comfyui(make) -> None:
    def run(job: Any) -> dict[str, Any]:
        if job.job_id == "f":
            return DONE
        text = f"Comfy workflow failed for prompt_id '{job.job_id}': RuntimeError: CUDA error at 0x1f{job.job_id[1]}"
        return {**failed(exception_type="RuntimeError"), "error": text}

    stack = make(run)
    stack.submit(comfy("v1"), comfy("v2"), comfy("v3"), comfy("v4"), image("f"))
    stack.start()
    wait_for(lambda: stack.status("f") is JobStatus.COMPLETED)
    assert stack.calls == ["v1", "v2", "v3", "f"] and stack.queued_order() == ["v3", "v4"]
    assert brake.engine_hold_info(stack.queue)["engine"] == "ComfyUI"


NOT_THE_ENGINE = {
    "own_missing_file": engine_error("FileNotFoundError: C:/in/1.png"),
    "wrong_setting": engine_error("ValueError: bad sampler"),
    "refused_by_forge": engine_error(http_status=422),
    "refused_by_stablenew": failed(error_code="invalid_model"),
    "made_something_first": {**engine_error(), "variants": [{"path": "out/a.png"}]},
    "outcome_unknown": engine_error(request_may_have_executed=True),
}


@pytest.mark.parametrize("case", sorted(NOT_THE_ENGINE))
def test_a_bad_job_never_trips_the_brake(make, case: str) -> None:
    stack = make(lambda _job: dict(NOT_THE_ENGINE[case]))
    stack.submit(*(image(f"f{n}") for n in range(5)))
    stack.start()
    wait_for(lambda: stack.status("f4") is JobStatus.FAILED)
    assert not stack.queue.is_admission_held() and len(stack.calls) == 5


@pytest.mark.parametrize("between", [DONE, engine_error("RuntimeError: another fault")])
def test_a_success_or_another_error_starts_the_count_again(make, between: dict[str, Any]) -> None:
    stack = make(lambda job: dict(between) if job.job_id == "f2" else engine_error())
    stack.submit(*(image(f"f{n}") for n in range(5)))
    stack.start()
    wait_for(lambda: stack.status("f4") is JobStatus.FAILED)
    assert not stack.queue.is_admission_held()


def test_slow_failures_do_not_count(make, monkeypatch) -> None:
    monkeypatch.setattr(brake, "QUICK_FAILURE_S", -1.0)
    stack = make(lambda _job: engine_error())
    stack.submit(*(image(f"f{n}") for n in range(4)))
    stack.start()
    wait_for(lambda: stack.status("f3") is JobStatus.FAILED)
    assert not stack.queue.is_admission_held()


def test_errors_are_compared_without_paths_ids_and_numbers() -> None:
    one = brake.stable_error(
        r"OSError: C:\a\1.png job 6cd32e008e24470a9af604d55bdd6531 step 3 at 0x1f"
    )
    two = brake.stable_error(
        r"OSError: D:\b\22.png job a072d935ed404b16b42a37cb543feb1f step 14 at 0x2e"
    )
    assert one == two == "OSError: <path> job <id> step # at #"
    assert brake.stable_error("RuntimeError: a") != brake.stable_error("RuntimeError: b")
