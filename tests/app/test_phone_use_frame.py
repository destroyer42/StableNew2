"""CLIP-REVIEW CR-4 on the PC: ``use_frame``, Frame from the phone's clip screen.

The composed path: the runtime stack's own actions (real handler registry and context), real FFmpeg on a clip of a few KB,
a real sync ledger, and a runner and a queue that must never be called. No Comfy, GPU or network. A Frame is not a
generation: it queues nothing, and it writes one new picture and nothing else.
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
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from PIL import Image

from src.app.phone_control import frame_still, motion_harvest, registry
from src.app.phone_control.frame_still import CODES, UseFrameHandler
from src.app.phone_control.plan import ActionRefused, StillWorking
from src.app.phone_control.prep_worker import PrepWorker
from src.app.phone_control.queue_depth import jobs_running
from src.app.review_gateway_lanes import LaneSections, LedgerLaneFacts, lane_section_sources
from src.app.review_gateway_protocol import IN_PROGRESS, parse_record
from src.app.review_gateway_store import SyncLedger
from src.app.runtime_stack import _gateway_actions
from src.controller.job_service import JobService
from src.learning.learning_record import LearningRecordWriter
from src.pipeline.video import resolve_ffmpeg_executable
from src.queue.job_model import JobStatus
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from src.review.clip_frames import LINEAGE_KEY, STILLS_FOLDER, frame_path, read_lineage
from src.review.review_lanes import LaneIndex
from src.review.review_lists import default_lists
from src.video.container_metadata import resolve_ffprobe_executable
from tests.helpers.review_gateway_fakes import validate_def

FFMPEG = resolve_ffmpeg_executable()
needs_ffmpeg = pytest.mark.skipif(
    FFMPEG is None or resolve_ffprobe_executable() is None,
    reason="FFmpeg/FFprobe are not installed",
)
RUN = "20261204_101500_clips"
LIBRARY_ID = "a" * 32
RATE = 24
FRAMES = 120  # five seconds
JOB = "job-1"


def _clip(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    command = [
        str(FFMPEG), "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=size=64x48:rate={RATE}",
        "-frames:v", str(FRAMES), "-pix_fmt", "yuv420p", "-c:v", "libx264", str(path),
    ]  # fmt: skip
    subprocess.run(command, check=True, capture_output=True, timeout=120)
    return path


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Env:
    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.tmp = tmp_path
        self.monkeypatch = monkeypatch
        self.root = (tmp_path / "output").resolve()
        self.clip = _clip(self.root / RUN / "walk.mp4")
        self.digest = _digest(self.clip)
        self.records = tmp_path / "learning.jsonl"
        self.writer = LearningRecordWriter(self.records)
        self.repository = JobRepository(tmp_path / "jobs.sqlite3")
        self.runner = Mock(is_running=lambda: True)
        self.runner.run_njr.side_effect = AssertionError("a frame reached the runner")
        self.jobs = JobService(JobQueue(repository=self.repository), runner=self.runner)
        self.jobs.submit_njrs = Mock(side_effect=AssertionError("a frame queued a job"))
        self.app = SimpleNamespace(job_service=self.jobs, output_dir=str(self.root))
        self.ledger = SyncLedger(tmp_path / "state" / "ledger.sqlite3")
        self.running = False
        monkeypatch.setattr(frame_still, "jobs_running", lambda _repository: self.running)
        self.actions = self.start()

    def start(self) -> Any:
        """The runtime stack's actions, with a handler of its own (as after a restart)."""

        actions = _gateway_actions(self.app, self.ledger, self.root, self.records)
        self.handler = UseFrameHandler(PrepWorker("TestUseFrame"))
        actions._controls = {**actions._controls, "use_frame": self.handler}
        return actions

    def record(self, step: str, **params: Any) -> Any:
        return parse_record(
            {
                "record_id": str(uuid.uuid4()),
                "idempotency_key": uuid.uuid4().hex,
                "device_id": "phone-device-01",
                "created_at": "2026-12-04T10:00:00Z",
                "kind": "control_request",
                "control_request": {
                    "control": "use_frame",
                    "target": {"item": {"library_id": LIBRARY_ID, "sha256": self.digest}},
                    "params": {"step": step, **params},
                },
            }
        )

    def answer(self, record: Any, path: Path | None = None) -> Any:
        """The record's final outcome, asked again as the sync cycle does while the picture is taken."""

        deadline = time.monotonic() + 60
        while True:
            outcome = self.actions.handle_control(record, path or self.clip)
            if outcome.outcome != IN_PROGRESS:
                _check(record, outcome, self.tmp)
                return outcome
            assert time.monotonic() < deadline, "the frame was not taken"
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

    def keep(self, **params: Any) -> Any:
        prepared, summary = self.ask(**params)
        assert summary.outcome == "applied", summary
        return self.confirm(prepared, summary)[1]

    def pictures(self) -> list[Path]:
        folder = self.root / STILLS_FOLDER
        return sorted(folder.iterdir()) if folder.is_dir() else []


