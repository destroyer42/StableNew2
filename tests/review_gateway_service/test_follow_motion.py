"""PHONE-MOTION PM-3 at the gateway: the ``follow_motion`` item action (an image or a clip), its ``result.follow_motion``
and the ``follow_engine`` section. The gateway checks shapes and holds requests; it never prepares, lines up or queues."""

from __future__ import annotations

import uuid

import pytest

from tests.review_gateway_service.test_actions import prepare, summary
from tests.review_gateway_service.test_catalog_sections import put, section

ENGINE = {
    "id": "wan_animate2_drive_i2v_v1",
    "version": "1.3.0",
    "label": "Wan-Animate-2 Driving Video Motion (Experimental)",
    "experimental": True,
    "warnings": ["Experimental: not proven on this PC."],
    "length": {"min_s": 0.7, "max_s": 3.4, "default_s": 1.7, "fps": 24},
    "align_supported": True,
    "default_prompt": "the same subject, clothing and background as the reference image",
    "motion_presets": [{"id": "gesture", "version": 1, "label": "Gesture"}],
}
SETTINGS = {
    "motion_asset": "mlib_0123",
    "align": "fit",
    "duration_seconds": 2.0,
    "prompt": "a red coat",
}


@pytest.fixture
def queue_rig(rig):
    rig.image = rig.publish()
    rig.clip = rig.publish("clip", kind="video")
    rig.device = rig.pair(scopes=("review", "queue"))
    return rig


def ask(rig, item, step="prepare", **params):
    return rig.phone.post(
        "/api/actions",
        json={
            **item,
            "action": "follow_motion",
            "params": {"step": step, **params},
            "idempotency_key": uuid.uuid4().hex,
        },
    )


def test_a_picture_and_a_clip_can_both_be_followed(queue_rig) -> None:
    for item in (queue_rig.image, queue_rig.clip):
        response = prepare(queue_rig, item, "follow_motion", settings=SETTINGS, settings_version=1)
        assert response.status_code == 200, response.text

    records = queue_rig.outbox()["records"]
    assert [record["action_request"]["action"] for record in records] == ["follow_motion"] * 2
    assert records[1]["action_request"]["params"]["settings"] == SETTINGS


def test_variants_of_the_line_up_travel_as_they_were_sent(queue_rig) -> None:
    variants = {"key": "align", "values": ["fit", "none"]}

    response = ask(
        queue_rig,
        queue_rig.image,
        settings={"motion_asset": "mlib_0123"},
        settings_version=1,
        variants=variants,
    )

    assert response.status_code == 200, response.text
    [record] = queue_rig.outbox()["records"]
    assert record["action_request"]["params"]["variants"] == variants


def test_a_follow_may_wait_for_the_pc_unlike_a_continued_clip(queue_rig) -> None:
    for item in (queue_rig.image, queue_rig.clip):
        response = ask(queue_rig, item, "queue", settings=SETTINGS, settings_version=1)
        assert response.status_code == 200, response.text


def test_a_review_only_phone_cannot_follow(rig) -> None:
    image = rig.publish()
    rig.pair()

    assert ask(rig, image, settings=SETTINGS).status_code == 403


def test_a_refusal_with_a_closed_code_and_a_reason_is_shown(queue_rig) -> None:
    record_id = ask(queue_rig, queue_rig.image, settings=SETTINGS).json()["record_id"]
    queue_rig.outbox()
    result = {"follow_motion": {"code": "fit_failed", "why": "No person was found."}}

    answered = queue_rig.acknowledge(
        record_id,
        "refused",
        reason_code="action_unavailable",
        receipt={"detail": "operation_unsupported", "result": result},
    )

    assert answered.is_success, answered.text
    shown = queue_rig.phone.get(f"/api/actions/{record_id}").json()
    assert shown["receipt"]["result"] == result


@pytest.mark.parametrize(
    "result",
    [
        {"code": "your_own_words"},  # only the closed codes
        {"code": "fit_failed", "why": "C:\\Users\\someone\\clip.mp4"},  # no path of the PC
        {"code": "fit_failed", "why": "/home/someone/clip.mp4"},
        {"code": "fit_failed", "why": "x" * 301},
        {"code": "fit_failed", "path": "C:\\x"},
    ],
)
def test_a_result_that_is_not_the_closed_shape_is_refused(queue_rig, result) -> None:
    record_id = ask(queue_rig, queue_rig.image, settings=SETTINGS).json()["record_id"]
    queue_rig.outbox()

    answered = queue_rig.acknowledge(
        record_id,
        "refused",
        reason_code="action_unavailable",
        receipt={"result": {"follow_motion": result}},
    )

    assert answered.status_code == 422


def test_the_follow_engine_section_is_stored_and_shown(queue_rig) -> None:
    sent = section(queue_rig, "follow_engine", {"engine": ENGINE})
    assert queue_rig.phone.get("/api/catalog/follow_engine").status_code == 404

    assert put(queue_rig, sent).status_code == 200

    shown = queue_rig.phone.get("/api/catalog/follow_engine").json()
    shown.pop("received_at")
    assert shown == sent


def test_a_pc_with_no_engine_publishes_a_null_one(queue_rig) -> None:
    sent = section(queue_rig, "follow_engine", {"engine": None})

    assert put(queue_rig, sent).status_code == 200
    assert queue_rig.phone.get("/api/catalog/follow_engine").json()["body"] == {"engine": None}


@pytest.mark.parametrize(
    "engine",
    [
        {**ENGINE, "path": "C:\\models\\wan.safetensors"},
        {key: value for key, value in ENGINE.items() if key != "length"},
        {**ENGINE, "length": {**ENGINE["length"], "fps": 0}},
        {**ENGINE, "warnings": ["w"] * 7},
    ],
)
def test_an_engine_outside_the_contract_is_refused(queue_rig, engine) -> None:
    response = put(queue_rig, section(queue_rig, "follow_engine", {"engine": engine}))

    assert response.status_code == 422, response.text
    assert queue_rig.phone.get("/api/catalog/follow_engine").status_code == 404


def test_a_summary_for_a_follow_has_the_ordinary_shape(queue_rig) -> None:
    record_id = ask(queue_rig, queue_rig.image, settings=SETTINGS).json()["record_id"]
    queue_rig.outbox()

    answered = queue_rig.acknowledge(
        record_id,
        receipt={"action_summary": summary("follow_motion", title="Follow a movement")},
    )

    assert answered.is_success, answered.text
