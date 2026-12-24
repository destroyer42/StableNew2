from __future__ import annotations

import json
import tkinter as tk
from collections.abc import Iterable
from pathlib import Path

import pytest

from src.gui.prompt_pack_adapter_v2 import PromptPackAdapterV2
from src.gui.prompt_pack_list_manager import PromptPackListManager
from src.gui.sidebar_panel_v2 import PromptPackSummary, SidebarPanelV2
from src.promptpacks.storage import CURRENT_PROMPTPACK_SCHEMA_VERSION


class DummyPromptPackAdapter:
    def __init__(self, summaries: Iterable[PromptPackSummary]):
        self._summaries = list(summaries)

    def load_summaries(self) -> list[PromptPackSummary]:
        return list(self._summaries)


def _build_panel(root: tk.Tk, summaries: Iterable[PromptPackSummary]) -> SidebarPanelV2:
    adapter = DummyPromptPackAdapter(summaries)
    panel = SidebarPanelV2(root, prompt_pack_adapter=adapter)
    names = [summary.name for summary in summaries]
    panel.set_pack_names(names)
    panel._prompt_summaries = list(summaries)
    panel._current_pack_names = names
    return panel


@pytest.mark.gui
def test_single_selection_preview_shows_full_block(tmp_path):
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk not available: {exc}")
    root.withdraw()
    try:
        pack_path = tmp_path / "pack_alpha.txt"
        pack_path.write_text("Positive prompt line\n\nNegative prompt")
        summary = PromptPackSummary(
            name="alpha", description="desc", prompt_count=1, path=pack_path
        )
        panel = _build_panel(root, [summary])

        panel.pack_listbox.selection_clear(0, "end")
        panel.pack_listbox.selection_set(0)
        panel._on_pack_selection_changed()
        panel._toggle_pack_preview()

        assert panel._preview_visible is True
        text = panel.pack_preview_text.get("1.0", "end")
        assert "Pack: alpha" in text
        assert "Positive prompt line" in text
    finally:
        root.destroy()


@pytest.mark.gui
def test_multi_selection_hides_preview(tmp_path):
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk not available: {exc}")
    root.withdraw()
    try:
        summary = PromptPackSummary(
            name="alpha", description="", prompt_count=1, path=Path(tmp_path / "alpha.txt")
        )
        summary_b = PromptPackSummary(
            name="beta", description="", prompt_count=1, path=Path(tmp_path / "beta.txt")
        )
        panel = _build_panel(root, [summary, summary_b])

        panel.pack_listbox.selection_set(0)
        panel._on_pack_selection_changed()
        panel._toggle_pack_preview()
        assert panel._preview_visible is True

        panel.pack_listbox.selection_clear(0, "end")
        panel.pack_listbox.selection_set(0, 1)
        panel._on_pack_selection_changed()

        assert str(panel.preview_toggle_button.cget("state")) == "disabled"
        assert panel._preview_visible is False
    finally:
        root.destroy()


@pytest.mark.gui
def test_preview_selection_changes_only_regenerate_when_pack_changes(tmp_path):
    class CountingPanel(SidebarPanelV2):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.describe_calls = 0

        def _describe_first_prompt(self, summary: PromptPackSummary) -> str:
            self.describe_calls += 1
            return f"Pack: {summary.name}\nPrompts: {summary.prompt_count}\n"

    summaries = [
        PromptPackSummary(
            name="alpha", description="", prompt_count=1, path=Path(tmp_path / "alpha.txt")
        ),
        PromptPackSummary(
            name="beta", description="", prompt_count=1, path=Path(tmp_path / "beta.txt")
        ),
    ]
    adapter = DummyPromptPackAdapter(summaries)
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk not available: {exc}")
    root.withdraw()
    try:
        panel = CountingPanel(root, prompt_pack_adapter=adapter)
        panel.set_pack_names([s.name for s in summaries])
        panel._prompt_summaries = summaries
        panel._current_pack_names = [s.name for s in summaries]

        panel.pack_listbox.selection_clear(0, "end")
        panel.pack_listbox.selection_set(0)
        panel._on_pack_selection_changed()
        panel._toggle_pack_preview()

        assert panel.describe_calls == 1

        panel.pack_listbox.selection_clear(0, "end")
        panel.pack_listbox.selection_set(1)
        panel._on_pack_selection_changed()
        assert panel.describe_calls == 2
    finally:
        root.destroy()


