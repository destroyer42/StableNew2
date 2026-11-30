"""A re-work runs the ADetailer settings the stage card shows.

``PromptPackInfo`` carries no config, so with "Override pack configs with current stages" off the reprocess builder
used to fall through to its hard-coded ADetailer values (confidence 0.69, denoise 0.25, 12 steps) for every phone
fix and Review re-work, and with it on it kept only nine face keys.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from src.pipeline.reprocess_builder import ReprocessJobBuilder, ReprocessSourceItem
from src.utils.prompt_packs import PromptPackInfo
from tests.helpers.app_controller_factory import make_test_app_controller

_CARD: dict[str, Any] = {
    "adetailer_model": "face_yolov8n.pt",
    "adetailer_confidence": 0.3,
    "adetailer_denoise": 0.44,
    "adetailer_steps": 24,
    "adetailer_cfg": 5.0,
    "adetailer_sampler": "DPM++ 2M",
    "ad_inpaint_only_masked": True,
    "ad_inpaint_only_masked_padding": 48,
    "ad_mask_k_largest": 0,
    "adetailer_hands_denoise": 0.31,
    "adetailer_hands_steps": 18,
    "ad_hands_padding": 40,
}


def _controller(tmp_path: Any, *, override: bool, pack_selected: bool) -> Any:
    controller = make_test_app_controller()
    controller._append_log = lambda _line: None
    controller.override_pack_config_enabled = override
    card = SimpleNamespace(to_config_dict=lambda: dict(_CARD))
    controller._get_stage_cards_panel = lambda: SimpleNamespace(adetailer_card=card)
    if pack_selected:
        controller.packs = [PromptPackInfo(name="pack-a", path=tmp_path / "pack-a.txt")]
        controller._selected_pack_index = 0
    return controller


@pytest.mark.parametrize("override", [False, True])
@pytest.mark.parametrize("pack_selected", [False, True])
def test_a_rework_uses_every_adetailer_card_setting(
    tmp_path: Any, override: bool, pack_selected: bool
) -> None:
    config = _controller(
        tmp_path, override=override, pack_selected=pack_selected
    ).build_reprocess_config(["adetailer"])

    assert {key: config["adetailer"].get(key) for key in _CARD} == _CARD
    assert config["adetailer_denoising_strength"] == 0.44
    assert config["adetailer_steps"] == 24
    # Whether the stage runs is the request's choice, not the card's.
    assert "adetailer_enabled" not in config["adetailer"]


def test_the_compiled_rework_job_carries_the_card_settings(tmp_path: Any) -> None:
    fallback = _controller(tmp_path, override=False, pack_selected=False).build_reprocess_config(
        ["adetailer"]
    )
    source = tmp_path / "source.png"
    source.write_bytes(b"png")

    plan = ReprocessJobBuilder().build_grouped_reprocess_jobs(
        items=[ReprocessSourceItem(input_image_path=str(source))],
        stages=["adetailer"],
        fallback_config=fallback,
        output_dir=str(tmp_path / "out"),
    )

    (job,) = plan.jobs
    (stage,) = job.stage_chain
    assert (stage.denoising_strength, stage.steps, stage.cfg_scale) == (0.44, 24, 5.0)
    assert {key: stage.extra.get(key) for key in _CARD} == _CARD
