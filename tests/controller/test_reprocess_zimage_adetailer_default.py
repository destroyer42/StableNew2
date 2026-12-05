"""A re-work of a Z-Image Turbo picture does not take the ADetailer card's SDXL-sized denoise."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.controller.review_batch_service import AdetailerPasses, prepare_review_batch
from src.pipeline.reprocess_builder import ReprocessJobBuilder

_CARD = {
    "adetailer_denoise": 0.4,
    "adetailer_steps": 28,
    "adetailer_hands_denoise": 0.35,
    "ad_inpaint_only_masked_padding": 48,
}
_FALLBACK: dict[str, Any] = {"adetailer": _CARD, "adetailer_denoising_strength": 0.4}
# A Z-Image Turbo checkpoint outside the two exact profile files (which are admitted too, further below).
_ZIMAGE = "otherZImageTurbo_v2.safetensors"
_SDXL = "someSdxl_v1.safetensors"


def _compile(tmp_path: Any, model: str, overrides: dict[str, Any] | None = None) -> Any:
    source = tmp_path / "source.png"
    Image.new("RGB", (64, 64)).save(source)
    controller = SimpleNamespace(
        extract_reprocess_baseline=lambda _path: {
            "model": model,
            "prompt": "a portrait",
            "config": {},
        }
    )
    preview = prepare_review_batch(
        controller,
        image_paths=[str(source)],
        stages=["adetailer"],
        fallback_config=_FALLBACK,
        adetailer_passes=AdetailerPasses(("face_yolov8n.pt",), ("hand_yolov8n.pt",)),
        config_overrides=overrides,
    )
    assert not preview.blocked, preview.blocked
    (job,) = preview.jobs
    (stage,) = job.stage_chain
    return stage


def _strengths(stage: Any) -> tuple[float, float, float]:
    return (
        stage.denoising_strength,
        stage.extra["adetailer_denoise"],
        stage.extra["adetailer_hands_denoise"],
    )


def test_a_zimage_rework_uses_the_profile_strength_not_the_card(tmp_path: Any) -> None:
    stage = _compile(tmp_path, _ZIMAGE)

    assert _strengths(stage) == (0.5, 0.5, 0.5)
    assert stage.extra["ad_inpaint_only_masked_padding"] == 48  # the rest of the card still applies


@pytest.mark.parametrize(
    "model", ["zImageTurboQuantized_fp8ScaledE4m3fnKJ.safetensors", "zImageTurbo_turbo.safetensors"]
)
def test_a_re_work_of_either_exact_zimage_file_that_only_fixes_the_face_is_admitted(
    tmp_path: Any, model: str
) -> None:
    stage = _compile(tmp_path, model)  # asserts the preview is not blocked

    assert _strengths(stage) == (0.5, 0.5, 0.5)
    assert (stage.extra["adetailer_steps"], stage.extra["adetailer_cfg"]) == (9, 1.0)
    assert stage.extra["distilled_cfg_scale"] == 9.0


def test_the_zimage_default_is_the_owner_decision_of_2026_12_05() -> None:
    from src.image_backends.forge_zimage_profile import (
        ZIMAGE_REWORK_ADETAILER_DENOISE,
        zimage_rework_adetailer_defaults,
    )

    assert ZIMAGE_REWORK_ADETAILER_DENOISE == 0.5
    assert zimage_rework_adetailer_defaults(_ZIMAGE) == {
        "adetailer": {"adetailer_denoise": 0.5, "adetailer_hands_denoise": 0.5},
        "adetailer_denoising_strength": 0.5,
    }
    assert zimage_rework_adetailer_defaults(_SDXL) == {}


def test_a_strength_that_is_named_still_wins_over_the_new_default(tmp_path: Any) -> None:
    """A re-work (or a stored job) that names its own strength, such as the old 0.2, is not moved to 0.5."""

    named = {
        "adetailer": {"adetailer_denoise": 0.2, "adetailer_hands_denoise": 0.2},
        "adetailer_denoising_strength": 0.2,
    }

    assert _strengths(_compile(tmp_path, _ZIMAGE, named)) == (0.2, 0.2, 0.2)


def test_other_models_keep_the_card_strength(tmp_path: Any) -> None:
    assert _strengths(_compile(tmp_path, _SDXL)) == (0.4, 0.4, 0.35)


def test_a_requested_value_wins_over_the_zimage_default(tmp_path: Any) -> None:
    requested = {
        "adetailer": {"adetailer_denoise": 0.3, "adetailer_hands_denoise": 0.25},
        "adetailer_denoising_strength": 0.3,
    }

    assert _strengths(_compile(tmp_path, _ZIMAGE, requested)) == (0.3, 0.3, 0.25)


@pytest.mark.parametrize(("model", "expected"), [(_ZIMAGE, 0.5), (_SDXL, 0.4)])
def test_the_effective_settings_preview_shows_the_same_strength(
    model: str, expected: float
) -> None:
    preview = ReprocessJobBuilder().build_effective_settings_preview(
        source_stage="txt2img",
        source_model=model,
        source_vae=None,
        stages=["adetailer"],
        fallback_config=_FALLBACK,
        metadata_config={},
        prompt="a portrait",
        negative_prompt="",
        prompt_mode="append",
        negative_prompt_mode="append",
        prompt_delta="",
        negative_prompt_delta="",
    )

    assert preview.stage_settings[0].denoise == expected
