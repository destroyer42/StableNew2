"""VUX-10: "Fit to my subject" on the Line up card.

The session's detection ports are scripted and the manual runner of the PR-VID-MOTION-420 tests decides when a
worker result arrives, so nothing is detected, decoded or queued.
"""

from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any

import pytest

from src.gui.view_contracts.video_motion_alignment_contract import (
    STATUS_VERIFIED,
    MotionAlignmentSession,
)
from src.gui.views.video_workflow_align_card_v2 import AlignCard
from src.video.auto_fit import AutoFit
from src.video.motion_alignment import (
    ORIGIN_DETECTED_DWPOSE,
    AlignmentIntent,
    AnchorPair,
    Rect,
    resolve_alignment,
)
from tests.gui_v2.test_pr_vid_motion_420_alignment_ui import (
    DRIVER,
    TARGET,
    ManualRunner,
    Ports,
    _inputs,
)

ANCHORS = (
    AnchorPair("head", (240.0, 100.0), (135.0, 60.0)),
    AnchorPair("feet", (240.0, 700.0), (135.0, 420.0)),
)
FITTED = AlignmentIntent(
    scale=0.8,
    translate_x=36.0,
    translate_y=-24.0,
    origin=ORIGIN_DETECTED_DWPOSE,
    anchors=ANCHORS,
    fit={"detector": "dwpose-onnx/1"},
)
OUTLINE = Rect(50, 60, 200, 500)


class Detecting(Ports):
    def __init__(self, result: AutoFit | None = None, outline: Rect | None = None, **kw: Any):
        super().__init__(**kw)
        self.result = result or AutoFit(FITTED, "Fitted from 6 of 6 body points.", outline=OUTLINE)
        self.found_outline = outline
        self.fits: list[tuple[dict, dict, bool, threading.Event, str]] = []
        self.outlines = 0

    def ports(self):
        base = super().ports()

        def detect_fit(form, request, loaded, mirror, cancel):
            self.fits.append(
                (dict(form), dict(request), mirror, cancel, threading.current_thread().name)
            )
            return self.result

        def detect_outline(loaded, cancel):
            self.outlines += 1
            return self.found_outline

        return base.__class__(
            load=base.load,
            render=base.render,
            prepare=base.prepare,
            driver_observations=base.driver_observations,
            media_allowed=base.media_allowed,
            detect_fit=detect_fit,
            detect_outline=detect_outline,
        )


def _ready(**kw: Any) -> tuple[MotionAlignmentSession, ManualRunner, Detecting]:
    ports = Detecting(**kw)
    runner = ManualRunner()
    session = MotionAlignmentSession(ports=ports.ports(), runner=runner)
    session.refresh(_inputs())
    session.open_workspace()
    for _ in range(3):
        runner.run_all()
    return session, runner, ports


def _card(tk_root: Any, session: MotionAlignmentSession) -> AlignCard:
    host = SimpleNamespace(
        session=session, open=lambda: None, discard=session.discard, refresh=lambda: None
    )
    card = AlignCard(tk_root, host=host, prepare_debounce_ms=60_000)  # type: ignore[arg-type]
    card.grid(row=0, column=0)
    tk_root.update_idletasks()
    return card


def _numbers(session: MotionAlignmentSession) -> tuple[float, float, float, bool]:
    intent = session.draft_intent()
    return (intent.scale, intent.translate_x, intent.translate_y, intent.mirror)


def test_the_outline_is_found_by_itself_and_a_hand_drawn_one_still_wins(tk_root: Any) -> None:
    session, _runner, ports = _ready(outline=OUTLINE)
    card = _card(tk_root, session)
    assert ports.outlines == 1 and card.outline() == OUTLINE
    from src.video.motion_alignment_compatibility import SubjectObservations

    session.set_observations("source", SubjectObservations(bounds=Rect(1, 2, 30, 40)))
    assert card.outline() == Rect(1, 2, 30, 40)


