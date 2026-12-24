"""Clips in the PC Review list, through the real Review tab (temporary roots, synthetic media only).

A clip is listed, held, undone, retained and discarded like an image, with its own lanes and reasons; the tools that
need a picture are off for it and say why.
"""

# ruff: noqa: F811

from __future__ import annotations

import tkinter as tk
from pathlib import Path

import pytest

from src.gui.view_contracts.review_workspace_contract import (
    ItemState,
    item_key,
    media_count_text,
    selection_label_text,
)
from src.gui.views import review_clip_rules_v2, review_open_v2
from src.gui.views.review_lanes_v2 import LaneChoice
from src.gui.views.review_tab_frame_v2 import ReviewTabFrame
from src.review import archive as arc
from src.review.review_desk_lanes import keep_metadata, read_desk_lanes
from src.review.review_evidence import file_sha256, save_disposition
from src.review.review_lists import default_lists
from src.review.workspace_io import scan_image_folder
from tests.gui_v2.edit_work_helpers import use_manual_registry
from tests.gui_v2.test_review_lanes_e_gui import _clip, _metadata, _outputs
from tests.gui_v2.test_review_lifecycle_621_gui import _attach_writer

SHOWN_TOOLS = (
    "compare_button",
    "use_picture_button",
    "edit_image_button",
    "write_rating_button",
    "save_rating_button",
)
HIGHLIGHTED_TOOLS = ("send_video_button", "send_to_button", "apply_selected_button")


@pytest.fixture
def warnings(monkeypatch) -> list[str]:
    """What the tab warned about; a real message box would hang the run."""

    said: list[str] = []
    monkeypatch.setattr(
        review_clip_rules_v2.messagebox,
        "showwarning",
        lambda _title, text, **_kwargs: said.append(text),
    )
    return said


def _open_mixed(tab: ReviewTabFrame, tmp_path: Path):
    """One image, then one clip, then another clip; the image is shown."""

    image = _outputs(tmp_path, 1)[0]
    clips = [_clip(tmp_path, "walk.mp4"), _clip(tmp_path, "turn.mp4")]
    writer = _attach_writer(tab, tmp_path)
    tab._set_selected_images([image, *clips])
    return image, clips, writer


def _labels(menu: tk.Menu) -> list[str]:
    end = menu.index("end")
    return [] if end is None else [str(menu.entrycget(i, "label")) for i in range(end + 1)]


def _state(tab: ReviewTabFrame, name: str) -> str:
    return str(getattr(tab, name).cget("state"))


def _highlight(tab: ReviewTabFrame, *rows: int) -> None:
    tab.images_list.selection_clear(0, tk.END)
    for row in rows:
        tab.images_list.selection_set(row)
    tab._refresh_decision_controls()


# -- words and the folder scan (no window) ---------------------------------------------------------------------------


def test_the_count_says_images_only_for_images_and_names_clips() -> None:
    assert selection_label_text(3, 3) == "3 image(s) selected"
    assert selection_label_text(3, 3, clips=1) == "2 image(s), 1 clip(s) selected"
    assert selection_label_text(2, 2, clips=2) == "2 clip(s) selected"
    assert media_count_text(["a.png"]) == "1 image(s)"
    assert media_count_text(["a.png", "b.mp4", "c.webm"]) == "1 image(s), 2 clip(s)"


def test_a_folder_scan_lists_clips_only_when_asked_and_counts_them_in_the_limit(tmp_path) -> None:
    image, clip = _outputs(tmp_path, 1)[0], _clip(tmp_path)
    root = tmp_path / "output"

    assert list(scan_image_folder(root, skip=()).paths) == [image]
    both = scan_image_folder(root, skip=(), suffixes=review_open_v2.REVIEW_SUFFIXES)
    assert set(both.paths) == {image, clip}
    over = scan_image_folder(root, skip=(), limit=1, suffixes=review_open_v2.REVIEW_SUFFIXES)
    assert over.too_many


# -- the list and the folder dialog ----------------------------------------------------------------------------------


@pytest.mark.gui
def test_a_folder_with_clips_loads_off_the_ui_thread(tk_root, tmp_path, monkeypatch):
    registry = use_manual_registry(monkeypatch)
    tab = ReviewTabFrame(tk_root)
    try:
        _attach_writer(tab, tmp_path)
        image, clip = _outputs(tmp_path, 1)[0], _clip(tmp_path)
        monkeypatch.setattr(
            review_open_v2.filedialog, "askdirectory", lambda **_: str(tmp_path / "output")
        )
        tab._on_select_folder()

        assert not tab._session.items  # only the worker walks the folder
        assert "images and clips" in tab.selection_label.cget("text")
        registry.run_all()
        assert {item.path for item in tab._session.items} == {image, clip}
        assert tab.selection_label.cget("text") == "1 image(s), 1 clip(s) selected"
    finally:
        tab.destroy()


