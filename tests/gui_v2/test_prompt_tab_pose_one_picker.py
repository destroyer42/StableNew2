"""POSE-UI-ONE-PICKER: the Conditioning tab has one pose picker (the ordered units); legacy OpenPose becomes a unit."""

from __future__ import annotations

import json
from pathlib import Path
from tkinter import ttk
from typing import Any

import pytest

from src.assets.compatibility import CompatibilityProfile, CompatibilityStatus, ModelFamily
from src.conditioning.controlnet import CONTRACT, UNIT_CONTRACT, convert_legacy_slot, parse_units
from src.conditioning.openpose import new_declaration
from src.gui.models.prompt_pack_model import PromptPackModel
from src.gui.views.prompt_tab_frame_v2 import PromptTabFrame
from src.gui.widgets.controlnet_units_panel import CONVERTED_NOTE
from src.gui_v2.controlnet_guidance import describe_readiness, new_unit, unit_choice_label
from src.gui_v2.model_policy_projection import project_model_controls
from src.image_backends import model_policy as mp

pytestmark = pytest.mark.gui

SDXL = "juggernaut.safetensors"
CN = "xinsir_openpose_sdxl"
_SDXL_EVIDENCE = CompatibilityProfile(CompatibilityStatus.RESOLVED, ModelFamily.SDXL, ())
LEGACY = {
    **new_declaration("Standing/relaxed.png", model=CN),
    "weight": 0.7,
    "guidance_start": 0.2,
    "guidance_end": 0.8,
    "control_mode": "ControlNet is more important",
    "resize_mode": "Crop and Resize",
    "enabled": False,
}


def _pack_file(tmp_path: Path, **slot_fields: Any) -> Path:
    path = tmp_path / "packs" / "legacy.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    document = {
        "schema_version": 1,
        "pack_data": {
            "name": "legacy",
            "slots": [{"index": 0, "text": "a person", "negative": "", **slot_fields}],
            "matrix": {"enabled": False, "mode": "fanout", "limit": 8, "slots": []},
        },
        "preset_data": {},
    }
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def _saved_slot(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))["pack_data"]["slots"][0]


@pytest.fixture
def tab(tk_root, tmp_path: Path):
    frame = PromptTabFrame(tk_root, packs_dir=tmp_path / "packs")
    frame.workspace_state.new_pack("Pose", slot_count=3)
    frame._refresh_editor()
    yield frame
    frame.destroy()


def _labelframe_titles(widget) -> list[str]:
    titles = [str(widget.cget("text"))] if isinstance(widget, ttk.LabelFrame) else []
    for child in widget.winfo_children():
        titles.extend(_labelframe_titles(child))
    return titles


def test_the_editor_has_no_legacy_openpose_section(tab) -> None:
    assert not hasattr(tab, "openpose_picker")
    titles = _labelframe_titles(tab.conditioning_scroll.inner)
    assert any("ordered units" in title for title in titles)
    assert not any(title.startswith("ControlNet OpenPose") for title in titles)


def test_a_legacy_slot_converts_on_load_to_one_pose_unit_with_every_setting(
    tab, tmp_path: Path
) -> None:
    frame = tab
    frame.workspace_state.load_pack(_pack_file(tmp_path, controlnet_openpose=LEGACY))
    frame._refresh_editor()
    picker = frame.controlnet_picker

    declaration = picker.get_declaration()
    assert declaration["contract"] == CONTRACT and len(declaration["units"]) == 1
    unit = declaration["units"][0]
    assert (
        unit["contract"] == UNIT_CONTRACT
        and unit["modality"] == "openpose"
        and unit["preprocessor"] == "None"
    )
    carried = {key: value for key, value in LEGACY.items() if key != "contract"}
    assert {key: unit[key] for key in carried} == carried
    assert parse_units(declaration)[0].settings.weight == 0.7
    assert (
        picker.legacy_var.get() == CONVERTED_NOTE and picker.legacy_frame.winfo_manager() == "grid"
    )
    assert all(str(button.cget("state")) == "normal" for button in picker.add_buttons.values())
    slot = frame.workspace_state.get_slot(0)
    assert slot.openpose is None and slot.controlnet_units == declaration
    assert frame.workspace_state.dirty is False  # a load, not an edit
    assert (
        _saved_slot(tmp_path / "packs" / "legacy.json")["controlnet_openpose"] == LEGACY
    )  # disk untouched


