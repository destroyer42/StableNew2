from __future__ import annotations

import tkinter as tk

import pytest

from src.gui import main_window_v2
from src.utils.app_version import app_version
from tests.helpers.gui_harness_v2 import GuiV2Harness


@pytest.mark.gui
def test_main_window_v2_smoke(tk_root: tk.Tk) -> None:
    harness = GuiV2Harness(tk_root)
    try:
        notebook = harness.window.center_notebook
        tab_texts = [notebook.tab(idx, "text") for idx in range(notebook.index("end"))]
        assert "Prompt" in tab_texts
        assert "Pipeline" in tab_texts
        assert "Learning - Adv" in tab_texts
        assert "Photo Optimize - Adv" in tab_texts
        assert "SVD Img2Vid" in tab_texts
        assert all(not text.endswith("(disabled)") for text in tab_texts)
        assert harness.window.header_zone.help_button.cget("text") == "Help"
    finally:
        harness.cleanup()


@pytest.mark.gui
def test_main_window_help_button_opens_the_help_window(tk_root: tk.Tk) -> None:
    harness = GuiV2Harness(tk_root)
    try:
        state = harness.controller.app_state
        assert state.help_mode_enabled is False
        harness.window.header_zone.help_button.invoke()
        tk_root.update()
        window = harness.window.help_host.window
        assert window is not None and window.winfo_exists()
        assert state.help_mode_enabled is False
        window.guidance_tick.invoke()
        assert state.help_mode_enabled is True
        assert harness.window.header_zone.help_button.cget("text") == "Help"
    finally:
        harness.cleanup()


@pytest.mark.gui
def test_title_bar_and_about_box_show_the_full_version(
    tk_root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(
        main_window_v2.messagebox,
        "showinfo",
        lambda title, message, **_kwargs: shown.append((title, message)),
    )
    harness = GuiV2Harness(tk_root)
    try:
        assert tk_root.title() == f"StableNew {app_version()}"
        harness.window.header_zone.about_button.invoke()
        assert shown == [("About StableNew", f"StableNew {app_version()}")]
    finally:
        harness.cleanup()
