"""BRAKE-PER-MODEL: a model whose files do not load holds its own jobs; an engine's own fault still holds the engine."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.app.phone_control.sections_queue import _held
from src.controller import engine_failure_brake as brake
from src.controller.app_controller_services.dispatch_hold_status import format_dispatch_hold
from src.controller.video_backend_hold import NOT_HELD, TRIED
from src.queue.job_model import JobStatus
from src.queue.job_model_key import job_model
from src.services.queue_idle_report import idle_reason
from tests.helpers.njr_factory import make_queue_job, make_stage_config
from tests.queue.test_webui_outage_containment_171 import (
    CONNECTION,
    Stack,
    failed,
    image,
    settle,
    wait_for,
)

NO_CLIP = "txt2img error: AssertionError: You do not have CLIP state dict!"
BAD_FILE = "SafetensorError: Error while deserializing header: InvalidHeaderDeserialization"
DONE = {"success": True, "variants": [{"path": "out/a.png"}]}


def forge_error(text: str = NO_CLIP) -> dict[str, Any]:
    return {**failed(http_status=500), "error": text}


def comfy_error(job: Any, text: str = BAD_FILE) -> dict[str, Any]:
    text = f"Comfy workflow failed for prompt_id '{job.job_id}': {text}"
    return {**failed(exception_type="RuntimeError"), "error": text}


def clip(job_id: str, workflow: str, version: str = "1") -> Any:
    block = {"backend_id": "comfy", "workflow_id": workflow, "workflow_version": version}
    return make_queue_job(
        job_id,
        stage_chain=[make_stage_config("video_workflow")],
        config={"video_workflow": {"video_execution": block}},
    )


def on_model(job_id: str, model: str) -> Any:
    return image(job_id, base_model=model, stage_chain=[make_stage_config(model=model)])


def picture(job_id: str) -> Any:
    """A picture whose model is the first letter of its id."""
    return on_model(job_id, f"model_{job_id[0]}.safetensors")


@pytest.fixture
def make(tmp_path: Path):
    stacks: list[Stack] = []

    def build(behavior, **fields: Any) -> Stack:
        stacks.append(Stack(tmp_path, behavior, up=True, **fields))
        return stacks[-1]

    yield build
    for stack in stacks:
        stack.close()


def test_a_model_that_does_not_load_holds_only_its_own_jobs_in_a_mixed_queue(make) -> None:
    broken = True
    stack = make(lambda job: forge_error() if broken and job.job_id[0] == "a" else DONE)
    names = ["a0", "a1", "a2", "b0", "a3", "b1", "a4"]
    stack.submit(*(picture(name) for name in names), clip("v", "wan"))
    stack.start()
    wait_for(lambda: stack.status("v") is JobStatus.COMPLETED)
    settle(0.1)

    # The third failure went back to its own place; the other model and the clip ran, in order.
    assert stack.calls == ["a0", "a1", "a2", "b0", "b1", "v"]
    assert stack.queued_order() == ["a2", "a3", "a4"]
    shown = brake.engine_hold_info(stack.queue)
    assert shown["model"] == "model_a" and shown["engine"] == "Forge"
    assert shown["reason"].startswith("model_a on Forge: 3 jobs in a row failed")
    assert "You do not have CLIP state dict!" in shown["reason"]
    summary = stack.queue.dispatch_summary()
    assert (summary["held_model"], summary["held_admission"], summary["held_comfy"]) == (3, 3, 0)
    text = format_dispatch_hold(summary)
    assert "3 held because one model keeps failing - model_a on Forge" in text
    assert "Forge keeps failing" not in text
    assert _held(stack.queue, runtime=True, video=True) == "video"  # the phone's Try again line
    assert "model_a on Forge" in idle_reason(SimpleNamespace(job_queue=stack.queue))

    broken = False
    assert stack.coordinator.try_video_backend_again() == TRIED
    wait_for(lambda: stack.status("a4") is JobStatus.COMPLETED)
    assert stack.calls[6:] == ["a2", "a3", "a4"]
    assert stack.coordinator.try_video_backend_again() == NOT_HELD


def test_a_trial_that_fails_the_same_way_holds_the_model_again_though_others_worked(make) -> None:
    stack = make(lambda job: forge_error() if job.job_id[0] == "a" else DONE)
    stack.submit(*(picture(name) for name in ("a0", "a1", "a2", "a3", "b0")))
    stack.start()
    wait_for(lambda: stack.status("b0") is JobStatus.COMPLETED)
    assert stack.coordinator.try_video_backend_again() == TRIED
    wait_for(lambda: len(stack.calls) == 5 and stack.status("a2") is JobStatus.QUEUED)
    settle(0.1)
    assert stack.calls[-1] == "a2" and stack.queued_order() == ["a2", "a3"]
    assert brake.engine_hold_info(stack.queue)["model"] == "model_a"


def test_a_clip_workflow_is_held_alone_and_other_comfyui_work_runs(make) -> None:
    stack = make(lambda job: comfy_error(job) if job.job_id[0] == "w" else DONE)
    stack.submit(*(clip(f"w{n}", "wan") for n in range(4)), clip("n", "wan", "2"), clip("l", "ltx"))
    stack.start()
    wait_for(lambda: stack.status("l") is JobStatus.COMPLETED)
    assert stack.calls == ["w0", "w1", "w2", "n", "l"] and stack.queued_order() == ["w2", "w3"]
    shown = brake.engine_hold_info(stack.queue)
    assert (shown["model"], shown["engine"]) == ("wan", "ComfyUI")


@pytest.mark.parametrize(
    "text",
    [
        "RuntimeError: CUDA error: device-side assert",
        "OutOfMemoryError: CUDA out of memory. Tried to allocate 20.00 MiB",
        "RuntimeError: CUDA out of memory while loading state_dict",
        "SafetensorError: Error while deserializing header: os error 1455",
        "RuntimeError: Error(s) in loading state_dict for ControlNet: size mismatch for x",
        "RuntimeError: something nobody has seen before",
    ],
)
def test_an_engine_fault_or_an_unclear_one_holds_the_whole_engine(make, text: str) -> None:
    stack = make(lambda job: forge_error(text) if job.job_id[0] == "a" else DONE)
    stack.submit(*(picture(name) for name in ("a0", "a1", "a2", "b0")), clip("v", "wan"))
    stack.start()
    wait_for(lambda: stack.status("v") is JobStatus.COMPLETED)
    settle(0.1)
    assert stack.calls == ["a0", "a1", "a2", "v"] and stack.queued_order() == ["a2", "b0"]
    shown = brake.engine_hold_info(stack.queue)
    assert "model" not in shown and shown["reason"].startswith("Forge failed 3 jobs in a row")
    assert "Forge keeps failing" in format_dispatch_hold(stack.queue.dispatch_summary())


def test_a_lost_connection_is_still_an_outage_of_the_whole_engine(make) -> None:
    stack = make(lambda _job: failed(**CONNECTION))
    stack.backend.up = False
    stack.submit(picture("a0"), picture("b0"))
    stack.start()
    wait_for(stack.queue.is_webui_held)
    settle(0.1)
    assert stack.calls == ["a0"] and brake.engine_hold_info(stack.queue) is None
    assert stack.queue.is_job_held("b0")


def test_the_same_error_from_several_models_holds_the_engine(make) -> None:
    stack = make(lambda _job: forge_error())
    stack.submit(*(picture(name) for name in ("a0", "b0", "a1", "c0")))
    stack.start()
    wait_for(stack.queue.is_admission_held)
    settle(0.1)
    assert stack.calls == ["a0", "b0", "a1"] and stack.queued_order() == ["a1", "c0"]
    assert "model" not in brake.engine_hold_info(stack.queue)


def test_a_second_model_failing_like_the_held_one_holds_the_engine_and_loses_no_job(make) -> None:
    stack = make(lambda _job: forge_error())
    stack.submit(*(picture(name) for name in ("a0", "a1", "a2", "b0", "c0")))
    stack.start()
    wait_for(lambda: len(stack.calls) == 4 and stack.status("b0") is JobStatus.QUEUED)
    settle(0.1)
    assert stack.calls == ["a0", "a1", "a2", "b0"]
    assert stack.queued_order() == ["a2", "b0", "c0"]
    reason = brake.engine_hold_info(stack.queue)["reason"]
    assert "Forge failed 3 jobs" in reason and "model_a on Forge" in reason
    summary = stack.queue.dispatch_summary()
    assert (summary["held_admission"], summary["held_model"]) == (3, 0)  # counted once
    stack.behavior = lambda _job: DONE
    assert stack.coordinator.try_video_backend_again() == TRIED  # one press releases both
    wait_for(lambda: stack.status("c0") is JobStatus.COMPLETED)
    assert not stack.queue.is_admission_held()


def test_a_job_that_names_no_model_never_gets_a_model_hold(make) -> None:
    stack = make(lambda job: comfy_error(job))
    stack.submit(*(clip(f"w{n}", "") for n in range(3)), clip("l", "ltx"))
    stack.start()
    wait_for(stack.queue.is_admission_held)
    settle(0.1)
    assert stack.calls == ["w0", "w1", "w2"] and stack.queue.is_job_held("l")


def test_two_held_models_are_both_named_within_the_phone_limit(make) -> None:
    def run(job: Any) -> dict[str, Any]:
        return comfy_error(job) if job.job_id[0] == "w" else forge_error(NO_CLIP + " x" * 60)

    stack = make(run)
    stack.submit(*(picture(f"a{n}") for n in range(3)), *(clip(f"w{n}", "wan") for n in range(3)))
    stack.start()
    wait_for(lambda: len(stack.queue.admission_hold_infos(brake.HOLD_OWNER)) == 2)
    shown = brake.engine_hold_info(stack.queue)
    assert "model_a on Forge" in shown["reason"] and "wan on ComfyUI" in shown["reason"]
    assert len(f"{shown['reason']}. {shown['remedy']}") <= 300


def test_a_restart_keeps_the_jobs_and_their_order_and_starts_without_a_hold(make) -> None:
    """No hold is ever saved, by this version or an older one: a restart releases it, as before."""

    stack = make(lambda job: forge_error() if job.job_id[0] == "a" else DONE)
    stack.submit(*(picture(name) for name in ("a0", "a1", "a2", "a3", "b0")))
    stack.start()
    wait_for(lambda: stack.status("b0") is JobStatus.COMPLETED)
    stack.runner.stop()

    again = make(lambda _job: forge_error(), repository=stack.repository)
    assert again.queued_order() == ["a2", "a3"] and not again.queue.is_admission_held()
    assert job_model(again.queue.get_job("a3")) == ("model:model_a", "model_a")
    again.submit(picture("a4"), picture("a5"), picture("b1"))
    again.behavior = lambda job: forge_error() if job.job_id[0] == "a" else DONE
    again.start()
    wait_for(lambda: again.status("b1") is JobStatus.COMPLETED)
    # The count starts afresh, and the jobs read back from the database are held by their model too.
    assert again.calls == ["a2", "a3", "a4", "b1"] and again.queued_order() == ["a4", "a5"]


def test_the_same_checkpoint_written_two_ways_is_one_model() -> None:
    one = on_model("1", r"SDXL\Some_Model.safetensors [abc123]")
    two = on_model("2", "some_model")
    assert job_model(one)[0] == job_model(two)[0] == "model:some_model"
