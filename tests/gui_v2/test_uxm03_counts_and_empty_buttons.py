"""UXM-03: the Motion Library total matches its rows, and a button with nothing to act on is off and says why."""

# ruff: noqa: F811

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from src.gui.view_contracts.motion_library_contract import MotionLibrarySession
from src.gui.views.movie_clips_tab_frame_v2 import MovieClipsTabFrameV2
from src.gui.views.review_clip_rules_v2 import NOTHING_HIGHLIGHTED_TEXT, NOTHING_SHOWN_TEXT
from src.gui.views.review_tab_frame_v2 import ReviewTabFrame
from src.gui.views.storyboard_tab_frame_v2 import NO_TARGET_TEXT
from src.gui.views.video_workflow_driver_library_picker_v2 import DriverLibraryPicker
from src.video.motion_library.importer import import_video
from src.video.motion_library.search import SearchQuery
from tests.gui_v2.test_pr_vid_motion_lib_353_panel import WORKFLOWS, ManualRunner
from tests.gui_v2.test_pr_vid_story_380_tab import fake_service, storyboard_tab  # noqa: F401
from tests.gui_v2.test_review_lanes_e_gui import _outputs
from tests.gui_v2.test_review_lifecycle_621_gui import _attach_writer
from tests.helpers.motion_library_353 import FakeInspector, make_ports, new_store, write_clip


def test_total_is_rows_plus_hidden_for_ready_made_and_library_clips(tmp_path: Path) -> None:
    store, inspector = new_store(tmp_path), FakeInspector()
    for name, tags in (("walk", "walk"), ("adult walk", "nude, walk"), ("dog", "dog")):
        clip = write_clip(tmp_path / "in" / f"{name}.mp4", name.encode())
        import_video(store, clip, annotations={"tags": tags}, inspect=inspector)
    runner = ManualRunner()
    session = MotionLibrarySession(
        ports=replace(
            make_ports(store, inspector, WORKFLOWS),
            job_shape=lambda: ("", None),
            plan_ready_made=lambda *_args: None,
        ),
        runner=runner,
        mode_provider=lambda: "sfw",
    )
    session.refresh()
    runner.run_all()

    everything = session.view()
    ready = everything.library_total - 3
    assert ready > 0 and everything.hidden_by_visibility == 1
    assert everything.total == len(everything.rows) + everything.hidden_by_visibility
    assert everything.total == everything.library_total

    session.set_query(SearchQuery(text="walk"))
    searched = session.view()
    assert searched.rows and searched.hidden_by_visibility == 1
    assert searched.total == len(searched.rows) + searched.hidden_by_visibility
    assert searched.total < searched.library_total == everything.library_total


@pytest.mark.gui
def test_the_picker_says_nothing_matches_with_the_library_count(tk_root, tmp_path):
    store, inspector = new_store(tmp_path), FakeInspector()
    for name, tags in (("walk", "walk"), ("secret", "nude")):
        clip = write_clip(tmp_path / "in" / f"{name}.mp4", name.encode())
        import_video(store, clip, annotations={"tags": tags}, inspect=inspector)
    runner = ManualRunner()
    picker = DriverLibraryPicker(
        tk_root,
        ports=make_ports(store, inspector, WORKFLOWS),
        selected_workflow=lambda: ("driving_wf", "1.0.0"),
        on_handoff=lambda _plan: None,
        mode_provider=lambda: "sfw",
        runner=runner,
    )
    try:
        runner.run_all()
        said = "Nothing matches. The library has 2 clip(s)."

        picker.search_var.set("nothing like this")
        assert picker.session.view().total == 0 and picker.status_var.get() == said

        picker.search_var.set("secret")  # its only match is hidden by the content mode
        view = picker.session.view()
        assert view.hidden_by_visibility == view.total == 1 and not view.rows
        assert picker.status_var.get() == said
    finally:
        picker.destroy()


@pytest.mark.gui
def test_queue_assembly_is_off_until_the_list_has_an_item(tk_root, tmp_path):
    tab = MovieClipsTabFrameV2(tk_root)
    try:

        def off() -> bool:
            return str(tab.build_btn.cget("state")) == "disabled"

        assert off() and tab.build_status_label.cget("text") == tab.build_tooltip.text
        assert "first" in tab.build_tooltip.text

        tab.add_files([tmp_path / "a.png"])
        assert not off() and tab.build_status_label.cget("text") == ""

        tab._on_clear_all()
        assert off()

        tab.set_source_frame_paths([str(tmp_path / "f.png")])
        assert not off()
        tab.image_list.selection_set(0)
        tab._on_remove_selected()
        assert off()

        tab.set_source_bundle({"output_paths": [str(tmp_path / "v.mp4")]})
        assert not off()
    finally:
        tab.destroy()


@pytest.mark.gui
def test_storyboard_preview_is_off_until_there_is_a_take_to_continue(storyboard_tab):
    preview = storyboard_tab.preview_button
    assert str(preview.cget("state")) == "disabled"
    assert preview.gate_tooltip.text == NO_TARGET_TEXT

    storyboard_tab.open_storyboard("diner")
    storyboard_tab.select_take("t1b")

    assert str(preview.cget("state")) == "normal" and preview.gate_tooltip.text == ""


@pytest.mark.gui
def test_compare_is_off_until_a_picture_is_shown(tk_root, tmp_path):
    tab = ReviewTabFrame(tk_root)
    try:
        button = tab.compare_button
        assert str(button.cget("state")) == "disabled"
        assert button.tooltip.text == NOTHING_SHOWN_TEXT

        _attach_writer(tab, tmp_path)
        tab._set_selected_images(_outputs(tmp_path, 2))
        assert str(button.cget("state")) == "normal"
        assert button.tooltip.text != NOTHING_SHOWN_TEXT

        tab._on_clear()
        assert str(button.cget("state")) == "disabled"
    finally:
        tab.destroy()


@pytest.mark.gui
def test_make_video_is_off_until_a_row_is_highlighted(tk_root, tmp_path):
    tab = ReviewTabFrame(tk_root)
    try:
        button = tab.send_video_button
        assert str(button.cget("state")) == "disabled"
        assert button.tooltip.text == NOTHING_HIGHLIGHTED_TEXT

        _attach_writer(tab, tmp_path)
        tab._set_selected_images(_outputs(tmp_path, 2))
        assert str(button.cget("state")) == "normal"

        tab.images_list.selection_clear(0, "end")
        tab._on_image_select(None)
        assert str(button.cget("state")) == "disabled"

        tab.images_list.selection_set(1)
        tab._on_image_select(None)
        assert str(button.cget("state")) == "normal"
    finally:
        tab.destroy()