def _check(record: Any, outcome: Any, private: Path) -> None:
    """Every answer fits the wire schema and names no path of the PC."""

    body = {
        "schema_version": "stablenew.review-gateway-sync.v1",
        "type": "acknowledgement",
        "record_id": record.record_id,
        "outcome": outcome.outcome,
        "acknowledged_at": "2026-12-04T10:00:01Z",
        "receipt": dict(outcome.receipt),
    }
    if outcome.reason:
        body["reason_code"] = outcome.reason
    validate_def(body, "acknowledgement")
    sent = json.dumps(body)
    assert private.name not in sent and "\\\\" not in sent and "walk.mp4" not in sent


def _result(outcome: Any) -> dict[str, Any]:
    return outcome.receipt["result"]["use_frame"]


@pytest.fixture
def env(tmp_path, monkeypatch) -> Env:
    return Env(tmp_path, monkeypatch)


# -- asking ----------------------------------------------------------------------------------------------------------


@needs_ffmpeg
def test_asking_says_which_frame_and_where_its_picture_would_come_from_and_writes_nothing(
    env: Env,
) -> None:
    _record, outcome = env.ask(frame="at", time_s=1.0)

    assert outcome.outcome == "applied"
    facts = _result(outcome)
    assert facts == {
        "frame": 24,
        "frames": FRAMES,
        "seconds": 1.0,
        "fps": 24.0,
        "source": "decoded",
        "existing": False,
    }
    summary = outcome.receipt["action_summary"]
    assert summary["title"] == "Use a frame" and summary["queue_position"] == "none"
    assert summary["job_count"] == 0 and summary["warnings"] == []
    assert summary["lines"] == [
        "The frame at 1.00 s: frame 24, at 1.00 s (the first frame is 0).",
        "Decoded from the video.",
        "Saved as a new picture on the PC and offered in Review. The clip is not changed.",
        "Nothing is queued.",
    ]
    assert env.pictures() == []


@needs_ffmpeg
@pytest.mark.parametrize(
    "seconds, frame",
    [(0, 0), (0.51, 12), (0.52, 12), (0.53, 13), (4.99, 119), (5.0, 119)],
)
def test_the_pc_rounds_the_phones_time_to_a_frame_and_a_time_at_the_end_is_the_last(
    env: Env, seconds: float, frame: int
) -> None:
    _record, outcome = env.ask(frame="at", time_s=seconds)

    assert outcome.outcome == "applied" and _result(outcome)["frame"] == frame


@needs_ffmpeg
def test_the_last_frame_is_the_clips_final_one(env: Env) -> None:
    _record, outcome = env.ask(frame="last")

    assert _result(outcome)["frame"] == FRAMES - 1
    assert outcome.receipt["action_summary"]["lines"][0].startswith(
        "The clip's last frame: frame 119"
    )


@needs_ffmpeg
def test_a_time_outside_the_clip_is_refused_by_code(env: Env) -> None:
    _record, outcome = env.ask(frame="at", time_s=5.5)

    assert outcome.outcome == "refused" and _result(outcome) == {"code": "time_outside"}
    assert outcome.receipt["detail"] == "choice_unavailable"


