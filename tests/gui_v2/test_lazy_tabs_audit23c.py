"""AUDIT-23C: character training, SVD, movie clips and photo optimize are built on first open.

Real Tk window through the GUI harness; no GPU, backend, model or network.
"""

from __future__ import annotations

import pytest

from src.gui.view_contracts import workspace_mode_contract as mode
from src.services.ui_state_store import get_ui_state_store
from tests.helpers.gui_harness_v2 import GuiV2Harness

LAZY = ("photo_optimize", "movie_clips", "character_training", "svd")
STORED = {
    "workspace": {"mode": "advanced"},
    "svd": {"source_image_path": "stored.png", "num_frames": 14},
    "movie_clips": {"kept": True},
    "photo_optimize": {"kept": True},
}


@pytest.fixture
def harness(tk_root):
    assert get_ui_state_store().save_state(dict(STORED))
    built = GuiV2Harness(tk_root)
    built.controller.main_window = built.window
    tk_root.update()
    yield built
    built.cleanup()


def _unbuilt(window) -> list[str]:
    return [tab_id for tab_id in LAZY if f"{tab_id}_tab" not in vars(window)]


def _page(window, tab_id: str) -> tuple[int, str]:
    notebook = window.center_notebook
    widget = window._tab_registry[tab_id]
    return notebook.index(widget), str(notebook.tab(widget, "text"))


def test_none_of_the_four_is_built_at_startup_and_all_are_registered(harness) -> None:
    window = harness.window

    assert _unbuilt(window) == list(LAZY)
    for tab_id in LAZY:
        assert str(window._tab_registry[tab_id]) in window.center_notebook.tabs()
        assert not window._tab_registry[tab_id].winfo_children()
    for tab_id in ("prompt", "pipeline", "generate", "review", "learning"):
        assert window._tab_registry[tab_id].winfo_children()


@pytest.mark.parametrize("tab_id", LAZY)
def test_first_selection_builds_the_tab_in_its_own_place(harness, tab_id) -> None:
    window = harness.window
    place = _page(window, tab_id)

    assert window.select_tab(tab_id) is True
    window.root.update()

    tab = vars(window)[f"{tab_id}_tab"]
    assert window.get_tab(tab_id) is tab and tab.winfo_children()
    assert _page(window, tab_id) == place
    assert str(window.center_notebook.select()) == str(tab)
    assert window.task_navigation.selected_tab_id == tab_id
    assert window.tab_failures() == {}
    assert _unbuilt(window) == [other for other in LAZY if other != tab_id]
    assert window.select_tab(tab_id) and window.get_tab(tab_id) is tab


def test_selecting_the_notebook_page_directly_builds_it_too(harness) -> None:
    window = harness.window

    window.center_notebook.select(window._tab_registry["movie_clips"])
    window.root.update()

    assert str(window.center_notebook.select()) == str(vars(window)["movie_clips_tab"])


def test_reading_the_attribute_builds_and_restores_the_saved_state(harness) -> None:
    window = harness.window

    tab = window.svd_tab

    assert window.get_tab("svd") is tab
    assert tab.get_svd_state()["source_image_path"] == "stored.png"
    assert window._readiness_source_image_path() == "stored.png"


def test_window_housekeeping_builds_nothing_and_keeps_saved_state(harness) -> None:
    window = harness.window

    window.connect_controller(harness.controller)
    window._on_content_visibility_mode_changed()
    window.open_operator_readiness()  # can open by itself at startup
    window.root.update()
    assert window._readiness_source_image_path() == "stored.png"
    window._save_ui_state()

    assert _unbuilt(window) == list(LAZY)
    saved = get_ui_state_store().load_state()
    for key in ("svd", "movie_clips", "photo_optimize"):
        assert saved[key] == STORED[key]


def test_switching_between_simple_and_advanced_builds_nothing(harness) -> None:
    window = harness.window

    window.set_workspace_mode(mode.WORKSPACE_SIMPLE)
    window.root.update()
    window.set_workspace_mode(mode.WORKSPACE_ADVANCED)
    window.root.update()

    assert _unbuilt(window) == list(LAZY)
    assert window.select_tab("character_training") is True
    window.set_workspace_mode(mode.WORKSPACE_SIMPLE)
    assert window.select_tab("svd") is True  # a tab Simple hides still opens
    assert _unbuilt(window) == ["photo_optimize", "movie_clips"]


def test_the_contract_says_tabs_are_built_on_first_open() -> None:
    assert "built no later than its first open" in " ".join(mode.__doc__.split())
