"""PHONE-CONTROL P6 (design 13.1, J6) in a real browser at 375 x 812: Create > Learning tests, a proposed test queued,
Test a setting on a picture with its summary and Queue, a refusal back in the form, a request that waits for an away
PC, and the picture view unchanged. The PC is stood in through the real sync API."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import SCHEMA_VERSION, pair, ready, wait_for
from tests.phone_e2e.sizes import PHONE, viewport
from tests.review_gateway_service.rating_samples import publish, score_task

REVISION = "cd" * 32
PROPOSAL = "evidence800-" + "1" * 32
EXPERIMENT = "phone-" + "2" * 32


def body(**changes: Any) -> dict[str, Any]:
    return {
        "model": "juggernautXL.safetensors",
        "variables": [
            {
                "key": "cfg_scale",
                "label": "CFG Scale",
                "stage": "txt2img",
                "kind": "number",
                "min": 1,
                "max": 30,
                "step": 0.5,
            },
            {
                "key": "steps",
                "label": "Steps",
                "stage": "txt2img",
                "kind": "integer",
                "min": 1,
                "max": 150,
                "step": 1,
            },
            {
                "key": "sampler",
                "label": "Sampler",
                "stage": "txt2img",
                "kind": "choice",
                "choices": [
                    {"id": "Euler", "label": "Euler"},
                    {"id": "DPM++ 2M", "label": "DPM++ 2M"},
                ],
            },
        ],
        "limits": {"values": [2, 8], "images": [1, 4]},
        "proposals": [
            {
                "id": PROPOSAL,
                "title": "Steps: 30, 50",
                "why": "unknown: no reviewed claim for this checkpoint.",
                "variable": "steps",
                "values": ["30", "50"],
                "job_count": 2,
                "images": 12,
            }
        ],
        "experiments": [
            {
                "id": EXPERIMENT,
                "title": "Phone test: CFG Scale 5 vs 7 on juggernautXL",
                "variable": "CFG Scale",
                "values": ["5", "7"],
                "state": "review",
                "outcome": "Awaiting ratings",
                "images": 4,
                "rated": 1,
                "phone": True,
                "rate": "learn-" + "3" * 32,
            }
        ],
        "objectives": [{"id": "better_setting", "label": "Find a better setting"}],
        **changes,
    }


def publish_learning(gateway, found: dict[str, Any]) -> None:
    canonical = json.dumps(found, sort_keys=True, separators=(",", ":"))
    response = gateway.sync.put(
        "/sync/v1/catalog-sections/learning",
        json={
            "schema_version": SCHEMA_VERSION,
            "type": "catalog_section",
            "name": "learning",
            "revision": hashlib.sha256(canonical.encode()).hexdigest(),
            "published_at": gateway.clock.stamp(),
            "truncated": False,
            "body": found,
        },
    )
    assert response.status_code == 200, response.text


def paired(phone, gateway) -> None:
    phone.set_viewport_size(viewport(PHONE))
    pair(phone, gateway, scopes=("review", "queue"))
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.section.learning') !== null"),
        what="the learning section on the phone",
        page=phone,
    )


def controls(gateway, control: str, step: str) -> list[dict[str, Any]]:
    return [
        record
        for record in gateway.outbox()
        if record.get("kind") == "control_request"
        and record["control_request"]["control"] == control
        and record["control_request"]["params"]["step"] == step
    ]


def latest(gateway, control: str, step: str, phone) -> dict[str, Any]:
    return wait_for(lambda: controls(gateway, control, step), what=f"a {step} request", page=phone)[
        -1
    ]


def summary(gateway, control: str, title: str, jobs: int, *lines: str) -> dict[str, Any]:
    return {
        "expires_at": gateway.clock.stamp(minutes=30),
        "action": control,
        "revision": REVISION,
        "title": title,
        "lines": list(lines),
        "job_count": jobs,
        "queue_position": "last",
        "warnings": [],
    }


def no_sideways_scroll(phone) -> None:
    assert phone.evaluate(
        "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
    )


def test_the_learning_screen_lists_proposals_and_recent_tests_and_queues_a_proposal(
    phone, gateway
) -> None:
    publish_learning(gateway, body())
    paired(phone, gateway)

    phone.get_by_role("link", name="Create").click()
    phone.get_by_role("button", name="Learning tests").click()

    expect(phone.locator("#title")).to_have_text("Learning tests")
    expect(
        phone.get_by_text(
            "For juggernautXL.safetensors, the checkpoint of the Learning baseline on the PC."
        )
    ).to_be_visible()
    card = phone.locator(".learn-card", has_text="Steps: 30, 50")
    expect(card).to_contain_text("unknown: no reviewed claim for this checkpoint.")
    expect(card).to_contain_text("12 pictures · 2 jobs")
    row = phone.locator(".learn-row", has_text="Phone test: CFG Scale 5 vs 7")
    expect(row).to_contain_text("Ready to rate · 1 of 4 rated · Awaiting ratings")
    expect(row.get_by_role("button", name="Rate")).to_be_visible()
    no_sideways_scroll(phone)

    card.get_by_role("button", name="Queue…").click()
    prepared = latest(gateway, "learning_proposal", "prepare", phone)
    assert prepared["control_request"]["target"] == {"proposal": PROPOSAL}
    shown = summary(
        gateway,
        "learning_proposal",
        "Proposed test: Steps",
        2,
        "A proposed test for juggernautXL: Steps, 30, 50.",
    )
    gateway.acknowledge(prepared["record_id"], receipt={"action_summary": shown})
    expect(phone.get_by_text("A proposed test for juggernautXL: Steps, 30, 50.")).to_be_visible()

    phone.get_by_role("button", name="Queue", exact=True).click()
    confirmed = latest(gateway, "learning_proposal", "confirm", phone)
    assert confirmed["control_request"]["params"]["summary_revision"] == REVISION
    gateway.acknowledge(
        confirmed["record_id"], receipt={"job_ids": ["a" * 32, "b" * 32], "action_summary": shown}
    )
    expect(
        phone.get_by_text(
            "2 jobs admitted on the PC. When they are done, rate the pictures blind in Rate."
        )
    ).to_be_visible()


def test_a_setting_is_tested_on_a_picked_picture(phone, gateway) -> None:
    item = gateway.publish("one")
    publish_learning(gateway, body())
    paired(phone, gateway)

    phone.goto("/#/create/tests/picture")
    phone.get_by_role("button", name="Test a setting on picture 1").click()

    expect(phone.get_by_role("heading", name="Test a setting on this picture")).to_be_visible()
    phone.get_by_label("From").fill("5")
    phone.get_by_label("To").fill("8")
    phone.get_by_label("Step").fill("1.5")
    expect(phone.get_by_text("Variations: 5 · 6.5 · 8")).to_be_visible()
    phone.get_by_label("Pictures per variation").select_option("2")
    expect(phone.get_by_text("6 pictures · 3 jobs · rate them in Rate")).to_be_visible()
    no_sideways_scroll(phone)

    phone.get_by_role("button", name="Ask the PC").click()
    prepared = latest(gateway, "learning_experiment", "prepare", phone)
    assert prepared["control_request"] == {
        "control": "learning_experiment",
        "target": {"item": item},
        "params": {
            "step": "prepare",
            "variable": "cfg_scale",
            "values": [5, 6.5, 8],
            "images_per_value": 2,
        },
    }
    shown = summary(
        gateway,
        "learning_experiment",
        "Test CFG Scale on this picture",
        3,
        "Tests CFG Scale on this picture's recipe: 5, 6.5, 8.",
    )
    gateway.acknowledge(prepared["record_id"], receipt={"action_summary": shown})
    expect(phone.get_by_text("3 jobs, joins the end of the queue")).to_be_visible()

    phone.get_by_role("button", name="Queue", exact=True).click()
    confirmed = latest(gateway, "learning_experiment", "confirm", phone)
    gateway.acknowledge(
        confirmed["record_id"], receipt={"job_ids": ["a" * 32] * 3, "action_summary": shown}
    )
    expect(
        phone.get_by_text(
            "3 jobs admitted on the PC. When they are done, rate the pictures blind in Rate."
        )
    ).to_be_visible()


def test_a_choice_is_ticked_and_a_refusal_comes_back_to_the_form(phone, gateway) -> None:
    gateway.publish("one")
    publish_learning(gateway, body())
    paired(phone, gateway)
    phone.goto("/#/create/tests/picture")
    phone.get_by_role("button", name="Test a setting on picture 1").click()

    phone.get_by_label("Vary").select_option("sampler")
    phone.get_by_label("Euler", exact=True).check()
    phone.get_by_role("button", name="Ask the PC").click()
    expect(phone.get_by_text("Choose 2 to 8 variations.")).to_be_visible()
    assert controls(gateway, "learning_experiment", "prepare") == []

    phone.get_by_label("DPM++ 2M").check()
    phone.get_by_role("button", name="Ask the PC").click()
    prepared = latest(gateway, "learning_experiment", "prepare", phone)
    assert prepared["control_request"]["params"]["values"] == ["Euler", "DPM++ 2M"]
    gateway.acknowledge(
        prepared["record_id"],
        outcome="refused",
        reason_code="action_unavailable",
        receipt={"detail": "recipe_not_variable"},
    )

    expect(phone.get_by_role("heading", name="Test a setting on this picture")).to_be_visible()
    expect(phone.locator(".sheet .error")).to_contain_text("Not possible")
    expect(phone.get_by_label("Vary")).to_have_value("sampler")


def test_with_the_gateway_out_of_reach_the_test_waits_for_the_pc(phone, gateway) -> None:
    gateway.publish("one")
    publish_learning(gateway, body())
    paired(phone, gateway)
    phone.goto("/#/create/tests/picture")
    phone.get_by_role("button", name="Test a setting on picture 1").click()
    phone.route("**/api/controls", lambda route: route.abort())

    phone.get_by_role("button", name="Ask the PC").click()
    expect(phone.get_by_text("The PC cannot be reached now.")).to_be_visible()
    phone.get_by_role("button", name="Wait for the PC").click()
    expect(phone.get_by_text("Saved; the PC makes the test when it is back")).to_be_visible()

    phone.unroute("**/api/controls")
    phone.evaluate("window.dispatchEvent(new Event('online'))")
    waiting = latest(gateway, "learning_experiment", "queue", phone)
    assert waiting["control_request"]["params"]["images_per_value"] == 2


def test_the_picture_view_is_unchanged_by_learning(phone, gateway) -> None:
    gateway.publish("one")
    paired_without = phone
    paired_without.set_viewport_size(viewport(PHONE))
    pair(phone, gateway, scopes=("review", "queue"))
    phone.get_by_role("button", name="Review all (1)").click()
    ready(phone)
    before = phone.locator(".stage").bounding_box()

    publish_learning(gateway, body())
    phone.evaluate("localStorage.removeItem('rg.section.learning')")
    phone.goto("/")
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.section.learning') !== null"),
        what="the learning section on the phone",
        page=phone,
    )
    phone.get_by_role("button", name="Review all (1)").click()
    ready(phone)
    after = phone.locator(".stage").bounding_box()

    assert after["height"] == before["height"] and after["width"] == before["width"]
    no_sideways_scroll(phone)


FINISH = "prp-" + "4" * 16
SITTING = "learn-" + "5" * 32


def listed(number: int, state: str, **changes: Any) -> dict[str, Any]:
    return {
        "id": f"sweep-{number}",
        "title": f"Steps on a lighthouse {number}",
        "variable": "Steps",
        "values": ["30", "50"],
        "state": state,
        "outcome": "Awaiting ratings",
        "images": 9,
        "rated": 0,
        "phone": False,
        "rate": "",
        **changes,
    }


def test_a_row_without_a_sitting_is_sent_to_to_rate_and_then_rated(phone, gateway) -> None:
    """LEARN-PHONE-RATE: the ``learned`` control's own ``rate`` act, then the row's ordinary Rate button."""

    waiting = listed(1, "review", send="a" * 24)
    publish_learning(gateway, body(finish=FINISH, experiments=[waiting]))
    paired(phone, gateway)
    phone.goto("/#/create/tests")
    row = phone.locator(".learn-row[data-experiment='sweep-1']")
    expect(row).to_contain_text("Ready to rate · 0 of 9 rated")
    expect(row.get_by_role("button", name="Rate", exact=True)).to_have_count(0)
    no_sideways_scroll(phone)

    row.get_by_role("button", name="Send to To rate").click()

    record = latest(gateway, "learned", "queue", phone)
    assert record["control_request"] == {
        "control": "learned",
        "target": {"proposal": FINISH},
        "params": {"step": "queue", "act": "rate", "experiment": "sweep-1", "revision": "a" * 24},
    }
    gateway.acknowledge(
        record["record_id"],
        receipt={"result": {"learned": {"act": "rate", "message": "Sent to To rate."}}},
    )
    publish_learning(gateway, body(finish=FINISH, experiments=[{**waiting, "send": "b" * 24}]))
    publish(gateway, score_task(SITTING))
    sent = listed(1, "review", rate=SITTING)
    publish_learning(gateway, body(finish=FINISH, experiments=[sent]))

    row.get_by_role("button", name="Rate", exact=True).click()
    wait_for(
        lambda: phone.url.endswith(f"#/rate/{SITTING}"), what="the sitting in To rate", page=phone
    )


def test_rows_say_closed_preparing_and_rated_only_on_the_pc(phone, gateway) -> None:
    rows = [
        listed(1, "closed", outcome="Needs execution review"),
        listed(2, "review", pc="Rated only on the PC, in the Learning tab."),
        listed(3, "review", rate=SITTING),
    ]
    publish_learning(gateway, body(finish=FINISH, experiments=rows))
    paired(phone, gateway)
    phone.goto("/#/create/tests")

    def row(number: int):
        return phone.locator(f".learn-row[data-experiment='sweep-{number}']")

    expect(row(1)).to_contain_text("Closed · 0 of 9 rated")
    expect(row(1)).not_to_contain_text("Ready to rate")
    expect(row(1).get_by_role("button")).to_have_count(0)
    expect(row(2)).to_contain_text("Rated only on the PC, in the Learning tab.")
    expect(row(2).get_by_role("button")).to_have_count(0)
    expect(row(3)).to_contain_text("Preparing the pictures for the phone")
    expect(row(3).get_by_role("button")).to_have_count(0)
    no_sideways_scroll(phone)
