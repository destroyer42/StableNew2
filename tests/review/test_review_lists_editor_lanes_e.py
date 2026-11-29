"""REVIEW-LANES (LANES-E): the owner's edits to the lists, as a draft of the overlay (design 5.3)."""

from __future__ import annotations

import json

import pytest

from src.review.review_lists import IMAGE, load_review_lists, read_overlay
from src.review.review_lists_editor import (
    DELETE_REASONS,
    KEEP_REASONS,
    LANES,
    EditRefused,
    ListsDraft,
)
from src.utils import atomic_io


def _ids(draft: ListsDraft, kind: str) -> list[str]:
    return [row.id for row in draft.rows(kind)]


def test_the_overlay_saves_atomically_and_the_pc_reads_it_back(tmp_path):
    path = tmp_path / "Settings" / "review_lists.json"
    draft = ListsDraft()
    added = draft.add(DELETE_REASONS, "Extra leg", [IMAGE])
    draft.rename(DELETE_REASONS, "hands", "Bad hands")
    draft.set_hidden(DELETE_REASONS, "duplicate", True)
    draft.add_album("Portraits 2026")
    draft.set_default_lane(IMAGE, "inbox")
    assert draft.dirty

    draft.save(path)

    assert not draft.dirty
    assert [p.name for p in path.parent.iterdir()] == ["review_lists.json"]  # no temp file left
    lists = load_review_lists(path)
    assert added == "c_extra_leg" and lists.reason(added).label == "Extra leg"
    assert lists.reason("hands").label == "Bad hands"
    assert lists.reason("duplicate").hidden is True
    assert [album.label for album in lists.albums] == ["Portraits 2026"]
    assert lists.default_lane_for(IMAGE) == "inbox"


def test_a_failed_save_leaves_the_saved_file_as_it_was(tmp_path, monkeypatch):
    path = tmp_path / "review_lists.json"
    first = ListsDraft()
    first.rename(KEEP_REASONS, "pose", "Nice pose")
    first.save(path)
    before = path.read_bytes()

    def refuse(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(atomic_io, "_replace_with_retry", refuse)
    second = ListsDraft.load(path)
    second.rename(KEEP_REASONS, "pose", "Pose again")
    with pytest.raises(OSError):
        second.save(path)

    assert path.read_bytes() == before
    assert second.dirty  # still unsaved
    assert [p.name for p in tmp_path.iterdir()] == ["review_lists.json"]


@pytest.mark.parametrize(
    ("kind", "entry"), [(DELETE_REASONS, "hands"), (KEEP_REASONS, "pose"), (LANES, "rework")]
)
def test_a_built_in_entry_cannot_be_deleted_only_hidden_or_retired(kind, entry):
    draft = ListsDraft()

    with pytest.raises(EditRefused, match="built in"):
        draft.delete(kind, entry)
    assert entry in _ids(draft, kind)

    draft.set_hidden(kind, entry, True)
    draft.set_retired(kind, entry, True)
    row = next(row for row in draft.rows(kind) if row.id == entry)
    assert (row.hidden, row.retired, row.state) == (True, True, "Retired")


def test_the_system_lane_cannot_be_changed():
    draft = ListsDraft()
    for change in (
        lambda: draft.rename(LANES, "done", "Over"),
        lambda: draft.set_hidden(LANES, "done", True),
        lambda: draft.delete(LANES, "done"),
        lambda: draft.move(LANES, "done", -1),
    ):
        with pytest.raises(EditRefused, match="system lane"):
            change()


def test_a_saved_custom_entry_is_retired_not_removed_so_its_id_is_never_reused(tmp_path):
    path = tmp_path / "review_lists.json"
    draft = ListsDraft()
    unsaved = draft.add(LANES, "Print", [IMAGE])
    assert draft.delete(LANES, unsaved) == "removed"
    assert unsaved not in _ids(draft, LANES)

    saved = draft.add(DELETE_REASONS, "Extra leg", [IMAGE])
    draft.save(path)
    assert draft.delete(DELETE_REASONS, saved) == "retired"
    draft.save(path)

    reloaded = ListsDraft.load(path)
    assert load_review_lists(path).reason(saved).retired is True
    assert reloaded.add(DELETE_REASONS, "Extra leg", [IMAGE]) == "c_extra_leg_2"


def test_labels_the_pc_would_not_take_are_refused_and_nothing_changes():
    draft = ListsDraft()
    for label in ("", "a/b", "x" * 41, "tab\there"):
        with pytest.raises(EditRefused, match="1 to 40"):
            draft.rename(DELETE_REASONS, "face", label)
        with pytest.raises(EditRefused):
            draft.add(DELETE_REASONS, label, [IMAGE])
    assert draft.lists().reason("face").label == "Face"
    assert not draft.dirty and draft.overlay()["reasons"] == {}
    with pytest.raises(EditRefused, match="Image, Clip"):
        draft.add(KEEP_REASONS, "Nice", [])


def test_move_reorders_within_one_list_only():
    draft = ListsDraft()
    before = _ids(draft, DELETE_REASONS)
    keep_before = _ids(draft, KEEP_REASONS)

    draft.move(DELETE_REASONS, before[1], -1)
    draft.move(DELETE_REASONS, before[0], 1)  # already moved down one: now third
    draft.move(DELETE_REASONS, before[1], -1)  # at the top: nothing happens

    after = _ids(draft, DELETE_REASONS)
    assert after[:3] == [before[1], before[2], before[0]]
    assert sorted(after) == sorted(before)
    assert _ids(draft, KEEP_REASONS) == keep_before


def test_only_a_custom_delete_reason_takes_a_rescue_and_it_must_fit():
    draft = ListsDraft()
    custom = draft.add(DELETE_REASONS, "Extra leg", [IMAGE])

    draft.set_rescue(custom, "rework", "fix_hands")
    assert draft.lists().reason(custom).rescue.action == "fix_hands"
    assert "Rework" in next(row.rescue for row in draft.rows(DELETE_REASONS) if row.id == custom)
    with pytest.raises(EditRefused, match="does not offer"):
        draft.set_rescue(custom, "rework", "make_video")
    with pytest.raises(EditRefused, match="same media"):
        draft.set_rescue(custom, "storyboard")  # a clip lane for an image reason
    with pytest.raises(EditRefused, match="built-in"):
        draft.set_rescue("hands", "rework", "fix_face")
    draft.set_rescue(custom, "")
    assert draft.lists().reason(custom).rescue is None


def test_the_default_lane_must_take_the_media_and_albums_are_checked(tmp_path):
    draft = ListsDraft()
    with pytest.raises(EditRefused):
        draft.set_default_lane(IMAGE, "storyboard")
    with pytest.raises(EditRefused):
        draft.set_default_lane(IMAGE, "done")
    with pytest.raises(EditRefused, match="album name"):
        draft.add_album("bad/name")
    draft.add_album("Trips")
    with pytest.raises(EditRefused, match="already"):
        draft.add_album("Trips")
    draft.remove_album("Trips")
    assert draft.albums() == []

    path = tmp_path / "review_lists.json"
    draft.save(path)
    assert json.loads(path.read_text(encoding="utf-8"))["version"] == 1
    assert read_overlay(path)["albums"] == []
