"""KLEIN-COMFY-REVIEW-ENGINE: Review, masked edits and the phone's Rework ask the engine the job would really use."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.api import webui_runtime_identity as identity
from src.app import site_phone_preview_host
from src.app.site_media_files import SiteOutputError
from src.controller.masked_edit_service import MaskEditSettings, prepare_mask_edit
from src.controller.outpaint_edit_service import describe_support
from src.controller.review_batch_service import prepare_review_batch
from src.image_backends.comfy_klein_edit import runs_klein_edit
from src.image_backends.comfy_klein_profile import KLEIN_COMFY_EDIT_PROFILE, KLEIN_COMFY_MODEL_NAME
from src.image_backends.operation_compatibility import OperationNotSupportedError
from src.pipeline import image_engine_choice
from src.pipeline.image_engine_choice import (
    PROVEN_ON_COMFYUI,
    PictureWorkEngine,
    picture_work_engine,
)
from src.pipeline.reprocess_builder import ReprocessEffectiveSettingsPreview, ReprocessJobBuilder
from src.queue.backend_dependency import classify_record
from src.review import correction_advice
from src.review.correction_advice import (
    GuidedReprocess,
    ReviewResources,
    detectors_for,
    recommend,
    resolve_target,
    resources_for,
    unavailable_rework,
)
from src.review.findings import Action, Category
from src.review.inspection import inspect_source
from src.review.workflow_adapter import ReviewWorkflowAdapter
from tests.app.test_review_gateway_rework_settings import _compiler, _digest
from tests.review.test_guided_review_400 import finding

SDXL = "someSdxl_v1.safetensors"
KLEIN = KLEIN_COMFY_MODEL_NAME
FORGE_KLEIN = "flux-2-klein-4b-fp8.safetensors"
COMFY = {"image": {"backend_id": "comfyui"}}
WORK = {"img2img": "image to image", "adetailer": "face pass", "upscale": "upscale"}
GUIDED = [
    (Action.REPROCESS, Category.ARTIFACT, "img2img"),
    (Action.FACE, Category.FACE, "adetailer"),
    (Action.HANDS, Category.HANDS, "adetailer"),
]


def why(stage: str) -> str:
    return f"it runs only on ComfyUI, which cannot do this on an existing picture: {WORK[stage]}"


@pytest.fixture(params=["automatic", "webui", "comfyui"])
def setting(request: Any, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.delenv("STABLENEW_WEBUI_RUNTIME_IDENTITY", raising=False)
    values = {"image_backend_default": request.param}
    monkeypatch.setattr(identity, "load_backend_settings", lambda config_manager=None: values)
    return str(request.param)


@pytest.fixture
def picture(tmp_path: Path) -> Path:
    path = tmp_path / "source.png"
    Image.new("RGB", (64, 64), "#223344").save(path)
    return path


def preview_of(
    model: str, stages: list[str], options: dict[str, Any] | None = None
) -> ReprocessEffectiveSettingsPreview:
    return ReprocessJobBuilder().build_effective_settings_preview(
        source_stage="txt2img",
        source_model=model,
        source_vae=None,
        stages=stages,
        fallback_config={},
        metadata_config={"backend_options": options} if options else {},
        prompt="a cat",
        negative_prompt="",
        prompt_mode="append",
        negative_prompt_mode="append",
        prompt_delta="",
        negative_prompt_delta="",
    )


@pytest.mark.parametrize("stage", WORK)
def test_a_comfyui_only_model_is_judged_on_comfyui_whatever_the_setting(
    setting: str, stage: str
) -> None:
    work = picture_work_engine(KLEIN, (stage,))
    assert work.engine == "comfyui"
    assert work.refusal is not None and why(stage) in work.refusal.explain()
    # A caller that has read the engine in Settings gets the same answer.
    assert picture_work_engine(KLEIN, (stage,), configured="forge_webui") == work


@pytest.mark.parametrize("options", [None, COMFY, {"image": {"backend_id": "forge_webui"}}])
@pytest.mark.parametrize("stage", WORK)
def test_sdxl_keeps_forge(setting: str, stage: str, options: dict[str, Any] | None) -> None:
    """Except the face and hand pass on a picture that ComfyUI made (owner, 2026-12-25)."""

    expected = "comfyui" if (stage, options) == ("adetailer", COMFY) else "forge_webui"
    assert picture_work_engine(SDXL, (stage,), options) == PictureWorkEngine(expected)
    assert picture_work_engine(SDXL, (stage,), options, recorded=False).engine == "forge_webui"
    assert {row.stage for row in PROVEN_ON_COMFYUI if row.family == "sdxl"} == {"txt2img"}


@pytest.mark.parametrize(("action", "category"), [(row[0], row[1]) for row in GUIDED[1:]])
def test_a_guided_repair_of_a_comfyui_picture_stays_on_comfyui(
    setting: str, picture: Path, comfy_detectors: None, action: Action, category: Category
) -> None:
    """Judged on the picture's own engine, though the connected WebUI (which lists the detectors) is Forge."""

    baseline = {"model": SDXL, "prompt": "a cat", "config": {"backend_options": COMFY}}
    source = inspect_source(picture, (1, 1)).source
    detectors = ("face_other.pt", "mediapipe_face_full", "face_yolov8n.pt", "hand_yolov8n.pt")
    resources = ReviewResources(frozenset({SDXL}), detectors, "forge_webui", True)
    targets = {name: resolve_target(baseline, {}, name) for name in ("img2img", "adetailer")}
    target = targets["adetailer"]
    assert (target.backend, target.own_engine_pass) == ("comfyui", True)
    assert targets["img2img"].backend == "forge_webui"
    advice, *_others = recommend(finding(source, None, category), targets, resources)
    assert advice.action is action and advice.eligible, advice.reason
    usable = detectors_for(action, resources_for(target, resources))
    assert usable[0] in {"face_yolov8n.pt", "hand_yolov8n.pt"}
    assert not any(name.startswith("mediapipe") for name in usable)

    # A picture without an engine of its own is not taken for one that ComfyUI made.
    unmade = resolve_target({"model": SDXL, "config": {}}, {"backend_options": COMFY}, "adetailer")
    assert (unmade.backend, unmade.own_engine_pass) == ("forge_webui", False)


