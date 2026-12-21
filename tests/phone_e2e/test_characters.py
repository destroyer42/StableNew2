"""CHAR-TRAIN-2B in a real browser: Characters under More, read only.

- nothing is offered until the PC publishes its "characters" section (an older PC);
- the list says each character's steps done and state, and a character opens to its six steps;
- a step not built yet says "Not available yet" with its reason, and nothing on the screen creates, edits or starts.

CI-only (the browser is not installed locally).
"""

from __future__ import annotations

import hashlib
import json

from playwright.sync_api import expect

from tests.phone_e2e.characters_fixture import characters_body
from tests.phone_e2e.harness import SCHEMA_VERSION, hook, pair, wait_for


def publish_characters(gateway) -> None:
    body = characters_body()
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    response = gateway.sync.put(
        "/sync/v1/catalog-sections/characters",
        json={
            "schema_version": SCHEMA_VERSION,
            "type": "catalog_section",
            "name": "characters",
            "revision": hashlib.sha256(canonical.encode()).hexdigest(),
            "published_at": gateway.clock.stamp(),
            "truncated": False,
            "body": body,
        },
    )
    assert response.status_code == 200, response.text


def open_more(phone, gateway, *, published: bool = True) -> None:
    gateway.publish("one")
    if published:
        publish_characters(gateway)
    pair(phone, gateway, scopes=("review", "queue"))
    if published:
        wait_for(
            lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.characters'))"),
            what="the characters on the phone",
            page=phone,
        )
    hook(phone, "tabs.more").click()


def test_an_older_pc_has_no_characters_row(phone, gateway) -> None:
    open_more(phone, gateway, published=False)

    expect(hook(phone, "characters.row")).to_have_count(0)


def test_the_list_and_the_steps_are_read_only(phone, gateway) -> None:
    open_more(phone, gateway)
    hook(hook(phone, "core.more-pc"), "characters.row").click()

    expect(hook(phone, "characters.open.char-a")).to_contain_text("2 of 6")
    expect(hook(phone, "characters.open.char-a")).to_contain_text("Waiting for you")
    expect(hook(phone, "characters.open.char-b")).to_contain_text("1 of 6")

    hook(phone, "characters.open.char-a").click()
    steps = hook(phone, "characters.steps")
    expect(steps.locator("li")).to_have_count(6)
    expect(hook(phone, "characters.step.training_stills")).to_contain_text("41 of 100 rated")
    expect(hook(phone, "characters.step.training")).to_contain_text("Not available yet")
    expect(hook(phone, "characters.step.training")).to_contain_text("waits for a trainer")
    # Read only: the only buttons are Back and Close, none inside a step.
    expect(steps.locator("button")).to_have_count(0)
    expect(phone.locator("#characters-sheet button")).to_have_count(2)

    hook(phone, "characters.back").click()
    expect(hook(phone, "characters.list")).to_be_visible()
