"""KLEIN-NAG-DEFAULT: the model selection freezes a version with NAG, so a FLUX.2 Klein on ComfyUI job uses its negative prompt."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from src.controller.recipe_extras_service import RecipeFit
from src.gui.app_state_v2 import PackJobEntry
from src.image_backends.comfy_klein_graphs import KLEIN_COMFY_T2I, graph_for_klein_comfy_profile
from src.image_backends.comfy_klein_profile import (
    KLEIN_COMFY_EDIT_PROFILE,
    KLEIN_COMFY_MODEL_NAME,
    KleinComfyProfileError,
    check_klein_comfy_negative,
    klein_comfy_profile_for_model,
)
from src.image_backends.comfy_klein_profile import (
    KLEIN_COMFY_PROFILE_V1 as V1,
)
from src.image_backends.comfy_klein_profile import (
    LATEST_KLEIN_COMFY_PROFILE as LATEST,
)
from src.image_backends.exact_model_profile import model_profile_for_model
from src.image_backends.forge_klein_profile import KLEIN_PROFILE_V1
from src.image_backends.image_backend_types import normalize_image_backend_options
from src.image_backends.model_policy import resolve_model_policy
from src.pipeline.compile_evidence import CompileEvidence
from src.pipeline.job_builder_v2 import JobBuilderV2
from src.pipeline.prompt_pack_job_builder import PromptPackNormalizedJobBuilder
from src.pipeline.resolution_layer import PackPromptIntent, adapt_pack_intent
from src.prompting.prompt_compatibility import PromptStateSnapshot, project_prompt_target
from tests.pipeline.test_prompt_pack_adaptation_140 import _Config, write_pack
from tests.pipeline.test_prompt_pack_job_builder import SequentialIdGenerator

FORGE_NAME = KLEIN_PROFILE_V1.transformer.filename
V1_OPTIONS = {"image": {"backend_id": "comfyui", "model_profile": V1.reference()}}


def test_the_model_selection_freezes_the_version_with_the_negative_prompt() -> None:
    assert klein_comfy_profile_for_model(KLEIN_COMFY_MODEL_NAME) is LATEST
    assert model_profile_for_model(KLEIN_COMFY_MODEL_NAME) == LATEST.reference()
    plain = normalize_image_backend_options({}, model_name=KLEIN_COMFY_MODEL_NAME)
    assert plain["image"]["model_profile"] == LATEST.reference()
    assert resolve_model_policy(KLEIN_COMFY_MODEL_NAME).feature("negative_prompt").supported
    assert not resolve_model_policy(FORGE_NAME).feature("negative_prompt").supported


def test_an_empty_negative_still_sends_the_plain_graph() -> None:
    profile = klein_comfy_profile_for_model(KLEIN_COMFY_MODEL_NAME)
    assert profile is not None
    for empty in ("", "   "):
        assert graph_for_klein_comfy_profile(profile, negative=empty) is KLEIN_COMFY_T2I


def test_a_saved_version_1_reference_is_kept_and_leaves_the_negative_out() -> None:
    kept = normalize_image_backend_options(V1_OPTIONS, model_name=KLEIN_COMFY_MODEL_NAME)
    assert kept["image"]["model_profile"] == V1.reference()
    policy = CompileEvidence().policy_for_job(
        KLEIN_COMFY_MODEL_NAME, {"backend_options": V1_OPTIONS}
    )
    assert not policy.feature("negative_prompt").supported
    fresh = CompileEvidence().policy_for_job(KLEIN_COMFY_MODEL_NAME, {})
    assert fresh.feature("negative_prompt").supported


def test_an_edit_still_takes_no_negative_prompt() -> None:
    assert not KLEIN_COMFY_EDIT_PROFILE.supports_negative_prompt
    with pytest.raises(KleinComfyProfileError, match="negative"):
        check_klein_comfy_negative(KLEIN_COMFY_EDIT_PROFILE, "blurry")


def intent(**changes: Any) -> PackPromptIntent:
    values: dict[str, Any] = {
        "quality": "",
        "subject": "A lantern.",
        "pack_negative": "",
        "global_negative": "bad hands",
    }
    values.update(changes)
    return PackPromptIntent(**values)


@pytest.mark.parametrize(("own", "expected"), [("", ""), ("people", "people")])
def test_the_global_negative_reaches_klein_on_comfy(own: str, expected: str) -> None:
    policy = resolve_model_policy(KLEIN_COMFY_MODEL_NAME)
    adapted = adapt_pack_intent(intent(pack_negative=own, apply_global_negative=True), policy)
    assert adapted.intent.pack_negative == expected
    assert adapted.intent.apply_global_negative
    assert adapted.intent.global_negative == "bad hands"
    assert "global_negative_not_applied" not in [op.code for op in adapted.plan.operations]


def test_the_pc_prompt_area_says_what_the_negative_costs() -> None:
    state = PromptStateSnapshot(negative_text="people", global_negative_present=True)
    comfy = project_prompt_target(
        resolve_model_policy(KLEIN_COMFY_MODEL_NAME), KLEIN_COMFY_MODEL_NAME, state
    )
    assert comfy.negative_prompt_supported
    assert "about a second" in comfy.negative_note
    assert comfy.global_negative_note == ""
    forge = project_prompt_target(resolve_model_policy(FORGE_NAME), FORGE_NAME, state)
    assert not forge.negative_prompt_supported and "about a second" not in forge.negative_note


def test_the_recipe_editor_says_what_the_negative_costs() -> None:
    fit = RecipeFit()
    assert any("about a second" in line for line in fit.support(KLEIN_COMFY_MODEL_NAME).lines())
    assert not any("about a second" in line for line in fit.support(FORGE_NAME).lines())


@pytest.mark.parametrize("own_negative", ["", "people"])
def test_a_pack_compiles_to_version_2_with_the_global_words_and_its_own_negative(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, own_negative: str
) -> None:
    """A new job of a pack with the switch on sends the global words in front of the pack's own."""

    monkeypatch.setattr(
        "src.image_backends.image_backend_types.configured_image_backend_id", lambda: "comfyui"
    )
    config = _Config(tmp_path, model=KLEIN_COMFY_MODEL_NAME)
    txt2img = config._config["txt2img"]
    txt2img.update(width=1024, height=1024, negative_prompt=own_negative)
    config._config["prompt_optimizer"] = {"enabled": False}
    write_pack(tmp_path, {"index": 0, "text": "a paper lantern on a lake", "negative": ""})
    builder = PromptPackNormalizedJobBuilder(
        config_manager=config,
        job_builder=JobBuilderV2(time_fn=lambda: 1.0, id_fn=SequentialIdGenerator()),
        packs_dir=config.packs_dir,
    )
    entry = PackJobEntry(
        pack_id="adapt-pack", pack_name="adapt-pack", config_snapshot={}, pack_row_index=0
    )
    (record,) = builder.build_jobs([entry])
    assert record.negative_prompt == ", ".join(filter(None, ["global-negative", own_negative]))
    assert record.backend_options["image"]["model_profile"] == LATEST.reference()
