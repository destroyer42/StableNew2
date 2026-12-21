"""PHONE-AGAIN-TAKES: Again with changes on a Storyboard take remakes that one shot as one more take of the story.

Real protocol, action service, JobService and Storyboard service (the ``test_phone_storyboards`` environment). No GPU,
Comfy, FFmpeg or network. Lookups are by ``hook()`` only (wording guard).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from src.video.sequence_ledger import sha256_of
from tests.app.test_phone_storyboards import _env, _finished_take, _Phone, _record  # noqa: F401


def _again(phone: Any, path: Path, settings: dict[str, Any]) -> tuple[Any, dict[str, Any]]:
    params = {"step": "prepare", "settings": settings, "settings_version": 1}
    record = _record("rerun_clip", params, sha256_of(path))
    outcome = phone.actions.handle(record, path)
    summary = (outcome.receipt or {}).get("action_summary") or {}
    return outcome, {
        "step": "confirm",
        "prepared_record": record.record_id,
        "summary_revision": summary.get("revision", ""),
    }


@pytest.fixture
def take(tmp_path: Path, monkeypatch: Any):
    env = _env(tmp_path)
    job = _finished_take(env)
    monkeypatch.setattr("src.app.phone_control.clips.published_clip_job", lambda *_args: job)
    monkeypatch.setattr("src.app.phone_control.storyboards.published_clip_job", lambda *_args: job)
    phone = _Phone(env, tmp_path, monkeypatch)
    monkeypatch.setattr(
        "src.app.phone_control.clips.phone_storyboard_service",
        lambda _repository, _root, job_service, new_id=None: env.make(job_service, new_id),
    )
    yield env, phone
    phone.ledger.close()


def test_again_on_a_take_remakes_that_shot_as_a_new_take(take: Any) -> None:
    env, phone = take
    ((storyboard_id, _t, _u),) = env.store.list_trees()
    (original,) = env.store.load(storyboard_id).takes

    prepared, confirm = _again(
        phone, env.clip, {"prompt": "a calm harbour", "motion": "she sits down"}
    )

    assert prepared.outcome == "applied", (prepared.reason, prepared.receipt)
    done = phone.actions.handle(_record("rerun_clip", confirm, sha256_of(env.clip)), env.clip)
    assert done.outcome == "applied", (done.reason, done.receipt)
    (job_id,) = done.receipt["job_ids"]
    takes = env.store.load(storyboard_id).takes
    assert len(takes) == 2 and takes[0] == original
    branched = takes[1]
    assert branched.attempts == (job_id,)
    assert (branched.parent_id, branched.handoff_index) == (
        original.parent_id,
        original.handoff_index,
    )
    assert "a calm harbour" in branched.prompt and "she sits down" in branched.prompt


def test_again_on_a_take_keeps_its_own_words_when_nothing_is_changed(take: Any) -> None:
    env, phone = take
    ((storyboard_id, _t, _u),) = env.store.list_trees()
    (original,) = env.store.load(storyboard_id).takes

    prepared, confirm = _again(phone, env.clip, {"seed": 7})
    assert prepared.outcome == "applied", (prepared.reason, prepared.receipt)
    done = phone.actions.handle(_record("rerun_clip", confirm, sha256_of(env.clip)), env.clip)

    assert done.outcome == "applied", (done.reason, done.receipt)
    branched = env.store.load(storyboard_id).takes[1]
    assert branched.prompt == original.prompt and branched.seed_intent == "7"


def test_again_on_a_take_says_what_a_take_cannot_change(take: Any) -> None:
    env, phone = take

    prepared, _confirm = _again(phone, env.clip, {"preset": "slow_push"})

    assert prepared.outcome == "refused"
    assert "single clips" in prepared.receipt["settings"]["hint"]
    assert len(env.desktop.njrs) == 1
