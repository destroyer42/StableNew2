"""UXM-04: a pack saved in Prompt can be chosen in Generate at once.

Real ``MainWindowV2`` over the real ``AppController`` with a fake pipeline runner; the PromptPack folder is the
isolated one from ``conftest``. The hidden test window sends no <Map>, so "opening Generate" calls
``refresh_sources``, which is what showing the tab runs.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from src.gui.models.prompt_pack_model import PromptPackModel
from tests.helpers.gui_harness_v2 import GuiV2Harness

pytestmark = pytest.mark.gui


def _write(path: Path, text: str = "a quiet harbour") -> Path:
    pack = PromptPackModel.new(name=path.stem, slot_count=1)
    pack.slots[0].text = text
    pack.save_to_file(path)
    return path


@pytest.fixture
def packs() -> Path:
    folder = Path(os.environ["STABLENEW_PROMPTPACK_DIR"])
    _write(folder / "alpha.json")
    return folder


@pytest.fixture
def window(tk_root, packs, monkeypatch):
    def _no_dialog(title: str, message: str) -> None:
        raise AssertionError(f"{title}: {message}")

    monkeypatch.setattr("src.gui.views.prompt_tab_frame_v2.messagebox.showerror", _no_dialog)
    harness = GuiV2Harness(tk_root)
    harness.controller.main_window = harness.window
    tk_root.update()
    yield harness.window
    harness.cleanup()


def _deliver(window) -> None:
    """Announcements reach the screen in order on a 15 ms timer: wait for one queued after them."""
    arrived: list[int] = []
    window.app_state._invoker.schedule(lambda: arrived.append(1))
    deadline = time.monotonic() + 10
    while not arrived and time.monotonic() < deadline:
        window.root.update()
        time.sleep(0.005)
    assert arrived


def _save_as(window, path: Path, monkeypatch) -> None:
    prompt = window.prompt_tab
    prompt.workspace_state.new_pack("Untitled", slot_count=1)
    prompt.workspace_state.current_pack.slots[0].text = "a red kite"
    monkeypatch.setattr(
        "src.gui.views.prompt_tab_frame_v2.filedialog.asksaveasfilename", lambda **_: str(path)
    )
    prompt._on_save_pack_as()
    _deliver(window)


def _listed(listbox_owner) -> list[str]:
    return list(listbox_owner.pack_list.get(0, "end"))


def _select(sidebar, name: str) -> None:
    sidebar.pack_listbox.selection_set(sidebar._current_pack_names.index(name))


def _selected(sidebar) -> list[str]:
    return [sidebar._current_pack_names[i] for i in sidebar.pack_listbox.curselection()]


def _count_scans(sidebar, monkeypatch) -> list[int]:
    scans: list[int] = []
    real = sidebar.prompt_pack_adapter.load_summaries

    def _counted():
        scans.append(1)
        return real()

    monkeypatch.setattr(sidebar.prompt_pack_adapter, "load_summaries", _counted)
    return scans


def test_a_pack_saved_as_in_prompt_is_in_the_pipeline_card_and_generate(
    window, packs, monkeypatch
) -> None:
    sidebar = window.pipeline_tab.sidebar
    _select(sidebar, "alpha")
    scans = _count_scans(sidebar, monkeypatch)

    _save_as(window, packs / "beta.json", monkeypatch)

    assert sidebar._current_pack_names == ["alpha", "beta"]
    assert _selected(sidebar) == ["alpha"]
    assert scans == []  # only the saved file is read; no folder scan on the screen thread

    window.generate_tab.refresh_sources()
    assert _listed(window.generate_tab.batch_panel) == ["alpha", "beta"]


def test_save_updates_the_list_and_keeps_both_selections(window, packs, monkeypatch) -> None:
    sidebar, generate = window.pipeline_tab.sidebar, window.generate_tab
    _save_as(window, packs / "beta.json", monkeypatch)
    generate.refresh_sources()
    generate.batch_panel.pack_list.selection_set(1)
    _select(sidebar, "beta")

    window.prompt_tab.workspace_state.current_pack.slots[0].text = "a green kite"
    window.prompt_tab._on_save_pack()
    _deliver(window)
    generate.refresh_sources()

    assert sidebar._current_pack_names == ["alpha", "beta"]
    assert _selected(sidebar) == ["beta"]
    assert generate.batch_panel.selected_packs() == ["beta"]


def test_refresh_lists_shows_a_saved_and_a_dropped_in_pack(window, packs, monkeypatch) -> None:
    sidebar, generate = window.pipeline_tab.sidebar, window.generate_tab
    generate.refresh_sources()  # Generate is already open
    generate.batch_panel.pack_list.selection_set(0)
    _select(sidebar, "alpha")

    _save_as(window, packs / "beta.json", monkeypatch)
    _write(packs / "gamma.json")
    generate.refresh_button.invoke()

    assert _listed(generate.batch_panel) == ["alpha", "beta", "gamma"]
    assert generate.batch_panel.selected_packs() == ["alpha"]
    assert _selected(sidebar) == ["alpha"]


def test_a_pack_saved_outside_the_pack_folder_is_not_listed(window, tmp_path, monkeypatch) -> None:
    _save_as(window, tmp_path / "elsewhere.json", monkeypatch)

    assert (tmp_path / "elsewhere.json").exists()
    assert window.pipeline_tab.sidebar._current_pack_names == ["alpha"]
    window.generate_tab.refresh_sources()
    assert _listed(window.generate_tab.batch_panel) == ["alpha"]
