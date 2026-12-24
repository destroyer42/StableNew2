"""HELP-WIKI HW-3: every setting's hover shows the words recorded before the texts moved to ``help/``."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from src.gui.help_tooltip import hover_text
from src.gui.views.movie_clips_tab_frame_v2 import MovieClipsTabFrameV2
from src.gui.views.svd_tab_frame_v2 import SVDTabFrameV2
from src.gui.views.video_workflow_tab_frame_v2 import VideoWorkflowTabFrameV2
from src.help_wiki import page_of
from tests.helpers.video_tab_driver import drive

RECORDED: dict[str, dict[str, dict[str, str]]] = json.loads(
    (Path(__file__).parents[1] / "data/help_wiki/setting_hover_texts.json").read_text(
        encoding="utf-8"
    )
)
#: Base Generation has these; the card builds its own only when it stands alone.
ELSEWHERE = {
    "txt2img": {"model", "vae", "sampler", "steps", "cfg"},
}


def _expected(row: dict[str, str]) -> str:
    """The recorded words while the page is a draft; a page that was rewritten since has its own."""

    page = page_of(row["id"])
    assert page is not None, row["id"]
    return row["text"] if page.header.get("draft") else hover_text(row["id"])


def _same(surface: str, tooltips: dict[str, Any]) -> None:
    left_out = ELSEWHERE.get(surface, set())
    shown = {key: tooltip.text for key, tooltip in tooltips.items()}
    assert shown == {
        key: _expected(row) for key, row in RECORDED[surface].items() if key not in left_out
    }


def test_every_recorded_word_is_still_there() -> None:
    for rows in RECORDED.values():
        for row in rows.values():
            assert _expected(row) == hover_text(row["id"]) != ""


@pytest.mark.gui
def test_the_pipeline_cards_show_the_recorded_words(gui_app_factory) -> None:
    pipeline = gui_app_factory().pipeline_tab
    cards = {"base_generation": pipeline.sidebar.base_generation_panel}
    for name in ("txt2img", "img2img", "upscale", "adetailer"):
        cards[name] = getattr(pipeline.stage_cards_panel, f"{name}_card")
    for name, card in cards.items():
        _same(name, card._setting_tooltips)


@pytest.mark.gui
def test_the_video_tabs_show_the_recorded_words(tk_root) -> None:
    tabs = [
        kind(tk_root) for kind in (SVDTabFrameV2, VideoWorkflowTabFrameV2, MovieClipsTabFrameV2)
    ]
    try:
        _same("svd", tabs[0]._setting_tooltips)
        _same("video_workflow", drive(tabs[1]).setting_tooltips)
        _same("movie_clips", tabs[2]._setting_tooltips)
    finally:
        for tab in tabs:
            tab.destroy()
