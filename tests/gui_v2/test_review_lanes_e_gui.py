"""REVIEW-LANES (LANES-E) through the real Review tab and the lists window (temporary roots, synthetic media only).

Discard with reasons, Retain into a lane, the lane filter and view, Mark done, Open in Storyboard and Harvest Motion.
Every write goes through the one evidence writer; the lane index is the per-test one (``tests/conftest.py``). A real
modal would hang the run, so the window's confirmation is injected.
"""

# ruff: noqa: F811

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.gui.view_contracts.review_workspace_contract import ItemState, item_key
from src.gui.views import review_lists_window_v2
from src.gui.views.review_lanes_v2 import ALL_LANES, LaneChoice
from src.gui.views.review_lists_window_v2 import ReviewListsWindow, open_review_lists_window
from src.gui.views.review_tab_frame_v2 import ReviewTabFrame
from src.review import archive as arc
from src.review.review_desk_lanes import keep_metadata
from src.review.review_evidence import file_sha256, save_disposition
from src.review.review_lists import default_lists, load_review_lists
from src.review.review_lists_editor import DELETE_REASONS, LANES
from src.video import storyboard_import
from src.video.storyboard_import import KnownClip
from tests.gui_v2.test_review_lifecycle_621_gui import _attach_writer, _evidence_rows, _png


def _outputs(tmp_path: Path, count: int = 3) -> list[Path]:
    return [_png(tmp_path / "output" / "Pipeline" / "run" / f"s{i}.png", i) for i in range(count)]


def _clip(tmp_path: Path, name: str = "walk.mp4") -> Path:
    path = tmp_path / "output" / "Video" / "run" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x00\x00\x00\x18ftypmp42" + hashlib.sha256(name.encode()).digest())
    return path


def _metadata(writer) -> list[dict]:
    return [row["metadata"] for row in _evidence_rows(writer)]


def _open(tab: ReviewTabFrame, tmp_path: Path, count: int = 3):
    paths = _outputs(tmp_path, count)
    writer = _attach_writer(tab, tmp_path)
    tab._set_selected_images(paths)
    return paths, writer


def _choose(tab: ReviewTabFrame, lane_id: str) -> None:
    tab._lanes.refresh()
    tab._lanes.choose_lane(lane_id)


@pytest.mark.gui
def test_discard_moves_to_the_archive_and_the_reasons_after_it_add_one_row(tk_root, tmp_path):
    tab = ReviewTabFrame(tk_root)
    try:
        paths, writer = _open(tab, tmp_path)
        tab._on_decision_key("discard")

        assert not paths[0].exists() and arc.mirror_target(paths[0], tmp_path / "output").exists()
        assert len(_evidence_rows(writer)) == 1
        row = tab.reason_row
        assert row.shown and "s0.png discarded" in row.title_var.get()
        assert "jitter" not in row.vars  # clip reasons are not offered for an image
        row.vars["hands"].set(True)
        row.vars["other"].set(True)
        row._sync_note()
        assert row.note_entry.winfo_manager()  # Other asks for a note
        row.note_var.set("extra finger\n on the left")
        row.save()

        metadata = _metadata(writer)
        assert len(metadata) == 2 and not row.shown
        assert [m["review_disposition"] for m in metadata] == ["discard", "discard"]
        assert metadata[1]["review_reasons"] == ["hands", "other"]
        assert metadata[1]["review_reason_note"] == "extra finger on the left"
        assert "review_reasons" not in metadata[0]
        assert tab._session.state_of(item_key(paths[0])) is ItemState.ARCHIVED
        assert arc.mirror_target(paths[0], tmp_path / "output").exists()  # not moved again
        assert "Reasons saved for 1" in tab._feedback_status_var.get()
        tab._on_decision_key("undo")  # Undo still takes back the discard itself
        assert paths[0].exists()
    finally:
        tab.destroy()


