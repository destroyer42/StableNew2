"""BACKEND-STATUS-PHONE in a real browser: the Queue tab says what the PC says about Forge and ComfyUI, and a model
list that is a saved one says so. An older PC (no "backend_status" section) shows neither.

CI-only (the browser is not installed locally).
"""

from __future__ import annotations

import hashlib
import json

from playwright.sync_api import expect

from tests.phone_e2e.harness import SCHEMA_VERSION, hook, pair, wait_for
from tests.phone_e2e.test_pack_model_picker import open_list
from tests.phone_e2e.test_pack_model_picker import publish as publish_packs

BODY = {
    "engines": [
        {
            "id": "forge",
            "name": "Forge",
            "state": "stopped for video job",
            "problem": False,
            "seen_at": "2020-01-01T00:00:00Z",
        },
        {"id": "comfy", "name": "ComfyUI", "state": "running", "problem": False},
    ],
    "saved_model_list": {"seen_at": "2020-01-01T00:00:00Z"},
}


def publish_backends(gateway) -> None:
    canonical = json.dumps(BODY, sort_keys=True, separators=(",", ":"))
    response = gateway.sync.put(
        "/sync/v1/catalog-sections/backend_status",
        json={
            "schema_version": SCHEMA_VERSION,
            "type": "catalog_section",
            "name": "backend_status",
            "revision": hashlib.sha256(canonical.encode()).hexdigest(),
            "published_at": gateway.clock.stamp(),
            "truncated": False,
            "body": BODY,
        },
    )
    assert response.status_code == 200, response.text


def test_the_queue_tab_shows_each_engine(phone, gateway) -> None:
    publish_backends(gateway)
    pair(phone, gateway, scopes=("review", "queue"))
    wait_for(
        lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.backend_status'))"),
        what="the engine states on the phone",
        page=phone,
    )

    hook(phone, "tabs.queue").click()

    lines = hook(phone, "backends.engine")
    expect(lines).to_have_count(2)
    expect(lines.nth(0)).to_contain_text("Forge: stopped for video job · last ran")
    expect(lines.nth(1)).to_have_text("ComfyUI: running")


def test_an_older_pc_shows_no_engines(phone, gateway) -> None:
    pair(phone, gateway, scopes=("review", "queue"))

    hook(phone, "tabs.queue").click()

    expect(hook(phone, "backends.engines")).to_have_count(0)


def test_the_pack_model_list_says_it_is_a_saved_one(phone, gateway) -> None:
    publish_backends(gateway)
    gateway.publish("one")
    publish_packs(gateway)
    gateway.outbox_page()  # the PC has just been there
    pair(phone, gateway, scopes=("review", "queue"))
    wait_for(
        lambda: phone.evaluate(
            "Boolean(localStorage.getItem('rg.section.packs') && localStorage.getItem('rg.section.backend_status'))"
        ),
        what="the packs and engine states on the phone",
        page=phone,
    )

    open_list(phone)

    expect(hook(phone, "backends.saved-list")).to_contain_text("saved list, ")