def test_saving_a_converted_slot_writes_units_only_and_clears_the_note(tab, tmp_path: Path) -> None:
    frame = tab
    path = _pack_file(tmp_path, controlnet_openpose=LEGACY)
    frame.workspace_state.load_pack(path)
    frame._refresh_editor()
    expected = frame.controlnet_picker.get_declaration()

    frame.workspace_state.save_current_pack()

    saved = _saved_slot(path)
    assert "controlnet_openpose" not in saved and saved["controlnet_units"] == expected
    assert frame.workspace_state.get_slot(0).legacy_converted is False
    frame.workspace_state.load_pack(path)  # reloading the saved pack: units, no note
    frame._refresh_editor()
    assert frame.controlnet_picker.get_declaration() == expected
    assert frame.controlnet_picker.legacy_frame.winfo_manager() == ""


def test_a_units_only_slot_loads_unchanged_without_a_note(tab, tmp_path: Path) -> None:
    frame = tab
    units = {
        "contract": CONTRACT,
        "units": [
            {**LEGACY, "contract": UNIT_CONTRACT, "modality": "depth", "preprocessor": "None"}
        ],
    }
    frame.workspace_state.load_pack(_pack_file(tmp_path, controlnet_units=units))
    frame._refresh_editor()

    assert frame.controlnet_picker.get_declaration() == units
    assert frame.controlnet_picker.legacy_var.get() == ""
    assert frame.workspace_state.get_slot(0).legacy_converted is False


def test_a_legacy_value_joins_existing_units_when_there_is_room(tab, tmp_path: Path) -> None:
    frame = tab
    depth = {
        **new_declaration("Depth/room.png", model="diffusers_xl_depth_full"),
        "contract": UNIT_CONTRACT,
        "modality": "depth",
    }
    units = {"contract": CONTRACT, "units": [depth]}
    frame.workspace_state.load_pack(
        _pack_file(tmp_path, controlnet_openpose=LEGACY, controlnet_units=units)
    )
    frame._refresh_editor()

    shown = frame.controlnet_picker.get_declaration()["units"]
    assert [unit["modality"] for unit in shown] == ["openpose", "depth"] and shown[1] == depth


def test_unconvertible_input_is_kept_and_never_dropped() -> None:
    assert convert_legacy_slot(None, None) == (None, False)
    assert convert_legacy_slot("garbage", None) == (None, False)
    broken = {"contract": CONTRACT, "units": "nope"}
    assert convert_legacy_slot(LEGACY, broken) == (broken, False)


def test_the_converted_slot_stays_an_ordinary_slot_after_slot_navigation(
    tab, tmp_path: Path
) -> None:
    frame = tab
    frame.workspace_state.load_pack(_pack_file(tmp_path, controlnet_openpose=LEGACY))
    frame._refresh_editor()
    before = frame.workspace_state.get_slot(0).controlnet_units
    for index in (1, 0):
        frame.workspace_state.set_current_slot_index(index)
        frame._refresh_editor()
    assert frame.workspace_state.get_slot(0).controlnet_units == before
    assert frame.workspace_state.dirty is False


def test_a_unit_without_a_map_is_marked_and_the_error_names_the_unit_kind() -> None:
    mapped = {
        **new_declaration("Standing/relaxed.png", model=CN),
        "contract": UNIT_CONTRACT,
        "modality": "openpose",
    }
    empty = new_unit("depth", model="diffusers_xl_depth_full")
    assert unit_choice_label(0, mapped) == "Unit 1: Pose / Body Position"
    assert unit_choice_label(1, empty) == "Unit 2: Depth / Spatial Layout (no map)"

    readiness = describe_readiness({"contract": CONTRACT, "units": [empty, mapped]})
    assert (
        "Cannot execute: unit 1 (Depth / Spatial Layout): no reference map chosen yet"
        in readiness.text
    )
    assert "ControlNet unit 1" not in readiness.text


def test_the_unit_selector_shows_the_no_map_mark(tab) -> None:
    picker = tab.controlnet_picker
    picker.add_buttons["openpose"].invoke()
    assert "(no map)" in picker.unit_combo.cget("values")[0]
    picker._on_map_picked("Standing/relaxed.png")
    assert "(no map)" not in picker.unit_combo.cget("values")[0]