@pytest.mark.parametrize(
    "params",
    [
        {"frame": "at"},
        {"frame": "at", "time_s": True},  # a bool is not a time
        {"frame": "at", "time_s": -1},
        {"frame": "at", "time_s": float("inf")},
        {"frame": "last", "time_s": 1.0},
        {"frame": "first"},
        {"time_s": 1.0},
    ],
)
def test_a_request_that_asks_for_no_frame_is_refused_before_the_clip_is_opened(
    params: dict[str, Any],
) -> None:
    with pytest.raises(ActionRefused) as refused:
        frame_still.ask_of(params)

    assert refused.value.detail == "setting_invalid"


def test_the_phone_sends_a_whole_number_for_a_time_and_it_is_one() -> None:
    assert frame_still.ask_of({"frame": "at", "time_s": 0}).time_s == 0.0
    assert frame_still.ask_of({"frame": "at", "time_s": 3}).time_s == 3.0
    assert frame_still.ask_of({"frame": "last"}).time_s is None


@needs_ffmpeg
def test_a_request_with_settings_or_for_something_that_is_not_a_clip_is_refused(
    env: Env, tmp_path
) -> None:
    picture = env.root / RUN / "still.png"
    Image.new("RGB", (8, 8), "red").save(picture)
    record = env.record("prepare", frame="last")

    refused = env.actions.handle_control(record, picture)

    assert refused.outcome == "refused" and refused.receipt["detail"] == "operation_unsupported"
    assert env.pictures() == []


@needs_ffmpeg
def test_a_clip_whose_frame_rate_varies_gives_its_last_frame_but_not_a_time(
    env: Env, monkeypatch
) -> None:
    real = frame_still.inspect_driving_video

    def varying(path, **kwargs):
        found = real(path, **kwargs)
        facts = dataclasses.replace(found.facts, fps_is_variable_suspected=True)
        return dataclasses.replace(found, facts=facts)

    monkeypatch.setattr(frame_still, "inspect_driving_video", varying)

    _record, by_time = env.ask(frame="at", time_s=1.0)
    _record, last = env.ask(frame="last")

    assert by_time.outcome == "refused" and _result(by_time) == {"code": "variable_frame_rate"}
    assert last.outcome == "applied" and _result(last)["frame"] == FRAMES - 1


@needs_ffmpeg
def test_a_clip_that_cannot_be_probed_is_refused_by_code(env: Env, monkeypatch) -> None:
    monkeypatch.setattr(
        frame_still,
        "inspect_driving_video",
        lambda *_a, **_k: SimpleNamespace(facts=None, issues=()),
    )

    _record, outcome = env.ask(frame="last")

    assert outcome.outcome == "refused" and _result(outcome) == {"code": "probe_failed"}


# -- keeping ---------------------------------------------------------------------------------------------------------


@needs_ffmpeg
def test_a_confirmed_frame_is_one_new_picture_with_lineage_and_queues_nothing(env: Env) -> None:
    before = _digest(env.clip)
    prepared, summary = env.ask(frame="at", time_s=1.0)
    assert env.pictures() == []

    _record, outcome = env.confirm(prepared, summary)

    saved = _result(outcome)
    name = f"{env.digest[:16]}_frame000024.png"
    assert (saved["status"], saved["frame"], saved["frames"], saved["name"]) == (
        "saved",
        24,
        FRAMES,
        name,
    )
    assert (saved["width"], saved["height"], saved["source"]) == (64, 48, "decoded")
    assert [path.name for path in env.pictures()] == [name]
    picture = frame_path(env.root, env.digest, 24)
    assert read_lineage(picture) == {
        "v": 1,
        "job_id": "",
        "artifact_sha256": env.digest,
        "frame": 24,
        "source": "decoded",
    }
    with Image.open(picture) as image:
        assert set(image.text) == {LINEAGE_KEY}
    assert _digest(env.clip) == before, "the clip is not changed"
    env.jobs.submit_njrs.assert_not_called()
    env.runner.run_njr.assert_not_called()


