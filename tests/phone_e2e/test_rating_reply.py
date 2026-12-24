"""PHONE-RATING-STATE in a real browser: what Submit says follows the gateway's reply, not the fact that something was sent."""

from __future__ import annotations

from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, pair, wait_for
from tests.review_gateway_service.rating_samples import acknowledgement, pair_task, publish

SUBMIT = "**/api/rating/tasks/*/submit"
LOST = "Could not submit; try again."


def go(phone: Any, address: str) -> None:
    phone.evaluate("(address) => { location.hash = address; }", address)


def answer_all(phone: Any, task_id: str) -> None:
    for number in (0, 1):
        go(phone, f"#/rate/{task_id}/{number}")
        expect(hook(phone, "rating.position")).to_have_text(f"{number + 1} of 2")
        rows = phone.locator(".rt-options.choice")
        for row in (0, 1):
            rows.nth(row).locator("[data-value='A']").click()
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.rating.unsent') || '{}'") == "{}",
        what="the answers to be sent",
        page=phone,
    )


def tap_submit(phone: Any) -> None:
    phone.locator("#rt-submit").click()
    hook(phone, "rating.submit-confirm").click()


def state(phone: Any, task_id: str) -> Any:
    card = phone.locator(f"[data-hook='rating.set'][data-task='{task_id}']")
    return card.locator("[data-hook='rating.state']")


def test_a_submit_the_gateway_takes_says_submitted(phone, gateway) -> None:
    publish(gateway, pair_task("demo-one"))
    pair(phone, gateway)
    answer_all(phone, "demo-one")

    tap_submit(phone)
    expect(phone.locator("#toast")).to_have_text("Submitted. The PC records it when it next syncs.")
    expect(state(phone, "demo-one")).to_have_text("on its way")


@pytest.mark.parametrize(
    ("outcome", "fields", "words", "chip"),
    [
        ("applied", {}, "The PC has recorded your answers.", "sent, the PC has it"),
        (
            "refused",
            {"reason_code": "write_failed"},
            "The PC did not accept these answers. The list says why.",
            "not accepted",
        ),
    ],
)
def test_a_resend_after_a_lost_reply_says_what_the_pc_did(
    phone, gateway, outcome, fields, words, chip
) -> None:
    publish(gateway, pair_task("demo-one"))
    pair(phone, gateway)
    answer_all(phone, "demo-one")

    def lose_the_reply(route: Any) -> None:
        route.fetch()  # the gateway takes it; the phone never hears so
        route.abort("connectionreset")

    phone.context.route(SUBMIT, lose_the_reply)
    tap_submit(phone)
    expect(phone.locator("#toast")).to_have_text(LOST)
    phone.context.unroute(SUBMIT)
    [sent] = gateway.rating_submissions()
    reply = gateway.sync.post(
        "/sync/v1/rating-acknowledgements",
        json=acknowledgement(sent["submission_id"], outcome, **fields),
    )
    assert reply.status_code == 200, reply.text

    tap_submit(phone)  # the same request again
    expect(phone.locator("#toast")).to_have_text(words)
    expect(state(phone, "demo-one")).to_have_text(chip)


@pytest.mark.parametrize("pc_state", ["done", "withdrawn"])
def test_a_set_the_pc_closed_under_the_open_screen_is_not_called_submitted(
    phone, gateway, pc_state
) -> None:
    publish(gateway, pair_task("demo-one"))
    pair(phone, gateway)
    answer_all(phone, "demo-one")
    gateway.rating_task(pair_task("demo-one", state=pc_state))

    tap_submit(phone)
    expect(phone.locator("#toast")).to_have_text("This set is closed. Nothing was sent.")
    expect(hook(phone, "core.title")).to_have_text("To rate")
    assert gateway.rating_submissions() == []


def test_a_set_already_submitted_elsewhere_says_so(phone, gateway) -> None:
    publish(gateway, pair_task("demo-one"))
    pair(phone, gateway)
    answer_all(phone, "demo-one")
    status = phone.evaluate(
        """() => fetch("/api/rating/tasks/demo-one/submit", { method: "POST",
          headers: { "X-Review-Gateway": "1", "Content-Type": "application/json" },
          body: JSON.stringify({ idempotency_key: "submitted-elsewhere-0001" }) }).then((r) => r.status)"""
    )
    assert status == 200

    tap_submit(phone)
    expect(phone.locator("#toast")).to_have_text(
        "Already submitted. The PC has not confirmed it yet."
    )
    expect(state(phone, "demo-one")).to_have_text("on its way")
    assert len(gateway.rating_submissions()) == 1