def test_a_model_switch_updates_the_unit_target_without_touching_the_unit(
    tab, tmp_path: Path
) -> None:
    frame = tab
    frame.workspace_state.load_pack(_pack_file(tmp_path, controlnet_openpose=LEGACY))
    frame._refresh_editor()
    saved = frame.controlnet_picker.get_declaration()
    projection = project_model_controls(
        mp.resolve_model_policy(SDXL, family_lookup=lambda name: {SDXL: _SDXL_EVIDENCE}.get(name)),
        "forge_webui",
        model_name=SDXL,
    )

    frame.on_model_projection(projection)

    assert frame.controlnet_picker.get_declaration() == saved
    assert frame.workspace_state.get_slot(0).controlnet_units == saved


def test_the_preview_lists_the_units_and_redacts_a_flagged_name_in_sfw_mode(tab) -> None:
    frame = tab
    assert "CONTROLNET UNITS" not in frame.meta_text.get("1.0", "end")
    unit = {
        **new_declaration("Gone/nude pose.png", model=CN),
        "contract": UNIT_CONTRACT,
        "modality": "openpose",
    }
    frame.workspace_state.set_slot_controlnet_units(0, {"contract": CONTRACT, "units": [unit]})
    frame._refresh_editor()
    frame._refresh_metadata()
    assert "Gone/nude pose.png" in frame.meta_text.get("1.0", "end")
    frame.on_content_visibility_mode_changed("sfw")

    text = frame.meta_text.get("1.0", "end")

    assert "CONTROLNET UNITS" in text
    assert "nude" not in text.lower().replace("hidden in sfw", "")


def test_the_model_round_trip_converts_without_a_gui(tmp_path: Path) -> None:
    path = _pack_file(tmp_path, controlnet_openpose=LEGACY)
    pack = PromptPackModel.load_from_file(path)
    assert pack.slots[0].openpose is None and pack.slots[0].legacy_converted is True
    pack.save_to_file()
    assert "controlnet_openpose" not in _saved_slot(path)


_DEPTH = {
    **new_declaration("Depth/room.png", model="diffusers_xl_depth_full"),
    "contract": UNIT_CONTRACT,
    "modality": "depth",
}
_FULL = {"contract": CONTRACT, "units": [{**_DEPTH, "modality": "openpose"}] * 2}


@pytest.mark.parametrize(
    "old,units",
    [(LEGACY, _FULL), ("garbage", None), (LEGACY, {"contract": CONTRACT, "units": "nope"})],
    ids=["no-room", "not-a-mapping", "unreadable-units"],
)
def test_an_old_value_that_stayed_is_shown_and_removed_only_by_its_button(
    tab, tmp_path: Path, old: Any, units: Any
) -> None:
    frame = tab
    fields = {"controlnet_openpose": old}
    if units is not None:
        fields["controlnet_units"] = units
    path = _pack_file(tmp_path, **fields)
    frame.workspace_state.load_pack(path)
    frame._refresh_editor()
    picker = frame.controlnet_picker

    assert "old OpenPose reference" in picker.legacy_var.get()
    assert picker.remove_legacy_button.winfo_manager() == "pack"
    assert frame.workspace_state.get_slot(0).openpose == old
    assert frame.workspace_state.dirty is False  # showing it clears nothing

    picker.remove_legacy_button.invoke()

    slot = frame.workspace_state.get_slot(0)
    assert slot.openpose is None and slot.controlnet_units == units
    assert picker.get_declaration() == units
    assert picker.legacy_frame.winfo_manager() == ""
    assert frame.workspace_state.dirty is True

    frame.workspace_state.save_current_pack()
    saved = _saved_slot(path)
    assert "controlnet_openpose" not in saved and saved.get("controlnet_units") == units


def test_the_old_value_button_is_hidden_without_a_leftover(tab, tmp_path: Path) -> None:
    frame = tab
    frame.workspace_state.load_pack(_pack_file(tmp_path, controlnet_openpose=LEGACY))
    frame._refresh_editor()

    assert frame.controlnet_picker.legacy_var.get() == CONVERTED_NOTE
    assert frame.controlnet_picker.remove_legacy_button.winfo_manager() == ""