@pytest.mark.gui
def test_a_discard_decided_with_reasons_is_one_row_and_one_move(tk_root, tmp_path):
    tab = ReviewTabFrame(tk_root)
    try:
        paths, writer = _open(tab, tmp_path)
        tab._bind_writer()
        key = item_key(paths[1])
        metadata = {"review_reasons": ["face"]}

        assert tab._session.decide(key, "discard", metadata=metadata)

        assert _metadata(writer) == [
            {**_metadata(writer)[0], "review_reasons": ["face"], "review_disposition": "discard"}
        ]
        assert not paths[1].exists()
        assert arc.mirror_target(paths[1], tmp_path / "output").exists()
    finally:
        tab.destroy()


@pytest.mark.gui
def test_the_reasons_row_can_be_dismissed_and_saves_nothing(tk_root, tmp_path):
    tab = ReviewTabFrame(tk_root)
    try:
        _paths, writer = _open(tab, tmp_path)
        tab._on_decision_key("discard")
        tab.reason_row.vars["face"].set(True)
        tab.reason_row.dismiss()
        assert not tab.reason_row.shown and len(_evidence_rows(writer)) == 1
        tab._on_decision_key("discard")
        assert tab.reason_row.shown
        tab._on_decision_key("retain")  # the next decision closes it
        assert not tab.reason_row.shown
    finally:
        tab.destroy()


@pytest.mark.gui
def test_retain_goes_to_the_default_lane_and_lane_menu_retains_into_the_chosen_lane(
    tk_root, tmp_path
):
    tab = ReviewTabFrame(tk_root)
    try:
        paths, writer = _open(tab, tmp_path)
        tab._on_decision_key("retain")
        assert tab._decide_current("retain", lane=LaneChoice("rework", "fix_hands"))

        metadata = _metadata(writer)
        assert metadata[0]["review_lane"] == {"id": "gallery", "action": None, "album": None}
        assert metadata[1]["review_lane"] == {"id": "rework", "action": "fix_hands", "album": None}
        assert metadata[1]["image_path"] == str(paths[1])
        menu = tab._lanes.lane_menu
        for _ in range(3):  # opening it fills it; refills do not pile up submenus
            tab.tk.call(menu.cget("postcommand"))
        assert len(menu.winfo_children()) == 1  # Rework's actions (no albums listed)
        labels = [
            tab._lanes.lane_menu.entrycget(i, "label")
            for i in range(tab._lanes.lane_menu.index("end") + 1)
        ]
        assert labels == ["Rework", "Make clip", "Rate", "Gallery (default)", "Later"]
        assert tab._lanes.lane_menu.type(0) == "cascade"  # Rework offers its actions

        _choose(tab, "rework")
        assert tab._lanes.lane_var.get() == "Rework (1)"
        assert tab._lanes.panel.winfo_manager()
        values = tab._lanes.items_tree.item(tab._lanes.items_tree.get_children()[0], "values")
        assert values[:3] == ("s1.png", "waiting", "Fix hands")
        assert "Gallery (1)" in tab._lanes.lane_box.cget("values")
        tab._lanes.lane_var.set(ALL_LANES)
        tab._lanes._on_lane_chosen()
        assert not tab._lanes.panel.winfo_manager()
    finally:
        tab.destroy()


@pytest.mark.gui
def test_lane_view_moves_marks_done_and_opens_desk_work_in_review(tk_root, tmp_path):
    tab = ReviewTabFrame(tk_root)
    try:
        paths, writer = _open(tab, tmp_path)
        tab._on_decision_key("rework")  # the desktop's Re-work is in Rework, on the desk
        _choose(tab, "rework")
        tree = tab._lanes.items_tree
        tree.selection_set(tree.get_children()[0])
        tab._lanes._sync_buttons()
        assert str(tab._lanes.reprocess_button.cget("state")) == "normal"
        assert tree.item(tree.get_children()[0], "values")[2] == "On the desk"

        tab._confirm_replace_hook = lambda *_args: True
        assert tab._lanes.open_in_reprocess() == 1
        assert tab.selected_images == [paths[0]]
        assert "Edit mask" in tab.workflow_hint_label.cget("text")

        _choose(tab, "rework")
        tree.selection_set(tree.get_children()[0])
        assert tab._lanes.move_selected(LaneChoice("inbox")) == 1
        assert tab._lanes.lanes.count("rework") == 0 and tab._lanes.lanes.count("inbox") == 1

        tab._lanes.choose_lane("inbox")
        tree.selection_set(tree.get_children()[0])
        assert tab._lanes.mark_done() == 1
        assert tab._lanes.lanes.count("inbox") == 0
        assert [item.name for item in tab._lanes.lanes.items("done")] == ["s0.png"]
        assert "Finished (1)" in tab._lanes.lane_box.cget("values")
        assert [m["review_lane"]["id"] for m in _metadata(writer)[1:]] == ["inbox", "done"]
    finally:
        tab.destroy()


