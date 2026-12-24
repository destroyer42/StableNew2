"""MOTION-SCENE from the phone: save a clip's whole movement, and run a saved one with a new picture.

The real protocol, action service, JobService and scene service over the PC service's own fixture; the clips are
temporary files and their preparation a stub. No GPU, ComfyUI, FFmpeg or network.
"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from jsonschema import Draft202012Validator

from src.app.phone_control import motion_scenes
from src.app.phone_control.motion_scenes import MotionSceneHandler
from src.app.phone_control.plan import ControlContext
from src.app.review_gateway_protocol import parse_record
from src.app.review_gateway_store import SyncLedger
from src.app.runtime_stack import _gateway_actions
from src.controller.job_service import JobService
from src.controller.motion_scene_service import MotionSceneService
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from src.video.motion_library.scenes import MotionSceneStore
from src.video.motion_source_preparation import sha256_file
from src.video.sequence_plan import ROOT_PARENT, SequencePlan
from tests.controller.test_motion_scene_service import WORDS, _boards
from tests.controller.test_motion_scene_service import scene as scene  # noqa: PLC0414 - a fixture

SCHEMA = json.loads(
    (
        Path(__file__).resolve().parents[2]
        / "docs/schemas/stablenew.review-gateway-sync.v1.json"
    ).read_text(encoding="utf-8")
)


class Phone:
    def __init__(self, scene: Any, tmp_path: Path, monkeypatch: Any) -> None:
        self.scene, self.tmp = scene, tmp_path
        self.repository = JobRepository(tmp_path / "jobs.sqlite3")
        runner = Mock(is_running=lambda: True)
        runner.run_njr.side_effect = AssertionError("a phone job reached the runner directly")
        jobs = JobService(JobQueue(repository=self.repository), runner=runner)
        self.app = SimpleNamespace(
            job_service=jobs,
            extract_reprocess_baseline=lambda _path: {},
            get_video_workflow_controller=lambda: scene.video,
        )
        self.actions = _gateway_actions(
            self.app,
            SyncLedger(tmp_path / "ledger.sqlite3"),
            tmp_path,
            tmp_path / "learning.jsonl",
        )
        self.handler = MotionSceneHandler()
        for name in ("_controls", "_extensions"):
            table = getattr(self.actions, name, None)
            if table is not None:
                changed = {k: self.handler for k in table if k.startswith("motion_scene")}
                setattr(self.actions, name, {**table, **changed})
        self.clip = tmp_path / "last.mp4"
        self.clip.write_bytes(b"the last clip of the row")
        self.found: Any = (SimpleNamespace(storyboard_id="s1", revision=4), "t2")
        self.boards = _boards(scene.paths, kind="clip", job_id="first")
        monkeypatch.setattr(motion_scenes, "phone_storyboard_service", lambda *_a: self.boards)
        monkeypatch.setattr(motion_scenes, "published_clip_job", lambda *_a: "job-1")
        monkeypatch.setattr(motion_scenes, "find_clip_in_storyboards", lambda *_a: self.found)
        facts = SimpleNamespace(reported_fps=16.0, frame_count=81)
        monkeypatch.setattr(
            motion_scenes,
            "MotionSceneService",
            lambda video: MotionSceneService(
                video, inspect=lambda _path: SimpleNamespace(facts=facts)
            ),
        )

    def record(self, kind: str, path: Path, params: dict[str, Any], record_id: str = "") -> Any:
        item = {"library_id": "a" * 32, "sha256": sha256_file(path)}
        common = {
            "record_id": record_id or str(uuid.uuid4()),
            "idempotency_key": uuid.uuid4().hex,
            "device_id": "phone-device-01",
            "created_at": "2026-12-23T20:00:00Z",
        }
        if kind == "run":
            body = {"action": "motion_scene", "params": params}
            return parse_record(
                {**common, "target": item, "kind": "action_request", "action_request": body}
            )
        body = {"control": "motion_scene_save", "target": {"item": item}, "params": params}
        return parse_record({**common, "kind": "control_request", "control_request": body})

    def answer(self, kind: str, record: Any, path: Path) -> Any:
        """The final outcome, asked again as the sync cycle does while the worker is busy."""

        handle = self.actions.handle if kind == "run" else self.actions.handle_control
        deadline = time.monotonic() + 60
        while (outcome := handle(record, path)).outcome == "in_progress":
            assert time.monotonic() < deadline, "the PC did not answer"
            time.sleep(0.02)
        text = json.dumps(outcome.receipt or {})
        assert str(self.tmp) not in text and chr(92) not in text
        name = "motion_scene" if kind == "run" else "motion_scene_save"
        if result := ((outcome.receipt or {}).get("result") or {}).get(name):
            _fits(f"control_result_{name}", result)
        return outcome

    def ask(self, kind: str, path: Path, **params: Any) -> tuple[Any, Any]:
        record = self.record(kind, path, {"step": "prepare", **params})
        return record, self.answer(kind, record, path)

    def confirm(self, kind: str, path: Path, asked: tuple[Any, Any]) -> Any:
        record, outcome = asked
        assert outcome.outcome == "applied", outcome
        params = {
            "step": "confirm",
            "prepared_record": record.record_id,
            "summary_revision": outcome.receipt["action_summary"]["revision"],
        }
        return self.answer(kind, self.record(kind, path, params), path)

    def queued(self) -> list[Any]:
        return self.repository.list_recent_jobs(limit=10)

    def saved(self) -> list[Any]:
        return list(MotionSceneStore(self.scene.library.root).scenes())


def _fits(name: str, body: Any) -> None:
    schema = {"$defs": SCHEMA["$defs"], "$ref": f"#/$defs/{name}"}
    Draft202012Validator(schema).validate(body)


def _why(outcome: Any, name: str) -> str:
    assert outcome.outcome == "refused", outcome
    return outcome.receipt["result"][name]["why"]


@pytest.fixture
def phone(scene: Any, tmp_path: Path, monkeypatch: Any) -> Phone:
    return Phone(scene, tmp_path, monkeypatch)


def test_a_clips_row_is_saved_as_one_movement_and_queues_nothing(phone: Phone) -> None:
    asked = phone.ask("save", phone.clip, name="  Window   walk ")

    summary = asked[1].receipt["action_summary"]
    assert (summary["job_count"], summary["queue_position"]) == (0, "none")
    assert summary["lines"][0] == "3 parts, 14.6 s of movement."
    assert len(phone.saved()) == 1  # a prepare saves nothing: the fixture's own

    done = phone.confirm("save", phone.clip, asked)

    assert done.outcome == "applied", done
    kept = phone.saved()[-1]
    assert (kept.name, [part.words for part in kept.parts]) == ("Window walk", list(WORDS))
    result = done.receipt["result"]["motion_scene_save"]
    assert result == {"id": kept.scene_id, "name": "Window walk", "parts": 3, "seconds": 14.6}
    assert phone.queued() == []


def test_a_save_that_waited_for_the_pc_is_saved_once(phone: Phone, monkeypatch: Any) -> None:
    receipts: list[str] = []
    made = motion_scenes._scene_id
    monkeypatch.setattr(
        motion_scenes, "_scene_id", lambda receipt: receipts.append(receipt) or made(receipt)
    )
    record = phone.record("save", phone.clip, {"step": "queue", "name": "Walk 2"})

    assert phone.answer("save", record, phone.clip).outcome == "applied"
    assert [one.name for one in phone.saved()] == ["Walk", "Walk 2"]

    # The PC stopped before its answer was kept: the scene saved under the receipt's own id is found again.
    context = ControlContext(video=phone.scene.video)
    assert phone.handler.done_before(context, receipts[-1])["name"] == "Walk 2"
    assert phone.handler.done_before(context, str(uuid.uuid4())) is None


@pytest.mark.parametrize("found", [None, ROOT_PARENT])
def test_one_clip_on_its_own_says_to_continue_it_or_harvest(phone: Phone, found: Any) -> None:
    phone.found = None if found is None else (phone.found[0], found)

    _record, outcome = phone.ask("save", phone.clip, name="Walk")

    assert "one clip on its own" in _why(outcome, "motion_scene_save")


def test_a_row_that_is_not_finished_or_a_blank_name_is_refused_in_words(phone: Phone) -> None:
    _record, outcome = phone.ask("save", phone.clip, name="   ")
    assert _why(outcome, "motion_scene_save") == "Give the movement a name."

    phone.boards = _boards(phone.scene.paths, kind="clip", job_id="first", state="running")
    _record, outcome = phone.ask("save", phone.clip, name="Walk")
    assert _why(outcome, "motion_scene_save") == "This take is not finished yet."
    assert len(phone.saved()) == 1


def test_a_saved_movement_and_a_picture_are_one_job(phone: Phone) -> None:
    picture = Path(phone.scene.picture)
    settings = {"scene": phone.scene.saved.scene_id, "experimental": True}

    asked = phone.ask("run", picture, settings=settings)

    summary = asked[1].receipt["action_summary"]
    assert (summary["title"], summary["job_count"]) == ("Use a movement", 1)
    said = " ".join(summary["lines"])
    assert "Movement: Walk." in said and "3 parts, 15.0 s of film" in said
    assert phone.queued() == [] and len(phone.scene.cuts) == 3

    done = phone.confirm("run", picture, asked)

    assert done.outcome == "applied", done
    assert len(phone.scene.cuts) == 3  # what the prepare made is used, not made again
    (job,) = phone.queued()
    assert done.receipt["job_ids"] == [job.job_id]
    njr = phone.repository.get_job_model(job.job_id)._normalized_record
    plan = SequencePlan.from_dict(njr.workload.config["video_workflow"]["sequence_metadata"])
    assert [segment.prompt for segment in plan.segments] == list(WORDS)
    assert plan.plan_origin["scene_id"] == phone.scene.saved.scene_id
    source = njr.workload.config["video_workflow"]["source_preparation"]["original_source_path"]
    assert Path(source) == picture
    assert phone.scene.jobs.njrs == []  # the phone's own admission, once


def test_a_run_needs_consent_a_known_movement_and_a_picture(phone: Phone) -> None:
    picture = Path(phone.scene.picture)
    scene_id = phone.scene.saved.scene_id

    _record, outcome = phone.ask("run", picture, settings={"scene": scene_id})
    assert "Tick the box" in _why(outcome, "motion_scene")
    _record, outcome = phone.ask("run", picture, settings={"scene": "gone", "experimental": True})
    assert _why(outcome, "motion_scene")
    settings = {"scene": scene_id, "experimental": True}
    _record, outcome = phone.ask("run", phone.clip, settings=settings)
    assert (outcome.outcome, outcome.receipt["detail"]) == ("refused", "not_an_image")
    _record, outcome = phone.ask("run", picture, settings={**settings, "steps": 9})
    assert (outcome.outcome, outcome.receipt["detail"]) == ("refused", "setting_unknown")
    Path(phone.scene.paths[1]).unlink()
    _record, outcome = phone.ask("run", picture, settings=settings)
    assert "part 2 is missing" in _why(outcome, "motion_scene")
    assert phone.queued() == [] and phone.scene.cuts == []


def test_the_phone_is_told_the_saved_movements_newest_first(phone: Phone) -> None:
    parts = phone.scene.saved.parts
    store = MotionSceneStore(phone.scene.library.root)
    store.save("Too long", parts * 3)

    section = phone.handler.section(ControlContext(video=phone.scene.video))

    _fits("section_body_motion_scenes", section.body)
    long, walk = section.body["scenes"]
    assert (walk["name"], walk["parts"], walk["seconds"]) == ("Walk", 3, 15.2)
    assert (walk["minutes_low"], walk["minutes_high"]) == (21, 30) and "why" not in walk
    assert long["name"] == "Too long" and "fit" in long["why"]
    assert section.body["total"] == 2


def test_without_a_motion_library_the_list_is_empty(phone: Phone) -> None:
    from src.video.motion_library.store import LibraryError

    def closed() -> Any:
        raise LibraryError("library_unavailable")

    phone.scene.video.motion_library = closed

    section = phone.handler.section(ControlContext(video=phone.scene.video))

    assert section.body == {"scenes": [], "total": 0}
