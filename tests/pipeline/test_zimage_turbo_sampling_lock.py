"""The Z-Image Turbo sampling lock (owner rule, 2026-11-29): every fresh compile gets it; stored jobs do not change."""

from __future__ import annotations

import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

from src.image_backends.forge_zimage_profile import (
    ZIMAGE_PROFILE_V1,
    ZIMAGE_TURBO_LOCK,
    turbo_lock_for,
)
from src.pipeline.adetailer_checkpoint import CHECKPOINT_SELECTION_KEY, ADetailerCheckpointSelection
from src.pipeline.cli_njr_builder import build_cli_njr
from src.pipeline.history_variation_compiler import HistoryVariationDraft, compile_history_variation
from src.pipeline.job_builder_v2 import JobBuilderV2
from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.pipeline.replay_njr_compiler import ReplayIntent, compile_replay_intent
from src.pipeline.reprocess_builder import ReprocessJobBuilder
from src.pipeline.sampling_lock import LOCK_METADATA_KEY, lock_manifest_block, lock_summary

TURBO = "zImageTurbo_finetune.safetensors"  # a Turbo checkpoint without an exact profile
EXACT = ZIMAGE_PROFILE_V1.transformer.filename
SDXL = "juggernautXL.safetensors"
#: The wrong recipe a pipeline or preset passed through in 39 of 300 jobs.
WRONG = {
    "cfg_scale": 7.0,
    "steps": 30,
    "sampler_name": "DPM++ 2M",
    "sampler": "DPM++ 2M",
    "scheduler": "Karras",
}
LOCKED = (9, 1.0, "Euler", "Beta")


@pytest.fixture(autouse=True)
def _forge(monkeypatch):
    monkeypatch.setattr(
        "src.image_backends.image_backend_types.configured_image_backend_id", lambda: "forge_webui"
    )


def _sampling(record):
    return record.steps, record.cfg_scale, record.sampler_name, record.scheduler


def _config(model, **more):
    return {
        "model": model,
        "prompt": "a ceramic teapot",
        "negative_prompt": "blurry",
        "seed": 5,
        "width": 1024,
        "height": 1024,
        **WRONG,
        "txt2img": {
            "model": model,
            "negative_prompt": "blurry",
            "width": 1024,
            "height": 1024,
            **WRONG,
        },
        **more,
    }


def _overridden(record):
    return {
        (item["stage"], item["setting"]): item["from"]
        for item in record.extra_metadata[LOCK_METADATA_KEY]["overridden"]
    }


def test_the_lock_is_data_in_the_profile_and_matches_both_local_checkpoints():
    assert ZIMAGE_TURBO_LOCK.values == {
        "sampler_name": "Euler",
        "scheduler": "Beta",
        "steps": 9,
        "cfg_scale": 1.0,
    }
    assert ZIMAGE_TURBO_LOCK.sources
    for name in (TURBO, EXACT, "Z-Image-Turbo-bf16.safetensors", f"sub\\{TURBO} [0123456789]"):
        assert turbo_lock_for(name) is ZIMAGE_TURBO_LOCK, name
    for name in (SDXL, "z_image_base.safetensors", "sdxl_turbo.safetensors", "", None):
        assert turbo_lock_for(name) is None, name


@pytest.mark.parametrize("model", [TURBO, EXACT])
@pytest.mark.parametrize("route", ["pipeline", "cli"])
def test_pipeline_settings_and_presets_cannot_override_the_lock(model, route):
    source = _config(model)
    before = deepcopy(source)
    if route == "pipeline":
        record = JobBuilderV2().build_jobs(base_config=source)[0]
    else:
        record = build_cli_njr(prompt="a ceramic teapot", config=source, batch_size=1)

    assert source == before  # the operator's settings are never rewritten
    assert _sampling(record) == LOCKED
    assert record.negative_prompt == ""
    assert record.config["pipeline"]["apply_global_negative_txt2img"] is False
    evidence = record.extra_metadata[LOCK_METADATA_KEY]
    assert evidence["note"] == "locked by the Z-Image Turbo profile"
    assert evidence["negative_prompt_dropped"] is True
    assert _overridden(record) == {
        ("txt2img", "sampler_name"): "DPM++ 2M",
        ("txt2img", "scheduler"): "Karras",
        ("txt2img", "steps"): 30,
        ("txt2img", "cfg_scale"): 7.0,
    }
    assert "blurry" not in json.dumps(evidence)  # setting values only, never prompt text


@pytest.mark.parametrize("route", ["pipeline", "cli"])
def test_an_enabled_global_negative_is_not_sent_and_never_refuses(route):
    source = _config(
        EXACT,
        global_negative_prompt="distorted",
        global_prompt_policy_source="frozen_njr",
        pipeline={"apply_global_negative_txt2img": True},
    )
    record = (
        JobBuilderV2().build_jobs(base_config=source)[0]
        if route == "pipeline"
        else build_cli_njr(prompt="a ceramic teapot", config=source, batch_size=1)
    )
    assert record.config["pipeline"]["apply_global_negative_txt2img"] is False
    assert record.extra_metadata[LOCK_METADATA_KEY]["negative_prompt_dropped"] is True