@pytest.mark.gui
def test_a_list_of_images_keeps_its_words_and_its_tools(tk_root, tmp_path):
    tab = ReviewTabFrame(tk_root)
    try:
        _attach_writer(tab, tmp_path)
        tab._set_selected_images(_outputs(tmp_path, 2))

        assert tab.selection_label.cget("text") == "2 image(s) selected"
        assert "face" in tab.quick_reasons.buttons and "jitter" not in tab.quick_reasons.buttons
        assert tab._picture_tools._tips == {}  # the gate touched nothing
    finally:
        tab.destroy()


# -- Hold ------------------------------------------------------------------------------------------------------------


@pytest.mark.gui
def test_hold_keeps_a_clip_undecided_in_later_and_undo_takes_it_back(tk_root, tmp_path):
    tab = ReviewTabFrame(tk_root)
    try:
        _image, clips, writer = _open_mixed(tab, tmp_path)
        key = item_key(clips[0])
        tab._select_key(key)
        assert tab._current_key() == key and _state(tab, "hold_button") == "normal"

        tab._on_decision_key("hold")

        [metadata] = _metadata(writer)
        assert metadata["review_disposition"] == "hold"
        assert metadata["review_lane"] == {"id": "inbox", "action": None, "album": None}
        assert metadata["image_path"] == str(clips[0])
        assert tab._session.state_of(key) is ItemState.TO_REVIEW
        assert tab.images_list.get(1) == "[To review] walk.mp4 · Later · not decided"
        assert clips[0].exists()

        tab._on_decision_key("undo")
        assert _metadata(writer)[-1]["review_disposition"] == "cleared"
        assert tab.images_list.get(1) == "[To review] walk.mp4"
    finally:
        tab.destroy()


@pytest.mark.gui
def test_a_clip_held_in_a_lane_is_read_like_one_held_from_the_phone(tk_root, tmp_path):
    tab = ReviewTabFrame(tk_root)
    try:
        _image, clips, writer = _open_mixed(tab, tmp_path)
        tab._select_key(item_key(clips[0]))
        assert tab._decide_current("hold", lane=LaneChoice("continue"))
        # The phone's hold reaches the same evidence through the same writer function.
        save_disposition(
            writer,
            image_path=clips[1],
            disposition="hold",
            artifact_sha256=file_sha256(clips[1]),
            metadata=keep_metadata(default_lists(), clips[1], lane_id="continue"),
        )

        lanes = read_desk_lanes(writer.records_path, index_path=tmp_path / "lanes.sqlite3")
        found = {item.path: item.entry for item in lanes.items("continue")}
        assert set(found) == set(clips)
        assert {(e.media, e.lane, e.held) for e in found.values()} == {("clip", "continue", True)}
        desk, phone = _metadata(writer)
        assert desk["review_lane"] == phone["review_lane"]
    finally:
        tab.destroy()


@pytest.mark.gui
def test_a_held_clip_keeps_its_lane_on_retain(tk_root, tmp_path):
    tab = ReviewTabFrame(tk_root)
    try:
        _image, clips, writer = _open_mixed(tab, tmp_path)
        key = item_key(clips[0])
        tab._select_key(key)
        assert tab._decide_current("hold", lane=LaneChoice("continue"))
        tab._select_key(key)
        tab._on_decision_key("retain")

        assert _metadata(writer)[-1]["review_disposition"] == "retain"
        assert _metadata(writer)[-1]["review_lane"]["id"] == "continue"
        assert tab._session.state_of(key) is ItemState.RETAINED
    finally:
        tab.destroy()


@pytest.mark.gui
def test_a_decision_on_a_clip_records_the_job_that_made_it(tk_root, tmp_path, monkeypatch):
    monkeypatch.setattr(
        "src.gui.views.review_tab_frame_v2.clip_decision_job",
        lambda path, *, repository: f"job-of-{Path(path).stem}",
    )
    tab = ReviewTabFrame(tk_root)
    try:
        _image, clips, writer = _open_mixed(tab, tmp_path)
        tab._select_key(item_key(clips[0]))
        tab._on_decision_key("hold")
        assert _metadata(writer)[0]["source_job_id"] == "job-of-walk"
    finally:
        tab.destroy()


