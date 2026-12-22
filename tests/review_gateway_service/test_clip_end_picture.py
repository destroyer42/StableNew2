"""PHONE-END-PICTURE at the gateway: it takes the PC's start and end image engines and carries the choice; it decides
nothing."""

from __future__ import annotations

import uuid

from tests.review_gateway_service.test_clip_helpers import ENGINE, put_engines, queueing

ENDING = {**ENGINE, "id": "wan22_i2v_a14b_flf_v1", "recommended": False}
BODY = {"engines": [ENGINE, {**ENDING, "supports": [*ENGINE["supports"], "end_picture"]}]}


def test_health_lists_the_feature(rig) -> None:
    assert "clip_end_picture" in rig.sync.get("/sync/v1/health").json()["features"]


def test_the_engines_reach_a_queueing_phone(rig) -> None:
    queueing(rig)

    assert put_engines(rig, BODY).status_code == 200
    assert rig.phone.get("/api/catalog/engines").json()["body"] == BODY


def test_the_choice_travels_to_the_pc(rig) -> None:
    item = queueing(rig)
    settings = {"workflow_id": ENDING["id"], "end_library_id": "b" * 32, "end_sha256": "c" * 64}

    response = rig.phone.post(
        "/api/actions",
        json={
            **item,
            "action": "make_video",
            "params": {"step": "prepare", "settings": settings},
            "idempotency_key": uuid.uuid4().hex,
        },
    )

    assert response.status_code == 200, response.text
    (record,) = rig.outbox()["records"]
    assert record["action_request"]["params"]["settings"] == settings
