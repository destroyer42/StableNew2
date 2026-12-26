"""The face and hands pass of a few-step checkpoint follows the base picture (2026-12-22, SDXL Turbo batch)."""

from __future__ import annotations

import json
from copy import deepcopy

import pytest

from src.image_backends.sdxl_turbo_recipe import SDXL_TURBO_SETTINGS
from src.pipeline.adetailer_checkpoint import CHECKPOINT_SELECTION_KEY, ADetailerCheckpointSelection
from src.pipeline.eye_repair import eye_arguments
from src.pipeline.few_step_face_pass import (
    FOLLOW_METADATA_KEY,
    few_step_base,
    follow_few_step_base,
)
from src.pipeline.job_builder_v2 import JobBuilderV2
from src.pipeline.sampling_lock import LOCK_METADATA_KEY

TURBO = "sd_xl_turbo_1.0_fp16.safetensors"
SDXL = "juggernautXL.safetensors"
ZIMAGE = "zImageTurbo_finetune.safetensors"
#: What the batch of 21 December sent for the face pass.
FACE = {"adetailer_steps": 20, "adetailer_cfg": 5.5, "adetailer_sampler": "DPM++ 2M"}
RECIPE = {
    key: SDXL_TURBO_SETTINGS[key] for key in ("sampler_name", "scheduler", "steps", "cfg_scale")
}
ORDINARY = {"sampler_name": "DPM++ 2M", "scheduler": "Karras", "steps": 30, "cfg_scale": 7.0}


@pytest.fixture(autouse=True)
def _forge(monkeypatch):
    monkeypatch.setattr(
        "src.image_backends.image_backend_types.configured_image_backend_id", lambda: "forge_webui"
    )


def _config(model, sampling, adetailer):
    return {
        "model": model,
        "prompt": "a ceramic teapot",
        "negative_prompt": "blurry",
        "seed": 5,
        "width": 512,
        "height": 512,
        **sampling,
        "sampler": sampling["sampler_name"],
        "txt2img": {"model": model, "width": 512, "height": 512, **sampling},
        "pipeline": {"adetailer_enabled": True},
        "adetailer": {
            "enabled": True,
            "face_mode": "single",
            "adetailer_denoise": 0.35,
            **adetailer,
        },
    }


def _build(model, sampling, adetailer):
    source = _config(model, sampling, adetailer)
    before = deepcopy(source)
    record = JobBuilderV2().build_jobs(base_config=source)[0]
    assert source == before  # the operator's settings are never rewritten
    stages = {stage.stage_type: stage for stage in record.stage_chain}
    return record, stages


def test_the_turbo_recipe_counts_as_few_step_and_an_ordinary_one_does_not():
    stage = {"stage_type": "txt2img", "enabled": True}
    assert few_step_base([{**stage, **RECIPE}]) == {
        "steps": 4,
        "cfg_scale": 1.0,
        "sampler_name": "Euler a",
    }
    assert few_step_base([{**stage, **ORDINARY}]) is None
    assert few_step_base([{**stage, **ORDINARY, "steps": 8}]) is None  # few steps at a full CFG
    assert few_step_base([{**stage, **RECIPE, "enabled": False}]) is None


def test_a_turbo_batch_job_gets_the_recipe_in_both_passes():
    record, stages = _build(TURBO, RECIPE, FACE)
    base, adetailer = stages["txt2img"], stages["adetailer"]
    assert (base.steps, base.cfg_scale, base.sampler_name) == (4, 1.0, "Euler a")
    extra = dict(adetailer.extra)
    for prefix in ("adetailer", "adetailer_hands"):
        assert (extra[f"{prefix}_steps"], extra[f"{prefix}_cfg"]) == (4, 1.0), prefix
        assert extra[f"{prefix}_sampler"] == "Euler a", prefix
    assert extra["adetailer_denoise"] == 0.35  # strength stays the operator's
    assert (adetailer.steps, adetailer.cfg_scale) == (4, 1.0)
    section = record.config["adetailer"]
    assert (section["adetailer_steps"], section["adetailer_cfg"]) == (4, 1.0)

    evidence = record.extra_metadata[FOLLOW_METADATA_KEY]
    changed = {item["setting"]: (item["from"], item["to"]) for item in evidence["overridden"]}
    assert changed["steps"] == (20, 4) and changed["cfg_scale"] == (5.5, 1.0)
    assert changed["hands_steps"] == (12, 4) and changed["hands_cfg_scale"] == (5.0, 1.0)
    assert LOCK_METADATA_KEY not in record.extra_metadata
    assert "teapot" not in json.dumps(evidence) and "blurry" not in json.dumps(evidence)


def test_an_ordinary_sdxl_job_is_untouched():
    record, stages = _build(SDXL, ORDINARY, FACE)
    extra = dict(stages["adetailer"].extra)
    assert (extra["adetailer_steps"], extra["adetailer_cfg"]) == (20, 5.5)
    assert FOLLOW_METADATA_KEY not in record.extra_metadata


def test_a_pass_on_another_checkpoint_keeps_its_own_settings():
    other = {CHECKPOINT_SELECTION_KEY: ADetailerCheckpointSelection("explicit", SDXL).to_dict()}
    record, stages = _build(TURBO, RECIPE, {**FACE, **other})
    extra = dict(stages["adetailer"].extra)
    assert (extra["adetailer_steps"], extra["adetailer_cfg"]) == (20, 5.5)
    assert FOLLOW_METADATA_KEY not in record.extra_metadata


def test_a_pass_that_already_asks_for_no_more_is_left_alone():
    low = {"adetailer_steps": 3, "adetailer_cfg": 1.0, "adetailer_sampler": "LCM"}
    hands = {"adetailer_hands_steps": 4, "adetailer_hands_cfg": 1.0}
    record, stages = _build(TURBO, RECIPE, {**low, **hands})
    extra = dict(stages["adetailer"].extra)
    assert (extra["adetailer_steps"], extra["adetailer_sampler"]) == (3, "LCM")
    assert FOLLOW_METADATA_KEY not in record.extra_metadata


def test_a_locked_family_is_left_to_its_lock():
    record, stages = _build(ZIMAGE, ORDINARY, FACE)
    assert LOCK_METADATA_KEY in record.extra_metadata
    assert FOLLOW_METADATA_KEY not in record.extra_metadata
    assert dict(stages["adetailer"].extra)["adetailer_steps"] == 9


def test_no_face_pass_means_nothing_to_do():
    stage = {"stage_type": "txt2img", "enabled": True, "model": TURBO, **RECIPE}
    assert follow_few_step_base({"model": TURBO}, [stage]) is None


def test_the_eye_repair_follows_too_but_only_while_it_is_on():
    _, stages = _build(TURBO, RECIPE, {**FACE, "enable_eye_pass": True})
    eyes = eye_arguments(stages["adetailer"].extra)
    assert (eyes["ad_steps"], eyes["ad_cfg_scale"], eyes["ad_sampler"]) == (4, 1.0, "Euler a")
    _, stages = _build(TURBO, RECIPE, FACE)
    assert not [key for key in stages["adetailer"].extra if key.startswith("adetailer_eyes_")]
    _, stages = _build(SDXL, ORDINARY, {**FACE, "enable_eye_pass": True})
    assert eye_arguments(stages["adetailer"].extra)["ad_steps"] == 14