class _FakeStoryboards:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def create_from_clip(self, job_id: str, title: str) -> SimpleNamespace:
        self.calls.append((job_id, title))
        return SimpleNamespace(storyboard_id="sb-1")


def _clip_in_lane(tab: ReviewTabFrame, tmp_path: Path, lane: str) -> tuple[Path, object]:
    writer = _attach_writer(tab, tmp_path)
    clip = _clip(tmp_path)
    save_disposition(
        writer,
        image_path=clip,
        disposition="retain",
        artifact_sha256=file_sha256(clip),
        metadata=keep_metadata(default_lists(), clip, lane_id=lane),
    )
    return clip, writer


@pytest.mark.gui
def test_open_in_storyboard_calls_the_service_writes_done_and_shows_the_storyboard(
    tk_root, tmp_path, monkeypatch
):
    tab = ReviewTabFrame(tk_root)
    try:
        clip, writer = _clip_in_lane(tab, tmp_path, "storyboard")
        service = _FakeStoryboards()
        opened: list[str] = []
        storyboard_tab = SimpleNamespace(open_storyboard=opened.append)
        tab.app_controller = SimpleNamespace(
            get_video_workflow_controller=lambda: SimpleNamespace(storyboards=service),
            main_window=SimpleNamespace(storyboard_tab=storyboard_tab),
        )
        tab._resolve_learning_controller = lambda: None  # type: ignore[method-assign]
        tab._resolve_evidence_writer = lambda: writer  # type: ignore[method-assign]
        asked: list[Path] = []

        def resolve(path, *, repository):
            asked.append(Path(path))
            return KnownClip("unique", ("job12345678",))

        monkeypatch.setattr(storyboard_import, "resolve_published_clip", resolve)
        _choose(tab, "storyboard")
        tree = tab._lanes.items_tree
        tree.selection_set(tree.get_children()[0])
        tab._lanes._sync_buttons()
        tab._lanes.actions.reflow()
        shown = [widget for row in tab._lanes.actions.rows() for widget in row]
        assert tab._lanes.storyboard_button in shown and tab._lanes.harvest_button not in shown

        assert tab._lanes.open_in_storyboard()

        assert asked == [clip]
        assert service.calls == [("job12345678", "Storyboard job12345")]
        assert opened == ["sb-1"]
        assert _metadata(writer)[-1]["review_lane"]["id"] == "done"
        assert tab._lanes.lanes.count("storyboard") == 0
    finally:
        tab.destroy()


@pytest.mark.gui
def test_a_clip_without_a_known_job_is_not_made_into_a_storyboard(tk_root, tmp_path, monkeypatch):
    tab = ReviewTabFrame(tk_root)
    try:
        _clip_path, writer = _clip_in_lane(tab, tmp_path, "storyboard")
        service = _FakeStoryboards()
        tab.app_controller = SimpleNamespace(
            get_video_workflow_controller=lambda: SimpleNamespace(storyboards=service),
            main_window=None,
        )
        monkeypatch.setattr(
            storyboard_import,
            "resolve_published_clip",
            lambda path, *, repository: KnownClip("none", detail="No job recorded this clip."),
        )
        _choose(tab, "storyboard")
        tab._lanes.items_tree.selection_set(tab._lanes.items_tree.get_children()[0])
        tab._lanes.open_in_storyboard()

        assert service.calls == []
        assert "No job recorded this clip" in tab._feedback_status_var.get()
        assert len(_evidence_rows(writer)) == 1  # nothing written
    finally:
        tab.destroy()


