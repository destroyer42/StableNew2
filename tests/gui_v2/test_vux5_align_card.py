"""VUX-5: the inline "Line up the movement" card.

The card drives the same ``MotionAlignmentSession`` as the Align Motion window, with the scripted ports and the
manual runner of the PR-VID-MOTION-420 tests, so a test decides when each worker result arrives.  Nothing here
decodes a real clip, starts a runtime or queues a job.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from src.gui.view_contracts.video_motion_alignment_contract import (
    BLOCKED_FIELD,
    PREPARED_FIELD,
    STATUS_NOT_APPLIED,
    STATUS_PREPARING,
    STATUS_STALE,
    STATUS_VERIFIED,
    MotionAlignmentSession,
)
from src.gui.views.motion_alignment_dialog import MotionAlignmentDialog
from src.gui.views.video_workflow_align_card_v2 import AlignCard
from src.video import alignment_gestures as gestures
from src.video.motion_alignment import AlignmentIntent, Rect, resolve_alignment
from src.video.motion_alignment_compatibility import SubjectObservations
from tests.gui_v2.test_pr_vid_motion_420_alignment_ui import (
    DRIVER,
    TARGET,
    ManualRunner,
    Ports,
    _inputs,
)


def _host(session: MotionAlignmentSession, opened: list[int] | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        session=session,
        open=lambda: (opened.append(1) if opened is not None else None),
        discard=session.discard,
        refresh=lambda: None,
    )


def _ready(**kw: Any) -> tuple[MotionAlignmentSession, ManualRunner, Ports]:
    ports = Ports(**kw)
    runner = ManualRunner()
    session = MotionAlignmentSession(ports=ports.ports(), runner=runner)
    session.refresh(_inputs())
    session.open_workspace()
    runner.run_all()  # decode, then the first render
    runner.run_all()
    return session, runner, ports


def _card(tk_root: Any, session: MotionAlignmentSession, **kw: Any) -> AlignCard:
    card = AlignCard(tk_root, host=_host(session), prepare_debounce_ms=60_000, **kw)  # type: ignore[arg-type]
    card.grid(row=0, column=0)
    tk_root.update_idletasks()
    return card


def _event(card: AlignCard, frame_xy: tuple[float, float]) -> SimpleNamespace:
    assert card.view_fit is not None
    x, y = card.view_fit.to_view(*frame_xy)
    return SimpleNamespace(x=x, y=y)


def _drag(card: AlignCard, start: tuple[float, float], end: tuple[float, float]) -> None:
    card.on_press(_event(card, start))
    card.on_motion(_event(card, ((start[0] + end[0]) / 2, (start[1] + end[1]) / 2)))
    card.on_motion(_event(card, end))
    card.on_release(_event(card, end))


def _numbers(session: MotionAlignmentSession) -> tuple[float, float, float, bool]:
    intent = session.draft_intent()
    return (intent.scale, intent.translate_x, intent.translate_y, intent.mirror)


def test_the_card_shows_the_picture_with_the_driver_box_and_its_handles(tk_root: Any) -> None:
    session, _runner, _ports = _ready()
    card = _card(tk_root, session)
    assert card.view_fit is not None
    rectangles = card.canvas.find_all()
    assert len(rectangles) >= 1 + 1 + 1 + 4  # image, picture frame, driver box, four handles
    box = card.box()
    assert box is not None
    resolved = resolve_alignment(AlignmentIntent(), driver=DRIVER, target=TARGET)
    assert (box.left, box.top) == pytest.approx((resolved.placement.left, resolved.placement.top))
    assert "Play the 3 check frames" in str(card.play_button.cget("text"))
    assert str(card.alignment_row.button.cget("text")) == "More alignment tools..."


def test_dragging_the_box_moves_it_and_the_exact_render_follows_on_release(tk_root: Any) -> None:
    session, runner, ports = _ready()
    card = _card(tk_root, session)
    renders = len(ports.renders)
    card.on_press(_event(card, (240.0, 400.0)))
    card.on_motion(_event(card, (280.0, 380.0)))
    # While dragging, only the cheap preview moves: the draft and the exact render are untouched.
    assert _numbers(session) == (1.0, 0.0, 0.0, False)
    assert len(ports.renders) == renders and not runner.queue
    card.on_release(_event(card, (280.0, 380.0)))
    scale, tx, ty, mirror = _numbers(session)
    assert (
        scale == 1.0 and tx == pytest.approx(40.0, abs=0.5) and ty == pytest.approx(-20.0, abs=0.5)
    )
    assert runner.names() == ["align-render"]  # the exact render follows the drag


def test_a_corner_drag_resizes_with_the_opposite_corner_fixed(tk_root: Any) -> None:
    session, _runner, _ports = _ready()
    session.set_params(scale="0.5")
    card = _card(tk_root, session)
    box = card.box()
    assert box is not None
    _drag(card, (box.right, box.bottom), (box.right + 60.0, box.bottom))
    new = card.box()
    assert new is not None and new.width > box.width
    assert (new.left, new.top) == pytest.approx((box.left, box.top), abs=1.0)


def test_a_refused_drag_keeps_the_last_accepted_place_and_says_why(tk_root: Any) -> None:
    session, _runner, _ports = _ready()
    session.set_params(scale="1", translate_x="400")
    card = _card(tk_root, session)
    box = card.box()
    assert box is not None
    start = box.center
    card.on_press(_event(card, start))
    card.on_motion(_event(card, (start[0] + 40.0, start[1])))  # 440 px: still inside one frame
    card.on_motion(_event(card, (start[0] + 300.0, start[1])))  # 700 px: refused
    assert "more than one frame" in card.message_var.get()
    card.on_release(_event(card, (start[0] + 300.0, start[1])))
    assert _numbers(session)[1] == pytest.approx(440.0, abs=0.5)  # not clamped to 480


def test_centre_mirror_and_reset(tk_root: Any) -> None:
    session, runner, ports = _ready()
    session.set_params(scale="0.8", translate_x="50", translate_y="-30")
    card = _card(tk_root, session)
    card.centre()
    assert _numbers(session) == (0.8, 0.0, 0.0, False)
    card.toggle_mirror()
    assert _numbers(session) == (0.8, 0.0, 0.0, True)
    assert "reversed" in card.message_var.get()
    assert str(card.mirror_button.cget("text")) == "Mirror (on)"
    card.prepare_now()
    runner.run_all()
    assert session.status == STATUS_VERIFIED
    card.reset()  # back to the cover placement: the unaligned clip, so the alignment is discarded
    assert _numbers(session) == (1.0, 0.0, 0.0, False)
    assert session.submission_fields() == {} and session.status == STATUS_NOT_APPLIED


def test_crop_driver_is_a_zoom_plus_a_shift(tk_root: Any) -> None:
    session, _runner, _ports = _ready()
    card = _card(tk_root, session)
    card.set_mode("crop")
    assert "Crop driver" in card.message_var.get()
    expected_region = gestures.crop_from_drag(
        (100.0, 200.0), (340.0, 200.0), AlignmentIntent(), driver=DRIVER, target=TARGET
    )
    _drag(card, (100.0, 200.0), (340.0, 200.0))
    expected = gestures.intent_for_crop(expected_region, driver=DRIVER, target=TARGET)
    scale, tx, ty, _ = _numbers(session)
    assert scale == pytest.approx(expected.scale) and scale > 1.0
    assert (tx, ty) == pytest.approx((expected.translate_x, expected.translate_y), abs=0.01)
    assert card.mode == ""


def test_outline_my_person_records_the_subject_bounds(tk_root: Any) -> None:
    session, _runner, _ports = _ready()
    card = _card(tk_root, session)
    card.set_mode("outline")
    _drag(card, (100.0, 150.0), (300.0, 700.0))
    bounds = session.source_obs.bounds
    assert bounds is not None
    assert (bounds.left, bounds.top, bounds.right, bounds.bottom) == pytest.approx(
        (100.0, 150.0, 300.0, 700.0), abs=0.5
    )
    assert card.outline() == bounds


def test_the_vux10_hook_draws_an_automatic_outline_that_a_hand_drawn_one_overrides(
    tk_root: Any,
) -> None:
    session, _runner, _ports = _ready()
    auto = Rect(50, 60, 200, 500)
    card = _card(tk_root, session, subject_outline=lambda: auto)
    assert card.outline() == auto
    # VUX-10 fills the slot; without a detector port the button stays off.
    assert card.fit_button.master is card.fit_slot
    assert str(card.fit_button.cget("state")) == "disabled"
    session.set_observations("source", SubjectObservations(bounds=Rect(1, 2, 30, 40)))
    assert card.outline() == Rect(1, 2, 30, 40)


def test_exact_numbers_are_plain_percent(tk_root: Any) -> None:
    session, _runner, _ports = _ready()
    card = _card(tk_root, session)
    card.right_var.set("10")
    card.down_var.set("-5")
    card.size_var.set("80")
    card.commit_numbers()
    assert _numbers(session) == (0.8, 48.0, -41.6, False)
    card.size_var.set("900")
    card.commit_numbers()
    assert "outside the supported" in card.message_var.get()
    assert _numbers(session)[0] == 0.8  # refused, never clamped
    card.size_var.set("abc")
    card.commit_numbers()
    assert _numbers(session)[0] == 0.8


def test_preparation_is_debounced_after_the_last_change(tk_root: Any, tk_pump: Any) -> None:
    session, runner, ports = _ready()
    card = AlignCard(tk_root, host=_host(session), prepare_debounce_ms=80)  # type: ignore[arg-type]
    card.grid(row=0, column=0)
    tk_root.update_idletasks()
    card.centre()
    session.set_params(translate_x="30")
    card.toggle_mirror()
    card.toggle_mirror()
    assert not ports.prepares
    deadline = 50
    while not any(name == "align-prepare" for name in runner.names()) and deadline:
        tk_pump(0.05)
        deadline -= 1
    assert runner.names().count("align-prepare") == 1  # one preparation for the burst
    assert session.status == STATUS_PREPARING
    assert BLOCKED_FIELD in session.submission_fields()  # Queue still waits for it
    runner.run_all()
    assert session.status == STATUS_VERIFIED
    assert PREPARED_FIELD in session.submission_fields()


def test_a_stale_alignment_queues_unaligned_and_prepare_again_refreshes_it(tk_root: Any) -> None:
    session, runner, _ports = _ready()
    card = _card(tk_root, session)
    card.toggle_mirror()
    card.prepare_now()
    runner.run_all()
    assert session.status == STATUS_VERIFIED
    session.refresh(_inputs(source_path="other.png"))
    runner.run_all()
    runner.run_all()
    assert session.status == STATUS_STALE
    fields = session.submission_fields()
    assert fields["motion_alignment_outcome"]["outcome"] == "stale_fallback"
    assert BLOCKED_FIELD not in fields
    assert str(card.prepare_again_button.cget("state")) == "normal"
    card.prepare_now()
    runner.run_all()
    assert session.status == STATUS_VERIFIED


def test_warnings_come_from_the_compatibility_check_in_words(tk_root: Any) -> None:
    session, _runner, _ports = _ready()
    session.set_observations(
        "source", SubjectObservations(framing="close_up", viewpoint="front", count=1)
    )
    session.set_observations(
        "driver", SubjectObservations(framing="full_body", viewpoint="side", count=1)
    )
    card = _card(tk_root, session)
    card.render()
    assessment = session.view().compatibility
    assert assessment is not None and assessment.advisories
    assert card.warning_var.get().startswith("⚠ ")
    assert assessment.advisories[0].message in card.warning_var.get()


def test_the_card_writes_the_same_record_the_window_would_for_the_same_transform(
    tk_root: Any,
) -> None:
    card_session, card_runner, card_ports = _ready()
    card = _card(tk_root, card_session)
    box = card.box()
    assert box is not None
    _drag(card, box.center, (box.center[0] - 36.0, box.center[1] + 24.0))
    card.toggle_mirror()
    card.prepare_now()
    card_runner.run_all()
    scale, tx, ty, mirror = _numbers(card_session)

    window_session, window_runner, window_ports = _ready()
    dialog = MotionAlignmentDialog(tk_root, session=window_session)
    try:
        dialog.scale_var.set(f"{scale:g}")
        dialog.tx_var.set(f"{tx:g}")
        dialog.ty_var.set(f"{ty:g}")
        dialog.mirror_var.set(mirror)
        dialog._commit_params()
        window_runner.run_all()
        dialog._on_apply_prepare()
        window_runner.run_all()
    finally:
        dialog.destroy()

    (card_form, card_request), (window_form, window_request) = (
        card_ports.prepares[-1],
        window_ports.prepares[-1],
    )
    assert card_form == window_form
    assert card_request == window_request  # same intent, window, unit and rate conversion
    card_sha = resolve_alignment(
        card_request["intent"], driver=DRIVER, target=TARGET
    ).transform_sha256
    window_sha = resolve_alignment(
        window_request["intent"], driver=DRIVER, target=TARGET
    ).transform_sha256
    assert card_sha == window_sha
    assert card_session.submission_fields() == window_session.submission_fields()


def test_the_card_opens_the_workspace_once_it_is_on_screen(tk_root: Any, monkeypatch: Any) -> None:
    ports = Ports()
    runner = ManualRunner()
    session = MotionAlignmentSession(ports=ports.ports(), runner=runner)
    session.refresh(_inputs())
    card = _card(tk_root, session)
    assert not session.workspace_open and not ports.loads  # hidden: nothing is decoded
    monkeypatch.setattr(card.canvas, "winfo_ismapped", lambda: True)
    card.render()
    assert session.workspace_open
    runner.run_all()
    runner.run_all()
    assert ports.loads and card.box() is not None


def test_a_hidden_media_policy_decodes_nothing_and_says_so(tk_root: Any, monkeypatch: Any) -> None:
    ports = Ports(allowed=False)
    runner = ManualRunner()
    session = MotionAlignmentSession(ports=ports.ports(), runner=runner)
    session.refresh(_inputs())
    card = _card(tk_root, session)
    monkeypatch.setattr(card.canvas, "winfo_ismapped", lambda: True)
    card.render()
    assert not ports.loads
    assert "hidden" in card.message_var.get()
    assert str(card.centre_button.cget("state")) == "disabled"


def test_more_alignment_tools_opens_the_window(tk_root: Any) -> None:
    session, _runner, _ports = _ready()
    opened: list[int] = []
    card = AlignCard(tk_root, host=_host(session, opened), prepare_debounce_ms=60_000)  # type: ignore[arg-type]
    card.alignment_row.button.invoke()
    assert opened == [1]


def test_playing_steps_through_the_check_frames_and_stops_on_destroy(
    tk_root: Any, tk_pump: Any
) -> None:
    session, _runner, _ports = _ready()
    card = AlignCard(tk_root, host=_host(session), play_interval_ms=20)  # type: ignore[arg-type]
    first = session.view().selected_frame
    card.toggle_play()
    assert str(card.play_button.cget("text")) == "Pause"
    deadline = 40
    while session.view().selected_frame == first and deadline:
        tk_pump(0.03)
        deadline -= 1
    assert session.view().selected_frame != first
    card.destroy()
    tk_pump(0.1)  # no tick runs after the card is gone


def test_choosing_the_inputs_after_the_card_opened_decodes_them_once(
    tk_root: Any, monkeypatch: Any
) -> None:
    ports = Ports()
    runner = ManualRunner()
    session = MotionAlignmentSession(ports=ports.ports(), runner=runner)
    session.refresh(_inputs(source_path=""))
    card = _card(tk_root, session)
    monkeypatch.setattr(card.canvas, "winfo_ismapped", lambda: True)
    card.render()
    assert session.workspace_open and not runner.queue  # nothing to decode yet, and no loop
    assert "Choose a source image" in card.message_var.get()
    session.refresh(_inputs())  # the operator picks the picture
    assert runner.names() == ["align-load"]
    runner.run_all()
    runner.run_all()
    assert card.box() is not None and len(ports.loads) == 1


def test_leaving_an_unchanged_number_field_does_not_move_the_box(tk_root: Any) -> None:
    session, runner, _ports = _ready()
    session.set_params(translate_x="36.37")  # 7.577 % of 480: the field shows the rounded 7.6
    runner.run_all()
    card = _card(tk_root, session)
    card.render()
    assert card.right_var.get() == "7.6"
    card.commit_numbers()
    assert _numbers(session)[1] == 36.37
