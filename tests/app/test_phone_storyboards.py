"""PHONE-STORYBOARD: a Storyboard from a picture or a clip, and another take of a shot, asked from the phone.

The real protocol, action service, JobService and Storyboard service; job history and the video builder's inputs are the
storyboard fakes. No GPU, Comfy, FFmpeg or network.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock
from uuid import uuid4

import pytest

from src.app import review_gateway_protocol as protocol
from src.app.phone_control import motion_prompts
from src.app.phone_control.plan import ActionRefused, ControlContext
from src.app.phone_control.storyboards import storyboard_id_for
from src.app.review_gateway_store import SyncLedger
from src.app.runtime_stack import _gateway_actions
from src.controller.continue_clip import (
    ContinueRefused,
    branch_start_picture,
    branch_take,
    continue_clip,
    inspect_continuation,
)
from src.controller.job_service import JobService
from src.controller.storyboard_submission_service import StoryboardSubmissionService
from src.queue.job_model import JobStatus
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from src.video.motion_prompt_ideas import picture_of
from src.video.sequence_ledger import sha256_of
from src.video.sequence_plan import ROOT_PARENT
from src.video.storyboard_tree_store import StoryboardTreeStore
from tests.helpers.storyboard_380 import (
    REG,
    FakeRepository,
    builder,
    frames_out_job,
    source_image,
    unsmoothed_mp4,
)

_NAMES = ("storyboard_from_image", "storyboard_from_clip", "branch_take")


class _Submits:
    """The desktop's submit, for the takes a test makes before the phone asks."""

    def __init__(self, repository: FakeRepository) -> None:
        self.repository = repository
        self.njrs: list[Any] = []

    def submit_njrs(self, njrs: list[Any], policy: Any) -> list[str]:
        self.njrs.extend(njrs)
        return [self.repository.add(njr, status=JobStatus.QUEUED) for njr in njrs]


def _env(tmp_path: Path) -> SimpleNamespace:
    source, job_id, frames = frames_out_job(tmp_path, count=17)
    repository = FakeRepository(jobs=dict(source.jobs), files=dict(source.files))
    desktop = _Submits(repository)
    store = StoryboardTreeStore(tmp_path / "trees")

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

    return SimpleNamespace(
        make=make,
        service=make(),
        repository=repository,
        job_id=job_id,
        frames=frames,
        clip=unsmoothed_mp4(source, job_id),
        store=store,
        desktop=desktop,
    )


def _finished_take(env: SimpleNamespace) -> str:
    """A take of a Storyboard whose job has completed; returns its job id."""

    continue_clip(env.service, inspect_continuation(env.service, env.job_id), prompt="she waves")
    job_id = str(env.desktop.njrs[-1].job_id)
    env.repository.jobs[job_id].status = JobStatus.COMPLETED
    return job_id


# ------------------------------------------------------------------------------------------------- the service calls


def test_a_branched_take_is_a_sibling_from_the_same_frame(tmp_path: Path) -> None:
    env = _env(tmp_path)
    take_job = _finished_take(env)
    clip = inspect_continuation(env.service, take_job)
    ((storyboard_id, _title, _updated),) = env.store.list_trees()
    (first,) = env.store.load(storyboard_id).takes

    result = branch_take(env.service, clip, seed="99")

    tree = env.store.load(storyboard_id)
    assert len(env.store.list_trees()) == 1 and len(tree.takes) == 2
    (second,) = [take for take in tree.takes if take.take_id in result.take_ids]
    assert (second.parent_id, second.handoff_index) == (first.parent_id, first.handoff_index)
    assert second.prompt == first.prompt
    stage = dict(env.desktop.njrs[-1].stage_chain[0].extra)
    assert stage["seed"] == 99
    assert sha256_of(Path(env.desktop.njrs[-1].input_image_paths[0])) == sha256_of(
        Path(env.desktop.njrs[0].input_image_paths[0])
    )


def test_new_words_replace_the_takes_motion_words(tmp_path: Path) -> None:
    env = _env(tmp_path)
    clip = inspect_continuation(env.service, _finished_take(env))

    branch_take(env.service, clip, motion_phrase="she sits down")

    assert "she sits down" in dict(env.desktop.njrs[-1].stage_chain[0].extra)["prompt"]


