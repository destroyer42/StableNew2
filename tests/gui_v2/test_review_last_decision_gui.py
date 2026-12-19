"""PC-LAST-DECISION: the strip under the Review picture (temporary roots, synthetic media only)."""

# ruff: noqa: F811

from __future__ import annotations

from pathlib import Path

import pytest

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