@pytest.mark.gui
def test_preview_truncation_keeps_text_bounded(tmp_path):
    class LargePreviewPanel(SidebarPanelV2):
        def _describe_first_prompt(self, summary: PromptPackSummary) -> str:
            raw = "A" * (self._MAX_PREVIEW_CHARS + 1000)
            return self._limit_preview_text(raw)

    summary = PromptPackSummary(
        name="alpha", description="", prompt_count=1, path=Path(tmp_path / "alpha.txt")
    )
    adapter = DummyPromptPackAdapter([summary])
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk not available: {exc}")
    root.withdraw()
    try:
        panel = LargePreviewPanel(root, prompt_pack_adapter=adapter)
        panel._prompt_summaries = [summary]
        panel._current_pack_names = [summary.name]
        panel._update_preview_text(summary)
        text = panel.pack_preview_text.get("1.0", "end")
        assert "[Preview truncated]" in text
        assert len(text) <= panel._MAX_PREVIEW_CHARS + 50
    finally:
        root.destroy()


@pytest.mark.gui
def test_pack_selector_no_longer_exposes_legacy_prompt_entry(tmp_path):
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk not available: {exc}")
    root.withdraw()
    try:
        summary = PromptPackSummary(
            name="alpha", description="", prompt_count=1, path=Path(tmp_path / "alpha.txt")
        )
        panel = _build_panel(root, [summary])

        assert panel.prompt_text is not None
        assert panel.prompt_text.winfo_manager() == ""
        assert panel.refresh_packs_button is not None
    finally:
        root.destroy()


def _write_native_pack(path: Path, text: str) -> None:
    path.write_text(
        json.dumps(
            {
                "schema_version": CURRENT_PROMPTPACK_SCHEMA_VERSION,
                "pack_data": {"slots": [{"index": 0, "text": text, "negative": "bad"}]},
                "preset_data": {},
            }
        ),
        encoding="utf-8",
    )


@pytest.mark.gui
def test_refresh_prompt_packs_rediscovers_new_json_packs(tmp_path):
    _write_native_pack(tmp_path / "alpha.json", "first prompt")

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk not available: {exc}")
    root.withdraw()
    try:
        panel = SidebarPanelV2(root, prompt_pack_adapter=PromptPackAdapterV2(tmp_path))
        root.update_idletasks()
        assert panel._current_pack_names == ["alpha"]

        _write_native_pack(tmp_path / "beta.json", "json prompt")

        panel.refresh_prompt_packs()
        root.update_idletasks()

        assert panel._current_pack_names == ["alpha", "beta"]
        rows = panel.pack_listbox.get(0, "end")  # a row may also carry its mark for the model
        assert [name in row for name, row in zip(("alpha", "beta"), rows, strict=True)] == [
            True,
            True,
        ]
    finally:
        root.destroy()


@pytest.mark.gui
def test_refresh_prompt_packs_lists_only_native_json_packs_and_ignores_txt(tmp_path):
    # Native JSON is the sole PromptPack authority: a TXT file (including a
    # companion export next to a native pack) must not create or duplicate an entry.
    (tmp_path / "alpha.txt").write_text("txt prompt", encoding="utf-8")
    _write_native_pack(tmp_path / "alpha.json", "json prompt")
    (tmp_path / "legacy_only.txt").write_text("legacy txt prompt", encoding="utf-8")

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk not available: {exc}")
    root.withdraw()
    try:
        panel = SidebarPanelV2(root, prompt_pack_adapter=PromptPackAdapterV2(tmp_path))
        root.update_idletasks()

        assert panel._current_pack_names == ["alpha"]
        (row,) = panel.pack_listbox.get(0, "end")
        assert "alpha" in row
        assert [summary.path.suffix for summary in panel._prompt_summaries] == [".json"]
    finally:
        root.destroy()


@pytest.mark.gui
def test_refresh_drops_old_pushed_names_and_keeps_chosen_list(tmp_path):
    packs = tmp_path / "packs"
    packs.mkdir()
    for name in ("alpha", "beta", "gamma"):
        _write_native_pack(packs / f"{name}.json", "first prompt")
    lists = PromptPackListManager(tmp_path / "lists.json")
    lists.save_list("a-other", ["alpha"])
    lists.save_list("b-chosen", ["beta", "gamma", "delta"])

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk not available: {exc}")
    root.withdraw()
    try:
        panel = SidebarPanelV2(
            root, prompt_pack_adapter=PromptPackAdapterV2(packs), pack_list_manager=lists
        )
        panel.set_pack_names(["alpha", "beta", "gamma"])  # as the controller does at start
        panel.pack_list_var.set("b-chosen")
        panel.refresh_prompt_packs()
        assert panel._current_pack_names == ["beta", "gamma"]
        panel.pack_listbox.selection_set(1)

        _write_native_pack(packs / "delta.json", "saved later")
        (packs / "beta.json").unlink()
        panel.refresh_prompt_packs()

        assert panel.pack_list_var.get() == "b-chosen"
        assert panel._current_pack_names == ["delta", "gamma"]
        selected = panel.pack_listbox.curselection()
        assert [panel._current_pack_names[i] for i in selected] == ["gamma"]
    finally:
        root.destroy()
