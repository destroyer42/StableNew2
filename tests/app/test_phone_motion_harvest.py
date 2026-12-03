"""PHONE-MOTION PM-1 on the PC: ``motion_harvest``, Harvest from the phone's Harvest lane.

The composed path: the runtime stack's own actions (real handler registry and context), the application's real Video
Workflow controller with its one Motion Library, real FFmpeg on clips of a few KB, a real sync ledger and learning
record, and a runner that must never be called. No Comfy, GPU or network. Tests that need no clip need no FFmpeg.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import subprocess
import threading
import time
import uuid
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest

from src.app.phone_control import motion_harvest, prep_worker
from src.app.phone_control.motion_harvest import CODES, Marks, MotionHarvestHandler
from src.app.phone_control.plan import ActionRefused, ControlContext, StillWorking
from src.app.phone_control.prep_worker import PrepWorker
from src.app.review_gateway_lanes import LaneSections, LedgerLaneFacts, lane_section_sources
from src.app.review_gateway_protocol import IN_PROGRESS, parse_record
from src.app.review_gateway_store import SyncLedger
from src.app.runtime_stack import _gateway_actions
from src.controller.job_service import JobService
from src.controller.video_workflow_controller import VideoWorkflowController
from src.learning.learning_record import LearningRecordWriter
from src.pipeline.video import resolve_ffmpeg_executable
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from src.review.review_desk_lanes import keep_metadata
from src.review.review_evidence import DISPOSITION_HOLD, save_disposition
from src.review.review_lanes import LaneIndex
from src.review.review_lists import default_lists
from src.video.container_metadata import resolve_ffprobe_executable
from src.video.motion_library.harvest import HarvestOutcome
from src.video.motion_library.store import MotionLibraryStore
from tests.helpers.review_gateway_fakes import validate_def

FFMPEG = resolve_ffmpeg_executable()
needs_ffmpeg = pytest.mark.skipif(
    FFMPEG is None or resolve_ffprobe_executable() is None,
    reason="FFmpeg/FFprobe are not installed",
)
RUN = "20261202_101500_clips"
LIBRARY_ID = "a" * 32


def _clip(path: Path, *, rate: str = "24", frames: int = 120) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    command = [
        str(FFMPEG), "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=size=64x48:rate={rate}",
        "-frames:v", str(frames), "-pix_fmt", "yuv420p", "-c:v", "libx264", str(path),
    ]  # fmt: skip
    subprocess.run(command, check=True, capture_output=True, timeout=120)
    return path


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Env:
    def __init__(self, tmp_path: Path, *, library: bool = True) -> None:
        self.tmp = tmp_path
        self.root = (tmp_path / "output").resolve()
        self.clip = _clip(self.root / RUN / "walk.mp4")
        self.digest = _digest(self.clip)
        self.records = tmp_path / "learning.jsonl"
        self.writer = LearningRecordWriter(self.records)
        self.repository = JobRepository(tmp_path / "jobs.sqlite3")
        self.runner = Mock(is_running=lambda: True)
        self.runner.run_njr.side_effect = AssertionError("a harvest reached the runner")
        self.jobs = JobService(JobQueue(repository=self.repository), runner=self.runner)
        self.jobs.submit_njrs = Mock(side_effect=AssertionError("a harvest queued a job"))
        self.app = SimpleNamespace(job_service=self.jobs, output_dir=str(self.root))
        self.controller = VideoWorkflowController(app_controller=self.app)
        self.app.get_video_workflow_controller = lambda: self.controller
        if library:
            self.controller.configure_motion_library(tmp_path / "library")
        self.ledger = SyncLedger(tmp_path / "state" / "ledger.sqlite3")
        self.actions = self.start()

    def start(self) -> Any:
        """The runtime stack's actions, with a handler of its own (as after a restart)."""

        actions = _gateway_actions(self.app, self.ledger, self.root, self.records)
        self.handler = MotionHarvestHandler(clock=lambda: datetime(2026, 12, 2, 10, 15, tzinfo=UTC))
        actions._controls = {**actions._controls, "motion_harvest": self.handler}
        return actions

    def record(self, step: str, **params: Any) -> Any:
        return parse_record(
            {
                "record_id": str(uuid.uuid4()),
                "idempotency_key": uuid.uuid4().hex,
                "device_id": "phone-device-01",
                "created_at": "2026-12-02T10:00:00Z",
                "kind": "control_request",
                "control_request": {
                    "control": "motion_harvest",
                    "target": {"item": {"library_id": LIBRARY_ID, "sha256": self.digest}},
                    "params": {"step": step, **params},
                },
            }
        )

    def answer(self, record: Any) -> Any:
        """The record's final outcome, asked again as the sync cycle does while the harvest runs."""

        deadline = time.monotonic() + 90
        while True:
            outcome = self.actions.handle_control(record, self.clip)
            if outcome.outcome != IN_PROGRESS:
                _check(record, outcome, self.tmp)
                return outcome
            assert time.monotonic() < deadline, "the harvest did not end"
            time.sleep(0.05)

    def ask(self, step: str = "prepare", **params: Any) -> tuple[Any, Any]:
        record = self.record(step, **params)
        return record, self.answer(record)

    def confirm(self, prepared: Any, outcome: Any) -> tuple[Any, Any]:
        return self.ask(
            "confirm",
            prepared_record=prepared.record_id,
            summary_revision=outcome.receipt["action_summary"]["revision"],
        )

    def harvest(self, first: float = 1.0, last: float = 1.5, **params: Any) -> Any:
        prepared, summary = self.ask(first_s=first, last_s=last, **params)
        assert summary.outcome == "applied", summary
        return self.confirm(prepared, summary)[1]

    def lane(self, lane: str = "harvest", disposition: str = "retain") -> None:
        save_disposition(
            self.writer,
            image_path=self.clip,
            disposition=disposition,
            artifact_sha256=self.digest,
            metadata=keep_metadata(default_lists(), self.clip, lane_id=lane),
        )

    def rows(self) -> list[tuple[str, str]]:
        """``(disposition, lane)`` of every review row about the clip, oldest first."""

        if not self.records.exists():
            return []
        found = []
        for line in self.records.read_text(encoding="utf-8").splitlines():
            metadata = json.loads(line).get("metadata") or {}
            if "review_disposition" in metadata:
                lane = (metadata.get("review_lane") or {}).get("id", "")
                found.append((metadata["review_disposition"], lane))
        return found

    def assets(self) -> list[Any]:
        """The movements as a second reader finds them on disk."""

        return list(MotionLibraryStore(self.tmp / "library").harvests_of(self.digest))


