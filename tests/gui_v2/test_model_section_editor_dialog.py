"""PMF-3B: the Prompt tab's editor for one model family's part of a pack. Temporary packs only."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from src.controller.content_visibility_resolver import REDACTED_TEXT
from src.gui.views import model_section_editor_dialog as editor_module
from src.gui.views.prompt_tab_frame_v2 import PromptTabFrame
from src.gui.widgets.embedding_picker_panel import EmbeddingPickerPanel
from src.gui.widgets.lora_picker_panel import LoRAPickerPanel
from src.promptpacks.model_sections import backup_path_for

pytestmark = pytest.mark.gui

KLEIN = {"text": "klein words", "future_part": {"keep": 1}}


def _document() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "future_top": [1, 2],
        "pack_data": {
            "name": "words",
            "future_pack": "x",
            "slots": [
                {
                    "index": 0,
                    "text": "a lighthouse",
                    "negative": "fog",
                    "loras": [["coast", 0.6]],
                    "positive_embeddings": ["good"],
                    "negative_embeddings": ["bad"],
                    "future_slot": True,
                    "model_sections": {"flux2_klein": KLEIN, "future_model": {"text": "later"}},
                },
                {"index": 1, "text": "a harbour", "negative": ""},
            ],
            "matrix": {"enabled": False, "mode": "fanout", "limit": 8, "slots": []},
        },
        "model_settings": {"z_image": {"txt2img": {"width": 1024}}},
        "preset_data": {"txt2img": {"steps": 20}},
    }


@pytest.fixture(autouse=True)
def _no_disk_scans(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(LoRAPickerPanel, "start_initial_scan", lambda self: None)
    monkeypatch.setattr(EmbeddingPickerPanel, "_scan_embeddings", lambda self: None)


@pytest.fixture
def pack_path(tmp_path: Path) -> Path:
    path = tmp_path / "packs" / "words.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(_document()), encoding="utf-8")
    return path


@pytest.fixture
def tab(tk_root, pack_path: Path):
    frame = PromptTabFrame(tk_root, packs_dir=pack_path.parent)
    frame.workspace_state.load_pack(pack_path)
    frame._refresh_editor()
    yield frame
    frame.destroy()


def _open(tab, family: str = "z_image"):
    dialog = tab.model_words.open()
    dialog.choose_family(family)
    return dialog


def _type(dialog, part: str, text: str) -> None:
    widget = dialog.text_widgets[part]
    widget.delete("1.0", "end")
    widget.insert("1.0", text)


def _slots(path: Path) -> list[dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"))["pack_data"]["slots"]


def test_own_words_are_saved_and_seen_again_after_reopening(tab, pack_path: Path) -> None:
    dialog = _open(tab)
    assert str(dialog.text_widgets["text"].cget("state")) == "disabled"  # basic wording, only shown
    dialog.toggle("text", True)
    assert dialog.text_widgets["text"].get("1.0", "end-1c") == "a lighthouse"
    _type(dialog, "text", "A lighthouse at dusk.")
    dialog.toggle("loras", True)
    dialog.lora_picker.clear()
    assert dialog.save() is True
    dialog.cancel()

    assert _slots(pack_path)[0]["model_sections"]["z_image"] == {
        "text": "A lighthouse at dusk.",
        "loras": [],
    }
    tab.workspace_state.load_pack(pack_path)
    again = _open(tab)
    assert again.text_widgets["text"].get("1.0", "end-1c") == "A lighthouse at dusk."
    assert again.own_vars["text"].get() and again.own_vars["loras"].get()
    assert not again.own_vars["negative"].get()
    assert "own version" in again.row_combo.get()
    again.cancel()


def test_a_save_changes_only_that_section(tab, pack_path: Path) -> None:
    before = _document()
    dialog = _open(tab)
    dialog.toggle("negative", True)
    _type(dialog, "negative", "rain")
    assert dialog.save() is True

    after = json.loads(pack_path.read_text(encoding="utf-8"))
    assert after["pack_data"]["slots"][0]["model_sections"].pop("z_image") == {"negative": "rain"}
    assert after["pack_data"]["slots"][0]["model_sections"] == {
        "flux2_klein": KLEIN,
        "future_model": {"text": "later"},
    }
    for key in ("text", "negative", "loras", "positive_embeddings", "future_slot"):
        assert after["pack_data"]["slots"][0][key] == before["pack_data"]["slots"][0][key]
    assert "model_sections" not in after["pack_data"]["slots"][1]
    assert after["pack_data"]["future_pack"] == "x"
    for key in ("future_top", "model_settings", "preset_data"):
        assert after[key] == before[key]
    dialog.cancel()


def test_opening_looking_and_closing_leaves_the_file_byte_identical(tab, pack_path: Path) -> None:
    before = pack_path.read_bytes()
    dialog = _open(tab)
    for family in dialog._families:
        dialog.choose_family(family)
        for row in range(len(dialog.draft.slots)):
            dialog.choose_row(row)
    dialog.toggle("text", True)
    dialog.toggle("text", False)
    assert dialog.save() is False
    dialog.cancel()

    assert pack_path.read_bytes() == before
    assert not tab.workspace_state.dirty
    assert not backup_path_for(pack_path).exists()


def test_cancel_writes_nothing_and_asks_before_dropping_words(
    tab, pack_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = pack_path.read_bytes()
    answers = [False, True]
    monkeypatch.setattr(
        editor_module.messagebox, "askyesno", lambda *_a, **_k: answers.pop(0), raising=False
    )
    dialog = _open(tab)
    dialog.toggle("text", True)
    _type(dialog, "text", "dropped")
    dialog.cancel()
    assert dialog.winfo_exists()
    dialog.cancel()

    assert not dialog.winfo_exists()
    assert pack_path.read_bytes() == before
    assert "z_image" not in tab.workspace_state.get_slot(0).model_sections
    assert not tab.workspace_state.dirty


def test_the_first_section_of_a_pack_leaves_a_backup(tab, pack_path: Path) -> None:
    document = _document()
    del document["model_settings"], document["pack_data"]["slots"][0]["model_sections"]
    pack_path.write_text(json.dumps(document), encoding="utf-8")
    original = pack_path.read_bytes()
    tab.workspace_state.load_pack(pack_path)

    dialog = _open(tab)
    dialog.toggle("text", True)
    assert dialog.save() is True
    dialog.cancel()

    assert backup_path_for(pack_path).read_bytes() == original


def test_drafts_survive_switching_and_an_unticked_part_comes_back(tab) -> None:
    dialog = _open(tab)
    dialog.toggle("text", True)
    _type(dialog, "text", "first")
    dialog.choose_row(1)
    dialog.toggle("text", True)
    _type(dialog, "text", "second")
    dialog.choose_row(0)
    assert dialog.text_widgets["text"].get("1.0", "end-1c") == "first"
    dialog.toggle("text", False)
    assert dialog.text_widgets["text"].get("1.0", "end-1c") == "a lighthouse"
    dialog.toggle("text", True)
    assert dialog.text_widgets["text"].get("1.0", "end-1c") == "first"
    dialog.destroy()


def test_removing_every_known_part_keeps_unknown_parts(tab, pack_path: Path) -> None:
    dialog = _open(tab, "flux2_klein")
    dialog.toggle("text", False)
    assert dialog.save() is True
    dialog.cancel()
    assert _slots(pack_path)[0]["model_sections"]["flux2_klein"] == {"future_part": {"keep": 1}}


def test_editing_one_embedding_list_leaves_the_other_falling_back(tab, pack_path: Path) -> None:
    document = _document()
    document["pack_data"]["slots"][0]["model_sections"] = {
        "z_image": {"positive_embeddings": ["mine"]}
    }
    pack_path.write_text(json.dumps(document), encoding="utf-8")
    tab.workspace_state.load_pack(pack_path)
    dialog = _open(tab)
    dialog.embedding_picker.set_positive_embeddings([("other", 0.5)])
    dialog.embedding_picker._notify_change()
    assert dialog.save() is True
    dialog.cancel()
    assert _slots(pack_path)[0]["model_sections"]["z_image"] == {
        "positive_embeddings": [["other", 0.5]]
    }


def test_an_empty_own_prompt_is_not_saved(tab, pack_path: Path) -> None:
    before = pack_path.read_bytes()
    dialog = _open(tab)
    dialog.toggle("text", True)
    _type(dialog, "text", "  ")
    assert dialog.save() is False
    assert "empty" in dialog.status_var.get()
    assert pack_path.read_bytes() == before
    dialog.destroy()


def test_other_unsaved_edits_are_saved_only_after_a_yes(
    tab, pack_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = pack_path.read_bytes()
    tab.workspace_state.set_slot_text(1, "edited in the tab")
    dialog = _open(tab)
    dialog.toggle("text", True)
    monkeypatch.setattr(editor_module.messagebox, "askyesno", lambda *_a, **_k: False)
    assert dialog.save() is False
    assert pack_path.read_bytes() == before
    monkeypatch.setattr(editor_module.messagebox, "askyesno", lambda *_a, **_k: True)
    assert dialog.save() is True
    assert _slots(pack_path)[1]["text"] == "edited in the tab"
    dialog.cancel()


def test_a_failed_save_leaves_the_open_pack_and_the_draft(
    tab, pack_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _fail(*_args: object) -> None:
        raise OSError("disk full")

    shown: list[str] = []
    monkeypatch.setattr(tab.workspace_state, "save_current_pack", _fail)
    monkeypatch.setattr(
        editor_module.messagebox, "showerror", lambda _t, text, **_k: shown.append(text)
    )
    before = pack_path.read_bytes()
    dialog = _open(tab)
    dialog.toggle("text", True)
    _type(dialog, "text", "kept in the window")
    assert dialog.save() is False
    assert "disk full" in shown[0]
    assert "z_image" not in tab.workspace_state.get_slot(0).model_sections
    assert dialog.text_widgets["text"].get("1.0", "end-1c") == "kept in the window"
    assert pack_path.read_bytes() == before
    dialog.destroy()


def test_hidden_words_are_neither_shown_nor_changed(tab, pack_path: Path) -> None:
    document = _document()
    document["pack_data"]["slots"][0]["model_sections"] = {"z_image": {"text": "explicit nude"}}
    pack_path.write_text(json.dumps(document), encoding="utf-8")
    tab.workspace_state.load_pack(pack_path)
    dialog = _open(tab)
    assert dialog.text_widgets["text"].get("1.0", "end-1c") == "explicit nude"

    tab.on_content_visibility_mode_changed("sfw")

    assert dialog.text_widgets["text"].get("1.0", "end-1c") == REDACTED_TEXT
    assert str(dialog.text_widgets["text"].cget("state")) == "disabled"
    assert dialog.own_checks["text"].instate(["disabled"])
    assert dialog.draft.changed_rows() == []
    dialog.cancel()


def test_the_model_the_pack_is_written_for_is_not_offered(tab) -> None:
    dialog = _open(tab)
    assert "sdxl" not in dialog._families and "flux" not in dialog._families
    assert {"z_image", "flux2_klein", "flux1", "ideogram4", "qwen_image"} == set(dialog._families)
    dialog.cancel()


def test_a_pack_without_a_file_asks_for_a_save_first(tab, monkeypatch: pytest.MonkeyPatch) -> None:
    shown: list[str] = []
    monkeypatch.setattr(editor_module.messagebox, "showinfo", lambda _t, text: shown.append(text))
    tab.workspace_state.new_pack("Untitled")
    assert tab.model_words.open() is None
    assert shown and "Save the pack first" in shown[0]


def test_the_phone_may_not_save_while_this_window_works_on_a_copy(tab) -> None:
    dialog = _open(tab)
    assert tab.workspace_state.words_window_open
    dialog.cancel()
    assert not tab.workspace_state.words_window_open


def test_a_pack_the_phone_saved_is_read_again_with_its_row_still_open(tab, pack_path: Path) -> None:
    tab._refresh_slot_list()
    tab.workspace_state.set_current_slot_index(1)
    document = _document()
    document["pack_data"]["slots"][0]["model_sections"]["z_image"] = {"text": "from the phone"}
    pack_path.write_text(json.dumps(document), encoding="utf-8")

    tab.model_words.reload_open_pack()

    sections = tab.workspace_state.current_pack.slots[0].model_sections
    assert sections["z_image"] == {"text": "from the phone"}
    assert tab.workspace_state.get_current_slot_index() == 1
    assert tab.slot_list.curselection() == (1,)
    assert not tab.workspace_state.dirty
