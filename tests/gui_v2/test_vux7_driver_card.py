"""VUX-7: the Driving video card (design section 4.5).

Real Tk widgets over the production ``VideoWorkflowController`` and NJR builder, with the recording ``JobService``
stand-in.  Reading and preparing the driver are scripted except in the FFmpeg test, which checks that the frames a
preparation freezes are the plan the card's timeline showed.  No GPU, Comfy process, model, network or app start.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.gui.view_contracts.motion_library_contract import MotionLibrarySession
from src.gui.view_contracts.video_driver_card_contract import (
    NOT_OFFERED_TEXT,
    SEGMENT_AGAIN,
    SEGMENT_DRIVER,
    SEGMENT_HELD,
    SEGMENT_STILL,
    DriverLengthInputs,
    driver_length_view,
    limit_message,
    predict_frame_plan,
    timeline_from_plan,
    timeline_from_record,
    timeline_segments,
)
from src.gui.view_contracts.video_experiment_contract import BackgroundWorkRunner
from src.gui.views.video_workflow_tab_frame_v2 import VideoWorkflowTabFrameV2
from src.pipeline.njr_core_v26 import thaw_json
from src.pipeline.video import resolve_ffmpeg_executable
from src.video import motion_source_preparation as prep
from src.video.container_metadata import resolve_ffprobe_executable
from src.video.driving_video_inspection import DrivingVideoFacts
from src.video.motion_intent import length_policy
from src.video.motion_library.handoff import FIELD_LIBRARY_BINDING
from src.video.motion_library.importer import import_video
from src.video.motion_library.search import SearchQuery, search_assets
from src.video.motion_source_plan import (
    LENGTH_MODES,
    SCHEMA,
    MotionSourceSettings,
    build_frame_plan,
    frame_from_seconds,
    last_source_frame_needed,
    motion_source_contract,
    source_rate,
)
from tests.helpers.make_video_313 import ANIMATE2_ID, make_app, make_image, make_window
from tests.helpers.motion_library_353 import FakeInspector, make_ports, new_store, write_clip
from tests.helpers.video_tab_driver import drive, drive_part

pytestmark = pytest.mark.gui

FFMPEG = resolve_ffmpeg_executable()
needs_ffmpeg = pytest.mark.skipif(
    FFMPEG is None or resolve_ffprobe_executable() is None,
    reason="FFmpeg/FFprobe are not installed",
)


def _facts(seconds: float, fps: int = 30) -> DrivingVideoFacts:
    frames = int(round(seconds * fps))
    return DrivingVideoFacts(
        container_format="mov,mp4", codec_name="h264", pixel_format="yuv420p", coded_width=480,
        coded_height=832, rotation_quadrants=0, display_width=480, display_height=832,
        sample_aspect_ratio="", reported_fps=float(fps), fps_basis="average", fps_is_variable_suspected=False,
        reported_frame_count=frames, estimated_frame_count=None, frame_count_basis="reported",
        duration_seconds=seconds, duration_basis="stream", fps_rational=f"{fps}/1",
    )  # fmt: skip


class _ManualRunner:
    def __init__(self) -> None:
        self.jobs: list[tuple[str, Any, Any]] = []

    def start(self, name, work, on_done) -> None:
        self.jobs.append((name, work, on_done))

    def drain(self) -> None:
        while self.jobs:
            _name, work, on_done = self.jobs.pop(0)
            on_done(work())


class _QueuedRunner(BackgroundWorkRunner):
    """A real ``BackgroundWorkRunner`` whose workers run when asked."""

    def __init__(self) -> None:
        self.queue: list[Any] = []
        super().__init__(
            spawn=lambda name, target: self.queue.append(target), dispatch=lambda fn: fn()
        )

    def run_all(self) -> None:
        while self.queue:
            self.queue.pop(0)()


def _scripted_preparation(controller, tmp_path: Path, state, requests: list[dict[str, Any]]):
    """A prepared record holding the real VUX-6 frame plan, which the real job builder re-hashes."""

    def prepare(form, request, cancel=None):
        requests.append({**dict(request), "frame_count": form["frame_count"]})
        spec = controller._njr_builder.spec_for(form)
        contract = motion_source_contract(spec, form["frame_count"])
        rate = source_rate(state.facts)
        settings = MotionSourceSettings(
            start_frame=frame_from_seconds(float(request["start"]), rate),
            end_frame=None if request["end"] is None else frame_from_seconds(request["end"], rate),
            fps_conversion=request["fps_conversion"],
            length_mode=request.get("driver_length_mode", "fit_driver"),
            driver_lead_in_s=request.get("driver_lead_in_s"),
        )
        last = last_source_frame_needed(settings, contract, rate)
        available = min(last, state.facts.frame_count - 1) - settings.start_frame + 1
        plan = build_frame_plan(settings, contract, rate=rate, available_frames=available)
        original = Path(form["pose_video_path"])
        content = repr((contract.output_frames, settings.to_record())).encode()
        sha = hashlib.sha256(content).hexdigest()
        derived = prep.prepared_destination(tmp_path / "output", sha)
        derived.parent.mkdir(parents=True, exist_ok=True)
        derived.write_bytes(content)
        record = {
            "schema": SCHEMA,
            "original": {"path": str(original), "sha256": hashlib.sha256(original.read_bytes()).hexdigest(),
                         "width": 480, "height": 832, "frame_count": 60, "frame_rate": "30/1"},
            "derived": {"path": str(derived), "sha256": sha, "frames": contract.output_frames, "width": 480,
                        "height": 832, "frame_rate": "24/1", "size_bytes": len(content)},
            "contract": contract.to_record(),
            "plan": plan.to_record(),
            "settings": settings.to_record(),
            "processing": {"lossless": True},
        }  # fmt: skip
        return SimpleNamespace(
            status="prepared", message="Prepared.", record=record, explanation=(), preview=None,
            preview_captions=(),
        )  # fmt: skip

    return prepare


def _tab(tk_root, tmp_path, monkeypatch, *, scripted: bool = True, clip: Path | None = None):
    app, controller, service = make_app(tmp_path)
    controller.rife_available = lambda: False
    state = SimpleNamespace(facts=_facts(2.0))
    requests: list[dict[str, Any]] = []
    if scripted:
        controller.inspect_driving_video = lambda path, cancel=None: SimpleNamespace(
            facts=state.facts, issues=()
        )
        controller.prepare_motion_source = _scripted_preparation(
            controller, tmp_path, state, requests
        )
    tab = VideoWorkflowTabFrameV2(tk_root, app_controller=app, app_state=SimpleNamespace())
    app.main_window = make_window(tab)
    runner = _ManualRunner()
    drive(tab).driver_host._runner = runner
    drive_part(tab.motion_prep_panel).runner = runner
    tab.driver_card.runner = _QueuedRunner()
    # ALIGN-DEFAULT: Queue lines the movement up by itself; these tests are about everything else.
    tab.alignment_host.session.set_queue_unaligned(True)
    if clip is None:
        clip = tmp_path / "walk.mp4"
        clip.write_bytes(b"driver clip")
    monkeypatch.setattr(
        "src.gui.views.video_workflow_tab_frame_v2.filedialog.askopenfilename",
        lambda **_kwargs: str(clip),
    )
    assert tab.select_task("follow_clip")
    tab.source_image_var.set(make_image(tmp_path / "portrait.png", size=(64, 96)))
    return SimpleNamespace(
        tab=tab, app=app, service=service, runner=runner, clip=clip, state=state,
        requests=requests, card=tab.driver_card,
    )  # fmt: skip


@pytest.fixture
def env(tk_root, tmp_path, monkeypatch):
    built = _tab(tk_root, tmp_path, monkeypatch)
    yield built
    built.tab.destroy()


def _choose_driver(env) -> None:
    env.card.file_button.invoke()  # "Use a file..."
    env.runner.drain()


def _choose(env, mode: str) -> None:
    env.card.choice_buttons[mode].invoke()
    env.runner.drain()


def _queue(env) -> dict[str, Any]:
    count = len(env.service.submitted)
    drive(env.tab).submit()
    assert len(env.service.submitted) == count + 1, env.tab.status_var.get()
    njr = env.service.submitted[-1]
    return thaw_json(next(s for s in njr.stage_chain if s.stage_type == "video_workflow").extra)


def _kinds(timeline) -> list[str]:
    return list(dict.fromkeys(segment.kind for segment in timeline.segments))


# ------------------------------------------------------------------ the timeline


def test_the_timeline_cuts_every_pass_and_names_each_part() -> None:
    def parts(**kwargs):
        return [(s.kind, s.frames) for s in timeline_segments(81, **kwargs)]

    assert parts(length_mode="loop", movement=32) == [
        (SEGMENT_DRIVER, 32),
        (SEGMENT_AGAIN, 32),
        (SEGMENT_AGAIN, 17),
    ]
    assert parts(length_mode="ping_pong", movement=32) == [
        (SEGMENT_DRIVER, 32),
        (SEGMENT_AGAIN, 30),
        (SEGMENT_AGAIN, 19),
    ]
    assert parts(length_mode="lead_in", lead_in=19, held=14) == [
        (SEGMENT_STILL, 19),
        (SEGMENT_DRIVER, 48),
        (SEGMENT_HELD, 14),
    ]
    assert parts(length_mode="hold", held=33) == [(SEGMENT_DRIVER, 48), (SEGMENT_HELD, 33)]
    assert parts(length_mode="slow") == [(SEGMENT_DRIVER, 81)]


def test_the_limit_is_said_only_when_more_was_asked_for() -> None:
    policy = length_policy(
        {"minimum": 5, "maximum": 81, "step": 4, "offset": 1, "default": 81, "fps": 24}
    )
    assert limit_message(None, policy) == "" and limit_message(3.4, policy) == ""
    assert limit_message(5.0, policy) == (
        "A driven clip can be at most 3.4 s. For longer, use Continue a clip (prompt-only) after it, "
        "or Multi-shot."
    )


def test_an_engine_that_takes_the_driver_as_prepared_offers_no_choice() -> None:
    policy = length_policy(
        {"minimum": 5, "maximum": 81, "step": 4, "offset": 1, "default": 81, "fps": 24}
    )
    view = driver_length_view(
        DriverLengthInputs(facts=_facts(2.0), window_s=2.0, policy=policy, offered=False)
    )
    assert not view.show_choices and not view.choices and view.note == NOT_OFFERED_TEXT


# ------------------------------------------------------------------ the choices


def test_the_choices_appear_only_when_the_driver_is_shorter_than_the_clip(env):
    card = env.card
    env.state.facts = _facts(
        6.0
    )  # ANIM-121-DEFAULT: the picker's Animate-2 now makes clips of up to 5 s
    _choose_driver(env)
    assert not card.choices_frame.winfo_manager()
    assert card.limit_var.get() == "A driven clip can be at most 5.0 s."

    other = env.clip.with_name("short.mp4")
    other.write_bytes(b"short driver")
    env.state.facts = _facts(2.0)
    env.tab.pose_video_var.set(str(other))
    drive(env.tab).driver_host.choose(str(other))
    env.runner.drain()
    assert card.choices_frame.winfo_manager()
    assert card.headline_var.get() == "The clip is 5.0 s; the driver has 2.0 s of movement."
    labels = {mode: str(button.cget("text")) for mode, button in card.choice_buttons.items()}
    assert labels["fit_driver"] == "Make the clip as long as the driver (1.9 s)"  # a legal length
    assert labels["slow"] == "Slow the driver to fit (50% speed, then holds)"
    assert card.mode_var.get() == "fit_driver" and _kinds(card.timeline) == [SEGMENT_DRIVER]
    assert card.name_var.get() == "short" and card.facts_var.get() == "A file · 2.0 s · 30 fps"
    assert not env.tab.get_video_workflow_state().get("driver_length_mode")


@pytest.mark.parametrize(
    ("mode", "kinds"),
    [
        ("fit_driver", [SEGMENT_DRIVER]),
        ("hold", [SEGMENT_DRIVER, SEGMENT_HELD]),
        ("loop", [SEGMENT_DRIVER, SEGMENT_AGAIN]),
        ("ping_pong", [SEGMENT_DRIVER, SEGMENT_AGAIN]),
        ("slow", [SEGMENT_DRIVER]),
        ("lead_in", [SEGMENT_STILL, SEGMENT_DRIVER]),
    ],
)
def test_each_choice_is_prepared_drawn_and_queued_as_that_plan(env, mode, kinds):
    tab, card = env.tab, env.card
    _choose_driver(env)
    if mode != "fit_driver":
        _choose(env, mode)
    request = env.requests[-1]
    assert request.get("driver_length_mode", "fit_driver") == mode
    assert request["fps_conversion"] == "workflow_rate"  # real speed

    record_plan = tab.motion_prep_panel.prepared_plan()
    assert card.timeline == timeline_from_record(record_plan, length_mode=mode)
    assert _kinds(card.timeline)[: len(kinds)] == kinds
    assert card.timeline.frames == request["frame_count"]
    assert card.choices_frame.winfo_manager()

    stage = _queue(env)
    assert (
        stage["motion_source_preparation"]["plan"]["source_indices"]
        == record_plan["source_indices"]
    )
    assert stage["motion_source_preparation"]["settings"].get("length_mode", "fit_driver") == mode
    saved = tab.get_video_workflow_state()
    assert saved.get("driver_length_mode", "fit_driver") == mode
    assert saved.get("driver_lead_in_s") == (0.8 if mode == "lead_in" else None)


def test_a_lead_in_that_never_starts_stops_queue_with_the_reason(env):
    tab, card = env.tab, env.card
    _choose_driver(env)
    _choose(env, "lead_in")
    card.lead_in_var.set("9")
    card._on_lead_in_entered()
    env.runner.drain()
    assert str(tab.queue_workflow_button.cget("state")) == "disabled"
    assert "never start" in tab.queue_block_reason_var.get()
    assert "never start" in card.note_var.get() and card.timeline is None
    drive(tab).submit()
    assert env.service.submitted == []

    card.lead_in_var.set("0.5")
    card._on_lead_in_entered()
    env.runner.drain()
    assert str(tab.queue_workflow_button.cget("state")) == "normal"
    assert env.requests[-1]["driver_lead_in_s"] == 0.5
    assert _queue(env)["motion_source_preparation"]["plan"]["lead_in_frames"] == 12


def test_asking_for_a_longer_clip_says_the_limit(env):
    _choose_driver(env)
    env.tab.motion_intent_panel.enter_duration("6")
    env.runner.drain()
    assert env.card.limit_var.get().startswith("A driven clip can be at most 5.0 s. For longer")


def test_a_new_driver_starts_at_the_default_and_leaving_the_task_forgets_the_choice(env):
    tab = env.tab
    _choose_driver(env)
    _choose(env, "loop")
    other = env.clip.with_name("other.mp4")
    other.write_bytes(b"another driver")
    tab.pose_video_var.set(str(other))
    drive(tab).driver_host.choose(str(other))
    env.runner.drain()
    assert env.card.mode_var.get() == "fit_driver"
    assert "driver_length_mode" not in env.requests[-1]

    _choose(env, "hold")
    assert tab.select_task("animate")
    assert tab.motion_prep_panel.length_choice(str(other)) == ("fit_driver", None)


def test_a_choice_keeps_the_window_set_by_hand(env):
    _choose_driver(env)
    env.tab.motion_prep_panel.start_var.set("0.5")  # under Advanced
    _choose(env, "hold")
    assert env.requests[-1]["start"] == 0.5 and env.requests[-1]["driver_length_mode"] == "hold"
    assert env.card.headline_var.get().endswith("the driver has 1.5 s of movement.")
    assert _queue(env)["motion_source_preparation"]["settings"]["start_frame"] == 15


def test_use_original_video_returns_to_the_default(env):
    _choose_driver(env)
    _choose(env, "loop")
    env.tab.motion_prep_panel.clear_button.invoke()
    drive(env.tab).driver_host.replan()
    assert env.tab.motion_prep_panel.length_choice(str(env.clip)) == ("fit_driver", None)
    assert "driver_length_mode" not in env.tab.get_video_workflow_state(for_submission=True)


def test_alignment_prepares_the_cards_length_mode(env):
    _choose_driver(env)
    before = drive(env.tab).read_alignment_inputs()
    _choose(env, "loop")
    after = drive(env.tab).read_alignment_inputs()
    assert (before.length_mode, after.length_mode) == ("fit_driver", "loop")
    assert before.key() != after.key()


# ------------------------------------------------------------------ Pick from Library


def _library(env, tmp_path, monkeypatch):
    store = new_store(tmp_path)
    inspector = FakeInspector(_facts(2.0))
    ids = {}
    for index, name in enumerate(("walk", "dance")):
        source = write_clip(tmp_path / "in" / f"{name}.mp4", f"payload {index}".encode())
        ids[name] = import_video(
            store, source, annotations={"tags": name}, inspect=inspector
        ).asset_id
    ports = make_ports(store, inspector, drive(env.tab).workflow_map)
    monkeypatch.setattr(env.tab, "_motion_library_ports", lambda: ports)
    return store, ports, ids


def test_the_movement_chips_tags_filter_the_picker(env, tmp_path, monkeypatch):
    store, _ports, ids = _library(env, tmp_path, monkeypatch)
    names = lambda query: [a.display_name for a in search_assets(store.assets(), query)]  # noqa: E731
    assert names(SearchQuery(any_tags=("wave", "dance"))) == ["dance"]
    assert names(SearchQuery(tags=("walk", "dance"))) == []  # ``tags`` still needs all of them

    env.tab.motion_intent_panel.choose_preset("Walk")
    runner = _QueuedRunner()
    picker = env.card.open_picker(runner=runner)
    runner.run_all()
    assert picker.tags == ("walk",) and list(picker.tree.get_children()) == [ids["walk"]]
    picker.tagged_var.set(False)
    picker._apply_query()
    assert set(picker.tree.get_children()) == set(ids.values())
    picker.search_var.set("danc")
    assert list(picker.tree.get_children()) == [ids["dance"]]
    picker.destroy()

    env.tab.motion_intent_panel.choose_preset("Gesture")  # no clip carries its tags
    picker = env.card.open_picker(runner=runner)
    runner.run_all()
    assert list(picker.tree.get_children()) == []
    assert "Untick the tag filter to see all 2 clip(s)" in picker.status_var.get()
    picker.destroy()


def test_pick_from_library_binds_exactly_like_use_in_video(env, tmp_path, monkeypatch):
    tab = env.tab
    _store, ports, ids = _library(env, tmp_path, monkeypatch)

    def bound() -> tuple[Any, ...]:
        env.runner.drain()
        state = tab.get_video_workflow_state(for_submission=True)
        return (
            state["pose_video_path"],
            state[FIELD_LIBRARY_BINDING],
            drive(tab).library_bound_path,
            tab.workflow_var.get(),
            drive(tab).driver_host.engaged,
        )

    # The Motion Library tab's Use in Video: the library session, then the Video tab's handoff.
    runner = _QueuedRunner()
    session = MotionLibrarySession(
        ports=ports,
        runner=runner,
        selected_workflow=tab.driving_workflow_identity,
        on_handoff=drive(tab).apply_library_handoff,
    )
    session.refresh()
    runner.run_all()
    session.select(ids["walk"])
    session.use_as_driving()
    runner.run_all()
    expected = bound()
    assert expected[1]["asset_id"] == ids["walk"]

    assert tab.select_task("animate")  # forget the driver
    assert tab.select_task("follow_clip")
    assert tab.pose_video_var.get() == ""

    picker = env.card.open_picker(runner=runner)
    runner.run_all()
    picker.tree.selection_set(ids["walk"])
    picker.use_selected()
    runner.run_all()
    assert bound() == expected
    assert not picker.winfo_exists()  # the window closes once the clip is in the card

    env.card.runner.run_all()  # the card reads the clip's name and tags from the library
    assert env.card.name_var.get() == "walk  [walk]"
    assert env.card.facts_var.get().startswith("From the Motion Library · 2.0 s · 30 fps")


def test_open_in_motion_library_shows_that_tab_on_the_bound_clip(env):
    opened: list[str] = []
    env.app.main_window.select_tab = opened.append
    _choose_driver(env)
    env.card.refresh()
    env.card.library_button.invoke()
    assert opened == ["motion_library"]
    assert env.tab.driver_tools_section is not None
    assert env.tab.workflow_var.get() == ANIMATE2_ID


# ------------------------------------------------------------------ the real preparation


@needs_ffmpeg
def test_each_choice_freezes_the_frames_the_timeline_showed(tk_root, tmp_path, monkeypatch):
    from tests.helpers.motion_library_353 import make_clip

    clip = make_clip(tmp_path, "real.mp4", frames=60, rate=30, size="96x160")
    env = _tab(tk_root, tmp_path, monkeypatch, scripted=False, clip=clip)
    tab, card = env.tab, env.card
    try:
        _choose_driver(env)
        facts = drive(tab).driver_host.facts
        assert facts is not None and tab.motion_prep_panel.prepared_plan() is not None
        for mode in (*LENGTH_MODES[1:], LENGTH_MODES[0]):
            card.choice_buttons[mode].invoke()
            lead_in = 0.8 if mode == "lead_in" else None
            frames = drive(tab).driver_host.plan.frames
            predicted = predict_frame_plan(
                facts, frames=frames, fps=24, length_mode=mode, driver_lead_in_s=lead_in
            )
            shown = card.timeline  # before the preparation has run
            assert shown == timeline_from_plan(predicted), mode
            env.runner.drain()
            frozen = tab.motion_prep_panel.prepared_plan()
            assert frozen is not None, tab.motion_prep_panel.status_var.get()
            assert list(frozen["source_indices"]) == list(predicted.source_indices), mode
            assert card.timeline == timeline_from_record(frozen, length_mode=mode) == shown
    finally:
        tab.destroy()