def test_an_engine_that_can_do_the_work_is_kept(setting: str) -> None:
    a1111 = {"image": {"backend_id": "a1111_webui"}}
    assert picture_work_engine(SDXL, ("upscale",), a1111) == PictureWorkEngine("a1111_webui")


def test_what_comfyui_can_do_on_an_existing_picture_is_not_refused(setting: str) -> None:
    options = {
        "image": {"backend_id": "comfyui", "model_profile": KLEIN_COMFY_EDIT_PROFILE.reference()}
    }
    assert runs_klein_edit(options, ("img2img",))
    assert picture_work_engine(KLEIN, ("img2img",), options) == PictureWorkEngine("comfyui")


@pytest.mark.parametrize("stage", WORK)
def test_readiness_says_why_a_comfyui_only_model_cannot(setting: str, stage: str) -> None:
    adapter = ReviewWorkflowAdapter()
    preview = preview_of(KLEIN, [stage])
    readiness = adapter.assess_readiness(preview)
    assert not readiness.ready
    summary = adapter.format_effective_settings_summary(preview, readiness=readiness)
    assert f"NOT READY - {readiness.explain()}." in summary and why(stage) in summary
    assert "resolved backend" not in summary


@pytest.mark.parametrize("options", [None, COMFY])
@pytest.mark.parametrize("stage", WORK)
def test_sdxl_stays_ready(setting: str, stage: str, options: dict[str, Any] | None) -> None:
    assert ReviewWorkflowAdapter.assess_readiness(preview_of(SDXL, [stage], options)).ready


def test_readiness_uses_the_engine_the_picture_recorded() -> None:
    assert preview_of(SDXL, ["img2img"], COMFY).backend_options == COMFY


