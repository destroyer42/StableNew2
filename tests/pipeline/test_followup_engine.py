"""COMFY-FOLLOWUP-ENGINE: work on a ComfyUI picture is compiled for an engine that can run it, and says why."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.api import webui_runtime_identity as identity
from src.app.site_phone_admission import phone_records
from src.controller.review_batch_service import prepare_review_batch
from src.image_backends.comfy_qwen_image_profile import QWEN_IMAGE_21_PROFILE_V1
from src.image_backends.operation_compatibility import OperationNotSupportedError
from src.pipeline import image_engine_choice
from src.pipeline.image_engine_choice import ENGINE_CHOICE_KEY
from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.pipeline.njr_compiler import NjrDerivation, derive_njr
from src.pipeline.replay_njr_compiler import ReplayIntent, compile_replay_intent
from src.pipeline.reprocess_builder import ReprocessJobBuilder, ReprocessSourceItem
from tests.app.test_review_gateway_rework_settings import _compiler, _digest

MODEL = "someSdxl_v1.safetensors"
COMFY = {"image": {"backend_id": "comfyui"}}
WORK = {"upscale": "upscale", "adetailer": "face pass", "img2img": "image to image"}


@pytest.fixture(params=["webui", "comfyui", "automatic"])
def settings(request: Any, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    monkeypatch.delenv("STABLENEW_WEBUI_RUNTIME_IDENTITY", raising=False)
    values = {"image_backend_default": request.param}
    monkeypatch.setattr(identity, "load_backend_settings", lambda config_manager=None: values)
    return values


@pytest.fixture
def picture(tmp_path: Any) -> Any:
    path = tmp_path / "source.png"
    Image.new("RGB", (64, 64)).save(path)
    return path


def engine(record: NormalizedJobRecord) -> str:
    return str(record.workload.backend_options["image"]["backend_id"])


def assert_moved_to_forge(record: NormalizedJobRecord, stage: str) -> None:
    assert engine(record) == "forge_webui"
    choice = record.provenance.metadata[ENGINE_CHOICE_KEY]
    assert choice["engine"] == "forge_webui"
    if (
        stage == "adetailer"
    ):  # ComfyUI can do this one, but not with this checkpoint, which is not on disk
        assert choice["reason"].startswith("Forge, because ComfyUI cannot take this pass: ")
        return
    assert choice["reason"] == (
        f"Forge, because ComfyUI cannot do this on an existing picture: {WORK[stage]}."
    )


def review(picture: Any, stage: str, model: str = MODEL, **request: Any) -> Any:
    baseline = {"model": model, "prompt": "a cat", "config": {"backend_options": COMFY}}
    return prepare_review_batch(
        SimpleNamespace(extract_reprocess_baseline=lambda _path: baseline),
        image_paths=[str(picture)],
        stages=[stage],
        fallback_config={},
        **request,
    )


@pytest.mark.parametrize("stage", WORK)
def test_pc_reprocess_moves_to_forge(settings: dict, picture: Any, stage: str) -> None:
    item = ReprocessSourceItem(str(picture), model=MODEL, config={"backend_options": COMFY})
    (job,) = ReprocessJobBuilder().build_grouped_reprocess_jobs(items=[item], stages=[stage]).jobs
    assert_moved_to_forge(job, stage)


@pytest.mark.parametrize("stage", WORK)
def test_pc_history_picture_moves_to_forge(settings: dict, picture: Any, stage: str) -> None:
    """History opens the picture in Review with its own lineage; Review compiles it."""

    lineage = {str(picture): {"source_job_id": "comfy-parent"}}
    preview = review(picture, stage, source_metadata_by_image=lineage)
    assert not preview.blocked
    assert_moved_to_forge(preview.jobs[0], stage)


def test_phone_face_pass_moves_to_forge(settings: dict, picture: Any, tmp_path: Any) -> None:
    baseline = {"model": MODEL, "prompt": "a cat", "config": {"backend_options": COMFY}}
    host = _compiler(tmp_path, baseline)._host
    compiled = host.compile_gateway_fix(picture, _digest(picture), face=True, hands=False)
    (job,) = phone_records("owner", "receipt", "image", compiled.records)
    assert_moved_to_forge(job, "adetailer")


@pytest.fixture
def comfy_takes_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """ComfyUI's own checks pass: the checkpoint is a readable SDXL file and the detector files are there."""

    monkeypatch.setattr(image_engine_choice, "_comfy_refusal", lambda record: None)
    monkeypatch.setattr(image_engine_choice, "_detector_refusal", lambda record: None)


def test_the_repair_of_a_comfyui_picture_stays_on_comfyui(
    settings: dict, picture: Any, tmp_path: Any, comfy_takes_it: None
) -> None:
    """Whatever Settings say: from the PC's reprocess, from Review and from the phone."""

    item = ReprocessSourceItem(str(picture), model=MODEL, config={"backend_options": COMFY})
    built = ReprocessJobBuilder().build_grouped_reprocess_jobs(items=[item], stages=["adetailer"])
    reviewed = review(picture, "adetailer")
    assert not reviewed.blocked
    baseline = {"model": MODEL, "prompt": "a cat", "config": {"backend_options": COMFY}}
    host = _compiler(tmp_path, baseline)._host
    phone = host.compile_gateway_fix(picture, _digest(picture), face=True, hands=False)
    for job in (built.jobs[0], reviewed.jobs[0], phone.records[0]):
        assert engine(job) == "comfyui"
        assert ENGINE_CHOICE_KEY not in job.provenance.metadata


