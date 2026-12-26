from typing import Any

import pytest

from src.controller.app_controller_services.gui_config_service import (
    PackDraftConfig,
    build_stage_overrides,
)
from src.gui.stage_cards_v2.adetailer_stage_card_v2 import ADetailerStageCardV2


def test_build_stage_overrides_from_current_config_preserves_adetailer_pass_local_fields() -> None:
    current_config = {
        "adetailer": {
            "adetailer_enabled": True,
            "adetailer_checkpoint_model": "juggernautXL_ragnarokBy.safetensors",
            "adetailer_model": "mediapipe_face_full",
            "adetailer_confidence": 0.29,
            "adetailer_denoise": 0.13,
            "adetailer_steps": 7,
            "adetailer_cfg": 4.0,
            "adetailer_sampler": "DPM++ 2M",
            "adetailer_scheduler": "inherit",
            "enable_face_pass": False,
            "ad_inpaint_only_masked": False,
            "ad_use_inpaint_width_height": True,
            "ad_inpaint_width": 768,
            "ad_inpaint_height": 1024,
            "adetailer_hands_model": "hand_yolov8s.pt",
            "enable_hands_pass": False,
            "ad_hands_enabled": False,
            "ad_hands_inpaint_only_masked": True,
            "ad_hands_use_inpaint_width_height": True,
            "ad_hands_inpaint_width": 768,
            "ad_hands_inpaint_height": 1024,
        }
    }

    bundle = build_stage_overrides(current_config)

    assert bundle.adetailer is not None
    assert bundle.adetailer.checkpoint_model == "juggernautXL_ragnarokBy.safetensors"
    assert bundle.adetailer.enable_face_pass is False
    assert bundle.adetailer.use_inpaint_width_height is True
    assert bundle.adetailer.inpaint_width == 768
    assert bundle.adetailer.inpaint_height == 1024
    assert bundle.adetailer.hands_model == "hand_yolov8s.pt"
    assert bundle.adetailer.enable_hands_pass is False
    assert bundle.adetailer.hands_inpaint_only_masked is True
    assert bundle.adetailer.hands_use_inpaint_width_height is True
    assert bundle.adetailer.hands_inpaint_width == 768
    assert bundle.adetailer.hands_inpaint_height == 1024


#: Every key the card saves only when it is on or changed, with a value to save.
SAVED_WHEN_SET = {
    "enable_eye_pass": True,
    "adetailer_eyes_denoise": 0.35,
    "adetailer_eyes_prompt": "green eyes",
    "adetailer_eyes_negative_prompt": "red eyes",
    "adetailer_klein_face_pass": True,
    "adetailer_keep_character_lora": True,
}


def _merged(card: dict[str, Any], pack: dict[str, Any]) -> dict[str, Any]:
    """The run's ADetailer section with "Override pack configs" on."""

    on = {"adetailer_enabled": True, "adetailer_model": "face_yolov8n.pt"}
    draft = PackDraftConfig(
        base_config={},
        global_prompt_policy={
            "positive_enabled": False,
            "positive_text": "",
            "negative_enabled": False,
            "negative_text": "",
        },
        stage_overrides=build_stage_overrides({"adetailer": {**on, **card}}),
    )
    return draft.merge({"adetailer": {**on, **pack}})["adetailer"]


def test_what_the_card_switches_on_reaches_a_run_that_overrides_the_pack() -> None:
    merged = _merged(SAVED_WHEN_SET, {})
    assert {key: merged.get(key) for key in SAVED_WHEN_SET} == SAVED_WHEN_SET


def test_what_the_card_has_off_is_off_although_the_pack_was_saved_with_it_on() -> None:
    assert not set(SAVED_WHEN_SET) & set(_merged({}, SAVED_WHEN_SET))


def test_the_card_replaces_the_words_and_strength_of_the_pack_one_by_one() -> None:
    card = {"enable_eye_pass": True, "adetailer_eyes_prompt": "blue eyes"}
    merged = _merged(card, SAVED_WHEN_SET)
    assert {key: merged[key] for key in SAVED_WHEN_SET if key in merged} == card


@pytest.mark.gui
def test_the_real_card_saves_only_keys_the_override_carries(tk_root) -> None:
    untouched = ADetailerStageCardV2(tk_root).to_config_dict()
    card = ADetailerStageCardV2(tk_root)
    card.keep_character_lora_var.set(True)
    card.klein_face_pass_var.set(True)
    card.eyes.load(SAVED_WHEN_SET)
    saved = card.to_config_dict()
    assert {key: saved[key] for key in set(saved) - set(untouched)} == SAVED_WHEN_SET
    assert {key: _merged(saved, {}).get(key) for key in SAVED_WHEN_SET} == SAVED_WHEN_SET
