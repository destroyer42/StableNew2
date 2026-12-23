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
    # InstantID is one choice; either half's missing file makes it unavailable, by name.
    instantid = by_key[face.INSTANTID_MODEL]
    assert not instantid.available and "InstantID" in instantid.say()
    for half in (face.INSTANTID_MODEL, face.INSTANTID_KEYPOINTS_MODEL):
        assert any(half in item for item in instantid.missing)
    assert face.INSTANTID_KEYPOINTS_MODEL not in by_key
    (root / f"{face.INSTANTID_MODEL}.safetensors").write_bytes(b"x")
    half_there = {c.key: c for c in face.face_model_choices(root, None)}[face.INSTANTID_MODEL]
    assert half_there.missing == (
        f"models/ControlNet/{face.INSTANTID_KEYPOINTS_MODEL}.safetensors",
    )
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


# ------------------------------------------------------------------ InstantID: one choice, both halves


def _choose(panel: ControlNetUnitsPanel, model: str) -> None:
    panel.variables["model"].set(model)
    panel._edit()


def _instantid(panel: ControlNetUnitsPanel) -> list[dict[str, Any]]:
    panel.add_unit("identity")
    panel._on_map_picked("ref.png")
    _choose(panel, face.INSTANTID_MODEL)
    return _units(panel)


def test_choosing_instantid_makes_both_halves_with_its_own_defaults(panel) -> None:
    units = _instantid(panel)
    assert units == face.new_identity_units("ref.png", model=face.INSTANTID_MODEL)
    adapter, keypoints = units
    assert (adapter["weight"], adapter["guidance_start"], adapter["guidance_end"]) == (
        0.6,
        0.0,
        1.0,
    )
    assert (keypoints["weight"], keypoints["guidance_start"], keypoints["guidance_end"]) == (
        0.7,
        0.0,
        0.6,
    )
    assert len(panel.unit_combo.cget("values")) == 1  # the user handles one unit
    assert panel.instantid_frame.winfo_manager() == "grid"
    parse_units(panel.get_declaration())

    panel._on_map_picked("other.png")
    assert [u["asset"] for u in _units(panel)] == ["other.png", "other.png"]
    panel.enabled_var.set(False)
    panel._edit()
    assert [u["enabled"] for u in _units(panel)] == [False, False]


def test_switching_away_or_removing_takes_both_halves(panel) -> None:
    _instantid(panel)
    _choose(panel, face.DEFAULT_MODEL)
    assert _units(panel) == [face.new_identity_unit("ref.png")]  # weight 0.8 again
    assert not panel.instantid_frame.winfo_manager()
    _choose(panel, face.INSTANTID_MODEL)
    panel.remove_unit()
    assert panel.get_declaration() is None


def test_a_strength_the_user_set_stays_when_the_model_changes(panel) -> None:
    panel.add_unit("identity")
    panel.variables["weight"].set("0.5")
    panel._edit()
    _choose(panel, face.INSTANTID_MODEL)
    assert _units(panel)[0]["weight"] == 0.5


def test_the_keypoints_numbers_can_be_changed_and_are_range_checked(panel) -> None:
    _instantid(panel)
    panel.keypoint_vars["weight"].set("0.5")
    panel.keypoint_vars["guidance_end"].set("0.8")
    panel._edit_keypoints()
    adapter, keypoints = _units(panel)
    assert (keypoints["weight"], keypoints["guidance_end"]) == (0.5, 0.8)
    assert adapter["weight"] == 0.6
    panel.keypoint_vars["guidance_start"].set("0.9")
    panel._edit_keypoints()
    assert _units(panel)[1]["guidance_start"] == 0.0
    assert "guidance start must be lower" in panel.notice_var.get()


