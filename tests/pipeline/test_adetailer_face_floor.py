"""The built-in ADetailer face minimum mask ratio is 0.0 (owner decision, 2026-12-02): no face is too small."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

import pytest

from src.gui.stage_cards_v2 import adetailer_stage_card_v2 as card_module
from src.pipeline.adetailer_profiles import suggested_profile
from src.pipeline.executor import Pipeline
from src.refinement.refinement_policy_registry import NoOpRefinementPolicyRegistry


@pytest.mark.parametrize("mode", ["single", "multiple"])
def test_suggested_profiles_have_no_face_floor_and_keep_the_hand_floor(mode):
    profile = suggested_profile(mode)
    assert profile["ad_mask_min_ratio"] == 0.0
    assert profile["ad_hands_mask_min_ratio"] == 0.003


@pytest.mark.parametrize("scale_band", ["micro", "small"])
def test_small_face_recovery_policies_never_raise_the_face_floor(scale_band):
    bundle = NoOpRefinementPolicyRegistry().build_decision_bundle(
        mode="adetailer",
        observation={"subject_assessment": {"scale_band": scale_band}},
    )
    assert bundle.applied_overrides["ad_mask_min_ratio"] == 0.0


def test_executor_falls_back_to_no_face_floor(isolated_cwd, monkeypatch):
    monkeypatch.setattr(
        Pipeline,
        "_ensure_runtime_admissible",
        lambda *_a, **_k: {"status": "healthy", "reasons": []},
    )
    pipeline = Pipeline(Mock(), Mock())
    with (
        patch.object(pipeline, "_load_image_base64", return_value="b64"),
        patch.object(
            pipeline, "_generate_images_with_progress", return_value={"images": ["r"]}
        ) as generate,
        patch("src.pipeline.executor.save_image_from_base64", return_value=Path("out/test.png")),
        patch("builtins.open", MagicMock()),
    ):
        pipeline.run_adetailer(
            Path("input.png"),
            "prompt",
            "negative",
            {"adetailer_enabled": True, "enable_hands_pass": True},
            Path("out"),
            "test",
        )
    face, hands = generate.call_args.args[1]["alwayson_scripts"]["ADetailer"]["args"][2:]
    assert face["ad_mask_min_ratio"] == 0.0
    assert hands["ad_mask_min_ratio"] == 0.003


@pytest.mark.gui
def test_card_defaults_and_falls_back_to_no_face_floor(tk_root, monkeypatch):
    monkeypatch.setattr(
        card_module,
        "configured_adetailer_detector_fallbacks",
        lambda: (("face_yolov8n.pt",), ("hand_yolov8n.pt",)),
    )
    card = card_module.ADetailerStageCardV2(tk_root)
    assert card.to_config_dict()["ad_mask_min_ratio"] == 0.0
    assert card.to_config_dict()["ad_hands_mask_min_ratio"] == 0.003

    card.face_mask_min_ratio_var.set(0.02)
    card.load_from_dict({"enable_face_pass": True})  # no saved floor
    assert card.to_config_dict()["ad_mask_min_ratio"] == 0.0

    card.load_from_dict({"ad_mask_min_ratio": 0.01})  # a saved value is still honored
    assert card.to_config_dict()["ad_mask_min_ratio"] == 0.01
