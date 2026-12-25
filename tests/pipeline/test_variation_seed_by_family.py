"""VARIATION-SEED-REST: per picture model and engine, what of a variation seed a fresh job keeps and what is shown."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from src.assets.compatibility import CompatibilityProfile, CompatibilityStatus, ModelFamily
from src.image_backends.comfy_ideogram46_profile import LATEST_IDEOGRAM46_PROFILE
from src.image_backends.comfy_klein_profile import LATEST_KLEIN_COMFY_PROFILE
from src.image_backends.comfy_qwen_image_profile import (
    LATEST_QWEN_IMAGE_20B_FP8_PROFILE,
    QWEN_IMAGE_21_PROFILE_V3,
)
from src.image_backends.comfy_zimage_profile import ZIMAGE_COMFY_PROFILES
from src.image_backends.diffusers_ideogram4_profile import IDEOGRAM4_PROFILE_LATEST
from src.image_backends.forge_flux1_profile import FLUX1_DEV_PROFILE_V3
from src.image_backends.forge_klein_profile import KLEIN_PROFILE_V3
from src.image_backends.forge_zimage_profile import ZIMAGE_PROFILE_V8
from src.image_backends.model_policy import RegistryFamilyLookup, resolve_model_policy
from src.pipeline.exact_profile_effective_config import prepare_effective_config
from src.prompting.pack_model_settings import settings_fit

SUBSEED = {"subseed": 77, "subseed_strength": 0.5}
RESIZE = {"seed_resize_from_h": 512, "seed_resize_from_w": 768}
OFF = {"subseed": -1, "subseed_strength": 0.0, "seed_resize_from_h": -1, "seed_resize_from_w": -1}
SDXL, SD15 = "juggernautXL_v9.safetensors", "v1-5-pruned-emaonly.safetensors"
FAMILIES = {SDXL: ModelFamily.SDXL, SD15: ModelFamily.SD1}

#: case -> (model, engine, settings kept, rows shown)
BOTH, MIX, NONE = {*SUBSEED, *RESIZE}, set(SUBSEED), set()
TABLE: dict[str, tuple[str, str, set[str], bool]] = {
    "sdxl-forge": (SDXL, "forge_webui", BOTH, True),
    "sdxl-comfy": (SDXL, "comfyui", BOTH, True),
    "sd15-comfy": (SD15, "comfyui", NONE, True),  # its rows still count on Forge
    "flux1-forge": (
        FLUX1_DEV_PROFILE_V3.recommended_transformer.filename,
        "forge_webui",
        BOTH,
        True,
    ),
    "klein4b-forge": (KLEIN_PROFILE_V3.transformer.filename, "forge_webui", BOTH, True),
    "klein9b-forge": ("flux-2-klein-9b.safetensors", "forge_webui", BOTH, True),
    "klein4b-comfy": (LATEST_KLEIN_COMFY_PROFILE.model_name, "comfyui", MIX, True),
    "zimage-forge": (ZIMAGE_PROFILE_V8.transformer.filename, "forge_webui", MIX, True),
    "zimage-comfy": (ZIMAGE_COMFY_PROFILES[0].model_name, "comfyui", MIX, True),
    "qwen21-comfy": (QWEN_IMAGE_21_PROFILE_V3.model_name, "comfyui", MIX, True),
    "qwen20b-comfy": (LATEST_QWEN_IMAGE_20B_FP8_PROFILE.model_name, "comfyui", MIX, True),
    "ideogram4": (IDEOGRAM4_PROFILE_LATEST.model_name, "diffusers_ideogram4", NONE, False),
    "ideogram46": (LATEST_IDEOGRAM46_PROFILE.model_name, "comfyui", NONE, False),
}


@pytest.fixture(autouse=True)
def _classified(monkeypatch: pytest.MonkeyPatch) -> None:
    def lookup(_self: Any, name: str) -> Any:
        found = FAMILIES.get(name)
        return found and CompatibilityProfile(CompatibilityStatus.RESOLVED, found, ())

    monkeypatch.setattr(RegistryFamilyLookup, "__call__", lookup)
    # Qwen-Image 20B has no pinned name: the installed app recognises its file by its structure.
    monkeypatch.setattr(
        "src.image_backends.comfy_qwen_image_profile._structural_lookup",
        lambda name: name == TABLE["qwen20b-comfy"][0],
    )
    monkeypatch.setattr(
        "src.image_backends.image_backend_types.configured_image_backend_id", lambda: "forge_webui"
    )


def draft(case: str, **values: Any) -> dict[str, Any]:
    model, engine = TABLE[case][:2]
    config = {"model": model, "seed": 42, "txt2img": {"model": model, **values}}
    if case in ("sdxl-comfy", "sd15-comfy"):  # every other model names its own engine
        config["backend_options"] = {"image": {"backend_id": engine}}
    return config


@pytest.mark.parametrize("case", TABLE)
def test_a_fresh_job_keeps_what_its_engine_can_draw_and_says_what_it_left_out(case: str) -> None:
    kept = TABLE[case][2]
    asked = {**SUBSEED, **RESIZE}

    prepared = prepare_effective_config(draft(case, **asked))

    stage = prepared.config["txt2img"]
    assert {key: stage[key] for key in asked} == {
        key: asked[key] if key in kept else OFF[key] for key in asked
    }
    noticed = {item["setting"] for item in prepared.normalizations} & set(asked)
    assert noticed == set(asked) - kept
    assert prepared.config["seed"] == 42


@pytest.mark.parametrize("case", TABLE)
def test_strength_zero_is_no_variation_and_no_notice(case: str) -> None:
    config = draft(case, subseed=-1, subseed_strength=0.0)
    prepared = prepare_effective_config(copy.deepcopy(config))
    assert not {item["setting"] for item in prepared.normalizations} & set(OFF)
    assert prepared.config["txt2img"]["subseed_strength"] == 0.0


@pytest.mark.parametrize("case", TABLE)
def test_the_rows_are_hidden_only_for_a_model_that_takes_one_seed(case: str) -> None:
    policy = resolve_model_policy(TABLE[case][0], family_lookup=RegistryFamilyLookup())
    hidden = settings_fit(policy, list(SUBSEED)).hidden
    assert set(hidden) == (set() if TABLE[case][3] else set(SUBSEED))
