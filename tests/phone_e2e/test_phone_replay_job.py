"""PHONE-RERUN in a real browser: Run again on a picture's Rework sheet.

- nothing is offered until the PC publishes its "replay" section;
- a plain Run again asks the PC with no settings, shows its summary and queues it after one tap;
- a changed setting is asked as a variation and the summary shows "original → new";
- a version the PC no longer has is refused with the PC's reason, and nothing can be confirmed;
- with the PC away the request waits on the phone;
- the picture keeps at least 75% of the height under the header at both phone sizes.

CI-only (the browser is not installed locally).
"""

from __future__ import annotations

import hashlib
import json

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import SCHEMA_VERSION, pair, ready, wait_for
from tests.phone_e2e.sizes import SIZES

REVISION = "d" * 64


def descriptors() -> dict:
    """The PC's ``replay_job`` set (``src/app/phone_control/replay_job.py``)."""

    return {
        "target": "replay_job",
        "action": "replay_job",
        "settings_version": 1,
        "hint": "Change a setting to make a variation. Leave all as they are to run it exactly again.",
        "settings": [
            {
                "key": "steps",
                "label": "Steps",
                "kind": "integer",
                "min": 1,
                "max": 150,
                "default": 30,
            },
            {
                "key": "cfg",
                "label": "CFG",
                "kind": "number",
                "min": 0,
                "max": 30,
                "step": 0.5,
                "default": 7.0,
            },
            {"key": "seed", "label": "Seed", "kind": "seed", "default": "keep"},
        ],
    }


def receipt_settings() -> dict:
    """The same set in an acknowledgement's receipt, which carries no ``target`` (that is the section's)."""

    return {key: value for key, value in descriptors().items() if key != "target"}


def choice_catalog(gateway) -> dict:
    """What the PC publishes besides its sections; the phone needs it to offer a request while the PC is away."""

    return {
        "schema_version": SCHEMA_VERSION,
        "type": "choice_catalog",
        "published_at": gateway.clock.stamp(),
        "models": [],
        "warnings": [],
        "ratios": [],
        "video": {"available": False},
        "models_as_of": gateway.clock.stamp(),
        "image_backend_ready": True,
        "truncated": False,
    }


def put_section(gateway, name: str, body: dict) -> None:
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    response = gateway.sync.put(
        f"/sync/v1/catalog-sections/{name}",
        json={
            "schema_version": SCHEMA_VERSION,
            "type": "catalog_section",
            "name": name,
            "revision": hashlib.sha256(canonical.encode()).hexdigest(),
            "published_at": gateway.clock.stamp(),
            "truncated": False,
            "body": body,
        },
    )
    assert response.status_code == 200, response.text


def publish_replay(gateway) -> None:
    put_section(
        gateway, "replay", {"actions": ["replay_job"], "variation": ["steps", "cfg", "seed"]}
    )
    put_section(gateway, "settings", {"sets": [descriptors()]})
    response = gateway.sync.put("/sync/v1/choice-catalog", json=choice_catalog(gateway))
    assert response.status_code == 200, response.text


def summary(gateway, revision: str, changes: list[dict] | None = None, *, title: str) -> dict:
    body = {
        "expires_at": gateway.clock.stamp(minutes=30),
        "action": "replay_job",
        "revision": revision,
        "title": title,
        "lines": ["A new job from this picture's stored recipe."],
        "job_count": 1,
        "queue_position": "last",
        "warnings": [],
    }
    if changes:
        body["changes"] = changes
    return body


CHANGES = [
    {"key": "steps", "label": "Steps", "from": "30", "to": "40"},
    {"key": "seed", "label": "Seed", "from": "1234", "to": "new"},
]


def requests(gateway, step: str) -> list[dict]:
    return [
        record
        for record in gateway.outbox()
        if record["kind"] == "action_request"
        and record["action_request"]["action"] == "replay_job"
        and record["action_request"]["params"]["step"] == step
    ]


def unanswered(gateway, step: str, page=None) -> dict:
    (found,) = wait_for(lambda: requests(gateway, step), what=f"a {step} request", page=page)
    return found


def open_review(phone, gateway, *, replay: bool = True, pc_there: bool = True) -> None:
    gateway.publish("one")
    gateway.publish("two", colour=1)
    if replay:
        publish_replay(gateway)
    if pc_there:
        gateway.outbox_page()  # the PC has just asked for its outbox, so the phone knows it is there
    pair(phone, gateway, scopes=("review", "queue"))
    phone.get_by_role("button", name="Review all (2)").click()
    ready(phone)


def open_run_again(phone) -> None:
    phone.get_by_role("button", name="Rework ▸", exact=True).click()
    phone.locator(".tool-sheet").get_by_role("button", name="Run again", exact=True).click()