def test_the_pair_moves_as_one_beside_a_pose_and_a_fourth_unit_is_refused(panel) -> None:
    _instantid(panel)
    panel.add_unit("openpose")
    assert [u["modality"] for u in _units(panel)] == ["identity", "identity_keypoints", "openpose"]
    panel.move_up()
    assert [u["modality"] for u in _units(panel)] == ["openpose", "identity", "identity_keypoints"]
    panel.move_down()
    assert [u["modality"] for u in _units(panel)] == ["identity", "identity_keypoints", "openpose"]

    panel.set_declaration(
        {
            "contract": CONTRACT,
            "units": [
                face.new_identity_unit("ref.png"),
                *(
                    {**face.new_identity_unit("p.png"), "modality": m}
                    for m in ("openpose", "depth")
                ),
            ],
        }
    )
    before = panel.get_declaration()
    _choose(panel, face.INSTANTID_MODEL)
    assert panel.get_declaration() == before
    assert "remove a pose or structure unit first" in panel.notice_var.get()


def test_instantid_is_never_the_default_face_model(panel, tmp_path: Path) -> None:
    for half in (face.INSTANTID_MODEL, face.INSTANTID_KEYPOINTS_MODEL):
        (tmp_path / f"{half}.safetensors").write_bytes(b"x")
    panel._faces = face.face_model_choices(tmp_path, None)
    panel._loaded = True
    assert panel._face_default() == face.DEFAULT_MODEL == "ip-adapter-faceid-plusv2_sdxl"
    panel.add_unit("identity")
    assert list(panel.model_combo.cget("values")) == [face.INSTANTID_MODEL]


def test_the_cfg_is_shown_and_only_the_button_changes_it(panel) -> None:
    asked: list[float] = []

    def use(value: float) -> bool:
        asked.append(value)
        panel.set_run_cfg(value, use)
        return True

    panel.set_run_cfg(7.0, use)
    _instantid(panel)
    assert not asked and "CFG 7 " in panel.cfg_note_var.get()
    panel.use_cfg_button.invoke()
    assert asked == [4.5] and "has that CFG now" in panel.cfg_note_var.get()
    assert str(panel.use_cfg_button.cget("state")) == "disabled"
    panel.set_run_cfg(7.0, lambda _value: False)
    panel.use_cfg_button.invoke()
    assert "sets its own CFG" in panel.notice_var.get()


def test_the_window_links_the_base_cfg_field_to_the_editor(panel, tk_root) -> None:
    import tkinter as tk
    from tkinter import ttk
    from types import SimpleNamespace

    from src.gui.controlnet_base_settings import wire_run_cfg

    base = SimpleNamespace(cfg_var=tk.DoubleVar(tk_root, 7.0), _cfg_spin=ttk.Spinbox(tk_root))
    wire_run_cfg(base, panel)
    _instantid(panel)
    assert base.cfg_var.get() == 7.0
    panel.use_cfg_button.invoke()
    assert base.cfg_var.get() == 4.5
    base.cfg_var.set(6.0)
    assert "CFG 6 " in panel.cfg_note_var.get()
    base._cfg_spin.configure(state="disabled")
    panel.use_cfg_button.invoke()
    assert base.cfg_var.get() == 6.0


def test_the_face_picture_list_and_readiness_use_the_reference_folder(panel) -> None:
    from src.conditioning.openpose_catalog import LibraryEntry

    panel._references = (LibraryEntry("ref.png", 10, "d" * 64),)
    panel._loaded = True
    _instantid(panel)
    assert panel.browser.visible_identities() == ["ref.png"]
    assert "is not a documented Face reference model" not in panel.status_var.get()
    panel._on_map_picked("gone.png")
    assert "not in the face reference folder" in panel.status_var.get()


def test_the_preview_lines_name_both_halves_and_the_keypoints_range() -> None:
    from src.gui_v2.controlnet_guidance import ordered_summary

    units = face.new_identity_units("ref.png", model=face.INSTANTID_MODEL)
    text = str(ordered_summary({"contract": CONTRACT, "units": units}))
    assert "instant-id_face-adapter_sdxl, strength 0.6" in text
    assert "instant-id_controlnet_sdxl, strength 0.7, guidance 0 to 0.6" in text
