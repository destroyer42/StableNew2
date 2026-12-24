"""VIDEO-UX VUX-8: the Run summary string of each mode (design 4.9), the plain names (4.14) and the one Reset.

Real Tk widgets over the production ``VideoWorkflowController`` and the recording ``JobService`` stand-in.  No GPU,
Comfy process, model or network.
"""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest

from src.gui.view_contracts.video_control_copy import plain_message, to_engine, to_shown
from src.gui.view_contracts.video_driver_card_contract import (
    SEGMENT_AGAIN,
    SEGMENT_DRIVER,
    DriverLengthView,
    DriverTimeline,
    Segment,
)
from src.gui.views.video_workflow_run_summary_v2 import (
    aspect_label,
    driver_summary,
    seconds_text,
)
from src.gui.views.video_workflow_tab_frame_v2 import VideoWorkflowTabFrameV2
from src.video.motion_source_plan import LENGTH_LOOP
from src.video.workflow_picker import short_engine_name
from tests.gui_v2.test_vux7_driver_card import _choose_driver, _tab
from tests.helpers.make_video_313 import make_app, make_image, make_window
from tests.helpers.video_tab_driver import drive

pytestmark = pytest.mark.gui


@pytest.fixture
def env(tk_root, tmp_path):
    app, controller, service = make_app(tmp_path)
    controller.rife_available = lambda: False  # hermetic: smoothing is never suggested
    tab = VideoWorkflowTabFrameV2(tk_root, app_controller=app, app_state=SimpleNamespace())
    app.main_window = make_window(tab)
    tab.prompt_text.insert("1.0", "a woman on a balcony at dusk")
    tab.source_image_var.set(make_image(tmp_path / "start.png", size=(768, 1024)))
    yield SimpleNamespace(app=app, controller=controller, service=service, tab=tab, path=tmp_path)
    tab.destroy()


def _summary(tab) -> str:
    drive(tab).refresh_run_summary()
    return drive(tab).run_summary.summary_var.get()


def test_the_summary_words_for_lengths_shapes_engines_and_drivers() -> None:
    assert (seconds_text(5.0), seconds_text(3.44)) == ("5 s", "3.4 s")
    assert aspect_label(624, 832) == "3:4" and aspect_label(500, 900) == "9:16"
    assert aspect_label(1024, 600) == "1024×600"  # not within 3 % of a common shape
    assert short_engine_name("wan22_i2v_a14b_4step_full_picture_v1") == "A14B CK"
    assert short_engine_name("someone_elses_v1", "Their engine") == "Their engine"
    timeline = DriverTimeline(
        segments=(Segment(SEGMENT_DRIVER, 40), Segment(SEGMENT_AGAIN, 41)), fps=24
    )
    view = DriverLengthView(selected=LENGTH_LOOP, timeline=timeline)
    assert driver_summary("walk_forward_02", view, mirrored=True) == [
        "driver 'walk_forward_02' looped ×2",
        "mirrored",
    ]
    assert driver_summary("", view, mirrored=False) == []


#: With smoothing suggested and no RIFE on the host, the line says so.
UNSMOOTHED = "not smoothed: RIFE not found · "
#: A new clip starts with the default helper pair, which the line names.
HELPERS = "( · helper [^·]+ [0-9.]+/[0-9.]+){2}"


def test_prompt_only_summary(env) -> None:
    tab = env.tab
    tab.motion_intent_panel.choose_preset("Gesture")
    text = _summary(tab).replace(UNSMOOTHED, "")
    assert re.fullmatch(r"A14B CK · [\d.]+ s · 3:4 · Gesture" + HELPERS + " · new seed", text), text
    tab.seed_var.set("391")
    assert _summary(tab).endswith("seed 391")


def test_start_and_end_image_summary(env) -> None:
    tab = env.tab
    assert tab.select_task("between_images")
    tab.source_image_var.set(str(env.path / "start.png"))
    tab.end_anchor_var.set(make_image(env.path / "end.png", size=(768, 1024)))
    text = _summary(tab).replace(UNSMOOTHED, "")
    assert re.fullmatch(
        r"A14B start/end( ⚠)? · [\d.]+ s · start\.png → end\.png" + HELPERS + " · new seed", text
    ), text


def test_driving_video_summary(tk_root, tmp_path, monkeypatch) -> None:
    built = _tab(tk_root, tmp_path, monkeypatch)
    try:
        _choose_driver(built)
        built.tab.source_image_var.set(make_image(tmp_path / "me.png", size=(768, 1024)))
        text = _summary(built.tab).replace(UNSMOOTHED, "")
        assert re.fullmatch(r"Animate-2 ⚠ · [\d.]+ s · \d+:\d+ · driver 'walk' · new seed", text), (
            text
        )
    finally:
        built.tab.destroy()