@pytest.mark.parametrize(("action", "category", "stage"), GUIDED)
def test_a_guided_correction_gives_the_real_reason(
    setting: str, picture: Path, action: Action, category: Category, stage: str
) -> None:
    baseline = {"model": KLEIN, "prompt": "a cat", "config": {}}
    source = inspect_source(picture, (1, 1)).source
    resources = ReviewResources(
        frozenset({KLEIN}), ("face_yolov8n.pt", "hand_yolov8n.pt"), "comfyui", True
    )
    targets = {name: resolve_target(baseline, {}, name) for name in ("img2img", "adetailer")}
    assert targets[stage].backend == "comfyui"
    # A refusal is followed by the advice to look at the picture instead.
    advice, *_others = recommend(finding(source, None, category), targets, resources)
    assert advice.action is action and not advice.eligible and why(stage) in advice.reason

    detector = "hand_yolov8n.pt" if action is Action.HANDS else "face_yolov8n.pt"
    draft = GuidedReprocess(source, action, category, None, KLEIN, "comfyui", detector, resources)
    preview = prepare_review_batch(
        SimpleNamespace(extract_reprocess_baseline=lambda _path: baseline),
        image_paths=[str(picture)],
        stages=[stage],
        fallback_config={},
        guided=draft,
    )
    assert not preview.jobs and why(stage) in preview.blocked[0].error


def test_a_masked_edit_and_an_outpaint_give_the_real_reason(setting: str, picture: Path) -> None:
    with pytest.raises(OperationNotSupportedError) as refused:
        prepare_mask_edit(
            source_path=str(picture),
            source_sha256=_digest(picture),
            mask_data=b"never read",
            settings=MaskEditSettings("a red scarf"),
            fallback_config={},
            baseline={"model": KLEIN, "config": {}},
        )
    assert why("img2img") in str(refused.value)
    supported, text = describe_support(KLEIN, {})
    assert not supported and why("img2img") in text


def test_the_phone_offers_no_rework_the_compile_refuses(
    setting: str, picture: Path, tmp_path: Path
) -> None:
    baseline = {"model": KLEIN, "prompt": "a cat", "config": {}}
    assert unavailable_rework(baseline) == (
        "flux2_klein",
        ("fix_face", "fix_hands", "fix_both", "aspect_ratio", "prompt_tweak"),
    )
    host = _compiler(tmp_path, baseline)._host
    digest = _digest(picture)
    with pytest.raises(SiteOutputError, match="operation_unsupported"):
        host.compile_gateway_fix(picture, digest, face=True, hands=False)
    with pytest.raises(SiteOutputError, match="operation_unsupported"):
        host.compile_gateway_img2img(picture, digest, prompt_add="at night")


def test_another_checkpoint_still_reworks_the_picture(
    setting: str, picture: Path, tmp_path: Path
) -> None:
    baseline = {"model": KLEIN, "prompt": "a cat", "config": {}}
    host = _compiler(tmp_path, baseline)._host
    compiled = host.compile_gateway_img2img(picture, _digest(picture), model=SDXL)
    (job,) = compiled.records
    assert job.base_model == SDXL
    assert job.backend_options["image"]["backend_id"] == "forge_webui"


def test_forges_klein_picture_is_judged_on_forge(setting: str) -> None:
    """Its files run on both engines; work on an existing picture goes to Forge under every setting."""

    assert picture_work_engine(FORGE_KLEIN, ("img2img",)) == PictureWorkEngine("forge_webui")
    readiness = ReviewWorkflowAdapter.assess_readiness(preview_of(FORGE_KLEIN, ["img2img"]))
    assert "explicitly requested single-reference edit" in readiness.explain()
    assert "runs only on" not in readiness.explain()


FORGE_PICTURE = {"image": {"backend_id": "forge_webui"}}


@pytest.fixture
def comfy_detectors(monkeypatch: pytest.MonkeyPatch) -> None:
    """ComfyUI has both converted detector files and takes the pass."""

    names = ("face_yolov8n.pt", "hand_yolov8n.pt")
    monkeypatch.setattr(correction_advice, "installed_detectors", lambda: names)
    monkeypatch.setattr(image_engine_choice, "_comfy_refusal", lambda record: None)
    monkeypatch.setattr(image_engine_choice, "_detector_refusal", lambda record: None)


