"""PHONE-REWORK-KNOBS at the gateway: it checks the shape, stores and returns the settings, and decides nothing."""

from __future__ import annotations

import json
import uuid

import pytest

from tests.review_gateway_service.conftest import SCHEMA_VERSION
from tests.review_gateway_service.test_actions import prepare


def queueing(rig) -> dict:
    item = rig.publish()
    rig.pair(scopes=("review", "queue"))
    return item


def post(rig, item, action, params):
    body = {**item, "action": action, "params": params, "idempotency_key": uuid.uuid4().hex}
    return rig.phone.post("/api/actions", json=body)


def prepare_with(**settings):
    return {"step": "prepare", "settings": settings}


def test_health_lists_the_feature(rig) -> None:
    assert "rework_settings" in rig.sync.get("/sync/v1/health").json()["features"]


def test_settings_travel_to_the_pc_and_back_to_the_phone_unchanged(rig) -> None:
    item = queueing(rig)
    settings = {"denoise": 0.55, "seed": "random", "prompt_extra": "golden <b>hour</b>"}

    response = prepare(rig, item, "fix_face", key="k" * 20, settings=settings)

    assert response.status_code == 200, response.text
    record_id = response.json()["record_id"]
    (record,) = rig.outbox()["records"]
    assert record["action_request"]["params"]["settings"] == settings
    assert rig.phone.get(f"/api/actions/{record_id}").json()["settings"] == settings
    # The same key with other settings is a conflict, not a replacement.
    other = prepare(rig, item, "fix_face", key="k" * 20, settings={"denoise": 0.2})
    assert other.status_code == 409


@pytest.mark.parametrize(
    "action, params",
    [
        ("more_like_this", prepare_with(denoise=0.5)),
        ("make_video", prepare_with(denoise=0.5)),
        ("fix_face", {"step": "prepare", "settings": {"denoise": None}}),
        ("fix_face", {"step": "prepare", "settings": {"denoise": True}}),
        ("fix_face", {"step": "prepare", "settings": {"denoise": [0.5]}}),
        ("fix_face", {"step": "prepare", "settings": {"Not A Key": 1}}),
        ("fix_face", {"step": "prepare", "settings": {"prompt_extra": "x" * 1001}}),
        ("fix_face", {"step": "prepare", "settings": {f"k{n}": n for n in range(17)}}),
        (
            "fix_face",
            {
                "step": "confirm",
                "prepared_record": "00000000-0000-4000-8000-000000000001",
                "summary_revision": "a" * 64,
                "settings": {"denoise": 0.5},
            },
        ),
    ],
)
def test_misplaced_or_unbounded_settings_never_reach_the_pc(rig, action, params) -> None:
    item = queueing(rig)

    response = post(rig, item, action, params)

    assert response.status_code == 422, response.text
    assert rig.outbox()["records"] == []


@pytest.mark.parametrize("number", ["1e400", "-1e400", "1e19", "10000000000000000000", "NaN"])
def test_a_number_no_reply_could_carry_is_refused_and_the_outbox_stays_readable(
    rig, number
) -> None:
    """``1e400`` parses as infinity: stored, it would fail every later outbox page, decisions included."""

    item = queueing(rig)
    body = json.dumps(
        {
            **item,
            "action": "fix_face",
            "params": prepare_with(ad_denoise=0),
            "idempotency_key": uuid.uuid4().hex,
        }
    ).replace('"ad_denoise": 0', f'"ad_denoise": {number}')

    response = rig.phone.post(
        "/api/actions", content=body, headers={"Content-Type": "application/json"}
    )

    assert response.status_code in (400, 422), response.text
    assert rig.outbox()["records"] == []


def test_the_catalog_and_the_receipt_carry_the_descriptors_to_the_phone(rig) -> None:
    item = queueing(rig)
    descriptors = {
        "action": "fix_face",
        "settings_version": 1,
        "hint": "Barely changed? Raise Denoise.",
        "settings": [
            {"key": "ad_denoise", "label": "Denoise", "kind": "number", "min": 0.05, "max": 1.0},
            {
                "key": "sampler",
                "label": "Sampler",
                "kind": "choice",
                "choices": [{"id": "Euler", "label": "Euler", "warnings": []}, "Euler a"],
            },
            # A kind this gateway and page have never heard of passes through: the phone ignores it.
            {"key": "mask", "label": "Mask", "kind": "brush", "radius": 4},
        ],
    }
    catalog = {
        "schema_version": SCHEMA_VERSION,
        "type": "choice_catalog",
        "published_at": rig.clock.stamp(),
        "models": [],
        "warnings": [],
        "ratios": [],
        "video": {"available": False},
        "image_backend_ready": True,
        "truncated": False,
        "settings_version": 1,
        "actions": [descriptors],
    }
    assert rig.sync.put("/sync/v1/choice-catalog", json=catalog).status_code == 200
    assert rig.phone.get("/api/catalog").json()["catalog"]["actions"] == [descriptors]

    record_id = prepare(rig, item, "fix_face").json()["record_id"]
    receipt = {
        "settings": descriptors,
        "action_summary": {
            "action": "fix_face",
            "revision": "ab" * 32,
            "title": "Fix face",
            "lines": ["ADetailer face pass"],
            "changes": [{"key": "ad_denoise", "label": "Denoise", "from": "0.31", "to": "0.55"}],
            "settings_resolved": {"ad_denoise": {"value": 0.22, "source": "recorded"}},
            "job_count": 1,
            "queue_position": "next",
            "warnings": [],
            "expires_at": rig.clock.stamp(minutes=30),
        },
    }
    acknowledged = rig.acknowledge(record_id, receipt=receipt)
    assert acknowledged.status_code == 200, acknowledged.text
    assert rig.phone.get(f"/api/actions/{record_id}").json()["receipt"] == receipt


def test_the_staging_fixtures_publish_the_settings_only_to_a_gateway_that_takes_them() -> None:
    from review_gateway.contract import Contract

    from tests.review_gateway_service.conftest import SCHEMA_PATH
    from tools.review_gateway_stage import choice_catalog, fixture_items

    contract = Contract(SCHEMA_PATH)
    features = frozenset({"item_info", "item_parent", "rework_settings"})
    catalog = choice_catalog(features)
    contract.validate("choice_catalog", catalog)
    assert [entry["action"] for entry in catalog["actions"]] == [
        "another_model",
        "aspect_ratio",
        "fix_face",
        "fix_hands",
        "fix_both",
    ]
    assert "actions" not in choice_catalog(frozenset())
    manifests = [manifest for manifest, _blobs in fixture_items(features)]
    for manifest in manifests:
        contract.validate("item_manifest", manifest)
    assert any("phone_settings" in manifest.get("info", {}) for manifest in manifests)