def test_nothing_is_offered_until_the_pc_publishes_its_replay_section(phone, gateway) -> None:
    open_review(phone, gateway, replay=False)

    phone.get_by_role("button", name="Rework ▸", exact=True).click()
    sheet = phone.locator(".tool-sheet")
    expect(sheet.get_by_role("button", name="Edit prompt")).to_be_visible()
    expect(sheet.get_by_role("button", name="Run again")).to_have_count(0)


def test_run_again_asks_for_the_exact_recipe_and_queues_it(phone, gateway) -> None:
    open_review(phone, gateway)

    open_run_again(phone)
    first = unanswered(gateway, "prepare")
    assert first["action_request"] == {"action": "replay_job", "params": {"step": "prepare"}}
    gateway.acknowledge(
        first["record_id"],
        receipt={
            "action_summary": summary(gateway, REVISION, title="Run this again"),
            "settings": receipt_settings(),
        },
    )
    expect(phone.get_by_text("Run this again")).to_be_visible()

    phone.get_by_role("button", name="Queue", exact=True).click()
    confirmed = unanswered(gateway, "confirm")
    assert confirmed["action_request"]["params"] == {
        "step": "confirm",
        "prepared_record": first["record_id"],
        "summary_revision": REVISION,
    }
    gateway.acknowledge(
        confirmed["record_id"],
        receipt={
            "job_ids": ["a" * 32],
            "action_summary": summary(gateway, REVISION, title="Run this again"),
        },
    )
    expect(phone.get_by_role("heading", name="Run again: queued")).to_be_visible()


def test_a_changed_setting_is_a_variation_and_the_summary_shows_original_to_new(
    phone, gateway
) -> None:
    open_review(phone, gateway)

    open_run_again(phone)
    first = unanswered(gateway, "prepare")
    gateway.acknowledge(
        first["record_id"],
        receipt={
            "action_summary": summary(gateway, REVISION, title="Run this again"),
            "settings": receipt_settings(),
        },
    )
    phone.locator(".sheet details.adjust summary").click()
    phone.get_by_label("Steps", exact=True).fill("40")
    phone.get_by_role("button", name="Check the changes").click()

    second = unanswered(gateway, "prepare")
    assert second["action_request"]["params"]["settings"]["steps"] == 40
    gateway.acknowledge(
        second["record_id"],
        receipt={
            "action_summary": summary(gateway, "e" * 64, CHANGES, title="Run a variation"),
            "settings": receipt_settings(),
        },
    )
    expect(phone.get_by_text("Run a variation")).to_be_visible()
    expect(phone.get_by_text("Steps 30 → 40")).to_be_visible()
    expect(phone.get_by_text("Seed 1234 → new")).to_be_visible()


def test_a_version_the_pc_no_longer_has_is_refused_with_its_reason(phone, gateway) -> None:
    open_review(phone, gateway)

    open_run_again(phone)
    first = unanswered(gateway, "prepare")
    why = "This job used a workflow version that is not registered: sdxl_txt2img 3"
    gateway.acknowledge(
        first["record_id"],
        "refused",
        reason_code="action_unavailable",
        receipt={"detail": "not_registered", "result": {"replay_job": {"why": why}}},
    )
    expect(phone.get_by_text(why, exact=False)).to_be_visible()
    expect(phone.get_by_role("button", name="Queue", exact=True)).to_have_count(0)
    assert not requests(gateway, "confirm")


def test_with_the_pc_away_the_request_waits_on_the_phone(phone, gateway) -> None:
    open_review(phone, gateway, pc_there=False)
    wait_for(
        lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.replay'))"),
        what="the replay section on the phone",
        page=phone,
    )
    open_run_again(phone)
    expect(phone.get_by_role("button", name="Queue when the PC is back")).to_be_visible()
    phone.get_by_role("button", name="Queue when the PC is back").click()
    queued = unanswered(gateway, "queue", page=phone)
    assert queued["action_request"]["action"] == "replay_job"


@pytest.mark.parametrize("size", SIZES)
def test_the_picture_keeps_three_quarters_of_the_screen(phone, gateway, size) -> None:
    phone.set_viewport_size({"width": size[0], "height": size[1]})
    open_review(phone, gateway)

    header = phone.locator("#bar").bounding_box()
    picture = phone.locator(".stage").bounding_box()
    assert picture["height"] >= 0.75 * (size[1] - header["y"] - header["height"]), picture
    phone.get_by_role("button", name="Rework ▸", exact=True).click()
    expect(phone.locator(".tool-sheet").get_by_role("button", name="Run again")).to_be_visible()
