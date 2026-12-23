"""DELETE-OWN-LANE through the real Review tab: the Deleted lane, and a reason in the click that discards.

Temporary roots and synthetic media only; every write goes through the one evidence writer.
"""

# ruff: noqa: F811

from __future__ import annotations

from pathlib import Path

import pytest

from src.gui.view_contracts.review_workspace_contract import ItemState, item_key
from src.gui.views import review_reasons_v2
from src.gui.views.review_reasons_v2 import NO_REASON_YET, WITH_REASON
from src.gui.views.review_tab_frame_v2 import ReviewTabFrame
from src.review import archive as arc
from src.review.review_evidence import file_sha256
from src.review.review_lists import DELETED_LANE
from tests.gui_v2.test_review_lanes_e_gui import _choose, _metadata, _open


def _rows(tab: ReviewTabFrame) -> list[str]:
    return list(tab._lanes.items_tree.get_children())


def _shown(tab: ReviewTabFrame) -> set[str]:
    actions = tab._lanes.actions
    return {str(item.cget("text")) for item in actions._items if str(item) not in actions._hidden}


@pytest.fixture
def lane(tk_root, tmp_path):
    """Three images; the first discarded plainly, the second with a reason in the click."""

    tab = ReviewTabFrame(tk_root)
    try:
        paths, writer = _open(tab, tmp_path)
        digests = [file_sha256(path) for path in paths]
        tab._on_decision_key("discard")
        tab.quick_reasons.buttons["hands"].invoke()
        _choose(tab, DELETED_LANE)
        yield tab, paths, digests, writer
    finally:
        tab.destroy()


@pytest.mark.gui
def test_one_click_discards_and_says_why_without_asking(tk_root, tmp_path):
    tab = ReviewTabFrame(tk_root)
    try:
        assert all(str(b.cget("state")) == "disabled" for b in tab.quick_reasons.buttons.values())
        paths, writer = _open(tab, tmp_path)
        buttons = tab.quick_reasons.buttons
        assert "face" in buttons and "other" not in buttons and "jitter" not in buttons

        buttons["face"].invoke()

        (row,) = _metadata(writer)
        assert (row["review_disposition"], row["review_reasons"]) == ("discard", ["face"])
        assert not paths[0].exists() and not tab.reason_row.shown  # said already: not asked again
        assert tab._current_key() == item_key(paths[1])
        tab._on_decision_key("undo")
        assert paths[0].exists()
    finally:
        tab.destroy()


@pytest.mark.gui
def test_the_lane_lists_no_reason_yet_first_and_offers_only_its_own_actions(lane):
    tab, _paths, digests, _writer = lane

    assert _rows(tab) == [NO_REASON_YET, digests[0], WITH_REASON, digests[1]]
    assert _shown(tab) == {"Reasons…", "Restore", "Open file", "Refresh"}
    tab._lanes.items_tree.selection_set([NO_REASON_YET])  # a heading is not an item
    tab._lanes._sync_buttons()
    assert tab._lanes.selected_items() == []
    assert str(tab._lanes.deleted.restore_button.cget("state")) == "disabled"

    tab._lanes.fill_lane_menu(tab._lanes.move_menu, "image", lambda _choice: None)
    menu = tab._lanes.move_menu
    labels = [menu.entrycget(index, "label") for index in range((menu.index("end") or 0) + 1)]
    assert labels and not any("Deleted" in label for label in labels)

    tab._lanes.choose_lane("inbox")
    assert {"Show in Review", "Mark done"} <= _shown(tab) and "Restore" not in _shown(tab)


def _edit(tab: ReviewTabFrame, digest: str):
    tab._lanes.items_tree.selection_set([digest])
    tab._lanes._sync_buttons()  # the selection event is only delivered when Tk is idle
    tab._lanes.deleted.reasons_button.invoke()
    return tab._lanes.deleted.row


@pytest.mark.gui
def test_a_reason_and_a_note_are_given_later_changed_and_cleared(lane):
    tab, paths, digests, writer = lane

    row = _edit(tab, digests[0])
    row.vars["face"].set(True)
    row.note_var.set("left eye")
    row.save()
    last = _metadata(writer)[-1]
    assert (last["review_reasons"], last["review_reason_note"]) == (["face", "other"], "left eye")
    assert _rows(tab)[0] == WITH_REASON and len(_rows(tab)) == 3
    assert not paths[0].exists()  # still in the archive

    row = _edit(tab, digests[0])
    assert row.vars["face"].get() and row.note_var.get() == "left eye"
    row.vars["face"].set(False)
    row.vars["hands"].set(True)
    row.save()  # the note was not touched, so it stays
    last = _metadata(writer)[-1]
    assert set(last["review_reasons"]) == {"hands", "other"}
    assert last["review_reason_note"] == "left eye"

    row = _edit(tab, digests[0])
    row.note_var.set("")
    row.save()
    last = _metadata(writer)[-1]
    assert last["review_reasons"] == ["hands"] and "review_reason_note" not in last

    count = len(_metadata(writer))
    _edit(tab, digests[0]).save()  # nothing changed: nothing is written
    assert len(_metadata(writer)) == count


@pytest.mark.gui
def test_restore_brings_the_file_back_as_an_ordinary_keep(lane):
    tab, paths, digests, writer = lane

    tab._lanes.items_tree.selection_set([digests[1]])
    tab._lanes.deleted.restore()

    last = _metadata(writer)[-1]
    default = tab._lanes.lists.default_lane_for("image")
    assert (last["review_disposition"], last["review_lane"]["id"]) == ("retain", default)
    assert paths[1].exists() and _rows(tab) == [NO_REASON_YET, digests[0]]
    assert "Restored 1" in tab._feedback_status_var.get()
    tab._session.refresh()
    assert tab._session.state_of(item_key(paths[1])) is not ItemState.ARCHIVED


@pytest.mark.gui
def test_an_item_that_is_not_open_in_review_is_restored_too(tk_root, lane, tmp_path):
    _first, paths, digests, writer = lane
    tab = ReviewTabFrame(tk_root)
    try:
        tab._resolve_evidence_writer = lambda: writer
        tab._output_root = lambda: tmp_path / "output"
        _choose(tab, DELETED_LANE)
        assert not tab._session.paths()
        tab._lanes.items_tree.selection_set([digests[0]])
        tab._lanes.deleted.restore()
        assert paths[0].exists()
    finally:
        tab.destroy()


@pytest.mark.gui
def test_open_file_shows_the_copy_in_the_archive(lane, monkeypatch, tmp_path):
    tab, paths, digests, _writer = lane
    opened: list[str] = []
    monkeypatch.setattr(review_reasons_v2.os, "startfile", opened.append, raising=False)

    tab._lanes.items_tree.selection_set([digests[0]])
    tab._lanes.deleted.open_file()

    assert [Path(path) for path in opened] == [arc.mirror_target(paths[0], tmp_path / "output")]
