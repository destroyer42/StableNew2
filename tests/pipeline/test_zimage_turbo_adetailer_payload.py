"""A Z-Image Turbo job with ADetailer on sends Forge the locked recipe on both passes (the owner keeps denoise).

The NJR is compiled by the real builders, reduced to executor config by the real runner and Forge backend projection,
and run through the real ``Pipeline.run_adetailer``. Nothing contacts a runtime or a GPU.
"""

from __future__ import annotations

import contextlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from PIL import Image

from src.image_backends.webui_family_backend import WebUIFamilyImageBackend
from src.pipeline.executor import Pipeline, PipelineStageError
from src.pipeline.pipeline_runner import PipelineRunner
from src.pipeline.reprocess_builder import ReprocessJobBuilder

TURBO = "zImageTurbo_finetune.safetensors"  # a Turbo checkpoint without an exact profile
#: What the cards, curation profiles, photo optimize and the phone knobs state for other models.
STATED = {
    "adetailer_enabled": True,
    "enable_face_pass": True,
    "enable_hands_pass": True,
    "adetailer_steps": 28,
    "ad_steps": 28,
    "adetailer_cfg": 7.0,
    "ad_cfg_scale": 7.0,
    "adetailer_sampler": "DPM++ 2M Karras",
    "ad_sampler": "DPM++ 2M Karras",
    "adetailer_scheduler": "Karras",
    "adetailer_hands_steps": 12,
    "adetailer_hands_cfg": 5.0,
    "adetailer_hands_sampler": "DPM++ 2M Karras",
    "adetailer_negative_prompt": "blurry",
    "adetailer_denoise": 0.27,
    "adetailer_hands_denoise": 0.41,
    "adetailer_confidence": 0.44,
    "ad_mask_blur": 9,
}


@pytest.fixture(autouse=True)
def _isolated(monkeypatch):
    monkeypatch.setattr("src.pipeline.executor.collect_gpu_snapshot", lambda: None)
    monkeypatch.setattr(
        Pipeline,
        "_ensure_runtime_admissible",
        lambda *_a, **_k: {
            "schema": "stablenew.runtime-admission.v1",
            "status": "healthy",
            "reasons": [],
            "cause_codes": [],
        },
    )


def executor_config(record, stage_name: str) -> dict:
    """What the Forge backend would hand the executor for one stage of ``record``."""

    stage_config = PipelineRunner._stage_config_for_njr(record, stage_name)
    seen = []

    class Backend:
        def execute(self, _pipeline, request):
            seen.append(request)

    runner = SimpleNamespace(_image_backends={"forge_webui": Backend()}, _pipeline=None)
    PipelineRunner._execute_image_backend(
        runner,
        backend_id="forge_webui",
        stage_name=stage_name,
        njr=record,
        stage_config=stage_config,
        run_dir=Path("."),
        input_image_path=None,
        image_name="x",
        prompt=record.positive_prompt,
        negative_prompt=record.negative_prompt,
        cancel_token=None,
        selected_model=PipelineRunner._selected_stage_model(stage_name, stage_config, njr=record),
        selected_vae=None,
    )
    config = WebUIFamilyImageBackend._stage_executor_config(seen[0])
    config["adetailer_enabled"] = True
    return config


def forge_payload(tmp_path: Path, record, *, localized: bool = False) -> dict:
    """The ADetailer request ``record`` sends: localized-only (what fresh work runs) or the legacy whole-image form."""

    from src.pipeline.adetailer_localized import (
        EXECUTION_MODE_KEY,
        LEGACY_WHOLE_IMAGE,
        LOCALIZED_ONLY,
    )

    source = tmp_path / "in.png"
    Image.new("RGB", (64, 64), "#445566").save(source)
    client = Mock()
    client.get_current_model.return_value = record.base_model
    client.get_current_vae.return_value = "Automatic"
    pipeline = Pipeline(client, Mock())
    config = executor_config(record, "adetailer")
    assert config[EXECUTION_MODE_KEY] == LOCALIZED_ONLY  # newly compiled work
    if not localized:
        config[EXECUTION_MODE_KEY] = LEGACY_WHOLE_IMAGE
    with (
        patch.object(pipeline, "_load_image_base64", return_value="b64"),
        patch.object(pipeline, "_generate_images_with_progress", return_value=None) as generate,
    ):
        # No backend answers: the localized path then fails the stage, after the request is already built.
        with contextlib.suppress(PipelineStageError):
            pipeline.run_adetailer(
                source,
                record.positive_prompt,
                record.negative_prompt,
                config,
                tmp_path / "out",
                "case",
            )
    return generate.call_args.args[1]


