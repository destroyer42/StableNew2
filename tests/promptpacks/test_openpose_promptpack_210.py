"""PromptPack OpenPose declaration persistence (PR-IMG-CNET-210): round-trip, clone, clear, rows, lossy export."""

from __future__ import annotations

import copy
import json
import logging
from pathlib import Path

from src.conditioning.openpose import new_declaration
from src.gui.models.prompt_pack_model import PromptPackModel
from src.gui.prompt_workspace_state import PromptWorkspaceState
from src.promptpacks.storage import (
    export_prompt_pack,
    prompt_pack_row_by_index,
    prompt_pack_rows,
    save_prompt_pack_document,
    slots_with_conditioning,
)

DECLARATION_A = new_declaration("Standing/relaxed.png", model="openpose_sdxl")
DECLARATION_B = {**new_declaration("Walking/forward.png", model="openpose_sdxl"), "weight": 0.7}


def _write(path: Path, slots: list[dict]) -> Path:
    document = {
        "schema_version": 1,
        "pack_data": {"name": "pack", "slots": slots, "matrix": {"enabled": False, "slots": []}},
        "preset_data": {},
    }
    return save_prompt_pack_document(path, document)


def _slot(index: int, text: str, **extra) -> dict:
    return {
        "index": index,
        "text": text,
        "negative": "",
        "template_id": "",
        "template_variables": {},
        "positive_embeddings": [],
        "negative_embeddings": [],
        "loras": [],
        **extra,
    }


def _saved_slots(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))["pack_data"]["slots"]


def test_a_pack_without_the_field_loads_and_saves_without_gaining_one(tmp_path: Path) -> None:
    path = _write(tmp_path / "legacy.json", [_slot(0, "a cat"), _slot(1, "a dog")])

    pack = PromptPackModel.load_from_file(path, min_slots=2)
    assert all(slot.openpose is None for slot in pack.slots)
    pack.save_to_file(path)

    assert all("controlnet_openpose" not in slot for slot in _saved_slots(path))


def _pose_unit(slot) -> dict:
    """The one pose unit a slot's legacy declaration was converted into on load (POSE-UI-ONE-PICKER)."""

    units = slot.controlnet_units["units"]
    assert len(units) == 1 and units[0]["modality"] == "openpose"
    return units[0]


def _carried(unit: dict, declaration: dict) -> bool:
    """The unit holds every setting of the declaration (asset, model, weight, guidance, mode, resize, enabled)."""

    return all(unit[key] == value for key, value in declaration.items() if key != "contract")


def test_the_declaration_is_converted_to_a_unit_per_slot_and_saved_as_units_only(
    tmp_path: Path,
) -> None:
    path = _write(
        tmp_path / "pose.json",
        [
            _slot(0, "standing", controlnet_openpose=DECLARATION_A),
            _slot(1, "walking", controlnet_openpose=DECLARATION_B),
        ],
    )

    pack = PromptPackModel.load_from_file(path, min_slots=2)
    assert pack.slots[0].openpose is None and pack.slots[1].openpose is None
    assert pack.slots[0].legacy_converted and pack.slots[1].legacy_converted
    assert _carried(_pose_unit(pack.slots[0]), DECLARATION_A)
    assert _carried(_pose_unit(pack.slots[1]), DECLARATION_B)
    pack.save_to_file(path)
    reloaded = PromptPackModel.load_from_file(path, min_slots=2)

    saved = _saved_slots(path)
    assert all("controlnet_openpose" not in slot for slot in saved[:2])
    assert _carried(saved[0]["controlnet_units"]["units"][0], DECLARATION_A)
    assert _carried(saved[1]["controlnet_units"]["units"][0], DECLARATION_B)
    assert not any(slot.legacy_converted for slot in reloaded.slots)
    assert _carried(_pose_unit(reloaded.slots[0]), DECLARATION_A)
    assert _carried(_pose_unit(reloaded.slots[1]), DECLARATION_B)