def test_continue_summary_names_the_frame_and_the_storyboard(env, monkeypatch) -> None:
    tab = env.tab
    clip = SimpleNamespace(storyboard_title="beach", storyboard_id="board-1")
    monkeypatch.setattr(tab, "_queue_route", lambda: "continue")
    monkeypatch.setattr(
        tab, "_continue_host", SimpleNamespace(opening=SimpleNamespace(clip=clip)), False
    )
    monkeypatch.setattr(tab.continue_panel, "chosen_index", lambda: 80)
    text = _summary(tab)
    assert re.search(r"\+[\d.]+ s from frame 81 · joins Storyboard 'beach'", text), text


def test_multi_shot_summary(env) -> None:
    tab = env.tab
    assert tab.select_task("sequence")
    shots = len(tab.sequence_panel.shots())
    text = _summary(tab)
    assert re.match(rf"A14B CK · {shots} shots? · [\d.]+ s ", text), text


def test_several_images_summary_counts_the_clips(env, monkeypatch) -> None:
    tab = env.tab
    monkeypatch.setattr(tab, "_queue_route", lambda: "batch")
    monkeypatch.setattr(type(drive(tab).batch_session), "count", property(lambda _self: 4))
    text = _summary(tab)
    assert re.match(r"A14B CK · [\d.]+ s · 4 clips · ", text), text


def test_why_lists_the_reasons_from_the_summary_bar(env) -> None:
    tab = env.tab
    assert "Engine:" in tab.suggestion_reasons_var.get()
    assert not tab.reasons_label.winfo_manager()
    tab.why_button.invoke()
    assert tab.reasons_label.winfo_manager()


def test_one_reset_forgets_every_edit(env) -> None:
    tab = env.tab
    panel = tab.motion_intent_panel
    assert not panel.reset_button.winfo_manager()
    suggested = tab.frame_count_var.get()
    tab.seed_var.set("7")
    panel.enter_duration("2")
    drive(tab).refresh_suggested_line()
    assert panel.reset_button.winfo_manager() and tab.frame_count_var.get() != suggested
    panel.reset_button.invoke()
    assert tab.frame_count_var.get() == suggested
    assert not panel.reset_button.winfo_manager()


def test_motion_words_write_the_driver_engines_prompt_and_keep_their_own_text(
    tk_root, tmp_path, monkeypatch
) -> None:
    built = _tab(tk_root, tmp_path, monkeypatch)
    tab = built.tab
    try:
        _choose_driver(built)
        panel = tab.motion_intent_panel
        assert panel.phrase_entry.winfo_manager() and panel.phrase_hint_label.winfo_manager()
        panel.phrase_var.set("she walks toward the camera")
        form = tab.get_video_workflow_state(for_submission=True)
        assert form["operator_controls"]["pose_prompt"] == "she walks toward the camera"
        assert "she walks" not in form["prompt"]
        saved = tab.get_video_workflow_state()
        assert saved["motion_phrase"] == ""
        assert tab.select_task("animate")
        assert panel.phrase_var.get() == ""  # the engine's prompt never becomes prompt words
        panel.phrase_var.set("she smiles")
        assert tab.select_task("follow_clip")
        assert panel.phrase_var.get() == "she walks toward the camera"
        tab.restore_video_workflow_state(saved)
        assert panel.phrase_var.get() == "she walks toward the camera"
    finally:
        tab.destroy()


def test_engine_settings_use_plain_names_and_percentages() -> None:
    assert (to_shown("pose_end_percent", 0.55), to_engine("pose_end_percent", "55")) == (
        "55",
        "0.55",
    )
    assert to_engine("pose_strength", "1.5") == "1.5" and to_engine("pose_end_percent", "x") == "x"
    controls = [
        {"name": "pose_start_percent", "label": "Pose Start %"},
        {"name": "pose_end_percent", "label": "Pose End %"},
    ]
    assert plain_message("Pose End % must be between 0 and 1 (default 1).", controls) == (
        "When following ends must be between 0 and 100 (default 100)."
    )
    assert plain_message(
        "Pose Start % (0.5) must not be greater than Pose End % (0.2).", controls
    ) == ("When following starts (50) must not be greater than When following ends (20).")


def test_no_two_advanced_widgets_share_a_cell(env) -> None:
    cells: dict[tuple[int, int], str] = {}
    for widget in drive(env.tab).advanced_frame.winfo_children():
        info = widget.grid_info()
        if not info:
            continue
        row = int(info["row"])
        for column in range(int(info["column"]), int(info["column"]) + int(info["columnspan"])):
            assert (row, column) not in cells, (widget, cells.get((row, column)))
            cells[(row, column)] = str(widget)