@pytest.mark.parametrize(("action", "category"), [(row[0], row[1]) for row in GUIDED[1:]])
def test_a_comfyui_picture_is_repaired_with_forge_off(
    setting: str, picture: Path, comfy_detectors: None, action: Action, category: Category
) -> None:
    baseline = {"model": SDXL, "prompt": "a cat", "config": {"backend_options": COMFY}}
    source = inspect_source(picture, (1, 1)).source
    off = ReviewResources(frozenset({SDXL}), (), "forge_webui", False)
    targets = {name: resolve_target(baseline, {}, name) for name in ("img2img", "adetailer")}
    advice, *_others = recommend(finding(source, None, category), targets, off)
    assert advice.action is action and advice.eligible, advice.reason

    resources = resources_for(targets["adetailer"], off)
    (detector,) = detectors_for(action, resources)
    draft = GuidedReprocess(source, action, category, None, SDXL, "comfyui", detector, resources)
    preview = prepare_review_batch(
        SimpleNamespace(extract_reprocess_baseline=lambda _path: baseline),
        image_paths=[str(picture)],
        stages=["adetailer"],
        fallback_config={},
        guided=draft,
    )
    assert not preview.blocked
    (job,) = preview.jobs
    assert job.backend_options["image"]["backend_id"] == "comfyui"
    # Neither the queue nor the start of the app asks for Forge because of it.
    assert not classify_record(job).held_by_webui_outage

    # Forge's other detectors are not offered for a pass that ComfyUI runs.
    listed = replace(off, detectors=("face_other.pt", "hand_other.pt"), adetailer_available=True)
    assert detectors_for(action, resources_for(targets["adetailer"], listed)) == (detector,)


@pytest.mark.parametrize("category", [Category.FACE, Category.HANDS])
def test_a_forge_picture_still_needs_forge_and_says_so(
    setting: str, picture: Path, comfy_detectors: None, category: Category
) -> None:
    baseline = {"model": SDXL, "config": {"backend_options": FORGE_PICTURE}}
    source = inspect_source(picture, (1, 1)).source
    targets = {name: resolve_target(baseline, {}, name) for name in ("img2img", "adetailer")}
    for verified in (False, True):
        off = ReviewResources(frozenset({SDXL}), (), "forge_webui", verified)
        advice, *_others = recommend(finding(source, None, category), targets, off)
        assert not advice.eligible and "Forge" in advice.reason


def test_a_detector_that_comfyui_lacks_is_not_offered(
    setting: str, picture: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(correction_advice, "installed_detectors", lambda: ("face_yolov8n.pt",))
    baseline = {"model": SDXL, "config": {"backend_options": COMFY}}
    source = inspect_source(picture, (1, 1)).source
    targets = {name: resolve_target(baseline, {}, name) for name in ("img2img", "adetailer")}
    off = ReviewResources(frozenset({SDXL}), (), "forge_webui", False)
    face, *_others = recommend(finding(source, None, Category.FACE), targets, off)
    hands, *_others = recommend(finding(source, None, Category.HANDS), targets, off)
    assert face.eligible and not hands.eligible
    assert "ComfyUI has no detector file" in hands.reason and "Forge" in hands.reason
    # With Forge connected its list counts, because the compile sends such a pass there.
    on = ReviewResources(frozenset({SDXL}), ("hand_other.pt",), "forge_webui", True)
    assert recommend(finding(source, None, Category.HANDS), targets, on)[0].eligible


@pytest.mark.parametrize(("face", "hands"), [(True, False), (False, True), (True, True)])
def test_the_phone_repairs_a_comfyui_picture_with_forge_off(
    setting: str, picture: Path, tmp_path: Path, comfy_detectors: None, face: bool, hands: bool
) -> None:
    digest = _digest(picture)

    def host_for(options: dict[str, Any]) -> Any:
        baseline = {"model": SDXL, "prompt": "a cat", "config": {"backend_options": options}}
        host = _compiler(tmp_path, baseline)._host
        host._app.app_state.adetailer_detectors = []
        return host

    compiled = host_for(COMFY).compile_gateway_fix(picture, digest, face=face, hands=hands)
    (job,) = compiled.records
    assert job.backend_options["image"]["backend_id"] == "comfyui"
    (stage,) = job.stage_chain
    assert (stage.extra["enable_face_pass"], stage.extra["enable_hands_pass"]) == (face, hands)
    with pytest.raises(SiteOutputError, match="adetailer_unavailable"):
        host_for(FORGE_PICTURE).compile_gateway_fix(picture, digest, face=face, hands=hands)


def test_a_waiting_phone_repair_is_tried_when_only_comfyui_has_detectors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    compiler = _compiler(tmp_path)
    host = compiler._host
    host._app.app_state.adetailer_detectors = []
    found: list[str] = []
    monkeypatch.setattr(site_phone_preview_host, "installed_detectors", lambda: tuple(found))
    assert not compiler.ready("fix_face")
    found.append("face_yolov8n.pt")
    assert compiler.ready("fix_face")