def assert_locked_passes(payload: dict) -> None:
    assert (
        payload["steps"],
        payload["cfg_scale"],
        payload["sampler_name"],
        payload["scheduler"],
    ) == (
        9,
        1.0,
        "Euler",
        "Beta",
    )
    assert payload["negative_prompt"] == ""
    assert (
        payload["distilled_cfg_scale"] == 9.0
    )  # the shift txt2img ran at, not Forge's default (3.5)
    face, hands = payload["alwayson_scripts"]["ADetailer"]["args"][2:]
    for args in (face, hands):
        assert args["ad_use_steps"] and args["ad_use_cfg_scale"] and args["ad_use_sampler"]
        assert (
            args["ad_steps"],
            args["ad_cfg_scale"],
            args["ad_sampler"],
            args["ad_scheduler"],
        ) == (
            9,
            1.0,
            "Euler",
            "Beta",
        )
        assert args["ad_negative_prompt"] == ""
    # The owner's own: denoise, detection and mask settings.
    assert (face["ad_denoising_strength"], hands["ad_denoising_strength"]) == (0.27, 0.41)
    assert (face["ad_confidence"], face["ad_mask_blur"]) == (0.44, 9)


@pytest.mark.parametrize(
    "stated",
    [
        STATED,
        {
            "adetailer_enabled": True,
            "enable_hands_pass": True,
            "adetailer_denoise": 0.27,
            "adetailer_hands_denoise": 0.41,
            "adetailer_confidence": 0.44,
            "ad_mask_blur": 9,
        },
    ],
    ids=["stated-recipe", "built-in-defaults"],
)
def test_both_adetailer_passes_reach_forge_with_the_locked_recipe(tmp_path, stated):
    image = tmp_path / "source.png"
    Image.new("RGB", (64, 64)).save(image)
    record = ReprocessJobBuilder().build_reprocess_job(
        input_image_paths=[image],
        stages=["adetailer"],
        config={"adetailer": dict(stated)},
        prompt="a ceramic teapot",
        negative_prompt="blurry",
        model=TURBO,
    )
    assert_locked_passes(forge_payload(tmp_path, record))


def test_the_localized_request_fresh_jobs_send_is_locked_too(tmp_path):
    image = tmp_path / "source.png"
    Image.new("RGB", (64, 64)).save(image)
    record = ReprocessJobBuilder().build_reprocess_job(
        input_image_paths=[image],
        stages=["adetailer"],
        config={"adetailer": dict(STATED)},
        prompt="a ceramic teapot",
        negative_prompt="blurry",
        model=TURBO,
    )
    request = forge_payload(tmp_path, record, localized=True)
    assert (
        request["steps"],
        request["cfg_scale"],
        request["sampler_name"],
        request["scheduler"],
    ) == (
        9,
        1.0,
        "Euler",
        "Beta",
    )
    assert request["negative_prompt"] == ""
    assert request["distilled_cfg_scale"] == 9.0  # the companion applies it to each masked inpaint
    passes = {entry["label"]: entry["args"] for entry in request["passes"]}
    assert set(passes) == {"face", "hands"}
    for args in passes.values():
        assert (
            args["ad_steps"],
            args["ad_cfg_scale"],
            args["ad_sampler"],
            args["ad_scheduler"],
        ) == (
            9,
            1.0,
            "Euler",
            "Beta",
        )
    assert passes["face"]["ad_denoising_strength"] == 0.27


def test_another_model_sends_no_shift_with_its_adetailer_request(tmp_path):
    image = tmp_path / "source.png"
    Image.new("RGB", (64, 64)).save(image)
    record = ReprocessJobBuilder().build_reprocess_job(
        input_image_paths=[image],
        stages=["adetailer"],
        config={"adetailer": dict(STATED)},
        prompt="a ceramic teapot",
        model="someSdxl_v1.safetensors",
    )
    assert "distilled_cfg_scale" not in forge_payload(tmp_path, record, localized=True)


def test_curation_and_photo_optimize_routes_are_the_same_builder_and_are_locked(tmp_path):
    """Their own spellings (``ad_steps`` from a curation profile, Photo Optimize's flat keys) are replaced too."""

    image = tmp_path / "source.png"
    Image.new("RGB", (64, 64)).save(image)
    record = ReprocessJobBuilder().build_reprocess_job(
        input_image_paths=[image],
        stages=["adetailer"],
        config={
            "adetailer": dict(STATED),
            "adetailer_steps": 28,
            "adetailer_cfg_scale": 7.0,
            "adetailer_sampler_name": "DPM++ 2M Karras",
        },
        prompt="a ceramic teapot",
        model=TURBO,
        source="photo_optimize",
    )
    config = record.config
    assert (config["adetailer_steps"], config["adetailer_cfg_scale"]) == (9, 1.0)
    assert config["adetailer_sampler_name"] == "Euler"
