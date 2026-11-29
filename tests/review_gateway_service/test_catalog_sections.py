"""PHONE-CONTROL at the gateway: the catalog sections it keeps and shows, deciding nothing from them."""

from __future__ import annotations

import hashlib

import pytest

from tests.review_gateway_service.conftest import SCHEMA_VERSION


def section(rig, name="settings", body=None, **changes) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "type": "catalog_section",
        "name": name,
        "revision": hashlib.sha256(name.encode()).hexdigest(),
        "published_at": rig.clock.stamp(),
        "truncated": False,
        "body": {"sets": []} if body is None else body,
        **changes,
    }


def put(rig, payload, name=None):
    return rig.sync.put(f"/sync/v1/catalog-sections/{name or payload['name']}", json=payload)


@pytest.fixture
def queue_rig(rig):
    rig.device = rig.pair(scopes=("review", "queue"))
    return rig


def test_a_section_is_stored_and_shown_with_when_it_arrived(queue_rig) -> None:
    body = {
        "sets": [
            {
                "target": "fix_face",
                "action": "fix_face",
                "settings_version": 1,
                "settings": [{"key": "ad_denoise", "label": "Denoise", "kind": "number"}],
            }
        ]
    }
    sent = section(queue_rig, body=body)
    assert queue_rig.phone.get("/api/catalog/settings").status_code == 404

    assert put(queue_rig, sent).status_code == 200

    shown = queue_rig.phone.get("/api/catalog/settings").json()
    received = shown.pop("received_at")
    assert shown == sent and received.endswith("Z")
    newer = section(queue_rig, truncated=True)
    assert put(queue_rig, newer).status_code == 200
    assert queue_rig.phone.get("/api/catalog/settings").json()["truncated"] is True


def test_the_choice_catalog_route_is_unchanged(queue_rig) -> None:
    put(queue_rig, section(queue_rig))

    assert queue_rig.phone.get("/api/catalog").json()["catalog"] is None


def test_only_a_queueing_phone_reads_sections(rig) -> None:
    put(rig, section(rig))
    rig.pair()

    assert rig.phone.get("/api/catalog/settings").status_code == 403
    assert rig.new_phone().get("/api/catalog/settings").status_code == 401


@pytest.mark.parametrize(
    "change, name",
    [
        ({"name": "secrets"}, None),
        ({}, "engines"),  # the address and the document must name the same section
        ({"revision": "x"}, None),
        ({"body": {"sets": [{"target": "x"}]}}, None),
        ({"body": {"sets": [], "path": "C:\\x"}}, None),
        ({"name": "engines"}, None),  # a settings body is not an engines body
        ({"name": "pack/0123456789abcdef", "body": {}}, None),
        ({"extra": 1}, None),
    ],
)
def test_a_section_outside_the_contract_is_refused(queue_rig, change, name) -> None:
    response = put(queue_rig, {**section(queue_rig), **change}, name)

    assert response.status_code == 422, response.text
    assert queue_rig.phone.get("/api/catalog/settings").status_code == 404


def test_a_section_over_the_body_limit_is_refused(queue_rig) -> None:
    big = {
        "sets": [
            {
                "target": "fix_face",
                "settings_version": 1,
                "settings": [
                    {
                        "key": f"k{n}",
                        "label": "L",
                        "kind": "choice",
                        "choices": ["x" * 80] * 200,
                    }
                    for n in range(5)
                ],
            }
        ]
    }

    assert put(queue_rig, section(queue_rig, body=big)).status_code == 413


@pytest.mark.parametrize("name", ["../outbox", "unknown", "settings/extra"])
def test_a_name_that_is_no_section_is_not_found(queue_rig, name) -> None:
    assert queue_rig.phone.get(f"/api/catalog/{name}").status_code == 404


def test_the_number_of_stored_pack_sections_is_bounded(queue_rig, monkeypatch) -> None:
    from review_gateway import catalog_sections

    monkeypatch.setattr(catalog_sections, "MAX_SECTIONS", 3)
    store = queue_rig.gateway.store
    store.set_catalog_section(section(queue_rig))
    for index in range(4):
        queue_rig.clock.advance(seconds=1)
        store.set_catalog_section(section(queue_rig, f"pack/{index:016x}", {}))

    assert store.catalog_section("settings") is not None
    kept = [store.catalog_section(f"pack/{index:016x}") is not None for index in range(4)]
    assert kept == [False, False, True, True]


ENGINE = {
    "id": "wan22_i2v_a14b_4step_full_picture_v1",
    "label": "Wan2.2 I2V-A14B 4-step full picture",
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
        "presets_s": [2.1, 7.6],
        "presets_frames": [33, 121],
    },
    "supports": ["prompt", "continue", "variants"],
    "motion_presets": [{"id": "walk", "version": 1, "label": "Walk"}],
}


def test_the_engines_section_is_shown_to_a_queueing_phone(queue_rig) -> None:
    attested = {**ENGINE, "attest": {"version": "v1", "text": "I confirm it."}}
    sent = section(queue_rig, name="engines", body={"engines": [ENGINE, attested]})

    assert put(queue_rig, sent).status_code == 200

    assert queue_rig.phone.get("/api/catalog/engines").json()["body"] == sent["body"]


@pytest.mark.parametrize(
    "change",
    [
        {"label": "C:/models/x"},
        {"id": "../x"},
        {"path": "x"},
        {"attest": {"text": "no version"}},
    ],
)
def test_an_engine_outside_the_contract_is_refused(queue_rig, change) -> None:
    sent = section(queue_rig, name="engines", body={"engines": [{**ENGINE, **change}]})

    assert put(queue_rig, sent).status_code == 422