def _check(record: Any, outcome: Any, private: Path) -> None:
    """Every answer fits the wire schema and names no path of the PC."""

    body = {
        "schema_version": "stablenew.review-gateway-sync.v1",
        "type": "acknowledgement",
        "record_id": record.record_id,
        "outcome": outcome.outcome,
        "acknowledged_at": "2026-12-02T10:00:01Z",
        "receipt": dict(outcome.receipt),
    }
    if outcome.reason:
        body["reason_code"] = outcome.reason
    validate_def(body, "acknowledgement")
    sent = json.dumps(body)
    assert private.name not in sent and "\\\\" not in sent and "walk.mp4" not in sent


def _result(outcome: Any) -> dict[str, Any]:
    return outcome.receipt["result"]["motion_harvest"]


@pytest.fixture
def isolated(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "appdata"))
    monkeypatch.delenv("STABLENEW_MOTION_LIBRARY_DIR", raising=False)
    return tmp_path


@pytest.fixture
def env(isolated) -> Env:
    return Env(isolated)


# -- the marks -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "rate", [Fraction(16), Fraction(24), Fraction(30), Fraction(30000, 1001)], ids=str
)
@pytest.mark.parametrize(("first", "last"), [(0, 0), (7, 7), (29, 74), (200, 299)])
def test_both_marked_frames_are_cut_at_every_rate(rate: Fraction, first: int, last: int) -> None:
    info = SimpleNamespace(frame_count=300, frame_count_reliable=True, lineage=None)
    # What the phone sends: the presentation times of the two frames, rounded to microseconds.
    marks = Marks(round(float(first / rate), 6), round(float(last / rate), 6))

    cut, seconds = MotionHarvestHandler()._cut(info, rate, marks, Path("clip.mp4"), "0" * 64)

    assert (cut.start, cut.end) == (first, last + 1)
    assert seconds == pytest.approx((last + 1 - first) / float(rate))


@pytest.mark.parametrize(
    "params",
    [{"first_s": 1.0}, {"last_s": 1.0}, {"first_s": -1, "last_s": 1}, {"name": "n" * 121}],
)
def test_marks_that_are_not_marks_are_refused(params: dict[str, Any]) -> None:
    with pytest.raises(ActionRefused) as refused:
        motion_harvest.marks_of(params)

    assert refused.value.detail == "setting_invalid"


