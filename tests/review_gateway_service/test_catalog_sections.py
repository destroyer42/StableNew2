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
        ({"name": "engines"}, None),  # reserved: nothing accepted until its package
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
