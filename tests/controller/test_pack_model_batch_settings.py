"""One rule decides which settings each batch model gets (``decide_settings``)."""

from __future__ import annotations

import pytest

from src.controller.app_controller_services import pack_model_batch_settings as settings
from tools.acceptance.image_model_smoke import _KLEIN_9B_RECIPE

RECIPE = {"sampler_name": "Euler a", "scheduler": "Karras", "steps": 22, "cfg_scale": 5.0}
BOXES = [(r, o) for r in (True, False) for o in (True, False)]


def _facts(model: str, family: str, **more) -> settings.ModelFacts:
    return settings.ModelFacts(model, family, **more)


@pytest.mark.parametrize(("use_recipes", "override"), BOXES)
@pytest.mark.parametrize(
    ("facts", "source", "steps"),
    [
        (_facts("dreamshaper_8.safetensors", "sd1"), "family", 25),
        (_facts("dreamshaper_8.safetensors", "sd1", recipe_values=RECIPE), "recipe", 22),
        (_facts("flux2Klein_9bBase", "flux", flux_variant="flux2_klein_9b"), "family", 20),
        (_facts("realvisxlV50_v50LightningBakedvae.safetensors", "sdxl"), "family", 8),
        (_facts("sd_xl_turbo_1.0_fp16.safetensors", "sdxl"), "family", 4),
        (_facts("realisticVisionV60B1_v51HyperVAE", "sd1"), "left_out", None),
        (_facts("someXL_LCM", "sdxl"), "left_out", None),
        (_facts("flux3Klein_klein_pruned_int8", "unknown"), "left_out", None),
    ],
)
def test_no_box_gives_these_models_the_pipeline_settings(
    facts, source, steps, use_recipes, override
):
    got = settings.decide_settings(facts, use_recipes=use_recipes, override=override)
    assert (got.source, got.values.get("steps"), got.use_override) == (source, steps, False)
    assert bool(got.problem) == (source == "left_out")


@pytest.mark.parametrize(
    ("use_recipes", "override", "source"),
    [
        (True, True, "pipeline"),
        (False, True, "pipeline"),
        (True, False, "recipe"),
        (False, False, "pack"),
    ],
)
def test_sdxl_follows_the_two_boxes(use_recipes, override, source):
    facts = _facts("cyberrealisticXL_v90-16fp", "sdxl", recipe_values=RECIPE)
    got = settings.decide_settings(facts, use_recipes=use_recipes, override=override)
    assert (got.source, got.use_override) == (source, override)


def test_a_word_inside_another_word_is_not_a_distilled_name():
    assert settings.distilled_kind("HyperRealismXL_v3.safetensors") == ""
    assert settings.distilled_kind("dreamshaperXL_lightningDPMSDE.safetensors") == "lightning"


def test_the_klein_9b_settings_are_the_ones_the_smoke_run_uses():
    held = settings.KLEIN_9B_BASE_SETTINGS
    assert (held["steps"], held["cfg_scale"]) == (
        _KLEIN_9B_RECIPE["steps"],
        _KLEIN_9B_RECIPE["cfg_scale"],
    )
    assert (held["sampler_name"], held["scheduler"]) == (
        _KLEIN_9B_RECIPE["sampler"],
        _KLEIN_9B_RECIPE["scheduler"],
    )