@pytest.mark.parametrize("name", [r"left\right/up", "left / right", "a \\ b", "/", ""])
def test_a_movements_name_never_carries_a_separator(name: str) -> None:
    shown = motion_harvest.shown_name(name)

    assert shown and "/" not in shown and "\\" not in shown


def test_every_refusal_is_a_closed_code() -> None:
    assert motion_harvest.refusal("frame_too_large").result == {"code": "output_too_large"}
    assert motion_harvest.refusal("file_missing").detail == "source_changed"
    assert motion_harvest.refusal("C:\\secret").result == {"code": "harvest_failed"}
    assert all(motion_harvest.refusal(code).result["code"] == code for code in CODES)


# -- the composed path -----------------------------------------------------------------------------------------------


@needs_ffmpeg
def test_opening_the_screen_answers_the_clips_facts_and_writes_nothing(env: Env) -> None:
    env.lane()

    record, outcome = env.ask()

    assert outcome.outcome == "applied"
    facts = _result(outcome)
    assert (facts["fps"], facts["rate"], facts["frame_count"]) == (24.0, "24/1", 120)
    assert facts["seconds"] == pytest.approx(5.0) and facts["follow_max_s"] == 3.375
    assert facts["existing"] == []
    assert env.assets() == [] and env.rows() == [("retain", "harvest")]
    # A facts answer is nothing to confirm.
    _record, confirmed = env.confirm(record, outcome)
    assert confirmed.outcome == "refused" and _result(confirmed) == {"code": "window_empty"}


@needs_ffmpeg
def test_a_confirmed_harvest_saves_the_frames_marks_the_lane_done_once_and_queues_nothing(
    env: Env,
) -> None:
    env.lane()
    prepared, summary = env.ask(first_s=1.208333, last_s=3.083333, label="wave")
    cut = _result(summary)
    assert (cut["start"], cut["end"], cut["frames"], cut["reuse"]) == (29, 75, 46, False)
    assert "Frames 29–74: 46 frames, 1.9 s" in summary.receipt["action_summary"]["lines"][0]
    assert env.assets() == []

    first = env.actions.handle_control(
        env.record(
            "confirm",
            prepared_record=prepared.record_id,
            summary_revision=summary.receipt["action_summary"]["revision"],
        ),
        env.clip,
    )
    assert first.outcome == IN_PROGRESS  # the encode runs on its own thread
    _confirm, outcome = env.confirm(prepared, summary)

    saved = _result(outcome)
    assert (saved["status"], saved["name"], saved["frames"]) == ("harvested", "wave", 46)
    assert saved["lane"] == "done" and saved["not_applied"] == []
    [asset] = env.assets()
    assert (asset.harvest.start_frame, asset.harvest.end_frame) == (29, 75)
    assert asset.motion_label == "wave"
    assert env.rows() == [("retain", "harvest"), ("retain", "done")]
    _again, replay = env.confirm(prepared, summary)
    assert replay.outcome in ("applied", "duplicate") and len(env.assets()) == 1
    assert env.rows() == [("retain", "harvest"), ("retain", "done")]
    env.jobs.submit_njrs.assert_not_called()
    env.runner.run_njr.assert_not_called()


@needs_ffmpeg
def test_a_request_made_while_the_pc_was_away_is_answered_once_even_after_a_restart(
    env: Env,
) -> None:
    env.lane()
    record, outcome = env.ask("queue", first_s=1.0, last_s=1.5)
    assert outcome.outcome == "applied" and _result(outcome)["status"] == "harvested"
    assert _result(outcome)["name"] == "Movement, 2026-12-02 10:15"

    env.actions = env.start()
    again = env.answer(record)

    assert _result(again) == _result(outcome)
    assert len(env.assets()) == 1 and env.rows()[-1] == ("retain", "done") and len(env.rows()) == 2


@needs_ffmpeg
def test_the_same_cut_again_is_success_says_what_was_not_applied_and_still_marks_done(
    env: Env,
) -> None:
    env.lane()
    env.harvest(name="wave")
    env.lane()  # sent to Harvest again

    prepared, summary = env.ask(first_s=1.0, last_s=1.5, name="other", label="turn")
    assert _result(summary)["reuse"] is True
    assert [found["name"] for found in _result(summary)["existing"]] == ["wave"]
    _record, outcome = env.confirm(prepared, summary)

    saved = _result(outcome)
    assert saved["status"] in ("reused", "duplicate") and saved["name"] == "wave"
    assert saved["not_applied"] == ["name", "label"] and saved["lane"] == "done"
    assert len(env.assets()) == 1 and env.rows()[-1] == ("retain", "done")
    # Already done: another cut writes nothing more.
    rows = env.rows()
    assert _result(env.harvest(2.0, 2.5))["lane"] == "done" and env.rows() == rows


