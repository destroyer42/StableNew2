"""REFPACK-IDENTITY-UNIT: the PC units editor adds, shows and edits a face-reference unit; it equals arm A2's JSON."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from src.assets.controlnet_identity import IDENTITY_MODELS, ROOT_CONTROLNET_DIR
from src.conditioning import identity_unit as face
from src.conditioning.controlnet import CONTRACT, parse_units
from src.gui.widgets.controlnet_units_panel import ControlNetUnitsPanel
from src.gui_v2.controlnet_guidance import modality_label, unit_choice_label
from tools.qualification.char_lib_cls1 import compile as cls1_compile
from tools.qualification.char_lib_cls1 import plan as plan_mod


def test_identity_unit_equals_arm_a2_hand_written_unit() -> None:
    plan = plan_mod.load_plan()
    spec = plan["arms"]["A2"]["identity_units"][0]
    handwritten = cls1_compile._unit(
        spec, "ref.png", modality="identity", model=spec["model"], preprocessor=spec["preprocessor"]
    )
    made = face.new_identity_unit("ref.png")
    assert made == handwritten
    parse_units({"contract": CONTRACT, "units": [made]})


def test_order_identity_first_and_pose_unit_is_kept() -> None:
    pose = {"modality": "openpose"}
    ident = face.new_identity_unit("ref.png")
    assert face.order_identity_first([pose, ident]) == [ident, pose]


def test_choices_offer_only_installed_and_say_what_is_missing(tmp_path: Path) -> None:
    root = tmp_path / "ControlNet"
    root.mkdir()
    (root / "ip-adapter-faceid-plusv2_sdxl.safetensors").write_bytes(b"x")
    forge = tmp_path / "forge"
    forge.mkdir()
    by_key = {c.key: c for c in face.face_model_choices(root, forge)}
    faceid = by_key["ip-adapter-faceid-plusv2_sdxl"]
    assert not faceid.available  # encoder and insightface files are not in the forge folder
    assert any("CLIP-ViT-H-14" in item for item in faceid.missing)
    assert "missing" in faceid.say()
    # Without a forge folder only the adapter is checkable, and that is said.
    unknown = {c.key: c for c in face.face_model_choices(root, None)}[
        "ip-adapter-faceid-plusv2_sdxl"
    ]
    assert unknown.available and unknown.unchecked
    assert "instant-id_face-adapter_sdxl" not in by_key  # InstantID is two units: not offered here
    assert set(by_key) <= set(IDENTITY_MODELS)
    assert ROOT_CONTROLNET_DIR


@pytest.fixture
def panel(tk_root):
    widget = ControlNetUnitsPanel(tk_root, runner=lambda w, d: d(w(), None), lazy=True)
    widget.pack()
    yield widget
    widget.destroy()


def _units(panel: ControlNetUnitsPanel) -> list[dict[str, Any]]:
    return panel.get_declaration()["units"]


def test_panel_adds_identity_first_with_design_defaults(panel) -> None:
    panel.add_buttons["openpose"].invoke()
    panel.add_buttons["identity"].invoke()
    units = _units(panel)
    assert [u["modality"] for u in units] == ["identity", "openpose"]
    assert units[0] == face.new_identity_unit("", model=units[0]["model"])
    assert (units[0]["weight"], units[0]["guidance_start"], units[0]["guidance_end"]) == (
        0.8,
        0.0,
        1.0,
    )
    assert modality_label("identity") == "Face reference"
    assert unit_choice_label(0, units[0]) == "Unit 1: Face reference (no picture)"
    assert panel.modality_label_var.get() == "Face reference"
    # a second identity unit is refused
    panel.add_unit("identity")
    assert [u["modality"] for u in _units(panel)] == ["identity", "openpose"]


def test_panel_lists_only_installed_models_and_edits_the_unit(panel, tmp_path: Path) -> None:
    root = tmp_path / "ControlNet"
    root.mkdir()
    (root / "ip-adapter-plus-face_sdxl_vit-h.safetensors").write_bytes(b"x")
    panel._faces = face.face_model_choices(root, None)
    panel._loaded = True
    panel.add_unit("identity")
    assert panel._face_default() == "ip-adapter-plus-face_sdxl_vit-h"
    assert list(panel.model_combo.cget("values")) == ["ip-adapter-plus-face_sdxl_vit-h"]
    assert "ip-adapter-faceid-plusv2_sdxl: missing" in panel.model_hint_var.get()

    panel._on_map_picked("ref.png")
    panel.variables["model"].set("ip-adapter-faceid-plusv2_sdxl")
    panel.variables["weight"].set("0.65")
    panel._edit()
    (unit,) = _units(panel)
    assert unit["asset"] == "ref.png" and unit["weight"] == 0.65
    assert unit["model"] == "ip-adapter-faceid-plusv2_sdxl"
    assert unit["preprocessor"] == face.preprocessor_for("ip-adapter-faceid-plusv2_sdxl")
    parse_units(panel.get_declaration())
