"""HELP-WIKI HW-1: hovering the PC's finishing controls shows the help page's words."""

from __future__ import annotations

import pytest

from src.gui.help_tooltip import attach_help, hover_text
from src.gui.views.video_workflow_finish_panel_v2 import FinishOptionsPanel
from src.help_wiki import get


@pytest.fixture
def panel(tk_root) -> FinishOptionsPanel:
    return FinishOptionsPanel(tk_root, on_change=lambda: None)


def flat(text: str) -> str:
    return " ".join(text.split())


def test_hovering_deflicker_shows_the_page(panel) -> None:
    tooltip = panel.deflicker_check.tooltip
    tooltip.show()
    try:
        shown = str(tooltip._window.winfo_children()[0].cget("text"))
    finally:
        tooltip.hide()

    entry = get("video.deflicker")
    assert entry
    assert flat(shown) == " ".join([*entry.lines, "Longer page: help/video/deflicker.md"])
    assert max(map(len, shown.splitlines())) <= 80


def test_every_finishing_control_has_its_own_help(panel) -> None:
    widgets = [
        panel.loop_combo,
        panel.trim_start_entry,
        panel.trim_end_entry,
        panel.upscale_check,
        panel.upscale_method_combo,
        panel.deflicker_check,
        panel.direction_combo,
        panel.smooth_method_combo,
        panel.smooth_factor_combo,
        *panel.knob_entries.values(),
    ]
    texts = [widget.tooltip.text for widget in widgets]
    assert all(texts) and len(set(texts)) == len(texts)


def test_the_upscale_label_makes_no_promise_about_time(panel) -> None:
    assert "min" not in str(panel.upscale_check.cget("text"))
    assert "2.3 minutes" in flat(panel.upscale_check.tooltip.text)


def test_an_unknown_id_leaves_the_control_as_it_was(panel) -> None:
    assert hover_text("video.nothing") == ""
    assert attach_help(panel, "video.nothing") is None
    assert not hasattr(panel, "tooltip")