def test_a_clip_that_is_not_a_take_is_not_branched(tmp_path: Path) -> None:
    env = _env(tmp_path)

    with pytest.raises(ContinueRefused, match="Only a take"):
        branch_take(env.service, inspect_continuation(env.service, env.job_id))

    continue_clip(env.service, inspect_continuation(env.service, env.job_id), prompt="again")
    # The root clip of that Storyboard is still not a take.
    again = inspect_continuation(env.service, env.job_id)
    assert again.parent_id == ROOT_PARENT
    with pytest.raises(ContinueRefused, match="Only a take"):
        branch_take(env.service, again)
    assert len(env.desktop.njrs) == 1


# ------------------------------------------------------------------------------------------------------ the protocol


def _record(action: str, params: dict[str, Any], digest: str) -> Any:
    return protocol.parse_record(
        {
            "record_id": str(uuid4()),
            "idempotency_key": uuid4().hex,
            "device_id": "phone-device-01",
            "created_at": "2026-12-07T12:00:00Z",
            "target": {"library_id": "a" * 32, "sha256": digest},
            "kind": "action_request",
            "action_request": {"action": action, "params": params},
        }
    )


@pytest.mark.parametrize("action", _NAMES)
def test_the_protocol_takes_words_in_two_steps_only(action: str) -> None:
    assert action in protocol.STORYBOARD_ACTIONS <= protocol.PHONE_ACTIONS

    parsed = _record(action, {"step": "prepare", "text": "the harbour"}, "b" * 64)

    assert (parsed.action_request.action, parsed.action_request.text) == (action, "the harbour")
    with pytest.raises(protocol.ProtocolError):
        _record(action, {"step": "queue"}, "b" * 64)


# ---------------------------------------------------------------------------------------- prepare, confirm, receipts


class _Phone:
    """The composed desktop path: a real JobService behind the gateway's actions."""

    def __init__(self, env: SimpleNamespace, tmp_path: Path, monkeypatch: Any) -> None:
        self.repository = JobRepository(tmp_path / "jobs.sqlite3")
        runner = Mock(is_running=lambda: True)
        runner.run_njr.side_effect = AssertionError("a phone job reached the runner directly")
        jobs = JobService(JobQueue(repository=self.repository), runner=runner)
        monkeypatch.setattr(
            "src.app.phone_control.storyboards.phone_storyboard_service",
            lambda _repository, _root, job_service, new_id=None: env.make(job_service, new_id),
        )
        self.ledger = SyncLedger(tmp_path / "ledger.sqlite3")
        app = SimpleNamespace(job_service=jobs, extract_reprocess_baseline=lambda _path: {})
        self.actions = _gateway_actions(app, self.ledger, tmp_path, tmp_path / "learning.jsonl")

    def jobs(self) -> list[str]:
        return [entry.job_id for entry in self.repository.list_recent_jobs(limit=10)]

    def ask(self, action: str, path: Path, text: str = "") -> tuple[Any, dict[str, Any]]:
        """Prepare; the outcome, and what confirming it would send."""

        params: dict[str, Any] = {"step": "prepare", **({"text": text} if text else {})}
        record = _record(action, params, sha256_of(path))
        outcome = self.actions.handle(record, path)
        summary = (outcome.receipt or {}).get("action_summary") or {}
        confirm = {
            "step": "confirm",
            "prepared_record": record.record_id,
            "summary_revision": summary.get("revision", ""),
        }
        return outcome, confirm

    def confirm(self, action: str, path: Path, confirm: dict[str, Any]) -> Any:
        return self.actions.handle(_record(action, confirm, sha256_of(path)), path)


@pytest.mark.parametrize(
    ("action", "words", "title", "kind"),
    [
        ("storyboard_from_image", "The harbour at dusk", "The harbour at dusk", "image"),
        ("storyboard_from_image", "", "source", "image"),
        ("storyboard_from_clip", "", "the person waves", "clip"),
    ],
)
def test_a_confirmed_request_saves_one_storyboard_and_queues_nothing(
    tmp_path: Path, monkeypatch: Any, action: str, words: str, title: str, kind: str
) -> None:
    env = _env(tmp_path)
    phone = _Phone(env, tmp_path, monkeypatch)
    path = env.clip if kind == "clip" else source_image(tmp_path)

    prepared, confirm = phone.ask(action, path, words)

    assert prepared.outcome == "applied", (prepared.reason, prepared.receipt)
    summary = prepared.receipt["action_summary"]
    assert (summary["job_count"], summary["queue_position"]) == (0, "none")
    assert f"Title: {title}" in summary["lines"]
    assert env.store.list_trees() == []

    first = phone.confirm(action, path, confirm)
    assert first.outcome == "applied", (first.reason, first.receipt)
    phone.confirm(action, path, confirm)

    ((storyboard_id, saved, _updated),) = env.store.list_trees()
    assert first.receipt["result"] == {action: {"storyboard_id": storyboard_id, "title": title}}
    assert saved == title and phone.jobs() == []
    tree = env.store.load(storyboard_id)
    if kind == "clip":
        assert tree.root.job_id == env.job_id
    else:
        assert Path(tree.root.image_path) == path
    phone.ledger.close()