def test_setting_and_clearing_through_the_workspace_persists_exactly(tmp_path: Path) -> None:
    path = _write(tmp_path / "pose.json", [_slot(0, "a", controlnet_openpose=DECLARATION_A), _slot(1, "b")])
    state = PromptWorkspaceState()
    state.load_pack(path)

    state.set_slot_openpose(1, DECLARATION_B)
    state.set_slot_openpose(0, None)  # clearing must really remove the stored declaration
    state.save_current_pack()

    saved = _saved_slots(path)
    assert "controlnet_openpose" not in saved[0]
    assert saved[1]["controlnet_openpose"] == DECLARATION_B


def test_copying_a_slot_deep_copies_the_converted_unit(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "pose.json", [_slot(0, "a", controlnet_openpose=copy.deepcopy(DECLARATION_A))]
    )
    state = PromptWorkspaceState()
    state.load_pack(path)

    state.copy_slot(0)
    copied = state.get_slot(1)
    assert _carried(_pose_unit(copied), DECLARATION_A)
    _pose_unit(copied)["weight"] = 0.1  # editing the copy must not touch the original

    assert _pose_unit(state.get_slot(0))["weight"] == 1.0


def test_removing_a_slot_never_leaks_its_declaration_onto_another(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "pose.json",
        [_slot(0, "zero"), _slot(1, "one", controlnet_openpose=DECLARATION_A), _slot(2, "two")],
    )
    state = PromptWorkspaceState()
    state.load_pack(path)

    state.remove_slot(1)
    state.save_current_pack()

    assert all("controlnet_openpose" not in slot for slot in _saved_slots(path))


def test_a_conditioning_only_slot_is_not_discarded_as_empty_padding(tmp_path: Path) -> None:
    path = _write(tmp_path / "pose.json", [_slot(0, "a"), _slot(1, "")])
    state = PromptWorkspaceState()
    state.load_pack(path)
    state.set_slot_openpose(1, DECLARATION_A)
    state.save_current_pack()

    saved = _saved_slots(path)

    assert [slot.get("controlnet_openpose") for slot in saved] == [None, DECLARATION_A]


def test_a_malformed_value_is_preserved_verbatim_not_dropped(tmp_path: Path) -> None:
    path = _write(tmp_path / "bad.json", [_slot(0, "a", controlnet_openpose="not-an-object")])
    pack = PromptPackModel.load_from_file(path, min_slots=1)

    assert pack.slots[0].openpose == "not-an-object"
    pack.save_to_file(path)

    assert _saved_slots(path)[0]["controlnet_openpose"] == "not-an-object"


def test_rows_carry_their_own_slot_conditioning_and_row_index_selection_keeps_it(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "pose.json",
        [
            _slot(0, "standing", controlnet_openpose=DECLARATION_A),
            _slot(1, ""),  # empty padding: not a row
            _slot(2, "walking", controlnet_openpose=DECLARATION_B),
            _slot(3, "plain"),
        ],
    )
    document = json.loads(path.read_text(encoding="utf-8"))

    rows = prompt_pack_rows(document)

    assert [row.conditioning for row in rows] == [DECLARATION_A, DECLARATION_B, None]
    assert prompt_pack_row_by_index(document, 2).conditioning == DECLARATION_B
    assert slots_with_conditioning(document) == [0, 2]


def test_flattened_export_warns_that_conditioning_is_not_preserved(tmp_path: Path, caplog) -> None:
    path = _write(tmp_path / "pose.json", [_slot(0, "standing", controlnet_openpose=DECLARATION_A)])
    target = tmp_path / "pose.txt"

    with caplog.at_level(logging.WARNING, logger="src.promptpacks.storage"):
        export_prompt_pack(path, target)

    assert "drops the OpenPose conditioning" in caplog.text
    assert "openpose" not in target.read_text(encoding="utf-8").lower()
    assert "Standing" not in target.read_text(encoding="utf-8")
