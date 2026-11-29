"""REVIEW-LANES at the gateway (LANES-A): it checks the shape of the new members, sections and control and nothing
else. What an id means is the PC's business."""

from __future__ import annotations

import hashlib
import uuid

import pytest

from tests.review_gateway_service.conftest import SCHEMA_VERSION
from tests.review_gateway_service.test_catalog_sections import put, section
from tests.review_gateway_service.test_control_requests import control

GROUP = "0123456789abcdef"
LISTS = {
    "version": 1,
    "reasons": [
        {
            "id": "hands",
            "label": "Hands",
            "verdict": "delete",
            "media": ["image"],
            "order": 20,
            "rescue": {"lane": "rework", "action": "fix_hands"},
        }
    ],
    "lanes": [
        {
            "id": "rework",
            "label": "Rework",
            "media": ["image"],
            "actions": ["fix_hands", "desk"],
            "upload": "on_leave",
            "order": 10,
        }
    ],
    "default_lane": {"image": "gallery", "clip": "gallery"},
    "albums": [{"id": GROUP, "label": "Portraits"}],
    "rate_criteria": [{"id": "overall", "label": "Overall"}],
}


@pytest.fixture
def lanes_rig(rig):
    rig.item = rig.publish()
    rig.device = rig.pair(scopes=("review", "queue"))
    return rig


def decide(rig, verdict="keep", *, favorite=False, key=None, **members):
    return rig.phone.post(
        "/api/decisions",
        json={
            **rig.item,
            "verdict": verdict,
            "favorite": favorite,
            "idempotency_key": key or str(uuid.uuid4()),
            **members,
        },
    )


def test_health_lists_review_lanes(rig) -> None:
    assert "review_lanes" in rig.sync.get("/sync/v1/health").json()["features"]


def test_the_new_members_reach_the_pc_unchanged(lanes_rig) -> None:
    members = {
        "reasons": ["hands", "c_not_in_any_list"],
        "note": "extra finger",
        "lane": {"id": "gallery", "album": {"name": "Portraits 2026"}},
        "lists_revision": "f" * 64,
        "pair": {"group": GROUP, "role": "both"},
    }

    response = decide(lanes_rig, **members)

    assert response.status_code == 200, response.text
    [record] = lanes_rig.outbox()["records"]
    assert record["decision"] == {"verdict": "keep", "favorite": False, "tags": [], **members}


def test_a_decision_without_them_is_recorded_as_before(lanes_rig) -> None:
    assert decide(lanes_rig).status_code == 200

    [record] = lanes_rig.outbox()["records"]
    assert record["decision"] == {"verdict": "keep", "favorite": False, "tags": []}


def test_the_same_key_with_other_reasons_conflicts(lanes_rig) -> None:
    assert decide(lanes_rig, "delete", key="k" * 20, reasons=["hands"]).status_code == 200
    assert decide(lanes_rig, "delete", key="k" * 20, reasons=["hands"]).status_code == 200

    assert decide(lanes_rig, "delete", key="k" * 20, reasons=["face"]).status_code == 409


@pytest.mark.parametrize(
    "verdict, members",
    [
        ("delete", {"lane": {"id": "rework"}}),
        ("keep", {"pair": {"group": GROUP, "role": "superseded"}}),
        ("keep", {"reasons": ["Not An Id"]}),
        ("keep", {"reasons": ["hands", "hands"]}),
        ("keep", {"reasons": [f"c_{n}" for n in range(9)]}),
        ("keep", {"note": "x" * 201}),
        ("keep", {"note": None}),
        ("keep", {"lane": "rework"}),
        ("keep", {"lane": {"id": "rework", "action": "format_disk"}}),
        ("keep", {"lane": {"id": "gallery", "album": {"name": "..\\x"}}}),
        ("keep", {"lane": {"id": "gallery", "album": {"name": "a/b"}}}),
        ("keep", {"lane": {"id": "gallery", "album": {"name": "trailing\n"}}}),
        ("keep", {"lane": {"id": "gallery", "album": {"id": "x"}}}),
        ("keep", {"lane": {"id": "gallery", "album": {"id": GROUP, "name": "x"}}}),
        ("keep", {"lane": {"id": "gallery", "path": "x"}}),
        ("keep", {"lists_revision": "x"}),
        ("keep", {"pair": {"group": "x", "role": "both"}}),
        ("keep", {"path": "C:\\x"}),
    ],
)
def test_a_wrong_shape_never_reaches_the_pc(lanes_rig, verdict, members) -> None:
    response = decide(lanes_rig, verdict, **members)

    assert response.status_code == 422, response.text
    assert lanes_rig.outbox()["records"] == []


def test_a_superseded_delete_is_accepted(lanes_rig) -> None:
    response = decide(lanes_rig, "delete", pair={"group": GROUP, "role": "superseded"})

    assert response.status_code == 200, response.text


