"""REFPACK-MOTION-LIB in a real browser: a ready-made movement and a character's start picture in Follow a movement."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import SCHEMA_VERSION, hook, pair, wait_for
from tests.phone_e2e.test_follow import latest, publish_engine

DIGEST = "ab" * 32


def _section(gateway, name: str, body: dict[str, Any]) -> None:
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    section = {
        "schema_version": SCHEMA_VERSION,
        "type": "catalog_section",
        "name": name,
        "revision": hashlib.sha256(canonical.encode()).hexdigest(),
        "published_at": gateway.clock.stamp(),
        "truncated": False,
        "body": body,
    }
    response = gateway.sync.put(f"/sync/v1/catalog-sections/{name}", json=section)
    assert response.status_code == 200, response.text


def test_a_character_and_a_ready_made_movement_make_one_request(phone, gateway) -> None:
    target = gateway.publish("one")
    wave = {"id": "ready_wave", "sha256": DIGEST, "name": "Wave with one hand", "harvested": False}
    _section(gateway, "motions", {"motions": [wave], "total": 1, "truncated": False})
    _section(
        gateway,
        "character_starts",
        {
            "starts": [
                {"id": "char-a", "name": "Character A", "sha256": target["sha256"]},
                {"id": "char-b", "name": "Character B", "sha256": "cd" * 32},
            ]
        },
    )
    publish_engine(gateway)
    pair(phone, gateway, scopes=("review", "queue"))
    for name in ("motions", "follow_engine", "character_starts"):
        wait_for(
            lambda name=name: phone.evaluate(f"Boolean(localStorage.getItem('rg.section.{name}'))"),
            what=f"{name} on the phone",
            page=phone,
        )

    phone.goto("/#/create/movement/ready_wave")
    expect(phone.get_by_text("Ready-made", exact=False).first).to_be_visible()
    phone.get_by_role("button", name="Follow this ▸").click()
    phone.get_by_role("button", name="Character B").click()
    expect(phone.get_by_text("not among the reviewed pictures", exact=False)).to_be_visible()
    phone.get_by_role("button", name="Character A").click()
    hook(phone, "flow.check").click()

    record = latest(gateway, "prepare")
    assert record["target"]["sha256"] == target["sha256"]
    settings = record["action_request"]["params"]["settings"]
    assert (settings["motion_asset"], settings["motion_sha256"]) == ("ready_wave", DIGEST)