@needs_ffmpeg
def test_a_held_item_stays_held_and_an_item_outside_the_lane_is_not_moved(env: Env) -> None:
    env.lane("gallery")
    assert _result(env.harvest())["lane"] == "kept" and env.rows() == [("retain", "gallery")]

    env.lane(disposition=DISPOSITION_HOLD)
    assert _result(env.harvest(2.0, 2.5))["lane"] == "done"
    assert env.rows()[-1] == (DISPOSITION_HOLD, "done")


@needs_ffmpeg
def test_a_lane_that_cannot_be_written_is_said_and_the_movement_stays(
    env: Env, monkeypatch
) -> None:
    env.lane()

    def unsaved(*_args: Any, **_options: Any) -> None:
        raise OSError("the disk is full")

    monkeypatch.setattr(motion_harvest, "save_lane_move", unsaved)

    assert _result(env.harvest())["lane"] == "failed"
    assert len(env.assets()) == 1 and env.rows() == [("retain", "harvest")]


@needs_ffmpeg
@pytest.mark.parametrize(
    ("first", "last", "code"),
    [(2.0, 1.0, "window_"), (100.0, 101.0, "window_outside")],
)
def test_a_window_that_cannot_be_cut_is_refused_at_prepare(
    env: Env, first: float, last: float, code: str
) -> None:
    env.lane()

    _record, outcome = env.ask(first_s=first, last_s=last)

    assert outcome.outcome == "refused" and _result(outcome)["code"].startswith(code)
    assert env.assets() == [] and env.rows() == [("retain", "harvest")]


@needs_ffmpeg
@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"frame_count": 100_000}, "window_too_long"),
        ({"rate": None}, "frame_rate_unknown"),
        ({"variable": True}, "variable_frame_rate"),
    ],
)
def test_a_clip_that_cannot_be_harvested_is_said(
    env: Env, monkeypatch, change: dict[str, Any], code: str
) -> None:
    real = env.controller.open_harvest_source

    def opened(ref: Any, *args: Any, **options: Any) -> Any:
        info = real(ref, *args, **options)
        if change.get("variable"):
            facts = dataclasses.replace(info.facts, fps_is_variable_suspected=True)
            return dataclasses.replace(info, facts=facts)
        return dataclasses.replace(info, **change)

    monkeypatch.setattr(env.controller, "open_harvest_source", opened)
    marks = {"first_s": 0.0, "last_s": 1000.0} if code == "window_too_long" else {}

    _record, outcome = env.ask(**marks)

    assert outcome.outcome == "refused" and _result(outcome) == {"code": code}


@needs_ffmpeg
def test_without_a_library_folder_the_screen_is_told_so(isolated: Path) -> None:
    env = Env(isolated, library=False)

    _record, outcome = env.ask()

    assert outcome.outcome == "refused" and _result(outcome) == {"code": "library_unavailable"}


@needs_ffmpeg
def test_a_clip_that_changed_or_cannot_be_read_is_refused(env: Env) -> None:
    env.clip.write_bytes(b"not a video" * 8)
    _record, changed = env.ask()
    assert changed.outcome == "refused" and _result(changed)["code"] in (
        "source_changed",
        "probe_failed",
    )

    env.digest = _digest(env.clip)
    _record, unreadable = env.ask()
    assert unreadable.outcome == "refused" and _result(unreadable) == {"code": "probe_failed"}


@needs_ffmpeg
@pytest.mark.parametrize(
    ("engine", "code"),
    [("frame_too_large", "output_too_large"), ("encode_failed", "harvest_failed")],
)
def test_a_harvest_that_fails_leaves_the_lane_alone_and_sends_no_message(
    env: Env, monkeypatch, engine: str, code: str
) -> None:
    env.lane()

    def failed(*_args: Any, **_options: Any) -> HarvestOutcome:
        return HarvestOutcome("refused", code=engine, message=f"{env.clip} could not be cut")

    monkeypatch.setattr(env.controller, "harvest_motion_window", failed)

    outcome = env.harvest()

    assert outcome.outcome == "refused" and _result(outcome) == {"code": code}
    assert env.rows() == [("retain", "harvest")]


