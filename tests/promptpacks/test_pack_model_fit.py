"""PMF-1: one pack's mark and left-out list for each model family (design section 6)."""

from __future__ import annotations

import pytest

from src.assets.compatibility import CompatibilityProfile, CompatibilityStatus, ModelFamily
from src.conditioning.openpose import new_declaration
from src.image_backends.comfy_qwen_image_profile import LATEST_QWEN_IMAGE_20B_FP8_PROFILE
from src.image_backends.diffusers_ideogram4_profile import IDEOGRAM4_PROFILE_LATEST
from src.image_backends.forge_flux1_profile import FLUX1_DEV_PROFILE_V3
from src.image_backends.forge_zimage_profile import ZIMAGE_PROFILE_V1
from src.image_backends.model_policy import policy_for_profile, resolve_model_policy
from src.pipeline.prompt_pack_parser import PackRow
from src.prompting.pack_model_fit import (
    MARK_CANNOT_RUN,
    MARK_CONVERTED,
    MARK_NOT_CHECKED,
    MARK_NOT_IDENTIFIED,
    MARK_WRITTEN,
    MARKS,
    pack_model_fit,
    sort_key,
)

SDXL = "juggernaut.safetensors"
KLEIN = "flux-2-klein-4b-fp8.safetensors"
_SDXL = CompatibilityProfile(CompatibilityStatus.RESOLVED, ModelFamily.SDXL, ())


def _lookup(name: str):
    return {SDXL: _SDXL}.get(name)


def policies():
    return {
        "sdxl": resolve_model_policy(SDXL, family_lookup=_lookup),
        "z_image": resolve_model_policy(ZIMAGE_PROFILE_V1.transformer.filename),
        "flux2_klein": resolve_model_policy(KLEIN),
        "qwen_image": policy_for_profile(LATEST_QWEN_IMAGE_20B_FP8_PROFILE),
        "flux1": policy_for_profile(FLUX1_DEV_PROFILE_V3),
        "ideogram4": policy_for_profile(IDEOGRAM4_PROFILE_LATEST),
        "unknown": resolve_model_policy("mystery.safetensors"),
    }


def row(**changes) -> PackRow:
    found = {
        "embeddings": (("goodpos", 1.0),),
        "quality_line": "(masterpiece:1.2), best quality",
        "subject_template": "a woman on a beach",
        "lora_tags": (("beachlora", 0.8), ("skin", 0.5)),
        "negative_embeddings": (("badneg", 1.0),),
        "negative_phrases": ("blurry",),
    }
    found.update(changes)
    return PackRow(**found)


POSE = new_declaration("Standing/relaxed.png", model="xinsir_openpose_sdxl")
FULL = (row(), row(conditioning=POSE))
PLAIN = (row(lora_tags=(), embeddings=(), negative_embeddings=(), conditioning=None),)


def fit(rows, family, **kwargs):
    policy = policies()[family]
    return pack_model_fit(rows, policy, backend_id="forge_webui", **kwargs)


@pytest.mark.parametrize("family", list(policies()))
def test_every_family_gets_a_known_mark_and_nothing_is_changed(family: str) -> None:
    rows = FULL
    before = [r.__dict__ if hasattr(r, "__dict__") else r for r in rows]
    result = fit(rows, family)
    assert result.mark in MARKS
    assert rows == FULL and before == [r.__dict__ if hasattr(r, "__dict__") else r for r in rows]
    if result.mark == MARK_CANNOT_RUN:
        assert result.reasons and result.summary().startswith("Cannot run: ")
    result.to_dict()  # serializable


def test_sdxl_is_written_for_it_with_nothing_left_out() -> None:
    result = fit(PLAIN, "sdxl")
    assert (result.mark, result.left_out) == (MARK_WRITTEN, ())
    assert result.summary() == "Written for it"


def test_zimage_leaves_out_negative_weights_and_embeddings() -> None:
    result = fit(PLAIN + (row(lora_tags=()),), "z_image")
    assert result.mark == MARK_CONVERTED
    left = dict(result.left_out)
    assert left["negative"] == 2 and left["weights"] == 2 and left["embeddings"] == 2
    assert "negative prompt" in result.summary() and "2 embeddings" in result.summary()


def test_unidentified_loras_make_it_not_checked_and_are_counted() -> None:
    result = fit((row(),), "z_image")
    assert result.mark == MARK_NOT_CHECKED
    assert dict(result.left_out)["loras"] == 2


def test_a_pose_unit_cannot_run_on_a_model_without_controlnet() -> None:
    result = fit((row(conditioning=POSE),), "z_image")
    assert result.mark == MARK_CANNOT_RUN and "row 1" in result.reasons[0]


def test_an_unidentified_checkpoint_converts_nothing() -> None:
    result = fit(FULL, "unknown")
    assert (result.mark, result.left_out, result.reasons) == (MARK_NOT_IDENTIFIED, (), ())


def test_a_section_for_the_family_makes_it_written_for_it() -> None:
    sectioned = row(
        lora_tags=(),
        embeddings=(),
        negative_embeddings=(),
        negative_phrases=(),
        model_sections={"z_image": {"text": "A woman stands on a sunny beach.", "negative": ""}},
    )
    assert fit((sectioned,), "z_image").mark == MARK_WRITTEN
    assert fit((sectioned,), "sdxl").mark == MARK_WRITTEN  # basic wording is SDXL's


def test_written_for_names_the_family_of_the_basic_wording() -> None:
    plain = (PackRow((), "", "A woman stands on a sunny beach.", (), (), ()),)
    assert fit(plain, "z_image", written_for="z_image").mark == MARK_WRITTEN
    assert fit(plain, "z_image").mark == MARK_CONVERTED


def test_marks_sort_in_the_design_order() -> None:
    marks = [MARK_CANNOT_RUN, MARK_WRITTEN, MARK_NOT_CHECKED, MARK_CONVERTED]
    from src.prompting.pack_model_fit import PackFit

    ordered = sorted(((PackFit(m), m) for m in marks), key=lambda item: sort_key(item[0], item[1]))
    assert [m for _, m in ordered] == [
        MARK_WRITTEN,
        MARK_CONVERTED,
        MARK_NOT_CHECKED,
        MARK_CANNOT_RUN,
    ]