@pytest.mark.parametrize(
    "name, body",
    [
        ("review_lists", LISTS),
        (
            "lanes",
            {
                "lanes": [
                    {
                        "id": "rework",
                        "count": 1,
                        "waiting": 1,
                        "started": 0,
                        "done_7d": 0,
                        "pages": 2,
                        "items": [],
                    }
                ],
                "not_on_phone": {"rework": 2},
            },
        ),
        (
            "lanes/rework/2",
            {
                "lane": "rework",
                "page": 2,
                "items": [
                    {
                        "library_id": "a" * 32,
                        "sha256": "b" * 64,
                        "media": "image",
                        "state": "waiting",
                        "since": "2026-11-28T10:00:00.000Z",
                        "action": "fix_hands",
                        "reasons": ["hands"],
                    }
                ],
            },
        ),
    ],
)
def test_the_two_new_sections_are_stored_and_shown(lanes_rig, name, body) -> None:
    sent = section(lanes_rig, name, body, revision=hashlib.sha256(b"x").hexdigest())

    assert put(lanes_rig, sent).status_code == 200
    shown = lanes_rig.phone.get(f"/api/catalog/{name}").json()

    assert shown["body"] == body


@pytest.mark.parametrize(
    "name, body",
    [
        ("review_lists", {**LISTS, "path": "C:\\x"}),
        ("review_lists", {**LISTS, "albums": [{"id": GROUP, "label": "a\\b"}]}),
        ("lanes", {"lanes": [], "not_on_phone": {}, "path": "x"}),
        ("lanes", {"lanes": []}),
        ("lanes/rework/2", {"lane": "rework", "page": 1, "items": []}),
        ("lanes/Rework/2", {"lane": "rework", "page": 2, "items": []}),
    ],
)
def test_a_wrong_section_is_refused(lanes_rig, name, body) -> None:
    response = put(lanes_rig, section(lanes_rig, name, body))

    assert response.status_code in (404, 422), response.text
    assert lanes_rig.phone.get(f"/api/catalog/{name}").status_code == 404


def test_a_review_only_phone_still_reads_no_section(rig) -> None:
    assert put(rig, section(rig, "review_lists", LISTS)).status_code == 200
    rig.pair()

    assert rig.phone.get("/api/catalog/review_lists").status_code == 403


def test_a_lane_op_becomes_an_outbox_record(lanes_rig) -> None:
    target = {"lane": "rate", "items": [lanes_rig.item]}
    params = {"step": "queue", "op": "rate_sitting"}

    response = control(lanes_rig, "lane_op", target, params)

    assert response.status_code == 200, response.text
    [record] = lanes_rig.outbox()["records"]
    assert record["control_request"] == {"control": "lane_op", "target": target, "params": params}


@pytest.mark.parametrize(
    "target, params",
    [
        ({"lane": "rate", "items": []}, {"step": "prepare", "op": "rate_sitting"}),
        ({"lane": "rate"}, {"step": "prepare", "op": "rate_sitting"}),
        ({"lane": "rate", "items": [{"path": "x"}]}, {"step": "prepare", "op": "rate_sitting"}),
        (
            {"lane": "rate", "items": [{"library_id": "a" * 32, "sha256": "b" * 64}] * 51},
            {"step": "prepare", "op": "rate_sitting"},
        ),
        ({"pack": GROUP, "digest": "c" * 64}, {"step": "prepare", "op": "rate_sitting"}),
        (None, {"step": "prepare"}),
        (None, {"step": "prepare", "op": "delete_all"}),
        (None, {"step": "prepare", "op": "rate_sitting", "path": "x"}),
    ],
)
def test_a_malformed_lane_op_is_refused(lanes_rig, target, params) -> None:
    target = {"lane": "rate", "items": [lanes_rig.item]} if target is None else target

    response = control(lanes_rig, "lane_op", target, params)

    assert response.status_code == 422, response.text
    assert lanes_rig.outbox()["records"] == []


def test_an_immich_receipt_may_name_the_lane_album(rig) -> None:
    rig.gateway.contract.validate(
        "immich_receipt",
        {
            "schema_version": SCHEMA_VERSION,
            "type": "immich_receipt",
            "record_id": str(uuid.uuid4()),
            "item": {"library_id": "a" * 32, "sha256": "b" * 64},
            "status": "failed",
            "error_code": "immich_album_refused",
            "lane_album": "Portraits",
            "at": "2026-11-28T10:00:00Z",
        },
    )


def test_a_manifest_may_carry_a_stage_group(rig) -> None:
    manifest, _blobs = rig.manifest("two")
    manifest["stage_group"] = {
        "group": GROUP,
        "order": 2,
        "of": 2,
        "role": "final",
        "stage_path": "txt2img+adetailer",
    }

    assert rig.sync.post("/sync/v1/items", json=manifest).status_code == 200
    manifest["stage_group"]["of"] = 5
    assert rig.sync.post("/sync/v1/items", json=manifest).status_code == 422
