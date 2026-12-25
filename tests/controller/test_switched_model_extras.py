"""The pack runs' LoRA filter over a re-work's recorded words (PHONE-SINGLE-LORA-FILTER). Made-up names only."""

from __future__ import annotations

from src.controller.app_controller_services.switched_model_extras import fit_switched_rework

_KLEIN = "flux-2-klein-4b-fp8.safetensors"


def test_every_stage_prompt_is_filtered_and_each_lora_is_named_once():
    config = {"adetailer": {"adetailer_prompt": "face, <lora:made_up:1>", "steps": 20}, "seed": 2}

    prompt, negative, filtered, left_out = fit_switched_rework(
        "made_up_xl.safetensors",
        _KLEIN,
        "a fox, <lora:made_up:1>",
        "blur, <lora:other_up:1>",
        config,
    )

    assert (prompt, negative) == ("a fox", "blur")
    assert filtered == {"adetailer": {"adetailer_prompt": "face", "steps": 20}, "seed": 2}
    assert config["adetailer"]["adetailer_prompt"] == "face, <lora:made_up:1>"  # the input is kept
    assert [name for _kind, name in left_out] == ["made_up", "other_up"]


def test_the_same_checkpoint_is_not_filtered():
    assert fit_switched_rework(_KLEIN, _KLEIN, "a, <lora:made_up:1>", "", {})[0::3] == (
        "a, <lora:made_up:1>",
        {},
    )
