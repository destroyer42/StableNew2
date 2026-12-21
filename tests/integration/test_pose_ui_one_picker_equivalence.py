"""POSE-UI-ONE-PICKER: a legacy-declared slot and its converted pose unit compile to the same frozen input and wire unit."""

from __future__ import annotations

import pytest

from src.conditioning.controlnet import FrozenControlNet, convert_legacy_slot
from src.conditioning.openpose_snapshot import FrozenOpenPose, verify_frozen
from src.image_backends.forge_controlnet import build_unit
from tests.integration import test_pr_img_cnet_220 as cnet_220
from tests.pipeline.test_openpose_compile_210 import POSE_B, _slot

harness = cnet_220.harness

SETTINGS = {
    **POSE_B,
    "guidance_start": 0.1,
    "control_mode": "ControlNet is more important",
    "resize_mode": "Crop and Resize",
}


def test_the_converted_unit_freezes_and_sends_the_same_as_the_legacy_path(harness) -> None:
    legacy_njr = harness.build([_slot(0, "a person", controlnet_openpose=SETTINGS)])[0]
    converted, did_convert = convert_legacy_slot(SETTINGS, None)
    assert did_convert
    unit_njr = harness.build([_slot(0, "a person", controlnet_units=converted)])[0]

    legacy = FrozenOpenPose.from_config(legacy_njr.config["controlnet_openpose"])
    (unit,) = FrozenControlNet.from_config(unit_njr.config["controlnet_units"]).units

    # The same reference, hashes and settings are frozen; only the declaration's wrapper differs.
    assert unit.modality == "openpose" and unit.module == "None"
    assert unit.image.to_config() == legacy.to_config()
    # The Forge wire unit is built by the same function from the same record and model.
    model = SETTINGS["model"]
    assert build_unit(
        unit.image, model=model, image_bytes=verify_frozen(unit.image), module=unit.module
    ) == build_unit(legacy, model=model, image_bytes=verify_frozen(legacy))


def test_legacy_and_converted_slots_report_the_same_executability(harness) -> None:
    converted, _ = convert_legacy_slot({**SETTINGS, "asset": "Gone/vanished.png"}, None)
    with pytest.raises(ValueError) as legacy_error:
        harness.build(
            [_slot(0, "a person", controlnet_openpose={**SETTINGS, "asset": "Gone/vanished.png"})]
        )
    with pytest.raises(ValueError) as unit_error:
        harness.build([_slot(0, "a person", controlnet_units=converted)])
    assert "vanished" in str(legacy_error.value) and "vanished" in str(unit_error.value)