def test_the_storyboard_id_comes_from_the_confirming_receipt() -> None:
    assert storyboard_id_for("receipt-a") == storyboard_id_for("receipt-a")
    assert storyboard_id_for("receipt-a") != storyboard_id_for("receipt-b")
    assert len(storyboard_id_for("receipt-a")) == 32


def test_a_confirmed_branch_queues_one_take_once(tmp_path: Path, monkeypatch: Any) -> None:
    env = _env(tmp_path)
    take_job = _finished_take(env)
    monkeypatch.setattr(
        "src.app.phone_control.storyboards.published_clip_job", lambda *_args: take_job
    )
    phone = _Phone(env, tmp_path, monkeypatch)

    prepared, confirm = phone.ask("branch_take", env.clip, "she sits down")

    assert prepared.outcome == "applied", (prepared.reason, prepared.receipt)
    summary = prepared.receipt["action_summary"]
    assert (summary["title"], summary["job_count"], summary["queue_position"]) == (
        "Branch this take",
        1,
        "last",
    )
    ((storyboard_id, _title, _updated),) = env.store.list_trees()
    assert len(env.store.load(storyboard_id).takes) == 1 and phone.jobs() == []

    first = phone.confirm("branch_take", env.clip, confirm)
    assert first.outcome == "applied", (first.reason, first.receipt)
    again = phone.confirm("branch_take", env.clip, confirm)

    (job_id,) = first.receipt["job_ids"]
    assert (again.outcome, again.receipt["job_ids"]) == ("duplicate", [job_id])
    assert phone.jobs() == [job_id]
    original, branched = env.store.load(storyboard_id).takes
    assert branched.attempts == (job_id,)
    assert (branched.parent_id, branched.handoff_index) == (
        original.parent_id,
        original.handoff_index,
    )
    phone.ledger.close()


@pytest.mark.parametrize(
    ("action", "kind", "code"),
    [
        ("branch_take", "clip", "not_a_take"),
        ("branch_take", "image", "operation_unsupported"),
        ("storyboard_from_clip", "image", "operation_unsupported"),
        ("storyboard_from_image", "clip", "operation_unsupported"),
    ],
)
def test_what_cannot_be_done_says_why_and_saves_nothing(
    tmp_path: Path, monkeypatch: Any, action: str, kind: str, code: str
) -> None:
    env = _env(tmp_path)
    phone = _Phone(env, tmp_path, monkeypatch)
    path = env.clip if kind == "clip" else source_image(tmp_path)

    outcome, _confirm = phone.ask(action, path)

    assert (outcome.outcome, outcome.receipt["detail"]) == ("refused", code)
    assert env.store.list_trees() == [] and phone.jobs() == []
    phone.ledger.close()


def test_a_branch_takes_ideas_are_asked_about_by_its_start_frame(
    tmp_path: Path, monkeypatch: Any
) -> None:
    env = _env(tmp_path)
    take_job = _finished_take(env)
    start = Path(branch_start_picture(env.service, inspect_continuation(env.service, take_job)))
    # The frame the take itself was made from, not the take's last frame.
    assert sha256_of(start) == sha256_of(Path(env.desktop.njrs[0].input_image_paths[0]))
    monkeypatch.setattr(motion_prompts, "_clip_job", lambda context, path: take_job)
    monkeypatch.setattr(motion_prompts, "_clip_prompt", lambda context, job_id: "a quiet harbour")
    monkeypatch.setattr(motion_prompts, "clip_picture", lambda *_args: pytest.fail("last frame"))
    monkeypatch.setattr(
        "src.app.site_phone_continue.phone_storyboard_service", lambda *_args, **_more: env.service
    )
    context = ControlContext(repository=env.repository, output_root=tmp_path)

    request = motion_prompts.question(context, (env.clip, "0" * 64), "phone-abc", "branch_take")

    assert request.image_jpeg == picture_of(start)
    monkeypatch.setattr(motion_prompts, "_clip_job", lambda context, path: env.job_id)
    with pytest.raises(ActionRefused) as refused:
        motion_prompts.question(context, (env.clip, "0" * 64), "phone-abd", "branch_take")
    assert refused.value.detail == "not_a_take"
