"""PHONE-HELPERS at the gateway: it takes the PC's helper catalog and a clip's slots, carries the choice to the PC and
the PC's reason back, and decides nothing."""

from __future__ import annotations

import copy
import hashlib
import json
import uuid
from typing import Any

import pytest

from tests.review_gateway_service.conftest import SCHEMA_VERSION

ENGINE = {
    "id": "wan22_i2v_a14b_4step_full_picture_v1",
    "label": "A14B full picture",
    "approved": True,
    "experimental": False,
    "needs_show_experimental": False,
    "recommended": True,
    "attest": None,
    "warnings": [],
    "length": {
        "min_s": 1.1,
        "max_s": 7.6,
        "default_s": 5.1,
        "default_frames": 81,
        "fps": 16,
        "presets_s": [2.1, 5.1],
        "presets_frames": [33, 81],
    },
    "supports": ["prompt"],
    "motion_presets": [],
}
CATALOG = {
    "slots": 2,
    "minimum": 0.2,
    "maximum": 1.0,
    "combined_maximum": 1.5,
    "step": 0.1,
    "helpers": [{"id": "helper-a", "label": "Helper A", "default": 0.6, "halves": ["high", "low"]}],
    "workflows": ["wan22_i2v_a14b_4step_full_picture_v1 1.1.0"],
}
BODY = {"engines": [{**ENGINE, "helpers": True}], "helper_loras": CATALOG}
SLOTS = [{"id": "helper-a", "high": 0.6, "low": 0}]


def put_engines(rig, body: dict[str, Any]):
    section = {
        "schema_version": SCHEMA_VERSION,
        "type": "catalog_section",
        "name": "engines",
        "revision": hashlib.sha256(json.dumps(body).encode()).hexdigest(),
        "published_at": rig.clock.stamp(),
        "truncated": False,
        "body": body,
    }
    return rig.sync.put("/sync/v1/catalog-sections/engines", json=section)


def queueing(rig, **options) -> dict:
    item = rig.publish(**options)
    rig.pair(scopes=("review", "queue"))
    return item


def test_health_lists_the_feature(rig) -> None:
    assert "clip_helpers" in rig.sync.get("/sync/v1/health").json()["features"]


def test_the_catalog_reaches_a_queueing_phone(rig) -> None:
    queueing(rig)

    assert put_engines(rig, BODY).status_code == 200

    served = rig.phone.get("/api/catalog/engines")
    assert served.status_code == 200, served.text
    assert served.json()["body"] == BODY


def test_an_older_pcs_section_is_still_taken(rig) -> None:
    assert put_engines(rig, {"engines": [ENGINE]}).status_code == 200


@pytest.mark.parametrize(
    "change",
    [
        lambda body: body["helper_loras"].pop("maximum"),
        lambda body: body["helper_loras"].update(path="models"),
        lambda body: body["helper_loras"]["helpers"][0].update(label="models\\x"),
        lambda body: body["helper_loras"]["helpers"][0].update(default=3),
        lambda body: body["engines"][0].update(helpers="yes"),
    ],
)
def test_a_catalog_outside_the_contract_is_refused(rig, change) -> None:
    body = copy.deepcopy(BODY)
    change(body)

    assert put_engines(rig, body).status_code == 422


def test_a_clips_slots_are_kept_and_served_with_the_item(rig) -> None:
    manifest, blobs = rig.manifest("clip", kind="video")
    manifest["info"] = {"helpers": SLOTS}
    for digest in rig.sync.post("/sync/v1/items", json=manifest).json()["missing"]:
        rig.sync.put(f"/sync/v1/media/{digest}", content=blobs[digest])
    assert rig.sync.post("/sync/v1/items", json=manifest).json()["status"] == "ready"
    item = manifest["item"]
    rig.pair(scopes=("review", "queue"))

    run = rig.phone.get("/api/runs/all").json()["items"]

    [served] = [entry for entry in run if entry["library_id"] == item["library_id"]]
    assert served["info"]["helpers"] == SLOTS


def test_slots_outside_the_contract_are_refused(rig) -> None:
    manifest, _blobs = rig.manifest("bad", kind="video")
    manifest["info"] = {"helpers": [{"id": "C:\\x", "high": 0.5, "low": 0.5}]}

    assert rig.sync.post("/sync/v1/items", json=manifest).status_code == 422


def test_the_choice_travels_to_the_pc_and_its_reason_back(rig) -> None:
    item = queueing(rig, kind="video")
    settings = {"helper_1": "helper-a", "helper_1_high": 0.7, "helper_1_low": 0}

    response = rig.phone.post(
        "/api/actions",
        json={
            **item,
            "action": "rerun_clip",
            "params": {"step": "prepare", "settings": settings},
            "idempotency_key": uuid.uuid4().hex,
        },
    )

    assert response.status_code == 200, response.text
    record_id = response.json()["record_id"]
    (record,) = rig.outbox()["records"]
    assert record["action_request"]["params"]["settings"] == settings
    why = "Helper A is chosen twice."
    answer = rig.acknowledge(
        record_id,
        outcome="refused",
        reason_code="action_unavailable",
        receipt={
            "detail": "setting_invalid",
            "settings": {
                "action": "rerun_clip",
                "settings_version": 1,
                "hint": why,
                "settings": [],
            },
        },
    )
    assert answer.status_code == 200, answer.text
    assert rig.phone.get(f"/api/actions/{record_id}").json()["receipt"]["settings"]["hint"] == why


# -- VARY-HELPERS ----------------------------------------------------------------------------------------------------


def test_a_pc_that_can_vary_helpers_says_so_in_its_section(rig) -> None:
    body = copy.deepcopy(BODY)
    body["engines"][0]["supports"] = [*body["engines"][0]["supports"], "vary_helpers"]
    queueing(rig)

    assert put_engines(rig, body).status_code == 200
    assert (
        "vary_helpers"
        in rig.phone.get("/api/catalog/engines").json()["body"]["engines"][0]["supports"]
    )


@pytest.mark.parametrize(
    "variants",
    [
        {"key": "helper_1", "values": ["none", "helper-a"]},
        {"key": "helper_2_strength", "values": ["0.9/0.6", "0/0.5"]},
    ],
)
def test_helper_variants_travel_to_the_pc(rig, variants) -> None:
    item = queueing(rig, kind="video")

    response = rig.phone.post(
        "/api/actions",
        json={
            **item,
            "action": "rerun_clip",
            "params": {"step": "prepare", "variants": variants},
            "idempotency_key": uuid.uuid4().hex,
        },
    )

    assert response.status_code == 200, response.text
    (record,) = rig.outbox()["records"]
    assert record["action_request"]["params"]["variants"] == variants
