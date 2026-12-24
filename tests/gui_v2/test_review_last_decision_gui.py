"""PC-LAST-DECISION: the strip under the Review picture (temporary roots, synthetic media only)."""

# ruff: noqa: F811

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PIL import Image

from src.gui.views.review_lanes_v2 import LaneChoice
from src.gui.views.review_tab_frame_v2 import ReviewTabFrame
from src.review import archive as arc
from tests.gui_v2.test_review_lanes_e_gui import _open


def _word(tab: ReviewTabFrame) -> str:
    return str(tab.last_decision_strip.word.cget("text"))


def _shown(tab: ReviewTabFrame) -> bool:
    return bool(tab.last_decision_strip.winfo_manager())


@pytest.mark.gui
def test_the_strip_shows_the_last_decision_and_follows_undo(tk_root, tmp_path: Path):
    tab = ReviewTabFrame(tk_root)
    try:
        tab.on_content_visibility_mode_changed("nsfw")
        paths, _writer = _open(tab, tmp_path)
        strip = tab.last_decision_strip
        assert not _shown(tab)

        tab._on_decision_key("retain")
        assert _shown(tab) and _word(tab) == "Kept"
        assert str(strip.word.cget("background")) == "#1a7f45"
        assert strip._thumbnail_path == paths[0] and str(strip.thumbnail.cget("image"))

        tab._on_decision_key("discard")
        archived = arc.mirror_target(paths[1], tmp_path / "output")
        assert _word(tab) == "Deleted" and strip._thumbnail_path == archived
        assert str(strip.thumbnail.cget("image"))  # read from where the Discard put the file
        assert str(strip.reasons.cget("text")) == ""

        tab.reason_row.vars["hands"].set(True)
        tab.reason_row.save()
        assert str(strip.reasons.cget("text")) == tab._lanes._reason_label("hands")

        strip.undo_button.invoke()  # what U does: the second image is back, the first decision shows again
        assert paths[1].exists()
        assert _word(tab) == "Kept" and strip._thumbnail_path == paths[0]
        assert str(strip.reasons.cget("text")) == ""

        tab._on_decision_key("undo")
        assert not _shown(tab)
    finally:
        tab.destroy()


@pytest.mark.gui
def test_the_undo_button_says_what_undo_takes_back(tk_root, tmp_path: Path, monkeypatch):
    tab = ReviewTabFrame(tk_root)
    try:
        _open(tab, tmp_path)
        strip = tab.last_decision_strip

        def text() -> str:
            return str(strip.undo_button.cget("text"))

        tab._on_decision_key("retain")
        assert text() == "Undo decision"

        # A rating is saved after the decision: Undo takes the rating back first.
        tab._undo_order.append("rating")
        tab._refresh_last_decision()
        assert _word(tab) == "Kept" and text() == "Undo rating"

        def take_back_rating() -> None:
            tab._discard_undo_marker("rating")
            tab._refresh_last_decision()

        monkeypatch.setattr(tab, "_undo_last_feedback_save", take_back_rating)
        strip.undo_button.invoke()
        assert _word(tab) == "Kept" and text() == "Undo decision"

        strip.undo_button.invoke()  # now the decision itself
        assert not _shown(tab)
    finally:
        tab.destroy()


@pytest.mark.gui
def test_the_strip_has_no_thumbnail_in_sfw_and_clears_with_a_new_set(tk_root, tmp_path: Path):
    tab = ReviewTabFrame(tk_root)
    try:
        paths, _writer = _open(tab, tmp_path)
        tab._on_decision_key("rework")
        tab.on_content_visibility_mode_changed("sfw")
        assert _word(tab) == "Rework"
        assert not str(tab.last_decision_strip.thumbnail.cget("image"))

        tab._set_selected_images(paths[1:])
        assert not _shown(tab)
    finally:
        tab.destroy()


@pytest.mark.gui
def test_a_kept_image_sent_to_another_lane_is_worded_with_that_lane(tk_root, tmp_path: Path):
    tab = ReviewTabFrame(tk_root)
    try:
        _open(tab, tmp_path)
        strip = tab.last_decision_strip

        tab._decide_current("retain", lane=LaneChoice("rework", "fix_hands"))
        assert _word(tab) == "Rework · Fix hands"
        assert str(strip.word.cget("background")) == "#2f6fe6"

        tab._on_decision_key("retain")  # the usual lane stays "Kept"
        assert _word(tab) == "Kept"

        tab._on_decision_key("undo")
        assert _word(tab) == "Rework · Fix hands"
    finally:
        tab.destroy()


@pytest.mark.gui
def test_a_clip_shows_its_saved_frame_and_a_mark_alone_without_one(tk_root, tmp_path: Path):
    run = tmp_path / "run"
    (run / "manifests").mkdir(parents=True)
    Image.new("RGB", (64, 48), "#336699").save(run / "frame_00001.png")
    with_still, without = run / "a.mp4", run / "b.mp4"
    (run / "manifests" / "a.json").write_text(
        json.dumps({"video_path": str(with_still), "thumbnail_path": str(run / "frame_00001.png")}),
        encoding="utf-8",
    )
    tab = ReviewTabFrame(tk_root)
    try:
        strip = tab.last_decision_strip
        # A Discard moved the clip: the still is found from where the run published it.
        strip.show(tmp_path / "archive" / "a.mp4", "discard", [], source=with_still)
        assert str(strip.thumbnail.cget("image")) and str(strip.thumbnail.cget("text")) == "▶"

        strip.show(without, "retain", [], source=without)
        assert not str(strip.thumbnail.cget("image"))
        assert str(strip.thumbnail.cget("text")) == "▶"
    finally:
        tab.destroy()
