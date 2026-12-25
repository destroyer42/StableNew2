"""PHONE-CONTROL P8 at the gateway: the ``queue`` section and the ``queue_op`` answer, within the contract."""

from __future__ import annotations

import pytest

from tests.review_gateway_service.test_catalog_sections import put, section

JOB = {"job": "0f" * 16, "label": "Pack “Forest” · row 1", "detail": "txt2img", "phone": False}


def body(**changes) -> dict:
    return {
        "paused": False,
        "held": "",
        "running": {**JOB, "stopping": True, "started_at": "2026-11-28T10:00:00.000Z"},
        "queued": [{**JOB, "priority": "high"}],
        "queued_total": 2000,
        "finished": [{**JOB, "status": "failed", "at": "2026-11-28T09:00:00.000Z"}],
        **changes,
    }


@pytest.fixture
def queue_rig(rig):
    rig.device = rig.pair(scopes=("review", "queue"))
    return rig


def test_the_queue_section_is_kept_and_shown_to_a_queueing_phone(queue_rig) -> None:
    sent = section(queue_rig, "queue", body(), truncated=True)

    assert put(queue_rig, sent).status_code == 200

    shown = queue_rig.phone.get("/api/catalog/queue").json()
    assert shown["body"] == sent["body"] and shown["truncated"] is True
    assert put(queue_rig, section(queue_rig, "queue", body(running=None))).status_code == 200


def test_the_pcs_chip_times_and_moves_are_kept_for_the_phone(queue_rig) -> None:
    ordered = body(
        moves=True,
        chip={"state": "Running", "left": "2000 left · about 1 d 3 h (rough)"},
        queued=[{**JOB, "priority": "normal", "time": "time unknown"}],
    )

    assert put(queue_rig, section(queue_rig, "queue", ordered)).status_code == 200
    assert queue_rig.phone.get("/api/catalog/queue").json()["body"] == ordered


def test_who_paused_the_queue_and_since_when_is_kept_for_the_phone(queue_rig) -> None:
    paused = body(paused=True, pause_note={"by": "gpu-night", "since": "2026-11-28T08:00:00.000Z"})

    assert put(queue_rig, section(queue_rig, "queue", paused)).status_code == 200
    assert queue_rig.phone.get("/api/catalog/queue").json()["body"] == paused


@pytest.mark.parametrize(
    "change",
    [
        {"pause_note": {"by": "gpu-night"}},
        {"pause_note": {"by": "", "since": "2026-11-28T08:00:00.000Z"}},
        {"pause_note": {"by": "a/b", "since": "2026-11-28T08:00:00.000Z"}},
        {"pause_note": {"by": "x", "since": "2026-11-28T08:00:00.000Z", "why": "test"}},
        {"queued": [{**JOB, "priority": "high"}] * 51},
        {"finished": [{**JOB, "status": "failed", "at": "2026-11-28T09:00:00Z"}] * 21},
        {"queued": [{**JOB, "priority": "high", "label": "C:\\packs\\forest"}]},
        {"queued": [{**JOB, "priority": "high", "detail": "a/b"}]},
        {"queued": [{**JOB, "priority": "high", "prompt": "words"}]},
        {"queued": [{**JOB, "priority": "high", "job": "../x"}]},
        {"running": {**JOB}},
        {"held": "because"},
        {"order": []},
        {"moves": "yes"},
        {"chip": {"state": "Running"}},
        {"queued": [{**JOB, "priority": "high", "time": ""}]},
    ],
)
def test_a_queue_section_outside_the_contract_is_refused(queue_rig, change) -> None:
    response = put(queue_rig, section(queue_rig, "queue", body(**change)))

    assert response.status_code == 422, response.text
    assert queue_rig.phone.get("/api/catalog/queue").status_code == 404


@pytest.mark.parametrize(
    "result, status", [({"ask": True}, 200), ({"ask": "yes"}, 422), ({"go": 1}, 422)]
)
def test_a_queue_op_answer_may_say_to_ask_first_and_nothing_else(queue_rig, result, status) -> None:
    record = queue_rig.phone.post(
        "/api/controls",
        json={
            "control": "queue_op",
            "target": {"job": "0f" * 16},
            "params": {"step": "prepare", "op": "cancel"},
            "idempotency_key": "a" * 32,
        },
    ).json()

    response = queue_rig.sync.post(
        "/sync/v1/acknowledgements",
        json={
            "schema_version": "stablenew.review-gateway-sync.v1",
            "type": "acknowledgement",
            "record_id": record["record_id"],
            "outcome": "applied",
            "acknowledged_at": queue_rig.clock.stamp(),
            "receipt": {"result": {"queue_op": result}},
        },
    )

    assert response.status_code == status, response.text