@pytest.mark.parametrize("options", [None, {"image": {"backend_id": "forge_webui"}}])
def test_the_repair_of_any_other_picture_stays_on_forge(
    settings: dict, picture: Any, comfy_takes_it: None, options: dict[str, Any] | None
) -> None:
    config = {"backend_options": options} if options else {}
    item = ReprocessSourceItem(str(picture), model=MODEL, config=config)
    built = ReprocessJobBuilder().build_grouped_reprocess_jobs(items=[item], stages=["adetailer"])
    assert engine(built.jobs[0]) == "forge_webui"


def test_a_repair_after_picture_to_picture_still_goes_to_forge(
    settings: dict, picture: Any, comfy_takes_it: None
) -> None:
    item = ReprocessSourceItem(str(picture), model=MODEL, config={"backend_options": COMFY})
    built = ReprocessJobBuilder().build_grouped_reprocess_jobs(
        items=[item], stages=["img2img", "adetailer"]
    )
    assert engine(built.jobs[0]) == "forge_webui"


@pytest.mark.parametrize("check", ["_comfy_refusal", "_detector_refusal"])
def test_a_repair_comfyui_refuses_goes_to_forge_and_says_why(
    settings: dict,
    picture: Any,
    comfy_takes_it: None,
    monkeypatch: pytest.MonkeyPatch,
    check: str,
) -> None:
    monkeypatch.setattr(image_engine_choice, check, lambda record: "the detector file is missing.")
    item = ReprocessSourceItem(str(picture), model=MODEL, config={"backend_options": COMFY})
    built = ReprocessJobBuilder().build_grouped_reprocess_jobs(items=[item], stages=["adetailer"])
    assert engine(built.jobs[0]) == "forge_webui"
    assert built.jobs[0].provenance.metadata[ENGINE_CHOICE_KEY]["reason"] == (
        "Forge, because ComfyUI cannot take this pass: the detector file is missing."
    )


def test_an_unnamed_engine_under_the_comfyui_setting_moves_too(
    monkeypatch: pytest.MonkeyPatch, picture: Any
) -> None:
    values = {"image_backend_default": "comfyui"}
    monkeypatch.delenv("STABLENEW_WEBUI_RUNTIME_IDENTITY", raising=False)
    monkeypatch.setattr(identity, "load_backend_settings", lambda config_manager=None: values)
    job = ReprocessJobBuilder().build_reprocess_job([picture], ["upscale"], config={"model": MODEL})
    assert_moved_to_forge(job, "upscale")


def test_an_engine_that_can_do_it_is_kept_and_nothing_is_recorded(picture: Any) -> None:
    forge = {"image": {"backend_id": "forge_webui"}}
    item = ReprocessSourceItem(str(picture), model=MODEL, config={"backend_options": forge})
    (job,) = (
        ReprocessJobBuilder().build_grouped_reprocess_jobs(items=[item], stages=["upscale"]).jobs
    )
    assert engine(job) == "forge_webui" and ENGINE_CHOICE_KEY not in job.provenance.metadata


def test_an_engine_named_for_the_new_job_is_refused_not_replaced(
    settings: dict, picture: Any
) -> None:
    with pytest.raises(OperationNotSupportedError, match="ComfyUI was chosen for this job"):
        ReprocessJobBuilder().build_reprocess_job(
            [picture], ["upscale"], config={"model": MODEL, "backend_options": COMFY}
        )
    preview = review(picture, "upscale", config_overrides={"backend_options": COMFY})
    assert not preview.jobs and "ComfyUI was chosen for this job" in preview.blocked[0].error


def test_a_model_that_runs_only_on_comfyui_is_refused_in_plain_words(
    settings: dict, picture: Any
) -> None:
    preview = review(picture, "upscale", model=QWEN_IMAGE_21_PROFILE_V1.model_name)
    assert not preview.jobs and preview.blocked[0].assessment is not None
    assert (
        "it runs only on ComfyUI, which cannot do this on an existing picture: upscale. "
        "Nothing was queued"
    ) in preview.blocked[0].error


def test_a_replay_or_new_identity_keeps_the_recorded_engine(settings: dict, picture: Any) -> None:
    job = ReprocessJobBuilder().build_reprocess_job([picture], ["upscale"], config={"model": MODEL})
    recorded = replace(job, workload=replace(job.workload, backend_options=COMFY))  # an older job
    assert engine(derive_njr(recorded, NjrDerivation(job_id="retry"))) == "comfyui"
    assert engine(compile_replay_intent(ReplayIntent(recorded))) == "comfyui"
    fresh = derive_njr(recorded, NjrDerivation(job_id="new", fresh=True))
    assert engine(fresh) == "forge_webui" and ENGINE_CHOICE_KEY in fresh.provenance.metadata