@needs_ffmpeg
def test_the_phone_and_the_desktop_share_one_library(env: Env) -> None:
    env.harvest(0.0, 0.5, name="first")
    [first] = env.assets()
    record = env.record("queue", first_s=2.0, last_s=2.5, name="second")
    assert env.actions.handle_control(record, env.clip).outcome == IN_PROGRESS

    env.controller.annotate_motion_asset(first.asset_id, {"motion_label": "turn"})  # the desktop
    env.answer(record)

    found = {asset.display_name: asset.motion_label for asset in env.assets()}
    assert found == {"first": "turn", "second": ""}


# -- the worker ------------------------------------------------------------------------------------------------------


class FakeRegistry:
    def __init__(self) -> None:
        self.listeners: list[Any] = []
        self.threads: list[threading.Thread] = []

    def add_shutdown_listener(self, listener: Any) -> Any:
        self.listeners.append(listener)
        return lambda: self.listeners.remove(listener)

    def spawn(self, target: Any, **_options: Any) -> None:
        thread = threading.Thread(target=target, daemon=True)
        self.threads.append(thread)
        thread.start()


@pytest.fixture
def registry(monkeypatch) -> FakeRegistry:
    found = FakeRegistry()
    monkeypatch.setattr(prep_worker, "get_thread_registry", lambda: found)
    return found


def test_one_slot_works_and_a_second_request_waits(registry: FakeRegistry) -> None:
    worker, release = PrepWorker(), threading.Event()
    with pytest.raises(StillWorking):
        worker.run("one", lambda _cancel: release.wait(10) and "done")
    with pytest.raises(StillWorking):
        worker.run("two", lambda _cancel: pytest.fail("the slot is taken"))
    release.set()
    registry.threads[0].join(10)

    assert worker.run("one", lambda _cancel: "again") == "done"
    with pytest.raises(StillWorking):
        worker.run("two", lambda _cancel: "second")
    registry.threads[-1].join(10)
    assert worker.run("two", lambda _cancel: "third") == "second"
    assert registry.listeners == []


def test_a_failure_reaches_its_request(registry: FakeRegistry) -> None:
    worker = PrepWorker()

    def broken(_cancel: threading.Event) -> None:
        raise motion_harvest.refusal("harvest_failed")

    with pytest.raises(StillWorking):
        worker.run("one", broken)
    registry.threads[0].join(10)
    with pytest.raises(ActionRefused):
        worker.run("one", broken)


def test_closing_cancels_the_work_and_leaves_no_answer(registry: FakeRegistry) -> None:
    worker = PrepWorker()

    def cancelled(cancel: threading.Event) -> None:
        assert cancel.wait(10)
        raise motion_harvest.refusal("source_changed")

    with pytest.raises(StillWorking):
        worker.run("one", cancelled)
    registry.listeners[0]()  # the application closes
    registry.threads[0].join(10)

    with pytest.raises(StillWorking):  # asked again after a restart, it is simply done again
        worker.run("one", lambda _cancel: "fresh")


@pytest.mark.parametrize(
    ("can", "features", "said"),
    [(True, ("motion_harvest",), True), (True, (), False), (False, ("motion_harvest",), False)],
)
def test_the_lists_say_this_pc_harvests_only_when_it_and_the_gateway_can(
    tmp_path: Path, can: bool, features: tuple[str, ...], said: bool
) -> None:
    """A phone offers Harvest only then, so an older gateway or PC shows the lane as desk only."""

    ledger = SyncLedger(tmp_path / "ledger.sqlite3")
    facts = LedgerLaneFacts(ledger, tmp_path)
    facts.can_harvest = can
    index = LaneIndex(ledger.path)
    sources = lane_section_sources(
        index,
        tmp_path / "learning.jsonl",
        facts,
        default_lists,
        clock=lambda: datetime(2026, 12, 2, tzinfo=UTC),
    )
    sent: dict[str, dict] = {}

    def send(name: str, payload: dict) -> bool:
        sent[name] = payload["body"]
        return True

    client = SimpleNamespace(features=frozenset(features), send_catalog_section=send)
    LaneSections(sources, facts).step(client, 100.0)

    body = sent["review_lists"]
    assert body.get("motion_harvest", False) is said
    validate_def(body, "section_body_review_lists")


def test_a_request_without_the_video_controller_is_refused(tmp_path: Path) -> None:
    context = ControlContext(output_root=tmp_path, ledger=None)

    with pytest.raises(ActionRefused) as refused:
        MotionHarvestHandler().compile(context, Mock(), None, lambda: 1)

    assert refused.value.detail == "control_unavailable"
