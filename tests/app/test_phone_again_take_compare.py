# ruff: noqa: F811 (the imported ``take`` fixture is used as a test argument)
"""PHONE-AGAIN-TAKES-2: a remade take is shown beside the take it remakes, and the owner's choice (keep the original,
the new take, both or neither) lands on the two takes' marks.

Real protocol, action service, ledger, record applier and Storyboard service (the ``test_phone_storyboards``
environment). No GPU, Comfy, FFmpeg or network. Lookups are by ``hook()`` only where a page is involved (none here).
"""

from __future__ import annotations

import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.app.phone_control.plan import CompiledAction
from src.app.review_gateway_apply import RecordApplier
from src.controller.take_again import TakeAgainRefused, mark_for_choice, mark_take, take_of_job
from src.video.sequence_ledger import sha256_of
from tests.app.test_phone_again_take_remake import _again, take  # noqa: F401
from tests.app.test_phone_storyboards import _record

ORIGINAL_ID = "a" * 32
REMAKE_ID = "c" * 32
DEVICE = "phone-device-01"


def _remake(env: Any, phone: Any) -> str:
    """Confirm an Again on the take; returns the new take's job id."""

    prepared, confirm = _again(phone, env.clip, {"prompt": "a calm harbour"})
    assert prepared.outcome == "applied", (prepared.reason, prepared.receipt)
    done = phone.actions.handle(_record("rerun_clip", confirm, sha256_of(env.clip)), env.clip)
    assert done.outcome == "applied", (done.reason, done.receipt)
    (job_id,) = done.receipt["job_ids"]
    return str(job_id)


def test_a_confirmed_again_on_a_take_pairs_the_new_take_with_the_original(take: Any) -> None:
    env, phone = take

    job_id = _remake(env, phone)

    assert phone.ledger.rework_original(job_id) == (ORIGINAL_ID, sha256_of(env.clip))


def test_another_take_without_changes_is_not_paired(take: Any) -> None:
    env, phone = take

    _outcome, confirm = phone.ask("branch_take", env.clip)
    done = phone.confirm("branch_take", env.clip, confirm)

    assert done.outcome == "applied", (done.reason, done.receipt)
    assert not phone.ledger.has_rework()


def test_only_an_again_on_a_take_asks_to_be_paired() -> None:
    assert CompiledAction.__dataclass_fields__["pairs_original"].default is False


# ------------------------------------------------------------------------------------- the owner's four choices

_CHOICES = {
    # choice: (original's decision, the remake's decision), mark of each
    "original": (("keep", "kept"), ("delete", "dropped")),
    "remake": (("delete", "dropped"), ("keep", "kept")),
    "both": (("keep", "kept"), ("keep", "kept")),
    "neither": (("delete", "dropped"), ("delete", "dropped")),
}


class _Owner:
    """A paired original and remake, published, and an applier that carries decisions into the story."""

    def __init__(self, env: Any, phone: Any, tmp_path: Path) -> None:
        self.env = env
        self.phone = phone
        original_job = _finished_job(env)
        self.remake_job = _remake(env, phone)
        self.remake_clip = tmp_path / "remade_take.mp4"
        self.remake_clip.write_bytes(b"the remade take")
        ledger = phone.ledger
        offer = str(uuid.uuid4())
        ledger.add_offer(offer, ("review",), "Pixel", "2099-01-01T00:00:00Z", "{}")
        assert ledger.bind_device(DEVICE, offer, "Pixel", "2026-12-21T10:00:00Z")
        for library_id, path in ((ORIGINAL_ID, env.clip), (REMAKE_ID, self.remake_clip)):
            ledger.mark_published(
                library_id,
                "1",
                path.relative_to(tmp_path).as_posix(),
                sha256_of(path),
                "video",
                "published",
                "2026-12-21T10:00:00Z",
            )
        ledger.remember_result(REMAKE_ID, ORIGINAL_ID, sha256_of(env.clip))
        jobs = {env.clip: original_job, self.remake_clip: self.remake_job}
        self.applier = RecordApplier(
            ledger,
            tmp_path,
            tmp_path / "records.jsonl",
            active_inputs=set,
            take_marker=lambda path: (
                (lambda mark, job=jobs[path]: mark_take(env.service, job, mark))
                if take_of_job(env.service, jobs[path]) is not None
                else None
            ),
        )

    def decide(self, library_id: str, path: Path, verdict: str) -> None:
        raw = {
            "record_id": str(uuid.uuid4()),
            "idempotency_key": uuid.uuid4().hex,
            "device_id": DEVICE,
            "created_at": "2026-12-21T12:00:00Z",
            "kind": "decision",
            "target": {"library_id": library_id, "sha256": sha256_of(path)},
            "decision": {"verdict": verdict, "favorite": False},
        }
        result = self.applier.handle(raw)
        assert result is not None and result.outcome == "applied", result

    def marks(self) -> dict[str, str]:
        ((storyboard_id, _t, _u),) = self.env.store.list_trees()
        return {take.take_id: take.mark for take in self.env.store.load(storyboard_id).takes}