@pytest.mark.gui
def test_harvest_motion_opens_the_window_and_a_saved_window_writes_done(tk_root, tmp_path):
    tab = ReviewTabFrame(tk_root)
    try:
        clip, writer = _clip_in_lane(tab, tmp_path, "harvest")
        opened: list[tuple[object, object]] = []

        def open_motion_harvest(ref, *, on_saved=None):
            opened.append((ref, on_saved))

        tab.app_controller = SimpleNamespace(
            main_window=SimpleNamespace(
                video_workflow_tab=SimpleNamespace(open_motion_harvest=open_motion_harvest)
            )
        )
        tab._resolve_learning_controller = lambda: None  # type: ignore[method-assign]
        tab._resolve_evidence_writer = lambda: writer  # type: ignore[method-assign]
        _choose(tab, "harvest")
        tab._lanes.items_tree.selection_set(tab._lanes.items_tree.get_children()[0])

        assert tab._lanes.harvest_motion()
        ref, on_saved = opened[0]
        assert ref.path == str(clip) and ref.surface == "review_lane"
        assert len(_evidence_rows(writer)) == 1  # opening writes nothing
        on_saved(SimpleNamespace(asset_id="a1"))
        assert _metadata(writer)[-1]["review_lane"]["id"] == "done"
        assert tab._lanes.lanes.count("harvest") == 0
    finally:
        tab.destroy()


@pytest.mark.gui
def test_the_lists_window_saves_the_overlay_and_refuses_to_delete_a_built_in(tk_root, tmp_path):
    path = tmp_path / "Settings" / "review_lists.json"
    saved: list[object] = []
    window = ReviewListsWindow(
        tk_root, overlay_path=path, on_saved=saved.append, confirm=lambda *_: True
    )
    try:
        assert window.draft is not None
        tree = window.trees[DELETE_REASONS]
        assert "hands" in tree.get_children()

        tree.selection_set("hands")
        window._on_select(DELETE_REASONS)
        assert not window.delete(DELETE_REASONS)
        assert "built in" in window.status_var.get() and tree.exists("hands")

        window.label_vars[DELETE_REASONS].set("Extra leg")
        assert window.add(DELETE_REASONS)
        assert tree.exists("c_extra_leg")
        window.label_vars[LANES].set("Print")
        assert window.add(LANES)
        window.trees[LANES].selection_set("harvest")
        assert window.toggle_hidden(LANES)
        assert window.trees[LANES].item("harvest", "values")[4] == "Hidden"
        window.album_var.set("Portraits")
        assert window.add_album()

        window.save()

        assert path.exists() and saved
        lists = load_review_lists(path)
        assert lists.reason("c_extra_leg").label == "Extra leg"
        assert lists.lane("c_print").label == "Print" and lists.lane("harvest").hidden
        assert [album.label for album in lists.albums] == ["Portraits"]
        assert json.loads(path.read_text(encoding="utf-8"))["version"] == 1
        assert "Saved" in window.status_var.get()
    finally:
        window.destroy()


@pytest.mark.gui
def test_the_lists_window_shows_used_by_and_asks_before_dropping_changes(tk_root, tmp_path):
    tab = ReviewTabFrame(tk_root)
    try:
        _paths, writer = _open(tab, tmp_path)
        tab._on_decision_key("discard")
        tab.reason_row.vars["hands"].set(True)
        tab.reason_row.save()
        asked: list[str] = []
        window = open_review_lists_window(
            tab,
            overlay_path=tmp_path / "review_lists.json",
            records_path=lambda: writer.records_path,
            confirm=lambda _title, message: asked.append(message) or False,
        )
        assert open_review_lists_window(tab) is window  # one window
        assert window.trees[DELETE_REASONS].item("hands", "values")[5] == "1"
        window.trees[DELETE_REASONS].selection_set("face")
        window.toggle_hidden(DELETE_REASONS)
        window.close()  # declined: stays open
        assert asked and window.winfo_exists()
        window._confirm = lambda *_: True
        window.close()
        assert not window.winfo_exists()
        assert review_lists_window_v2._OPEN.get(str(tab.winfo_toplevel())) is window
    finally:
        tab.destroy()


