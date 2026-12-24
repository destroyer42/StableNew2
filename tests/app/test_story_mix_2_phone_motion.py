"""STORY-MIX-2 (phone): a continuation as a motion-driven take, asked from the phone, and another take of one.

The real protocol, action service, JobService, Storyboard service and NJR builder over the storyboard fakes. The Motion
Library is a fake with one movement, and cutting a driving window (FFmpeg) is faked. No GPU, Comfy, FFmpeg or network.
"""

from __future__ import annotations

import functools
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock
from uuid import uuid4

import pytest

from src.app import review_gateway_protocol as protocol
from src.app.phone_control import continue_motion
from src.app.phone_control.clip_sets import length_entry
from src.app.phone_control.continue_sets import ContinueAsk, continue_set
from src.app.phone_control.validate import SettingError, validate_settings
from src.app.review_gateway_store import SyncLedger
from src.app.runtime_stack import _gateway_actions
from src.app import site_phone_continue
from src.app.site_phone_continue import ContinueNeedsPrompt, compile_continuation
from src.controller.job_service import JobService
from src.controller.storyboard_submission_service import StoryboardSubmissionService
from src.queue.job_model import JobStatus
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from src.video import storyboard_mix, workflow_registry
from src.video.sequence_ledger import sha256_of
from src.video.storyboard_motion import lengths_on_cut, prepare_driver_window
from src.video.storyboard_tree_store import StoryboardTreeStore
from src.video.workflow_catalog_wan_animate2 import WAN_ANIMATE2_CONTINUE_ID
from tests.helpers.storyboard_380 import (
    REG,
    FakeRepository,
    builder,
    frames_out_job,
    unsmoothed_mp4,
)
from tests.video.test_vux9b_driven_segments import driver_file, prepared_record

_MOVEMENT = "Slow walk"