def test_size_seed_and_prompt_are_not_locked():
    record = JobBuilderV2().build_jobs(
        base_config=_config(
            TURBO, width=832, height=1216, seed=77, txt2img={"model": TURBO, "width": 832}
        )
    )[0]
    assert (record.config["width"], record.config["height"], record.config["seed"]) == (
        832,
        1216,
        77,
    )
    assert record.config["prompt"] == "a ceramic teapot"


def test_another_checkpoint_is_untouched():
    record = JobBuilderV2().build_jobs(base_config=_config(SDXL))[0]
    assert (record.steps, record.cfg_scale, record.sampler_name) == (30, 7.0, "DPM++ 2M")
    assert LOCK_METADATA_KEY not in record.extra_metadata


def _reprocess(tmp_path, stages, model, config):
    image = tmp_path / "in.png"
    image.write_bytes(b"x")
    return ReprocessJobBuilder().build_reprocess_job(
        input_image_paths=[image],
        stages=stages,
        config=config,
        prompt="a ceramic teapot",
        negative_prompt="blurry",
        model=model,
    )


def _explicit(model):
    """ADetailer's own checkpoint choice, as the card records it."""

    return {CHECKPOINT_SELECTION_KEY: ADetailerCheckpointSelection("explicit", model).to_dict()}


def test_rework_and_adetailer_are_locked_and_denoise_stays_the_owners(tmp_path):
    record = _reprocess(
        tmp_path,
        ["img2img", "adetailer"],
        TURBO,
        {
            "img2img": {"denoising_strength": 0.4, **WRONG},
            "adetailer": {"adetailer_cfg": 6.0, "adetailer_steps": 20, "adetailer_denoise": 0.3},
        },
    )
    img2img, adetailer = record.stage_chain
    assert (img2img.steps, img2img.cfg_scale, img2img.sampler_name, img2img.scheduler) == LOCKED
    assert img2img.denoising_strength == 0.4
    assert dict(img2img.extra)["negative_prompt"] == ""
    extra = dict(adetailer.extra)
    for prefix in ("adetailer", "adetailer_hands"):
        assert (extra[f"{prefix}_steps"], extra[f"{prefix}_cfg"]) == (9, 1.0)
        assert (extra[f"{prefix}_sampler"], extra[f"{prefix}_scheduler"]) == ("Euler", "Beta")
        assert extra[f"{prefix}_negative_prompt"] == ""
    assert extra["adetailer_denoise"] == 0.3
    assert record.negative_prompt == ""
    assert ("adetailer", "cfg_scale") in _overridden(record)
    assert lock_summary(record.extra_metadata).startswith("Locked by the Z-Image Turbo profile: ")


def test_an_adetailer_pass_on_another_checkpoint_keeps_its_own_settings(tmp_path):
    record = _reprocess(
        tmp_path,
        ["img2img", "adetailer"],
        TURBO,
        {"adetailer": {**_explicit(SDXL), "adetailer_cfg": 6.0}},
    )
    adetailer = dict(record.stage_chain[1].extra)
    assert adetailer["adetailer_cfg"] == 6.0 and "adetailer_steps" not in adetailer
    assert (
        adetailer["adetailer_negative_prompt"] == "blurry"
    )  # it borrowed the base negative, so it keeps it
    assert record.extra_metadata[LOCK_METADATA_KEY]["stages"] == ["img2img"]


def test_an_adetailer_pass_on_a_turbo_checkpoint_is_locked_over_another_base(tmp_path):
    record = _reprocess(tmp_path, ["img2img", "adetailer"], SDXL, {"adetailer": _explicit(TURBO)})
    img2img, adetailer = record.stage_chain
    assert (img2img.steps, img2img.cfg_scale) == (15, 7.0)
    assert record.negative_prompt == "blurry"
    assert dict(adetailer.extra)["adetailer_cfg"] == 1.0
    assert record.extra_metadata[LOCK_METADATA_KEY]["stages"] == ["adetailer"]
    assert record.extra_metadata[LOCK_METADATA_KEY]["negative_prompt_dropped"] is True


def test_upscale_choices_are_not_locked_unless_the_upscale_samples(tmp_path):
    plain = _reprocess(
        tmp_path, ["upscale"], TURBO, {"upscale": {"upscale_mode": "single", "steps": 30}}
    )
    assert plain.stage_chain[0].steps == 30 and LOCK_METADATA_KEY not in plain.extra_metadata
    sampled = _reprocess(
        tmp_path,
        ["upscale"],
        TURBO,
        {"upscale": {"upscale_mode": "img2img", "denoising_strength": 0.2}},
    )
    [stage] = sampled.stage_chain
    assert (stage.steps, stage.cfg_scale, stage.sampler_name, stage.scheduler) == LOCKED
    assert stage.denoising_strength == 0.2


