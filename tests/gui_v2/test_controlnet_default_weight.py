"""CNET-DEFAULT-WEIGHT: new Canny and Depth units start at 0.5; OpenPose and old saved units stay at 1.0."""

from __future__ import annotations

import pytest

from src.conditioning.openpose import DEFAULT_WEIGHT
from src.gui_v2 import controlnet_guidance as g


def test_the_global_default_keeps_its_meaning():
    assert DEFAULT_WEIGHT == 1.0


@pytest.mark.parametrize(
    ("modality", "expected"), [("canny", 0.5), ("depth", 0.5), ("openpose", 1.0)]
)
def test_a_new_unit_starts_at_its_modalitys_default(modality, expected):
    assert g.default_weight(modality) == expected
    assert g.new_unit(modality)["weight"] == expected


def test_unknown_modality_and_face_unit_defaults_are_untouched():
    assert g.default_weight("future") == 1.0
    assert g.default_weight(None) == 1.0
    from src.conditioning import identity_unit

    assert identity_unit.DEFAULT_WEIGHT == 0.8


def test_an_old_unit_without_a_weight_still_reads_as_one_and_compiles_the_same():
    from src.conditioning.controlnet import CONTRACT, UNIT_CONTRACT, parse_units

    def pack(**extra):
        unit = {
            "contract": UNIT_CONTRACT,
            "modality": "canny",
            "enabled": True,
            "asset": "Standing/relaxed.png",
            "model": "diffusers_xl_canny_full",
            **extra,
        }
        return {"contract": CONTRACT, "units": [unit]}

    old = parse_units(pack())[0]
    explicit_one = parse_units(pack(weight=1.0))[0]
    assert old.to_dict()["weight"] == 1.0
    assert old == explicit_one and old.to_dict() == explicit_one.to_dict()


def test_help_text_says_the_default_and_why():
    assert "0.5" in g.STRENGTH_HELP and "blind" in g.STRENGTH_HELP and "Pose" in g.STRENGTH_HELP
