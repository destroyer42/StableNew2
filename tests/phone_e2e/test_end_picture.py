"""PHONE-END-PICTURE in a real browser: "End on this picture" on Make a clip and on Continue a clip."""

from __future__ import annotations

import hashlib
import json

from playwright.sync_api import expect

from tests.phone_e2e.harness import SCHEMA_VERSION, hook, open_action, wait_for
from tests.phone_e2e.test_clip_lab import FULL, engine, latest, paired, publish_engines
from tests.phone_e2e.test_continue_clip import actions, publish_clip

END = "wan22_i2v_a14b_flf_v1"


def publish_with_end(gateway) -> None:
    body = {
        "engines": [
            engine(FULL, "A14B full picture", recommended=True),
            engine(
                END,
                "A14B start and end",
                supports=["prompt", "continue", "variants", "end_picture"],
                motion_presets=[],
            ),
        ]
    }
    section = {
        "schema_version": SCHEMA_VERSION,
        "type": "catalog_section",
        "name": "engines",
        "revision": hashlib.sha256(json.dumps(body).encode()).hexdigest(),
        "published_at": gateway.clock.stamp(),
        "truncated": False,
        "body": body,
    }
    response = gateway.sync.put("/sync/v1/catalog-sections/engines", json=section)
    assert response.status_code == 200, response.text


def test_a_clip_ends_on_a_picked_picture(phone, gateway) -> None:
    start = gateway.publish("one")
    publish_with_end(gateway)
    paired(phone, gateway)
    phone.get_by_role("button", name="Review all (1)").click()
    open_action(phone, "Make clip")
    engines = phone.get_by_role("combobox", name="Engine", exact=True)
    motion = phone.get_by_role("textbox", name="Motion words", exact=True)
    expect(hook(phone, "clips.end")).to_be_hidden()

    engines.select_option(END)
    expect(hook(phone, "clips.end")).to_be_visible()
    expect(motion).to_be_disabled()
    hook(phone, "flow.check").click()
    expect(phone.get_by_role("alert").get_by_text("Choose the picture")).to_be_visible()
    assert actions(gateway, "prepare") == [], "nothing is asked without the end picture"

    pick = hook(phone, "clips.end-pick").first
    pick.click()
    expect(pick).to_have_attribute("aria-pressed", "true")

    engines.select_option(FULL)
    expect(hook(phone, "clips.end")).to_be_hidden()
    expect(motion).to_be_enabled()
    engines.select_option(END)  # the pick is kept
    hook(phone, "flow.check").click()

    params = latest(gateway, "prepare")["action_request"]["params"]
    assert params["settings"] == {
        "workflow_id": END,
        "end_library_id": start["library_id"],
        "end_sha256": start["sha256"],
    }


def test_continue_ends_on_a_picked_picture(phone, gateway) -> None:
    picture = gateway.publish("one")
    publish_clip(gateway)
    publish_with_end(gateway)
    paired(phone, gateway)
    phone.get_by_role("button", name="Review all (2)").click()
    expect(phone.get_by_role("button", name="Next item")).to_be_visible()
    if not phone.locator("video").count():
        phone.get_by_role("button", name="Next item").click()
    open_action(phone, "Continue clip")
    wait_for(lambda: len(actions(gateway, "prepare")) == 1, what="the opening prepare", page=phone)
    expect(hook(phone, "clips.end")).to_be_hidden()

    hook(phone, "clips.end-engine").select_option(END)
    hook(phone, "clips.end-pick").first.click()
    hook(phone, "flow.check").click()

    wait_for(lambda: len(actions(gateway, "prepare")) == 2, what="the owner's prepare", page=phone)
    settings = latest(gateway, "prepare")["action_request"]["params"]["settings"]
    assert settings == {
        "workflow_id": END,
        "end_library_id": picture["library_id"],
        "end_sha256": picture["sha256"],
    }


def test_without_such_an_engine_continue_shows_nothing_of_it(phone, gateway) -> None:
    publish_clip(gateway)
    publish_engines(gateway)
    paired(phone, gateway)
    phone.get_by_role("button", name="Review all (1)").click()
    open_action(phone, "Continue clip")

    wait_for(lambda: len(actions(gateway, "prepare")) == 1, what="the opening prepare", page=phone)
    expect(hook(phone, "clips.continue-end")).to_be_hidden()
