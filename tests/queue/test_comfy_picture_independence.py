"""COMFY-HANDOFF: a ComfyUI (or Diffusers) picture never waits for the WebUI, starts it, or counts as its outage."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

from src.controller.pipeline_controller import PipelineController
from src.controller.pipeline_controller_services.preview_admission import PreviewSupersededError
from src.controller.webui_connection_controller import WebUIConnectionState
from src.controller.webui_start_policy import next_job_needs_webui
from src.gui.app_state_v2 import AppStateV2
from src.image_backends import build_default_image_backend_registry
from src.image_backends.comfy_sdxl_img2img import SDXL_COMFY_CHAINS
from src.image_backends.image_backend_types import RUNTIME_FAMILY_WEBUI
from src.queue.backend_dependency import (
    BackendDependency,
    classify_job,
    classify_record,
    classify_snapshot,
)
from src.queue.dispatch_evidence import assess_dispatch
from src.queue.gpu_loss_assessment import facts_from_failure, needs_host_evidence
from src.queue.job_model import Job, JobStatus
from src.queue.video_backend_failure import VideoBackendFault, comfy_backend_fault, runs_on_comfy
from tests.helpers.njr_factory import make_pipeline_njr, make_queue_job, make_stage_config
from tests.queue.test_webui_outage_containment_171 import (
    CONNECTION,
    Stack,
    comfy,
    failed,
    settle,
    wait_for,
)


def picture(job_id: str, backend_id: str | None = "comfyui", **overrides: Any) -> Job:
    options = {"image": {"backend_id": backend_id}} if backend_id is not None else {}
    return make_queue_job(job_id, backend_options=options, **overrides)


@pytest.fixture
def make_stack(tmp_path: Path):
    stacks: list[Stack] = []

    def factory(*args: Any, **kwargs: Any) -> Stack:
        stacks.append(Stack(tmp_path, *args, **kwargs))
        return stacks[-1]

    yield factory
    for stack in stacks:
        stack.close()


class Handoff:
    """A runtime handoff that records every look at, or start of, the WebUI."""

    def __init__(self) -> None:
        self.touched: list[str] = []

    def __getattr__(self, name: str) -> Any:
        def call(*_args: Any, **_kwargs: Any) -> Any:
            self.touched.append(name)
            raise AssertionError(f"the WebUI handoff was asked: {name}")

        return call


# -- classification --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("backend_id", "expected"),
    [
        ("comfyui", BackendDependency.INDEPENDENT_IMAGE),
        ("diffusers", BackendDependency.INDEPENDENT_IMAGE),
        ("forge_webui", BackendDependency.REQUIRES_WEBUI),
        ("a1111_webui", BackendDependency.REQUIRES_WEBUI),
        ("", BackendDependency.REQUIRES_WEBUI),
        (None, BackendDependency.REQUIRES_WEBUI),
        ("somewhere_else", BackendDependency.UNRESOLVED),
    ],
)
def test_the_frozen_id_decides_for_a_live_and_for_a_persisted_job(backend_id, expected) -> None:
    job = picture("p", backend_id)
    restored = Job(job_id="p", snapshot=job.snapshot)  # no record object: only the saved snapshot
    for each in (job, restored):
        assessment = classify_job(each)
        assert assessment.dependency is expected
        assert assessment.held_by_webui_outage is (
            expected is not BackendDependency.INDEPENDENT_IMAGE
        )
        assert assessment.held_by_gpu_loss and not assessment.gpu_free
    if not backend_id:
        assert classify_job(job).webui_backend_id == "a1111_webui"


def chain(*stages: str) -> list[Any]:
    return [make_stage_config(stage) for stage in stages]


def every_level(job: Job) -> list[Any]:
    """The answer for the record, its saved snapshot, the live job, and a job restored from the snapshot alone."""

    return [
        classify_record(job._normalized_record),
        classify_snapshot(job.snapshot),
        classify_job(job),
        classify_job(Job(job_id=job.job_id, snapshot=job.snapshot)),
    ]


COMFY_CHAINS = [
    ("img2img",),
    ("adetailer",),
    ("txt2img", "img2img"),
    ("txt2img", "adetailer"),
    ("img2img", "adetailer"),
    ("txt2img", "img2img", "adetailer"),
]


@pytest.mark.parametrize("stages", COMFY_CHAINS, ids="+".join)
def test_work_that_runs_only_on_comfyui_needs_no_webui(stages) -> None:
    job = picture("p", stage_chain=chain(*stages))
    for assessment in every_level(job):
        assert assessment.dependency is BackendDependency.INDEPENDENT_IMAGE
        assert assessment.reason == "comfy_image" and not assessment.webui_backend_id
        assert not assessment.held_by_webui_outage and assessment.held_by_gpu_loss
    assert runs_on_comfy(job)


def test_every_sdxl_chain_of_comfyui_is_independent() -> None:
    for stages in SDXL_COMFY_CHAINS:
        assert not classify_job(picture("p", stage_chain=chain(*stages))).held_by_webui_outage


@pytest.mark.parametrize("stages", COMFY_CHAINS, ids="+".join)
@pytest.mark.parametrize("backend_id", ["forge_webui", "a1111_webui", "", None])
def test_the_same_work_for_forge_or_without_an_engine_still_needs_the_webui(
    backend_id, stages
) -> None:
    for assessment in every_level(picture("p", backend_id, stage_chain=chain(*stages))):
        assert assessment.dependency is BackendDependency.REQUIRES_WEBUI
        assert assessment.webui_backend_id == (backend_id or "a1111_webui")


@pytest.mark.parametrize(
    ("backend_id", "stages"),
    [
        ("comfyui", ("upscale",)),
        ("comfyui", ("txt2img", "adetailer", "upscale")),
        ("comfyui", ("img2img", "upscale")),
        ("diffusers", ("img2img",)),
        ("diffusers", ("txt2img", "adetailer")),
    ],
)
def test_one_stage_the_backend_cannot_run_keeps_the_job_held(backend_id, stages) -> None:
    for assessment in every_level(picture("p", backend_id, stage_chain=chain(*stages))):
        assert assessment.dependency is BackendDependency.UNRESOLVED
        assert assessment.held_by_webui_outage


def test_a_stage_that_is_switched_off_does_not_count() -> None:
    stages = [make_stage_config("img2img"), make_stage_config("upscale", enabled=False)]
    for assessment in every_level(picture("p", stage_chain=stages)):
        assert assessment.dependency is BackendDependency.INDEPENDENT_IMAGE


def test_independence_matches_the_registered_backends() -> None:
    registry = build_default_image_backend_registry()
    for backend_id in registry.list_backend_ids():
        capabilities = registry.get(backend_id).capabilities
        stages = chain(*capabilities.stage_types)
        independent = not classify_job(
            picture("p", backend_id, stage_chain=stages)
        ).held_by_webui_outage
        assert independent is (capabilities.runtime_family != RUNTIME_FAMILY_WEBUI), backend_id


# -- a picture is not a clip, but a lost GPU still counts ------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "fault"),
    [
        ("ComfyLaunchFailed", VideoBackendFault.START_FAILED),
        ("EndpointUnavailable", VideoBackendFault.LOST),
    ],
)
def test_a_comfy_backend_fault_under_a_picture_asks_the_gpu_and_the_comfy_hold(name, fault) -> None:
    result = failed(exception_type=name)
    job = picture("p")
    assert runs_on_comfy(job) and comfy_backend_fault(job, result=result) is fault
    assert comfy_backend_fault(picture("f", "forge_webui"), result=result) is None
    facts = facts_from_failure(job, result=result)
    assert facts.gpu_dependent and facts.backend_failed and needs_host_evidence(facts)
    assert facts_from_failure(comfy("v"), result=result).backend_failed
    assert not facts_from_failure(picture("f", "forge_webui"), result=result).backend_failed


def test_webui_shaped_evidence_on_a_comfy_picture_is_not_a_webui_failure() -> None:
    assessment, runs_webui = assess_dispatch(picture("p"), result=failed(**CONNECTION))
    assert not runs_webui and not assessment.suspects_outage and not assessment.safe_to_requeue


# -- the queue -------------------------------------------------------------------------------------------------------


def test_a_comfy_only_queue_runs_from_a_cold_start_without_touching_the_webui(make_stack) -> None:
    stack = make_stack(startup_gate=True)
    handoff = Handoff()
    stack.coordinator.enable_runtime_handoff(handoff)
    stack.submit(picture("c1"), picture("c2"), picture("d1", "diffusers"))
    stack.start()
    wait_for(lambda: len(stack.calls) == 3)
    assert stack.calls == ["c1", "c2", "d1"]
    assert handoff.touched == []


def test_a_failed_comfy_picture_opens_no_webui_outage(make_stack) -> None:
    stack = make_stack(lambda job: failed(**CONNECTION))
    stack.submit(picture("c1"), picture("c2"))
    stack.start()
    wait_for(lambda: len(stack.calls) == 2)
    wait_for(lambda: stack.queue.dispatch_summary()["queued"] == 0)
    settle(0.1)
    assert not stack.queue.is_webui_held()
    assert stack.backend.probes == 0  # not even a look at the WebUI
    assert stack.coordinator.snapshot()["recent_incidents"] == []
    assert stack.statuses() == {"c1": "failed", "c2": "failed"}


def test_a_mixed_queue_runs_the_comfy_pictures_while_the_forge_pictures_wait(make_stack) -> None:
    stack = make_stack(startup_gate=True)
    stack.submit(
        picture("f1", "forge_webui"), picture("c1"), picture("f2", "forge_webui"), picture("c2")
    )
    stack.start()
    wait_for(lambda: len(stack.calls) == 2)
    settle(0.1)
    assert stack.calls == ["c1", "c2"]
    assert stack.queued_order() == ["f1", "f2"]
    assert stack.status("f1") is JobStatus.QUEUED

    stack.backend.up = True
    wait_for(lambda: len(stack.calls) == 4)
    assert stack.calls == ["c1", "c2", "f1", "f2"]


def test_a_gpu_loss_still_holds_a_comfy_picture(make_stack) -> None:
    stack = make_stack()
    stack.submit(picture("c1"))
    stack.queue.quarantine_gpu_dispatch({"incident_id": "gpu-1"})
    assert stack.queue.claim_next_job() is None
    assert stack.queue.is_job_held_by_gpu_loss("c1") and not stack.queue.is_job_held_by_webui("c1")


def test_comfy_work_on_a_picture_runs_during_a_forge_outage_and_asks_nothing_of_it(
    make_stack,
) -> None:
    stack = make_stack(startup_gate=True)
    handoff = Handoff()
    stack.coordinator.enable_runtime_handoff(handoff)
    stack.submit(
        picture("i2i", stage_chain=chain("img2img")),
        picture("face", stage_chain=chain("txt2img", "adetailer")),
    )
    stack.start()
    wait_for(lambda: len(stack.calls) == 2)
    assert stack.calls == ["i2i", "face"]
    assert handoff.touched == []


def test_the_app_starts_without_forge_for_comfy_work_on_a_picture(make_stack) -> None:
    stack = make_stack()
    stack.submit(picture("i2i", stage_chain=chain("img2img")))
    assert not next_job_needs_webui(stack.queue)
    stack.queue.pause()  # no next job is named: every waiting job is asked
    stack.submit(picture("face", stage_chain=chain("txt2img", "adetailer")))
    assert not next_job_needs_webui(stack.queue)
    stack.submit(picture("up", stage_chain=chain("img2img", "upscale")))
    assert next_job_needs_webui(stack.queue)


# -- the Run button --------------------------------------------------------------------------------------------------


def controller_with(*backend_ids: str, preview: bool = True) -> tuple[PipelineController, Any]:
    records = [
        make_pipeline_njr(job_id=f"j{i}", backend_options={"image": {"backend_id": backend_id}})
        for i, backend_id in enumerate(backend_ids)
    ]
    controller = PipelineController()
    controller._app_state = AppStateV2()
    if preview:
        controller._app_state.set_preview_jobs(records)
    controller._webui_connection = Mock()
    controller._webui_connection.ensure_connected.return_value = WebUIConnectionState.ERROR
    controller.get_preview_jobs = Mock(return_value=records)
    controller.submit_preview_jobs_to_queue = Mock(return_value=len(records))
    return controller, records


@pytest.mark.parametrize("entry", ["start_pipeline", "start_pipeline_v2"])
def test_a_comfy_only_run_is_submitted_with_the_webui_down(entry) -> None:
    controller, records = controller_with("comfyui", "comfyui")
    assert getattr(controller, entry)() is True
    controller._webui_connection.ensure_connected.assert_not_called()
    assert controller.submit_preview_jobs_to_queue.call_args.kwargs["records"] == records
    controller.get_preview_jobs.assert_not_called()


def test_without_a_preview_the_draft_is_compiled_once_and_those_records_are_submitted() -> None:
    controller, records = controller_with("comfyui", preview=False)
    assert controller.start_pipeline() is True
    controller.get_preview_jobs.assert_called_once()
    controller._webui_connection.ensure_connected.assert_not_called()
    assert controller.submit_preview_jobs_to_queue.call_args.kwargs["records"] == records


@pytest.mark.parametrize("ids", [(), ("forge_webui",), ("forge_webui", "unknown"), ("unknown",)])
def test_any_other_run_still_waits_for_the_webui(ids) -> None:
    controller, _ = controller_with(*ids)
    assert controller.ensure_run_submission_ready() is False
    controller._webui_connection.ensure_connected.assert_called_once_with(autostart=True)
    assert controller.start_pipeline() is False
    controller.submit_preview_jobs_to_queue.assert_not_called()


@pytest.mark.parametrize("entry", ["start_pipeline", "start_pipeline_v2"])
def test_a_mixed_run_is_queued_whole_with_the_webui_down(entry) -> None:
    controller, records = controller_with("forge_webui", "comfyui", "forge_webui")
    assert getattr(controller, entry)() is True
    controller._webui_connection.ensure_connected.assert_not_called()
    assert controller.submit_preview_jobs_to_queue.call_args.kwargs["records"] == records


def test_a_draft_changed_during_the_compile_is_reported_and_not_submitted() -> None:
    controller, records = controller_with("comfyui", preview=False)

    def compile_while_the_draft_changes() -> list[Any]:
        controller._app_state.invalidate_preview()
        return records

    controller.get_preview_jobs.side_effect = compile_while_the_draft_changes
    errors: list[Exception] = []
    assert controller.start_pipeline(on_error=errors.append) is False
    assert isinstance(errors[0], PreviewSupersededError)
    controller.submit_preview_jobs_to_queue.assert_not_called()
    controller._webui_connection.ensure_connected.assert_not_called()
