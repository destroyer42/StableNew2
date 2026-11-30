"""Learning and the Z-Image Turbo sampling lock: locked axes are refused with the reason; arms compile locked."""

from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest

from src.gui.learning_state import LearningExperiment, LearningVariant
from src.image_backends.model_policy import resolve_model_policy
from src.learning.learning_njr import assemble_txt2img_njr
from src.learning.model_capabilities import project_learning_capabilities
from src.learning.model_policy_service import compile_variant
from src.learning.ordinary_njr import materialize_njr
from src.pipeline.sampling_lock import LOCK_METADATA_KEY

TURBO = "zImageTurbo_finetune.safetensors"  # a Turbo checkpoint without an exact profile
SDXL = "juggernautXL.safetensors"


@pytest.fixture(autouse=True)
def _forge(monkeypatch):
    monkeypatch.setattr(
        "src.image_backends.image_backend_types.configured_image_backend_id", lambda: "forge_webui"
    )


def _config(model=TURBO):
    section = {
        "model": model,
        "vae": "",
        "sampler_name": "DPM++ 2M",
        "scheduler": "Karras",
        "steps": 30,
        "cfg_scale": 7.0,
        "width": 1024,
        "height": 1024,
        "seed": 3,
    }
    return {"txt2img": section, "prompt": "a teapot", "negative_prompt": "blurry", "pipeline": {}}


def _capabilities(model, stage="txt2img"):
    return project_learning_capabilities(resolve_model_policy(model), model, stage)


@pytest.mark.parametrize("stage", ["txt2img", "img2img"])
@pytest.mark.parametrize("variable", ["CFG Scale", "Steps", "Sampler", "Scheduler"])
def test_the_designer_refuses_varying_a_locked_field_with_the_reason(variable, stage):
    capability = _capabilities(TURBO, stage)
    assert variable not in capability.variables
    with pytest.raises(ValueError, match="locked by the Z-Image Turbo profile"):
        capability.require(variable)
    assert (
        capability.unavailable_text(variable)
        == f"{variable} is locked by the Z-Image Turbo profile."
    )


def test_denoise_stays_the_owners_and_other_models_are_unchanged():
    assert "Denoise Strength" in _capabilities(TURBO, "img2img").variables
    other = _capabilities(SDXL)
    assert {"CFG Scale", "Steps", "Sampler", "Scheduler"} <= set(other.variables)


def test_a_variant_is_shown_locked_before_it_is_compiled():
    config = _config()
    experiment = SimpleNamespace(
        execution_snapshot_json="", variable_under_test="VAE", stage="txt2img", values=[""]
    )
    compile_variant(config, experiment)
    section = config["txt2img"]
    assert (
        section["steps"],
        section["cfg_scale"],
        section["sampler_name"],
        section["scheduler"],
    ) == (
        9,
        1.0,
        "Euler",
        "Beta",
    )


def _experiment():
    return LearningExperiment(
        name="seeds", experiment_id="exp", variable_under_test="VAE", values=[""], stage="txt2img"
    )


def test_an_ordinary_experiment_job_compiles_locked_whatever_the_baseline_says():
    record = materialize_njr(
        final_config=_config(),
        experiment=_experiment(),
        variant=LearningVariant(experiment_id="exp", param_value=""),
        prompt="a teapot",
        negative_prompt="blurry",
        learning_metadata={},
        job_id="job",
        variant_index=0,
        variant_total=1,
        selected_loras={},
        output_dir="output",
        filename_template="{seed}",
        strict=False,
    )
    assert (record.steps, record.cfg_scale, record.sampler_name, record.scheduler) == (
        9,
        1.0,
        "Euler",
        "Beta",
    )
    assert record.negative_prompt == ""
    assert record.extra_metadata[LOCK_METADATA_KEY]["note"] == "locked by the Z-Image Turbo profile"


def test_a_frozen_comparison_arm_is_verified_then_locked():
    config = _config()
    config["backend_options"] = {"image": {"backend_id": "forge_webui"}}
    frozen = copy.deepcopy(config)
    record = assemble_txt2img_njr(
        job_id="arm",
        display_name="arm",
        positive="a teapot",
        negative="blurry",
        config=config,
        metadata={},
        backend_options=config["backend_options"],
        images_per_prompt=1,
        output_dir="output",
        filename_template="{seed}",
        variant_index=0,
        variant_total=1,
        context=None,
    )
    assert (record.steps, record.cfg_scale, record.negative_prompt) == (9, 1.0, "")
    assert config == frozen  # the frozen arm itself is not rewritten