@pytest.mark.gui
def test_the_harvest_host_tells_the_opener_of_saves_from_the_source_it_opened(tk_root, monkeypatch):
    from src.gui.views import video_workflow_harvest_host as host_module
    from src.video.motion_library.harvest_service import HarvestSourceRef

    class _Dialog:
        def __init__(self, _owner, *, ports, on_saved, source_image) -> None:
            self.on_saved = on_saved
            self.sources: list[object] = []

        def winfo_exists(self) -> bool:
            return True

        def open_source(self, ref) -> None:
            self.sources.append(ref)

    monkeypatch.setattr(host_module, "MotionHarvestDialog", _Dialog)
    library: list[object] = []
    lane: list[object] = []
    host = host_module.HarvestHost(
        tk_root,
        controller=lambda: None,
        read_form=dict,
        mode_provider=lambda: "nsfw",
        on_saved=library.append,
    )
    host.open(HarvestSourceRef(path="a.mp4"), on_saved=lane.append)
    host.dialog.on_saved("first")
    host.open(HarvestSourceRef(path="b.mp4"))  # another source: the lane is no longer told
    host.dialog.on_saved("second")

    assert library == ["first", "second"] and lane == ["first"]


@pytest.mark.gui
def test_hold_by_key_waits_undecided_in_later_and_undo_takes_it_back(tk_root, tmp_path):
    tab = ReviewTabFrame(tk_root)
    try:
        paths, writer = _open(tab, tmp_path)
        key = item_key(paths[0])
        plain = tab.images_list.get(1)
        assert tab.images_list.bind("<Key-h>") and tab.images_list.bind("<Key-H>")

        tab._on_decision_key("hold")

        [metadata] = _metadata(writer)
        assert metadata["review_disposition"] == "hold" and "user_rating" not in metadata
        assert metadata["review_lane"] == {"id": "inbox", "action": None, "album": None}
        assert tab._session.state_of(key) is ItemState.TO_REVIEW
        assert tab.images_list.get(0) == "[To review] s0.png · Later · not decided"
        assert (
            tab.images_list.get(1) == plain == "[To review] s1.png"
        )  # an image without a hold is as before
        assert tab._current_key() == item_key(paths[1])  # the next one is shown
        assert (
            tab.last_decision_strip.word.cget("text") == "Later"
        )  # the lane, as the phone says it
        assert tab.last_decision_strip.reasons.cget("text") == "Not decided"

        tab._on_decision_key("undo")
        assert _metadata(writer)[-1]["review_disposition"] == "cleared"
        assert tab.images_list.get(0) == "[To review] s0.png"
    finally:
        tab.destroy()


@pytest.mark.gui
def test_a_held_image_moves_lane_keeps_it_on_retain_and_a_decided_one_is_not_held(
    tk_root, tmp_path
):
    tab = ReviewTabFrame(tk_root)
    try:
        paths, writer = _open(tab, tmp_path)
        key = item_key(paths[0])
        tab._on_decision_key("hold")
        tab._select_key(key)
        assert tab._decide_current("hold", lane=LaneChoice("rework", "fix_hands"))
        tab._select_key(key)
        tab._on_decision_key("hold")  # already waiting: nothing more is recorded
        assert len(_metadata(writer)) == 2

        tab._select_key(key)
        tab._on_decision_key("retain")  # like the phone's Keep, in the lane it waits in
        lane = {"id": "rework", "action": "fix_hands", "album": None}
        assert _metadata(writer)[-1]["review_disposition"] == "retain"
        assert _metadata(writer)[-1]["review_lane"] == lane

        tab._select_key(key)
        assert str(tab.hold_button.cget("state")) == "disabled"
        assert str(tab.hold_menu_button.cget("state")) == "disabled"
        tab._on_decision_key("hold")
        assert len(_metadata(writer)) == 3

        tab._on_decision_key("undo")
        assert _metadata(writer)[-1]["review_disposition"] == "hold"
        assert _metadata(writer)[-1]["review_lane"] == lane
        assert tab.images_list.get(0) == "[To review] s0.png · Rework · not decided"
    finally:
        tab.destroy()
