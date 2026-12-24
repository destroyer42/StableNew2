"""HELP-WIKI HW-3: every setting's hover shows the words recorded before the texts moved to ``help/``."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from src.gui.help_text import stage_setting_help_v2 as texts
from src.gui.views.movie_clips_tab_frame_v2 import MovieClipsTabFrameV2
from src.gui.views.svd_tab_frame_v2 import SVDTabFrameV2
from src.gui.views.video_workflow_tab_frame_v2 import VideoWorkflowTabFrameV2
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


def _same(surface: str, tooltips: dict[str, Any]) -> None:
    left_out = ELSEWHERE.get(surface, set())
    shown = {key: tooltip.text for key, tooltip in tooltips.items()}
    assert shown == {
        key: row["text"] for key, row in RECORDED[surface].items() if key not in left_out
    }


def test_every_recorded_word_is_still_there() -> None:
    tables = {
        "base_generation": texts.BASE_GENERATION_SETTING_HELP,
        "txt2img": texts.TXT2IMG_SETTING_HELP,
        "img2img": texts.IMG2IMG_SETTING_HELP,
        "upscale": texts.UPSCALE_SETTING_HELP,
        "adetailer": texts.ADETAILER_STAGE_HELP,
        "svd": texts.SVD_SETTING_HELP,
        "video_workflow": texts.VIDEO_WORKFLOW_SETTING_HELP,
        "movie_clips": texts.MOVIE_CLIPS_SETTING_HELP,
    }
    assert tables == {
        surface: {key: row["text"] for key, row in rows.items() if key != "face_mode"}
        for surface, rows in RECORDED.items()
    }


@pytest.mark.gui
def test_the_pipeline_cards_show_the_recorded_words(gui_app_factory) -> None:
    pipeline = gui_app_factory().pipeline_tab
    _same("base_generation", pipeline.sidebar.base_generation_panel._setting_tooltips)
    for name in ("txt2img", "img2img", "upscale", "adetailer"):
        _same(name, getattr(pipeline.stage_cards_panel, f"{name}_card")._setting_tooltips)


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
