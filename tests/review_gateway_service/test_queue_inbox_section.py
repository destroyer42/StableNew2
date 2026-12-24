"""IG-5 at the gateway: the ``queue`` section's idle-GPU ``batches``, within the contract."""
# ruff: noqa: F811 (imported fixtures are used as arguments)

from __future__ import annotations

import pytest

from tests.review_gateway_service.test_catalog_sections import put, section
from tests.review_gateway_service.test_queue_section import body, queue_rig  # noqa: F401

BATCH = {
    "id": "lim-video-2026-12-08",
    "label": "LIM-VIDEO re-run",
    "reason": "limit test, Animate 1.3.0 at 121 frames",
    "state": "deferred",
    "detail": "a higher priority job is waiting",
    "held": False,
    "can_hold": True,
    "can_resume": False,
    "intents": 2,
    "counts": {
        "waiting": 5,
        "running": 0,
        "done": 1,
        "failed": 0,
        "cancelled": 0,
        "not_admitted": 0,
    },
}


def test_the_batches_of_the_inbox_are_kept_and_shown(queue_rig) -> None:
    sent = section(queue_rig, "queue", body(batches=[BATCH], hold_all_batches=False))

    assert put(queue_rig, sent).status_code == 200

    shown = queue_rig.phone.get("/api/catalog/queue").json()["body"]
    assert shown["batches"] == [BATCH] and shown["hold_all_batches"] is False
    assert put(queue_rig, section(queue_rig, "queue", body(batches=[]))).status_code == 200


@pytest.mark.parametrize(
    "change",
    [
        {"label": "C:\\packs\\forest"},
        {"reason": "see a/b"},
        {"id": "Has Space"},
        {"state": "exploding"},
        {"prompt": "words"},
        {"intents": -1},
        {"counts": {"waiting": 1}},
        {"can_hold": "yes"},
    ],
)
def test_a_batch_outside_the_contract_is_refused(queue_rig, change) -> None:
    response = put(queue_rig, section(queue_rig, "queue", body(batches=[{**BATCH, **change}])))

    assert response.status_code == 422, response.text


def test_more_than_twenty_batches_are_refused(queue_rig) -> None:
    response = put(queue_rig, section(queue_rig, "queue", body(batches=[BATCH] * 21)))

    assert response.status_code == 422, response.text


def test_a_batch_may_say_it_can_be_approved_or_cancelled(queue_rig) -> None:
    offered = {**BATCH, "can_approve": True, "can_cancel": False}

    assert put(queue_rig, section(queue_rig, "queue", body(batches=[offered]))).status_code == 200
    assert queue_rig.phone.get("/api/catalog/queue").json()["body"]["batches"] == [offered]