@needs_ffmpeg
def test_the_same_request_again_makes_one_file_and_says_it_was_already_kept(env: Env) -> None:
    prepared, summary = env.ask(frame="at", time_s=2.0)
    first = env.confirm(prepared, summary)[1]
    stamp = frame_path(env.root, env.digest, 48).stat().st_mtime_ns

    replay = env.confirm(prepared, summary)[1]  # the same prepare, confirmed again
    _record, other_prepare = env.ask(frame="at", time_s=2.0)
    assert _result(other_prepare)["existing"] is True  # asked, it already says so
    again = env.confirm(*(_record, other_prepare))[1]  # a new receipt for the same frame

    assert _result(first)["status"] == "saved"
    assert _result(replay) == _result(first) or replay.outcome == "duplicate"
    assert _result(again)["status"] == "existing"
    assert [path.name for path in env.pictures()] == [f"{env.digest[:16]}_frame000048.png"]
    assert frame_path(env.root, env.digest, 48).stat().st_mtime_ns == stamp


@needs_ffmpeg
def test_a_request_made_while_the_pc_was_away_is_answered_once_even_after_a_restart(
    env: Env,
) -> None:
    record, outcome = env.ask("queue", frame="last")
    assert outcome.outcome == "applied" and _result(outcome)["status"] == "saved"

    env.actions = env.start()
    again = env.answer(record)

    assert _result(again) == _result(outcome)
    assert [path.name for path in env.pictures()] == [f"{env.digest[:16]}_frame000119.png"]


@needs_ffmpeg
def test_two_frames_of_one_clip_are_two_pictures(env: Env) -> None:
    env.keep(frame="at", time_s=0)
    env.keep(frame="last")

    assert [path.name for path in env.pictures()] == [
        f"{env.digest[:16]}_frame000000.png",
        f"{env.digest[:16]}_frame000119.png",
    ]


@needs_ffmpeg
def test_the_recorded_frame_is_kept_when_the_job_saved_it(env: Env, monkeypatch) -> None:
    generated = env.tmp / "gen.png"
    Image.new("RGB", (64, 48), (200, 10, 10)).save(generated)
    monkeypatch.setattr(frame_still, "clip_source_job", lambda *_a, **_k: JOB)
    monkeypatch.setattr(frame_still, "usable_recorded_frame", lambda *_a, **_k: generated)

    prepared, summary = env.ask(frame="last")
    outcome = env.confirm(prepared, summary)[1]

    assert _result(summary)["source"] == "recorded"
    assert "Taken from the frames the job saved" in summary.receipt["action_summary"]["lines"][1]
    assert _result(outcome)["source"] == "recorded"
    picture = frame_path(env.root, env.digest, FRAMES - 1)
    assert read_lineage(picture)["job_id"] == JOB and read_lineage(picture)["source"] == "recorded"
    with Image.open(picture) as image:
        assert image.convert("RGB").getpixel((3, 3)) == (200, 10, 10)


@needs_ffmpeg
def test_a_clip_that_changed_after_it_was_summarised_is_not_framed(env: Env) -> None:
    prepared, summary = env.ask(frame="last")
    with env.clip.open("ab") as stream:
        stream.write(b"\x00" * 16)  # the clip is not the one that was summarised

    _record, outcome = env.confirm(prepared, summary)

    assert outcome.outcome == "refused" and _result(outcome) == {"code": "source_changed"}
    assert outcome.receipt["detail"] == "source_changed"
    assert env.pictures() == []


# -- never during a running job ----------------------------------------------------------------------------------------


@needs_ffmpeg
def test_nothing_is_extracted_while_a_job_runs_and_the_request_waits_to_be_asked_again(
    env: Env,
) -> None:
    prepared, summary = env.ask(
        frame="last"
    )  # asking only reads the clip's facts: it is not extraction
    env.running = True
    record = env.record(
        "confirm",
        prepared_record=prepared.record_id,
        summary_revision=summary.receipt["action_summary"]["revision"],
    )

    for _ in range(3):
        waiting = env.actions.handle_control(record, env.clip)
        assert waiting.outcome == IN_PROGRESS  # unanswered: asked again on the next cycle
        time.sleep(0.05)
    assert env.pictures() == [] and not env.handler._worker.busy()

    env.running = False
    outcome = env.answer(record)

    assert outcome.outcome == "applied" and _result(outcome)["status"] == "saved"
    assert len(env.pictures()) == 1