class _Library:
    """A Motion Library of one movement, ``walk``."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.sha256 = sha256_of(path)
        self.seconds: float | None = 8.0
        self.gone = False

    def get(self, asset_id: str) -> Any:
        if self.gone or asset_id != "walk":
            return None
        return SimpleNamespace(
            asset_id="walk",
            sha256=self.sha256,
            display_name=_MOVEMENT,
            duration_seconds=self.seconds,
        )

    def asset_path(self, _asset: Any) -> Path:
        return self.path


class _Submits:
    def __init__(self, repository: FakeRepository) -> None:
        self.repository = repository
        self.njrs: list[Any] = []

    def submit_njrs(self, njrs: list[Any], policy: Any) -> list[str]:
        self.njrs.extend(njrs)
        return [self.repository.add(njr, status=JobStatus.QUEUED) for njr in njrs]


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    source, job_id, frames = frames_out_job(tmp_path, count=17)
    repository = FakeRepository(jobs=dict(source.jobs), files=dict(source.files))
    desktop = _Submits(repository)
    store = StoryboardTreeStore(tmp_path / "trees")
    library = _Library(driver_file(tmp_path / "library" / "walk.mp4"))

    def make(jobs: Any = lambda: desktop, new_id: Any = None) -> StoryboardSubmissionService:
        return StoryboardSubmissionService(
            njr_builder=builder(tmp_path),
            workflow_registry=REG,
            job_service=jobs,
            repository=lambda: repository,
            store=store,
            output_root=lambda: str(tmp_path),
            draw_seed=lambda: 11,
            **({} if new_id is None else {"new_id": new_id}),
        )

    def prepare(spec: Any, form: Any, request: Any, root: Any, cancel: Any = None) -> Any:
        record = prepared_record(
            tmp_path,
            Path(form["pose_video_path"]),
            int(form["frame_count"]),
            start=round(float(request["start"]) * 24),
            workflow=(spec.workflow_id, spec.workflow_version),
        )
        return SimpleNamespace(prepared=True, record=record, message="")

    monkeypatch.setattr(
        storyboard_mix,
        "prepare_driver_window",
        functools.partial(prepare_driver_window, prepare=prepare),
    )
    return SimpleNamespace(
        root=tmp_path,
        make=make,
        service=make(),
        repository=repository,
        job_id=job_id,
        frames=frames,
        clip=unsmoothed_mp4(source, job_id),
        store=store,
        desktop=desktop,
        library=library,
        video=SimpleNamespace(motion_library=lambda: library),
    )


def _ask(env: SimpleNamespace, **changes: Any) -> continue_motion.MotionAsk:
    return continue_motion.MotionAsk(
        **{"asset_id": "walk", "sha256": env.library.sha256, **changes}
    )


def _compile(env: SimpleNamespace, motion: Any, words: str = "", **kw: Any) -> Any:
    return compile_continuation(
        env.service,
        env.root,
        env.clip,
        sha256_of(env.clip),
        words,
        7,
        video=lambda *_a: pytest.fail("a motion-driven take does not use Make Video"),
        motion=motion,
        library=env.video,
        **kw,
    )


def _admit(env: SimpleNamespace) -> Any:
    def admit(njrs: list[Any]) -> list[str]:
        env.desktop.njrs.extend(njrs)
        return [env.repository.add(njr, status=JobStatus.QUEUED) for njr in njrs]

    return admit


def _kinds(entries: Any) -> list[str]:
    (kind,) = [item for item in entries if item["key"] == "kind"]
    return [choice["id"] for choice in kind["choices"]]


# ------------------------------------------------------------------------------------------------- what is offered


def test_a_prepare_offers_both_kinds_and_only_lengths_that_fit_the_clip(
    env: SimpleNamespace,
) -> None:
    compiled = _compile(env, None)

    assert _kinds(compiled.offer) == ["prompt", "motion"]
    found = {item["key"]: item for item in compiled.offer}
    spec = continue_motion.motion_spec(REG)
    assert [int(item["id"]) for item in found["driver_frames"]["choices"]] == list(
        lengths_on_cut(spec, 16)
    )
    assert int(found["driver_frames"]["default"]) in lengths_on_cut(spec, 16)
    assert found["kind"]["default"] == "prompt" and found["driver_start"]["default"] == 0


def test_without_a_motion_library_only_prompt_driven_is_offered_and_the_entry_says_why(
    env: SimpleNamespace,
) -> None:
    env.video = None

    compiled = _compile(env, None)

    assert _kinds(compiled.offer) == ["prompt"]
    assert [item["key"] for item in compiled.offer] == ["kind"]
    assert "Motion Library" in compiled.offer[0]["help"]


def test_a_clip_with_no_words_is_still_offered_the_kinds(
    env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    def needs(*_args: Any) -> Any:
        raise ContinueNeedsPrompt({"prompt": ""})

    monkeypatch.setattr("src.app.site_phone_continue._plan", needs)

    with pytest.raises(ContinueNeedsPrompt) as empty:
        _compile(env, None)

    assert _kinds(empty.value.offer) == ["prompt", "motion"]


def test_a_pc_from_before_this_refuses_the_new_settings_and_never_drops_them() -> None:
    # An older PC checks a request against this set, which has no kind: the phone's motion ask is refused whole.
    older = continue_set(length_entry(0.5, 30.0), version=1)

    with pytest.raises(SettingError) as refused:
        validate_settings(older, {"kind": "motion"}, 1)

    assert refused.value.code == "setting_unknown"


@pytest.mark.parametrize(
    "asked",
    [
        {"motion_asset": "walk"},
        {"kind": "prompt", "driver_start": 1},
        {
            "kind": "motion",
            "motion_asset": "walk",
            "motion_sha256": "0" * 64,
            "duration_seconds": 3,
        },
        {"kind": "motion", "motion_asset": "walk", "motion_sha256": "0" * 64, "driver_start": -1},
        {"kind": "other"},
    ],
)
def test_a_half_made_or_mixed_ask_is_refused(asked: dict[str, Any]) -> None:
    with pytest.raises(SettingError):
        continue_motion.take_ask(dict(asked))


def test_a_prompt_driven_ask_is_left_as_it_was() -> None:
    requested = {"motion": "she sits", "duration_seconds": 3}

    assert continue_motion.take_ask(requested) is None
    assert requested == {"motion": "she sits", "duration_seconds": 3}


# ------------------------------------------------------------------------------------------------- the summary


def test_the_summary_names_the_movement_and_shows_the_warning_and_writes_nothing(
    env: SimpleNamespace,
) -> None:
    compiled = _compile(env, _ask(env, start=1.0, frames=49), "she turns")

    assert compiled.lines[0] == (
        'Motion-driven: follows the movement "Slow walk" from 1 s, for 2.0 s.'
    )
    assert "Prompt: the person waves, she turns" in compiled.lines
    assert compiled.warnings and compiled.build is not None
    assert compiled.values["kind"] == "motion" and compiled.values["driver_frames"] == "49"
    assert {"key": "kind", "label": "Kind", "from": "Prompt-driven", "to": "Motion-driven"} in (
        compiled.changes
    )
    assert not any(str(env.root) in line for line in compiled.lines)
    assert env.store.list_trees() == [] and env.desktop.njrs == []


def test_the_notes_of_a_clip_not_yet_in_a_storyboard_are_the_engines_own(
    env: SimpleNamespace,
) -> None:
    before = _compile(env, _ask(env)).lines
    env.service.create_from_clip(env.job_id, "Scene")

    after = _compile(env, _ask(env)).lines

    # The same sentences; only where the take goes reads differently.
    assert [line for line in before if "Storyboard" not in line] == [
        line for line in after if "Storyboard" not in line
    ]


def test_confirming_queues_one_take_that_follows_the_movement(env: SimpleNamespace) -> None:
    compiled = _compile(env, _ask(env, start=0.5, frames=49), "she turns")

    assert compiled.build(_admit(env)) != []

    (njr,) = env.desktop.njrs
    ((storyboard_id, _title, _updated),) = env.store.list_trees()
    (take,) = env.store.load(storyboard_id).takes
    assert take.motion is not None
    assert (take.motion.driver_sha256, take.motion.start, take.motion.frame_count) == (
        env.library.sha256,
        0.5,
        49,
    )
    assert take.motion.asset == {"asset_id": "walk", "sha256": env.library.sha256}
    assert take.motion.workflow_id == WAN_ANIMATE2_CONTINUE_ID
    assert take.prompt == "the person waves, she turns"
    assert njr.stage_chain


def test_after_the_drive_default_moves_the_phone_take_names_the_v048_continuation(
    env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(
        workflow_registry.OWNER_PICKER_VERSIONS, "wan_animate2_drive_i2v_v1", "1.6.0"
    )
    ask = _ask(env, start=0.5, frames=49)
    spec = continue_motion.motion_spec(REG)

    built = continue_motion.take(
        spec,
        ask,
        continue_motion.movement(SimpleNamespace(motion_library=lambda: env.library), ask),
        16,
    )

    assert (built.workflow_id, built.workflow_version) == (WAN_ANIMATE2_CONTINUE_ID, "1.2.0")
    # Driving-frame timing is verified for the v0.48.2 revision, so the take is queued.
    compiled = _compile(env, ask, "she turns")
    assert compiled.build(_admit(env)) != []
    assert len(env.desktop.njrs) == 1


# ------------------------------------------------------------------------------------------------- refusals


@pytest.mark.parametrize(
    ("spoil", "detail", "words"),
    [
        (lambda lib: setattr(lib, "gone", True), "choice_unavailable", "not in the PC's Motion"),
        (lambda lib: setattr(lib, "sha256", "1" * 64), "source_changed", "changed on the PC"),
        (lambda lib: lib.path.write_bytes(b"other"), "source_changed", "changed on the PC"),
        (lambda lib: lib.path.unlink(), "choice_unavailable", "not in the PC's Motion"),
        (lambda lib: setattr(lib, "seconds", 1.0), "setting_invalid", "Start earlier"),
    ],
)
def test_a_movement_that_cannot_be_followed_says_why_without_a_path(
    env: SimpleNamespace, spoil: Any, detail: str, words: str
) -> None:
    ask = _ask(env)
    spoil(env.library)

    with pytest.raises(continue_motion.MotionRefused) as refused:
        _compile(env, ask)

    assert refused.value.detail == detail and words in refused.value.why
    assert str(env.root) not in refused.value.why


def test_a_length_that_does_not_fit_the_clip_is_refused(env: SimpleNamespace) -> None:
    with pytest.raises(continue_motion.MotionRefused) as refused:
        _compile(env, _ask(env, frames=50))

    assert refused.value.detail == "setting_invalid"


def test_helpers_are_not_dropped_in_silence(env: SimpleNamespace) -> None:
    asked = ContinueAsk(helpers=({"helper": "dr34ml4y-i2v-v2", "high": 0.6, "low": 0.4},))

    with pytest.raises(continue_motion.MotionRefused) as refused:
        _compile(env, _ask(env), ask=asked)

    assert refused.value.why == continue_motion.NO_HELPERS


# ------------------------------------------------------------------------------------------------- the phone's requests


class _Phone:
    """The composed desktop path: a real JobService behind the gateway's actions."""

    def __init__(self, env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
        self.env = env
        self.repository = JobRepository(env.root / "jobs.sqlite3")
        runner = Mock(is_running=lambda: True)
        runner.run_njr.side_effect = AssertionError("a phone job reached the runner directly")
        jobs = JobService(JobQueue(repository=self.repository), runner=runner)
        monkeypatch.setattr(
            "src.app.phone_control.clips.phone_storyboard_service", lambda *_args: env.service
        )
        monkeypatch.setattr(
            "src.app.phone_control.storyboards.phone_storyboard_service",
            lambda _repository, _root, job_service, new_id=None: env.make(job_service, new_id),
        )
        monkeypatch.setattr(
            "src.app.runtime_stack._gateway_video_controller", lambda _app: env.video
        )
        self.ledger = SyncLedger(env.root / "ledger.sqlite3")
        app = SimpleNamespace(job_service=jobs, extract_reprocess_baseline=lambda _path: {})
        self.actions = _gateway_actions(app, self.ledger, env.root, env.root / "learning.jsonl")

    def jobs(self) -> list[str]:
        return [entry.job_id for entry in self.repository.list_recent_jobs(limit=10)]

    def handle(self, action: str, params: dict[str, Any]) -> tuple[Any, Any]:
        record = protocol.parse_record(
            {
                "record_id": str(uuid4()),
                "idempotency_key": uuid4().hex,
                "device_id": "phone-device-01",
                "created_at": "2026-12-13T12:00:00Z",
                "target": {"library_id": "a" * 32, "sha256": sha256_of(self.env.clip)},
                "kind": "action_request",
                "action_request": {"action": action, "params": params},
            }
        )
        return record, self.actions.handle(record, self.env.clip)

    def prepare(self, action: str, **params: Any) -> tuple[Any, dict[str, Any]]:
        record, outcome = self.handle(action, {"step": "prepare", **params})
        summary = (outcome.receipt or {}).get("action_summary") or {}
        return outcome, {
            "step": "confirm",
            "prepared_record": record.record_id,
            "summary_revision": summary.get("revision", ""),
        }


def _motion_settings(env: SimpleNamespace, **changes: Any) -> dict[str, Any]:
    settings = {
        "kind": "motion",
        "motion_asset": "walk",
        "motion_sha256": env.library.sha256,
        "driver_start": 0,
        "driver_frames": "49",
        **changes,
    }
    return {"settings": settings, "settings_version": 1}


def test_a_confirmed_motion_request_queues_one_take_once(
    env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    phone = _Phone(env, monkeypatch)

    prepared, confirm = phone.prepare("continue_clip", **_motion_settings(env))

    assert prepared.outcome == "applied", (prepared.reason, prepared.receipt)
    summary = prepared.receipt["action_summary"]
    assert summary["lines"][0].startswith('Motion-driven: follows the movement "Slow walk"')
    assert summary["warnings"] and phone.jobs() == []

    _record, first = phone.handle("continue_clip", confirm)
    assert first.outcome == "applied", (first.reason, first.receipt)
    _record, again = phone.handle("continue_clip", confirm)

    (job_id,) = first.receipt["job_ids"]
    assert again.receipt["job_ids"] == [job_id] and phone.jobs() == [job_id]
    stored = phone.repository.get_job_model(job_id)._normalized_record
    assert stored.provenance.metadata["phone_control"]["settings"]["kind"] == "motion"
    phone.ledger.close()


def test_a_movement_changed_after_the_summary_queues_nothing_and_says_why(
    env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    phone = _Phone(env, monkeypatch)
    _prepared, confirm = phone.prepare("continue_clip", **_motion_settings(env))
    env.library.path.write_bytes(b"other")

    _record, outcome = phone.handle("continue_clip", confirm)

    assert (outcome.outcome, outcome.receipt["detail"]) == ("refused", "source_changed")
    assert "Choose it again" in outcome.receipt["settings"]["hint"]
    assert phone.jobs() == [] and env.store.list_trees() == []
    phone.ledger.close()


def _finished_motion_take(env: SimpleNamespace) -> str:
    """A motion-driven take whose job has completed; returns its job id."""

    compiled = _compile(env, _ask(env, start=1.0, frames=49), "she turns")
    (job_id,) = compiled.build(_admit(env))
    env.repository.jobs[job_id].status = JobStatus.COMPLETED
    return job_id


def test_another_take_of_a_motion_take_keeps_its_movement_and_says_so(
    env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    take_job = _finished_motion_take(env)
    monkeypatch.setattr(
        "src.app.phone_control.storyboards.published_clip_job", lambda *_args: take_job
    )
    phone = _Phone(env, monkeypatch)

    prepared, confirm = phone.prepare("branch_take")

    assert prepared.outcome == "applied", (prepared.reason, prepared.receipt)
    lines = prepared.receipt["action_summary"]["lines"]
    assert 'Motion-driven: follows the movement "Slow walk" from 1 s, for 2.0 s.' in lines
    assert "The same kind, movement, start, length and strength settings as this take." in lines
    assert prepared.receipt["action_summary"]["warnings"]

    _record, first = phone.handle("branch_take", confirm)
    assert first.outcome == "applied", (first.reason, first.receipt)
    ((storyboard_id, _title, _updated),) = env.store.list_trees()
    original, branched = env.store.load(storyboard_id).takes
    assert branched.motion == original.motion
    assert dict(branched.motion.operator_controls) == dict(original.motion.operator_controls)
    phone.ledger.close()


def test_another_take_whose_movement_is_gone_says_so_and_queues_nothing(
    env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    take_job = _finished_motion_take(env)
    monkeypatch.setattr(
        "src.app.phone_control.storyboards.published_clip_job", lambda *_args: take_job
    )
    phone = _Phone(env, monkeypatch)
    env.library.path.unlink()

    outcome, _confirm = phone.prepare("branch_take")

    assert outcome.outcome == "refused"
    assert outcome.receipt["settings"]["hint"] == continue_motion.NOT_AGAIN[:200]
    assert phone.jobs() == []
    phone.ledger.close()


def test_a_motion_take_of_a_clip_with_helpers_says_they_are_left_out(
    env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = site_phone_continue.inspect_continuation
    record = ({"helper": "dr34ml4y-i2v-v2", "high": 0.9, "low": 0.6},)

    def with_helpers(service: Any, job_id: str) -> Any:
        return replace(real(service, job_id), helper_record=record)

    assert not any("helpers" in line for line in _compile(env, _ask(env)).lines)
    monkeypatch.setattr(site_phone_continue, "inspect_continuation", with_helpers)

    (line,) = [line for line in _compile(env, _ask(env)).lines if "helpers" in line]

    assert line.startswith("Not carried: helpers ")
    assert line.endswith(continue_motion.NO_HELPERS)