def _stored_with_the_wrong_recipe(model=TURBO):
    """A job as one compiled before the lock was recorded."""

    record = JobBuilderV2().build_jobs(base_config=_config(model))[0]
    snapshot = record.to_dict()
    workload = snapshot["workload"]
    workload["negative_prompt"] = "blurry"
    workload["config"].update(WRONG, negative_prompt="blurry")
    for stage in snapshot["stages"]:
        stage.update(steps=30, cfg_scale=7.0, sampler_name="DPM++ 2M", scheduler="Karras")
    snapshot["provenance"]["metadata"].pop(LOCK_METADATA_KEY)
    return NormalizedJobRecord.from_dict(snapshot)


def test_a_stored_job_replays_exactly_as_recorded():
    stored = _stored_with_the_wrong_recipe()
    replayed = compile_replay_intent(ReplayIntent(record=stored))
    assert (replayed.steps, replayed.cfg_scale, replayed.sampler_name, replayed.scheduler) == (
        30,
        7.0,
        "DPM++ 2M",
        "Karras",
    )
    assert replayed.negative_prompt == "blurry"
    assert replayed.workload == stored.workload and replayed.stages == stored.stages
    assert LOCK_METADATA_KEY not in replayed.extra_metadata


def test_a_tweaked_rerun_of_a_stored_job_is_a_new_compile():
    stored = _stored_with_the_wrong_recipe()
    draft = HistoryVariationDraft.from_source(stored).with_edits(seed=11, steps=40, cfg_scale=5.0)
    record = compile_history_variation(draft)
    assert _sampling(record) == LOCKED
    assert record.negative_prompt == "" and record.seed == 11
    assert _overridden(record)[("txt2img", "steps")] == 40
    assert stored.steps == 30  # the source is untouched


def test_the_lock_record_reaches_the_stage_manifest(tmp_path):
    from src.pipeline.executor import Pipeline
    from src.pipeline.pipeline_runner import PipelineRunner

    record = JobBuilderV2().build_jobs(base_config=_config(TURBO))[0]
    pipeline = Pipeline.__new__(Pipeline)
    pipeline._current_job_id = None
    pipeline._current_pack_block = None
    PipelineRunner._stamp_run_identity(
        SimpleNamespace(_pipeline=pipeline, _job_output_names=None), record
    )
    manifest = tmp_path / "manifests" / "x.json"
    pipeline._write_manifest_file(manifest_path=manifest, metadata={"stage": "txt2img"})

    written = json.loads(manifest.read_text(encoding="utf-8"))
    assert (
        written[LOCK_METADATA_KEY] == lock_manifest_block(record.extra_metadata)[LOCK_METADATA_KEY]
    )
    assert written[LOCK_METADATA_KEY]["note"] == "locked by the Z-Image Turbo profile"
    assert written[LOCK_METADATA_KEY]["overridden"]


def test_a_prompt_pack_and_its_settings_cannot_override_the_lock(tmp_path, monkeypatch):
    from tests.pipeline.test_zimage_compile_policy import _pack

    builder, entry, path, original = _pack(tmp_path, monkeypatch, negative="blurry")
    section = builder._config_manager._config["txt2img"]
    section.update(model=TURBO, negative_prompt="low quality", **WRONG)
    builder._config_manager._config.pop("backend_options")

    [record] = builder.build_jobs([entry])

    assert _sampling(record) == LOCKED
    assert record.negative_prompt == ""
    assert record.extra_metadata[LOCK_METADATA_KEY]["negative_prompt_dropped"] is True
    assert _overridden(record)[("txt2img", "cfg_scale")] == 7.0
    assert path.read_bytes() == original  # the saved pack keeps what the operator wrote


def test_the_review_rework_preview_shows_what_the_compile_will_use():
    preview = ReprocessJobBuilder().build_effective_settings_preview(
        source_stage="txt2img",
        source_model=TURBO,
        source_vae=None,
        stages=["img2img"],
        fallback_config={"img2img": dict(WRONG, denoising_strength=0.4)},
        metadata_config={},
        prompt="a teapot",
        negative_prompt="blurry",
        prompt_mode="append",
        negative_prompt_mode="append",
        prompt_delta="",
        negative_prompt_delta="",
    )
    [stage] = preview.stage_settings
    assert (stage.steps, stage.cfg_scale, stage.sampler, stage.scheduler) == LOCKED
    assert stage.cfg_scale_source == "Z-Image Turbo profile"
    assert preview.negative_prompt_behavior == "not sent (locked by the Z-Image Turbo profile)"
    assert stage.denoise == 0.4
