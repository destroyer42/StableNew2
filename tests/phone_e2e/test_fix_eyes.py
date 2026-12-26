"""EYE-REPAIR-PASS in a real browser: Repair eyes on a picture's Rework sheet.

- nothing is offered until the PC publishes its "fix_eyes" section;
- a plain tap asks the PC, shows its summary, and queues after one more tap;
- a refusal shows the PC's reason, and nothing can be confirmed.
"""

from __future__ import annotations

from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, pair, ready, wait_for
from tests.phone_e2e.test_phone_replay_job import choice_catalog, put_section

ACTION = "fix_eyes"
REVISION = "e" * 64


def summary(gateway) -> dict:
    return {
        "expires_at": gateway.clock.stamp(minutes=30),
        "action": ACTION,
        "revision": REVISION,
        "title": "Repair eyes",
        "lines": ["Redraws only the eyes of this exact image, at strength 0.5, on ComfyUI."],
        "job_count": 1,
        "queue_position": "last",
        "warnings": [],
    }


def asked(gateway, step: str) -> dict:
    def found() -> list[dict]:
        return [
            record
            for record in gateway.outbox()
            if record["kind"] == "action_request"
            and record["action_request"]["action"] == ACTION
            and record["action_request"]["params"]["step"] == step
        ]

    (record,) = wait_for(found, what=f"a {step} request")
    return record


def open_rework(phone, gateway, *, offered: bool = True) -> None:
    gateway.publish("one")
    if offered:
        put_section(gateway, ACTION, {"offered": True})
        response = gateway.sync.put("/sync/v1/choice-catalog", json=choice_catalog(gateway))
        assert response.status_code == 200, response.text
    gateway.outbox_page()  # the PC has just asked for its outbox, so the phone knows it is there
    pair(phone, gateway, scopes=("review", "queue"))
    hook(phone, "inbox.review-all").click()
    ready(phone)
    hook(phone, "triage.open-rework").click()


def test_nothing_is_offered_until_the_pc_says_it_can(phone, gateway) -> None:
    open_rework(phone, gateway, offered=False)
    expect(phone.locator(".tool-sheet")).to_be_visible()
    expect(hook(phone, "eyes.repair")).to_have_count(0)


def test_repair_eyes_shows_the_summary_and_queues_after_one_more_tap(phone, gateway) -> None:
    open_rework(phone, gateway)
    button = hook(phone, "eyes.repair")
    expect(button).to_have_text("Repair eyes")
    button.click()
    first = asked(gateway, "prepare")
    assert first["action_request"] == {"action": ACTION, "params": {"step": "prepare"}}
    gateway.acknowledge(first["record_id"], receipt={"action_summary": summary(gateway)})
    expect(phone.locator(".sheet")).to_contain_text("Redraws only the eyes of this exact image")

    hook(phone, "flow.go").click()
    confirmed = asked(gateway, "confirm")
    assert confirmed["action_request"]["params"] == {
        "step": "confirm",
        "prepared_record": first["record_id"],
        "summary_revision": REVISION,
    }
    gateway.acknowledge(
        confirmed["record_id"],
        receipt={"job_ids": ["a" * 32], "action_summary": summary(gateway)},
    )
    expect(phone.locator(".sheet h2")).to_have_text("Repair eyes: queued")


def test_a_refusal_says_why_in_the_pcs_words(phone, gateway) -> None:
    open_rework(phone, gateway)
    hook(phone, "eyes.repair").click()
    first = asked(gateway, "prepare")
    why = "Repair eyes works only with SDXL checkpoints."
    gateway.acknowledge(
        first["record_id"],
        "refused",
        reason_code="action_unavailable",
        receipt={"detail": "operation_unsupported", "result": {ACTION: {"why": why}}},
    )
    expect(phone.locator(".sheet")).to_contain_text(why)
    expect(hook(phone, "flow.go")).to_have_count(0)
