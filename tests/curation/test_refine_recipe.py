"""REFINE-RECIPE: staged-curation Refine starts from the picture's recorded img2img settings.

The picture's own recipe (``inherit_recorded_img2img``, the helper Review's re-work uses) sits above the desktop
Pipeline card; the operator's confirmed Apply-to-Derived-Job choices sit above both; and the Preview is built by the
same builder as the submitted job.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from PIL import Image

from src.gui.app_state_v2 import AppStateV2
from src.gui.controllers.learning_controller import LearningController
from src.gui.learning_state import LearningState
from src.learning.discovered_review_models import (
    DiscoveredReviewExperiment,
    DiscoveredReviewItem,
)
from src.learning.discovered_review_store import DiscoveredReviewStore
from src.utils.image_metadata import ReadPayloadResult

RECORDED = {
    "steps": 28,
    "cfg_scale": 5.5,
    "sampler_name": "Euler a",
    "scheduler": "Karras",
}
DESKTOP = {
    "img2img": {
        "steps": 12,
        "cfg_scale": 9.0,
        "sampler_name": "DPM++ 2M",
        "scheduler": "Normal",
        "denoising_strength": 0.4,
        "width": 1024,
        "height": 1024,
    },
    "pipeline": {"batch_size": 1},
}


def _controller(tmp_path, *, generation: dict | None = None, size=(832, 1216)):
    pipeline_controller = MagicMock()
    pipeline_controller._job_service = MagicMock()
    pipeline_controller._config_manager = None
    pipeline_controller._app_state = AppStateV2()
    ctrl = LearningController(
        learning_state=LearningState(), pipeline_controller=pipeline_controller
    )
    ctrl._discovered_review_store = DiscoveredReviewStore(tmp_path / "discovered")
    ctrl._get_baseline_config = lambda: {  # type: ignore[method-assign]
        key: dict(value) for key, value in DESKTOP.items()
    }
    image_path = tmp_path / "pick.png"
    Image.new("RGB", size, "white").save(image_path)
    ctrl._discovered_review_store.save_group(
        DiscoveredReviewExperiment(
            group_id="disc-refine",
            display_name="Refine Group",
            stage="txt2img",
            prompt_hash="hash-1",
            items=[
                DiscoveredReviewItem(
                    item_id="cand-1",
                    artifact_path=str(image_path),
                    stage="txt2img",
                    model="juggernautXL",
                    positive_prompt="prompt text",
                    negative_prompt="negative text",
                )
            ],
            varying_fields=["cfg_scale"],
        )
    )
    ctrl.record_staged_curation_selection("disc-refine", "cand-1", "advanced_to_refine")
    payload: dict = {}
    if generation is not None:
        payload = {"stage_manifest": {"stage": "txt2img", "config": dict(generation)}}
    return ctrl, payload


def _patched(payload: dict):
    result = ReadPayloadResult(payload=payload, status="ok" if payload else "missing")
    return (
        patch(
            "src.gui.controllers.learning_controller.extract_embedded_metadata", return_value=result
        ),
        patch(
            "src.gui.controllers.learning_controller.resolve_prompt_fields",
            return_value=("prompt text", "negative text"),
        ),
        patch(
            "src.gui.controllers.learning_controller.resolve_model_vae_fields",
            return_value=("juggernautXL", "Automatic"),
        ),
        patch(
            "src.gui.controllers.learning_controller.ConfigManager.get_setting",
            return_value="output",
        ),
    )


def _plan(ctrl, payload, **kwargs):
    a, b, c, d = _patched(payload)
    with a, b, c, d:
        return ctrl.build_staged_curation_advancement_plan("disc-refine", "refine", **kwargs)


def _stage(plan):
    return plan.jobs[0].stage_chain[0]


def test_refine_uses_the_pictures_recorded_settings_over_the_desktop_card(tmp_path) -> None:
    ctrl, payload = _controller(tmp_path, generation=RECORDED)

    stage = _stage(_plan(ctrl, payload))

    assert stage.stage_type == "img2img"
    assert (stage.steps, stage.cfg_scale) == (28, 5.5)
    assert (stage.sampler_name, stage.scheduler) == ("Euler a", "Karras")
    assert stage.denoising_strength == 0.4  # denoise is the refine pass's own, never inherited
    assert (stage.extra["width"], stage.extra["height"]) == (832, 1216)  # the picture's pixels


def test_refine_dialog_choice_wins_over_the_recorded_settings(tmp_path) -> None:
    ctrl, payload = _controller(tmp_path, generation=RECORDED)
    patch_ = {
        "target_stage": "img2img",
        "stage_patch": {"steps": 40, "denoising_strength": 0.3, "sampler_name": "DDIM"},
    }

    stage = _stage(_plan(ctrl, payload, recommendation_patch=patch_))

    assert (stage.steps, stage.denoising_strength, stage.sampler_name) == (40, 0.3, "DDIM")
    assert (stage.cfg_scale, stage.scheduler) == (
        5.5,
        "Karras",
    )  # not chosen in the dialog: still the picture's


def test_refine_with_no_recorded_values_keeps_todays_desktop_behaviour(tmp_path) -> None:
    ctrl, payload = _controller(tmp_path, generation=None)

    stage = _stage(_plan(ctrl, payload))

    assert (stage.steps, stage.cfg_scale) == (12, 9.0)
    assert (stage.sampler_name, stage.scheduler) == ("DPM++ 2M", "Normal")
    assert (stage.extra["width"], stage.extra["height"]) == (1024, 1024)


def test_refine_preview_is_built_by_the_same_builder_as_the_submitted_job(tmp_path) -> None:
    ctrl, payload = _controller(tmp_path, generation=RECORDED)
    patch_ = {"target_stage": "img2img", "stage_patch": {"steps": 40}}

    a, b, c, d = _patched(payload)
    with a, b, c, d:
        plan = ctrl.build_staged_curation_advancement_plan(
            "disc-refine", "refine", recommendation_patch=patch_
        )
        preview = ctrl.preview_staged_curation_advancement(
            "disc-refine", "cand-1", "refine", recommendation_patch=patch_
        )

    stage, shown = _stage(plan), preview.stage_settings[0]
    assert (shown.steps, shown.cfg_scale, shown.sampler, shown.scheduler, shown.denoise) == (
        stage.steps,
        stage.cfg_scale,
        stage.sampler_name,
        stage.scheduler,
        stage.denoising_strength,
    )
    assert shown.steps == 40 and shown.sampler == "Euler a"


def test_non_refine_stage_patch_still_lands_in_the_stage_block(tmp_path) -> None:
    from src.curation.curation_workflow_builder import CurationWorkflowBuilder
    from tests.curation.test_curation_workflow_builder import (
        _make_source_selection,
        _make_workflow,
    )

    plan = CurationWorkflowBuilder().build_derived_stage_plan(
        workflow=_make_workflow(),
        target_stage="face_triage",
        selections=[_make_source_selection(tmp_path, decision="advanced_to_face_triage")],
        fallback_config={"adetailer": {"adetailer_steps": 3}},
        stage_patch={"steps": 9},
    )

    assert plan.jobs[0].config["adetailer"]["steps"] == 9