# -- lanes and reasons per media -------------------------------------------------------------------------------------


@pytest.mark.gui
def test_the_menus_and_reasons_are_those_of_the_item_shown(tk_root, tmp_path):
    tab = ReviewTabFrame(tk_root)
    try:
        image, clips, _writer = _open_mixed(tab, tmp_path)
        menus = (tab._lanes.lane_menu, tab._lanes.hold_menu)

        def offered() -> list[str]:
            texts = []
            for menu in menus:
                menu.tk.call(menu.cget("postcommand"))  # what opening the menu runs
                texts.append(" | ".join(_labels(menu)))
            assert texts[0] == texts[1]  # Hold in offers the lanes of Lane
            return texts

        tab._select_key(item_key(clips[0]))
        text = offered()[0]
        assert "Continue" in text and "Storyboard" in text and "Rework" not in text
        assert "jitter" in tab.quick_reasons.buttons and "hands" not in tab.quick_reasons.buttons

        tab._select_key(item_key(image))
        text = offered()[0]
        assert "Rework" in text and "Continue" not in text
        assert "hands" in tab.quick_reasons.buttons and "jitter" not in tab.quick_reasons.buttons
    finally:
        tab.destroy()


@pytest.mark.gui
def test_a_clip_is_discarded_with_a_clip_reason_and_undo_restores_it(tk_root, tmp_path):
    tab = ReviewTabFrame(tk_root)
    try:
        _image, clips, writer = _open_mixed(tab, tmp_path)
        tab._select_key(item_key(clips[0]))
        assert tab._decide_current("discard", reason="jitter")

        assert _metadata(writer)[0]["review_reasons"] == ["jitter"]
        assert not clips[0].exists()
        assert arc.mirror_target(clips[0], tmp_path / "output").exists()
        tab._on_decision_key("undo")
        assert clips[0].exists()
    finally:
        tab.destroy()


@pytest.mark.gui
def test_images_and_clips_together_are_discarded_only_without_a_reason(tk_root, tmp_path):
    tab = ReviewTabFrame(tk_root)
    try:
        image, clips, writer = _open_mixed(tab, tmp_path)
        asked: list[int] = []
        tab._confirm_discard_hook = lambda count: asked.append(count) or True
        _highlight(tab, 0, 1)

        assert not tab._decide_current("discard", reason="artifacts")
        assert "reasons differ" in tab._feedback_status_var.get()
        assert _metadata(writer) == [] and not asked and image.exists() and clips[0].exists()

        assert tab._decide_current("discard")
        assert asked == [2] and not image.exists() and not clips[0].exists()
        assert not tab.reason_row.shown  # no one list of reasons fits both
    finally:
        tab.destroy()


# -- what needs a picture --------------------------------------------------------------------------------------------


@pytest.mark.gui
def test_picture_tools_are_off_for_a_clip_say_why_and_come_back(tk_root, tmp_path):
    tab = ReviewTabFrame(tk_root)
    try:
        image, clips, _writer = _open_mixed(tab, tmp_path)
        names = (*SHOWN_TOOLS, *HIGHLIGHTED_TOOLS)
        before = {name: (_state(tab, name), getattr(tab, name).tooltip.text) for name in names}

        tab._select_key(item_key(clips[0]))
        for name in names:
            assert _state(tab, name) == "disabled", name
            assert "walk.mp4 is a clip" in getattr(tab, name).tooltip.text, name
        assert _state(tab, "mark_rework_button") == "disabled"
        assert "is a clip" in tab._session.decide_state(item_key(clips[0]), "rework").reason
        assert "is a clip" in tab._session.single_tool_state(item_key(clips[0])).reason

        tab._select_key(item_key(image))
        after = {name: (_state(tab, name), getattr(tab, name).tooltip.text) for name in names}
        assert after == before
        assert _state(tab, "mark_rework_button") == "normal"
    finally:
        tab.destroy()


@pytest.mark.gui
def test_rework_by_key_and_a_stale_rating_click_write_nothing_for_a_clip(
    tk_root, tmp_path, warnings
):
    tab = ReviewTabFrame(tk_root)
    try:
        _image, clips, writer = _open_mixed(tab, tmp_path)
        tab._select_key(item_key(clips[0]))

        tab._on_decision_key("rework")
        tab._save_feedback()

        assert _metadata(writer) == []
        assert warnings == ["Save rating works on images only: walk.mp4 is a clip."]
    finally:
        tab.destroy()
