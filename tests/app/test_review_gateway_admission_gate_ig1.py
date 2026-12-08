"""IDLE-GPU-100 IG-1: a phone queue or confirm step holds the queue's phone-confirm gate; a prepare does not.

The step bodies are stubbed: this checks only the seam between ``GatewayActions`` and ``JobQueue.priority_admission``
on a real queue and repository. The steps themselves are covered by ``test_review_gateway_actions``.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest

from src.app.review_gateway_actions import GatewayActions
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from tests.queue.test_idle_batch_eligibility_ig1 import batch_video


@pytest.fixture
def queue(tmp_path):
    repository = JobRepository(tmp_path / "queue.db")
    yield JobQueue(repository=repository)
    repository.close()


def actions_on(queue: JobQueue, seen: list[tuple[str, int, Any]]) -> GatewayActions:
    actions = GatewayActions(
        Mock(), Mock(), Mock(), owner_of=str, admission_gate=queue.priority_admission
    )

    def step(name: str, *_args: Any) -> str:
        seen.append(
            (name, queue.dispatch_summary()["deferred_low"], queue.priority_admission_info())
        )
        return name

    actions._prepare = lambda *args: step("prepare", *args)  # type: ignore[method-assign]
    actions._queue = lambda *args: step("queue", *args)  # type: ignore[method-assign]
    actions._confirm = lambda *args: step("confirm", *args)  # type: ignore[method-assign]
    return actions


@pytest.mark.parametrize(
    ("step", "gated"), [("prepare", False), ("queue", True), ("confirm", True)]
)
def test_only_steps_that_admit_hold_the_gate(queue, step, gated):
    queue.submit(batch_video("l1", "b1"))
    seen: list[tuple[str, int, Any]] = []
    actions = actions_on(queue, seen)

    assert actions._step(SimpleNamespace(record_id="rec-1"), Mock(), step, "", "") == step

    [(name, deferred, live)] = seen
    assert name == step
    assert deferred == (1 if gated else 0)
    assert list(live) == (["rec-1"] if gated else [])
    assert queue.priority_admission_info() == {}  # ended with the step


def test_the_gate_ends_when_a_confirm_fails(queue):
    seen: list[tuple[str, int, Any]] = []
    actions = actions_on(queue, seen)
    actions._confirm = lambda *_args: (_ for _ in ()).throw(RuntimeError("compile failed"))  # type: ignore[method-assign]

    with pytest.raises(RuntimeError):
        actions._step(SimpleNamespace(record_id="rec-2"), Mock(), "confirm", "", "")
    assert queue.priority_admission_info() == {}


def test_the_default_gate_gates_nothing():
    actions = GatewayActions(Mock(), Mock(), Mock(), owner_of=str)
    actions._confirm = lambda *_args: "confirm"  # type: ignore[method-assign]
    assert actions._step(SimpleNamespace(record_id="rec-3"), Mock(), "confirm", "", "") == "confirm"
