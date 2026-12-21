"""VIDEO-LORA-LTX25-PHONE at the gateway: it takes the PC's LTX LoRA catalog and the choice, carries the choice to the PC
and the PC's reason back, and decides nothing. An older engines section (without the members) still goes through."""

from __future__ import annotations

import copy
import uuid

import pytest

from tests.review_gateway_service.test_clip_helpers import CATALOG, ENGINE, put_engines, queueing

LTX = {
    "slots": 1,
    "minimum": 0.1,
    "maximum": 2.0,
    "default": 1.0,
    "licence_note": "The LTX-2 licence bars sexually explicit content, and that covers clips made with a LoRA too.",
    "step": 0.1,
    "loras": ["style/look.safetensors"],
    "not_listed": 1,
    "workflows": ["ltx25_distilled_i2v_v1 1.3.0"],
}
BODY = {"engines": [{**ENGINE, "ltx_lora": True}], "helper_loras": CATALOG, "ltx_lora": LTX}


def test_health_lists_the_feature(rig) -> None:
    assert "clip_ltx_lora" in rig.sync.get("/sync/v1/health").json()["features"]


def test_the_catalog_reaches_a_queueing_phone(rig) -> None:
    queueing(rig)

    assert put_engines(rig, BODY).status_code == 200

    served = rig.phone.get("/api/catalog/engines")
    assert served.status_code == 200, served.text
    assert served.json()["body"] == BODY


def test_an_older_pcs_section_without_the_members_is_still_taken(rig) -> None:
    body = {"engines": [ENGINE], "helper_loras": CATALOG}

    assert put_engines(rig, body).status_code == 200


@pytest.mark.parametrize(
    "change",
    [
        lambda body: body["ltx_lora"].pop("loras"),
        lambda body: body["ltx_lora"].update(path="models"),
        lambda body: body["ltx_lora"].update(loras=["a" * 301]),
        lambda body: body["ltx_lora"].update(default=9),
        lambda body: body["engines"][0].update(ltx_lora="yes"),
    ],
)
def test_a_catalog_outside_the_contract_is_refused(rig, change) -> None:
    body = copy.deepcopy(BODY)
    change(body)

    assert put_engines(rig, body).status_code == 422


def test_the_choice_travels_to_the_pc_and_its_reason_back(rig) -> None:
    item = queueing(rig)
    settings = {"ltx_lora": "style/look.safetensors", "ltx_lora_strength": 0.6}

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
    record_id = response.json()["record_id"]
    (record,) = rig.outbox()["records"]
    assert record["action_request"]["params"]["settings"] == settings
    why = "LoRA 'wan.safetensors' is not used."
    answer = rig.acknowledge(
        record_id,
        outcome="refused",
        reason_code="action_unavailable",
        receipt={
            "detail": "setting_invalid",
            "settings": {
                "action": "make_video",
                "settings_version": 1,
                "hint": why,
                "settings": [],
            },
        },
    )
    assert answer.status_code == 200, answer.text
    assert rig.phone.get(f"/api/actions/{record_id}").json()["receipt"]["settings"]["hint"] == why