@pytest.mark.parametrize(
    "counted, expected",
    [(0, False), (1, True), (RuntimeError("database is locked"), True)],
)
def test_a_job_is_running_when_the_repository_says_so_and_when_it_cannot_say(
    counted: Any, expected: bool
) -> None:
    asked: list[Any] = []

    def count(statuses: Any) -> int:
        asked.append(set(statuses))
        if isinstance(counted, Exception):
            raise counted
        return counted

    assert jobs_running(SimpleNamespace(count=count)) is expected
    assert asked == [{JobStatus.RUNNING}]  # waiting jobs do not stop a frame: only a running one


# -- what is wired ---------------------------------------------------------------------------------------------------


def test_every_refusal_is_a_closed_code() -> None:
    assert frame_still.refusal("bad_time").result == {"code": "time_outside"}
    assert frame_still.refusal("cancelled").result == {"code": "use_frame_failed"}
    assert frame_still.refusal("source_changed").detail == "source_changed"
    assert frame_still.refusal("C:\\secret").result == {"code": "use_frame_failed"}
    assert frame_still.refusal("time_outside").detail == "choice_unavailable"
    assert all(frame_still.refusal(code).result["code"] == code for code in CODES)


def test_the_control_is_registered_with_the_harvests_one_background_slot() -> None:
    assert registry.CONTROLS["use_frame"] is frame_still.HANDLER
    assert (
        frame_still.HANDLER._worker is motion_harvest.HANDLER.worker
    )  # their CPU work never overlaps


def test_the_worker_says_whether_a_request_has_started_so_one_not_begun_can_wait_for_a_job() -> (
    None
):
    worker = PrepWorker("TestStarted")
    release = threading.Event()
    assert worker.started("a") is False

    with pytest.raises(StillWorking):
        worker.run("a", lambda _cancel: release.wait(30) and "taken")
    assert worker.started("a") is True and worker.started("b") is False
    assert worker.busy()

    release.set()
    deadline = time.monotonic() + 30
    while worker.busy():
        assert time.monotonic() < deadline
        time.sleep(0.02)
    assert worker.started("a") is True  # its answer is waiting to be collected
    assert worker.run("a", lambda _cancel: "never run") == "taken"
    assert worker.started("a") is False


@pytest.mark.parametrize(
    ("can", "features", "said"),
    [(True, ("use_frame",), True), (True, (), False), (False, ("use_frame",), False)],
)
def test_the_lists_say_this_pc_keeps_frames_only_when_it_and_the_gateway_can(
    tmp_path: Path, can: bool, features: tuple[str, ...], said: bool
) -> None:
    """A phone offers Frame only then, so an older gateway or PC shows the clip screen without it."""

    ledger = SyncLedger(tmp_path / "ledger.sqlite3")
    facts = LedgerLaneFacts(ledger, tmp_path)
    facts.can_frame = can
    index = LaneIndex(ledger.path)
    sources = lane_section_sources(
        index,
        tmp_path / "learning.jsonl",
        facts,
        default_lists,
        clock=lambda: datetime(2026, 12, 4, tzinfo=UTC),
    )
    sent: dict[str, dict] = {}

    def send(name: str, payload: dict) -> bool:
        sent[name] = payload["body"]
        return True

    client = SimpleNamespace(features=frozenset(features), send_catalog_section=send)
    LaneSections(sources, facts).step(client, 100.0)

    body = sent["review_lists"]
    assert body.get("use_frame", False) is said
    assert any(lane["id"] == "again" and lane["upload"] == "on_leave" for lane in body["lanes"])
    validate_def(body, "section_body_review_lists")