def test_fitting_runs_on_the_worker_and_writes_the_numbers_a_hand_would(tk_root: Any) -> None:
    session, runner, ports = _ready()
    card = _card(tk_root, session)
    assert str(card.fit_button.cget("state")) == "normal"
    card.fit_button.invoke()
    # The click only queued work: nothing was detected on the Tk thread, and the card says it is working.
    assert ports.fits == [] and runner.names() == ["align-fit"]
    assert str(card.fit_button.cget("state")) == "disabled"
    assert card.fit_button.cget("text") == "Finding people..."
    runner.run_all()
    assert len(ports.fits) == 1
    assert ports.fits[0][2] is False and ports.fits[0][0]["pose_video_path"]
    assert _numbers(session) == (0.8, 36.0, -24.0, False)
    assert session.draft_intent().origin == ORIGIN_DETECTED_DWPOSE
    assert session.anchors == []  # detected points are not the operator's marked pairs
    assert "Fitted from 6 of 6" in card.fit_var.get()
    assert card.outline() == OUTLINE
    assert card._prepare_job is not None  # the same debounced preparation as any gesture
    runner.run_all()
    card.prepare_now()
    runner.run_all()
    assert session.status == STATUS_VERIFIED

    manual, manual_runner, manual_ports = _ready()
    manual.set_params(scale="0.8", translate_x="36", translate_y="-24")
    manual_runner.run_all()
    assert manual.apply() and manual.prepare()
    manual_runner.run_all()
    fitted, by_hand = ports.prepares[-1][1]["intent"], manual_ports.prepares[-1][1]["intent"]
    assert ports.prepares[-1][0] == manual_ports.prepares[-1][0]
    shared = {k: v for k, v in ports.prepares[-1][1].items() if k != "intent"}
    assert shared == {k: v for k, v in manual_ports.prepares[-1][1].items() if k != "intent"}
    ours, theirs = (
        resolve_alignment(intent, driver=DRIVER, target=TARGET) for intent in (fitted, by_hand)
    )
    assert ours.transform_record() == theirs.transform_record()
    assert ours.transform_sha256 == theirs.transform_sha256
    assert ours.to_record()["intent"]["origin"] == ORIGIN_DETECTED_DWPOSE
    assert ours.to_record()["intent"]["anchors"]


def test_editing_by_hand_cancels_a_running_fit_and_drops_its_provenance(tk_root: Any) -> None:
    session, runner, ports = _ready()
    card = _card(tk_root, session)
    card.fit_to_subject()
    card.right_var.set("10")
    card.commit_numbers()
    runner.run_all()
    assert _numbers(session)[1] == pytest.approx(48.0)  # the hand's numbers stand
    assert session.draft_intent().origin == "manual" and card.fit_var.get() == ""
    card.fit_to_subject()
    runner.run_all()
    assert session.draft_intent().origin == ORIGIN_DETECTED_DWPOSE
    card.centre()
    assert session.draft_intent().origin == "manual"


def test_changing_the_driver_cancels_the_fit_and_forgets_the_outline(tk_root: Any) -> None:
    session, runner, ports = _ready(outline=OUTLINE)
    card = _card(tk_root, session)
    card.fit_to_subject()
    session.refresh(_inputs(clip_path="other.mp4"))
    assert session.detected_outline() is None
    for _ in range(3):
        runner.run_all()
    assert _numbers(session) == (1.0, 0.0, 0.0, False)  # the stale result was dropped
    assert card.fit_var.get() == ""


def test_a_mirrored_fit_is_only_offered(tk_root: Any) -> None:
    mirrored = AlignmentIntent(
        scale=0.9, mirror=True, origin=ORIGIN_DETECTED_DWPOSE, anchors=ANCHORS
    )
    session, runner, _ports = _ready(
        result=AutoFit(
            FITTED,
            "Fitted.",
            error_percent=7.0,
            alternative=mirrored,
            alternative_error_percent=2.0,
        )
    )
    card = _card(tk_root, session)
    card.fit_to_subject()
    runner.run_all()
    assert session.draft_intent().mirror is False  # never mirrors by itself
    assert card.hint_var.get() == "Closer if mirrored (error 2% vs 7%)"
    assert card.hint_button.cget("text") == "Use mirrored" and card.hint_row.winfo_manager()
    card.hint_button.invoke()
    assert _numbers(session) == (0.9, 0.0, 0.0, True)
    assert session.draft_intent().origin == ORIGIN_DETECTED_DWPOSE
    assert card.hint_var.get() == "" and not card.hint_row.winfo_manager()


def test_a_refused_fit_says_why_and_changes_nothing(tk_root: Any) -> None:
    reason = "Couldn't find a person in the driver; drag the box instead."
    session, runner, ports = _ready(result=AutoFit(None, reason))
    card = _card(tk_root, session)
    card.fit_to_subject()
    runner.run_all()
    assert card.fit_var.get() == reason
    assert _numbers(session) == (1.0, 0.0, 0.0, False) and card._prepare_job is None
    assert session.submission_fields() == {}


def test_hidden_media_detects_nothing(tk_root: Any) -> None:
    ports = Detecting(allowed=False)
    runner = ManualRunner()
    session = MotionAlignmentSession(ports=ports.ports(), runner=runner)
    session.refresh(_inputs())
    card = _card(tk_root, session)
    session.open_workspace()
    runner.run_all()
    card.fit_to_subject()
    assert ports.fits == [] and ports.outlines == 0
    assert str(card.fit_button.cget("state")) == "disabled"


def test_reopening_keeps_the_applied_detected_provenance(tk_root: Any) -> None:
    session, runner, _ports = _ready()
    card = _card(tk_root, session)
    card.fit_to_subject()
    runner.run_all()
    runner.run_all()
    card.prepare_now()
    runner.run_all()
    session.set_params(scale="1.2")
    session.open_workspace()  # the window opens on the applied alignment
    assert session.draft_intent().origin == ORIGIN_DETECTED_DWPOSE
    assert session.draft_intent().scale == 0.8 and session.anchors == []
