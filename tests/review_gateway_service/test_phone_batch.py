"""PHONE-BATCH PB-3a at the gateway: it checks the shape of ``params.batch`` and the settings section's ``batch`` member,
stores and returns them, and decides nothing."""

from __future__ import annotations

import hashlib
import json
import uuid

import pytest

from tests.review_gateway_service.conftest import SCHEMA_VERSION

BATCH = {"id": "3f2c0a52-7d0e-4a62-9d0c-5a1f6f0c9b11", "index": 1, "count": 3}


def queueing(rig) -> dict:
    item = rig.publish()
    rig.pair(scopes=("review", "queue"))
    return item


def post(rig, item, action, params):
    body = {**item, "action": action, "params": params, "idempotency_key": uuid.uuid4().hex}
    return rig.phone.post("/api/actions", json=body)


def put_settings(rig, body) -> object:
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return rig.sync.put(
        "/sync/v1/catalog-sections/settings",
        json={
            "schema_version": SCHEMA_VERSION,
            "type": "catalog_section",
            "name": "settings",
            "revision": hashlib.sha256(canonical.encode()).hexdigest(),
            "published_at": "2026-12-04T10:00:00.000Z",
            "truncated": False,
            "body": body,
        },
    )


def test_health_lists_the_feature(rig) -> None:
    features = rig.sync.get("/sync/v1/health").json()["features"]
    assert {"phone_batch", "batch_tweak", "batch_clips"} <= set(features)


@pytest.mark.parametrize("action", ["fix_face", "fix_hands", "fix_both"])
@pytest.mark.parametrize("step", ["prepare", "queue"])
def test_a_fix_names_its_batch_and_the_pc_reads_it_back(rig, action, step) -> None:
    item = queueing(rig)

    response = post(rig, item, action, {"step": step, "batch": BATCH})

    assert response.status_code == 200, response.text
    (record,) = rig.outbox()["records"]
    assert record["action_request"]["params"]["batch"] == BATCH


@pytest.mark.parametrize(
    "action, params",
    [
        ("fix_face", {"step": "prepare", "batch": {**BATCH, "index": 50, "count": 51}}),
        ("fix_face", {"step": "prepare", "batch": {**BATCH, "id": "not-a-uuid"}}),
        ("fix_face", {"step": "prepare", "batch": {**BATCH, "name": "x"}}),
        ("fix_face", {"step": "prepare", "batch": {"id": BATCH["id"], "index": 0}}),
        (
            "fix_face",
            {
                "step": "confirm",
                "prepared_record": "00000000-0000-4000-8000-000000000001",
                "summary_revision": "a" * 64,
                "batch": BATCH,
            },
        ),
    ],
)
def test_a_batch_outside_the_contract_never_reaches_the_pc(rig, action, params) -> None:
    item = queueing(rig)

    response = post(rig, item, action, params)

    assert response.status_code == 422, response.text
    assert rig.outbox()["records"] == []


def test_a_tweak_prompt_names_its_batch_and_its_word_edits_and_the_pc_reads_them_back(rig) -> None:
    """PB-3b: ``prompt_edit`` carries the same reference, with edits as plain settings (the PC applies them)."""

    item = queueing(rig)
    settings = {
        "replace_from": "blurry",
        "replace_to": "sharp",
        "add": "golden hour",
        "mode": "rework",
    }

    for step in ("prepare", "queue"):
        response = post(
            rig, item, "prompt_edit", {"step": step, "batch": BATCH, "settings": settings}
        )
        assert response.status_code == 200, response.text

    records = rig.outbox()["records"]
    assert [r["action_request"]["params"]["batch"] for r in records] == [BATCH, BATCH]
    assert all(r["action_request"]["params"]["settings"] == settings for r in records)


def test_the_settings_section_may_also_name_tweak_prompt(rig) -> None:
    queueing(rig)
    body = {"sets": [], "batch": {"max_items": 50, "actions": ["fix_face", "prompt_edit"]}}

    assert put_settings(rig, body).status_code == 200
    assert rig.phone.get("/api/catalog/settings").json()["body"]["batch"] == body["batch"]


def test_the_settings_section_may_say_which_fixes_take_a_batch(rig) -> None:
    queueing(rig)
    body = {"sets": [], "batch": {"max_items": 50, "actions": ["fix_face", "fix_hands"]}}

    assert put_settings(rig, body).status_code == 200
    assert rig.phone.get("/api/catalog/settings").json()["body"]["batch"] == body["batch"]
    for bad in (
        {"max_items": 51, "actions": ["fix_face"]},
        {"max_items": 50, "actions": ["more_like_this"]},
    ):
        assert put_settings(rig, {"sets": [], "batch": bad}).status_code == 422