def test_until_the_owner_chooses_both_takes_are_unmarked(take: Any, tmp_path: Path) -> None:
    env, phone = take
    _remake(env, phone)

    ((storyboard_id, _t, _u),) = env.store.list_trees()
    assert {take_.mark for take_ in env.store.load(storyboard_id).takes} == {"none"}


@pytest.mark.parametrize("choice", sorted(_CHOICES))
def test_each_choice_lands_on_the_two_takes_marks(take: Any, tmp_path: Path, choice: str) -> None:
    env, phone = take
    owner = _Owner(env, phone, tmp_path)
    (original_verdict, original_mark), (remake_verdict, remake_mark) = _CHOICES[choice]

    owner.decide(ORIGINAL_ID, env.clip, original_verdict)
    owner.decide(REMAKE_ID, owner.remake_clip, remake_verdict)

    ((storyboard_id, _t, _u),) = env.store.list_trees()
    first, second = env.store.load(storyboard_id).takes
    assert (first.mark, second.mark) == (original_mark, remake_mark)
    assert mark_for_choice(choice) == (original_mark, remake_mark)


def test_a_clip_that_is_not_paired_is_decided_without_touching_the_story(
    take: Any, tmp_path: Path
) -> None:
    env, phone = take
    owner = _Owner(env, phone, tmp_path)
    lone = tmp_path / "lone.mp4"
    lone.write_bytes(b"a single clip")
    phone.ledger.mark_published(
        "d" * 32,
        "1",
        "lone.mp4",
        sha256_of(lone),
        "video",
        "published",
        "2026-12-21T10:00:00Z",
    )
    owner.applier._take_marker = lambda _path: pytest.fail("a lone clip has no take")  # type: ignore[assignment]

    owner.decide("d" * 32, lone, "delete")

    assert set(owner.marks().values()) == {"none"}


def test_a_choice_that_is_none_of_the_four_is_refused() -> None:
    with pytest.raises(TakeAgainRefused):
        mark_for_choice("maybe")


def _finished_job(env: Any) -> str:
    ((storyboard_id, _t, _u),) = env.store.list_trees()
    (original,) = env.store.load(storyboard_id).takes
    return str(original.attempts[-1])


def test_a_published_remade_clip_names_the_take_it_remakes(
    take: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    from src.app import review_gateway_publish as publish

    env, phone = take
    job_id = _remake(env, phone)
    ledger = phone.ledger
    ledger.mark_published(
        ORIGINAL_ID,
        "1",
        env.clip.relative_to(tmp_path).as_posix(),
        sha256_of(env.clip),
        "video",
        "published",
        "2026-12-21T10:00:00Z",
    )
    publisher = object.__new__(publish.GatewayPublisher)
    publisher._ledger = ledger  # type: ignore[attr-defined]
    monkeypatch.setattr(publish, "clip_source_job", lambda _path: job_id)

    parent = publisher._parent(REMAKE_ID, SimpleNamespace(kind="video"), tmp_path / "x.mp4")  # type: ignore[attr-defined]

    assert parent == (ORIGINAL_ID, sha256_of(env.clip))
    assert ledger.rework_original_of(REMAKE_ID) == (ORIGINAL_ID, sha256_of(env.clip))
