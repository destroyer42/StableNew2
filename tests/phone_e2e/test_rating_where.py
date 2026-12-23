"""RATING-LOOP-2 in a real browser: To Rate says where a set is: on this phone only, on its way, or at the PC."""

from __future__ import annotations

from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, pair, wait_for
from tests.review_gateway_service.rating_samples import acknowledgement, pair_task, publish

ANSWERS = "**/api/rating/tasks/*/answers"
UNSENT = "localStorage.getItem('rg.rating.unsent') || '{}'"


def go(phone: Any, address: str) -> None:
    phone.evaluate("(address) => { location.hash = address; }", address)


def answer_all(phone: Any, task_id: str) -> None:
    for number in (0, 1):
        go(phone, f"#/rate/{task_id}/{number}")
        expect(hook(phone, "rating.position")).to_have_text(f"{number + 1} of 2")
        rows = phone.locator(".rt-options.choice")
        for row in (0, 1):
            rows.nth(row).locator("[data-value='A']").click()


def submit(phone: Any, gateway: Any, waiting: int) -> list[dict[str, Any]]:
    phone.locator("#rt-submit").click()
    hook(phone, "rating.submit-confirm").click()
    return wait_for(
        lambda: len(found := gateway.rating_submissions()) == waiting and found,
        what="the submission",
        page=phone,
    )


def card(phone: Any, task_id: str) -> Any:
    return phone.locator(f"[data-hook='rating.set'][data-task='{task_id}']")


def state(phone: Any, task_id: str) -> Any:
    return card(phone, task_id).locator("[data-hook='rating.state']")


def test_a_set_goes_from_this_phone_to_on_its_way_to_the_pc_has_it(phone, gateway) -> None:
    for task_id in ("demo-one", "demo-two"):
        publish(gateway, pair_task(task_id))
    publish(gateway, pair_task("demo-desk"))
    gateway.rating_task(pair_task("demo-desk", state="done"))
    pair(phone, gateway)

    # Answered while the gateway takes nothing: on this phone only, and not "on its way".
    phone.context.route(ANSWERS, lambda route: route.abort("internetdisconnected"))
    answer_all(phone, "demo-one")
    go(phone, "#/rate")
    only = "[data-hook='rating.phone-only']"
    expect(card(phone, "demo-one").locator(only)).to_have_text("saved on this phone only")
    expect(card(phone, "demo-two").locator(only)).to_have_count(0)
    expect(hook(phone, "rating.on-way")).to_have_count(0)

    phone.context.unroute(ANSWERS)
    phone.evaluate("window.dispatchEvent(new Event('online'))")
    wait_for(lambda: phone.evaluate(UNSENT) == "{}", what="the answers to be sent", page=phone)

    go(phone, "#/rate/demo-one")
    (first,) = submit(phone, gateway, 1)
    expect(state(phone, "demo-one")).to_have_text("on its way")
    expect(card(phone, "demo-one").locator(only)).to_have_count(0)
    expect(hook(phone, "rating.on-way")).to_contain_text("1 set on its way")

    answer_all(phone, "demo-two")
    submit(phone, gateway, 2)
    expect(hook(phone, "rating.on-way")).to_contain_text("2 sets on their way")

    # The PC has read both (as above); only its "applied" makes one of them received.
    reply = gateway.sync.post(
        "/sync/v1/rating-acknowledgements", json=acknowledgement(first["submission_id"])
    )
    assert reply.status_code == 200, reply.text
    go(phone, "#/rate/demo-one")
    expect(hook(phone, "rating.result")).to_have_text("Sent, the PC has it.")
    go(phone, "#/rate/demo-two")
    expect(hook(phone, "rating.result")).to_contain_text("not confirmed")
    go(phone, "#/rate")
    expect(state(phone, "demo-one")).to_have_text("sent, the PC has it")
    expect(state(phone, "demo-two")).to_have_text("on its way")
    expect(state(phone, "demo-desk")).to_have_text("done")
    expect(hook(phone, "rating.on-way")).to_contain_text("1 set on its way")


def test_without_a_connection_to_rate_says_what_this_phone_still_holds(phone, gateway) -> None:
    publish(gateway, pair_task("demo-one"))
    pair(phone, gateway)
    phone.context.route("**/api/rating/**", lambda route: route.abort("internetdisconnected"))
    phone.evaluate(
        """localStorage.setItem('rg.rating.unsent', JSON.stringify({'demo-one|p01|':
        {item_id: 'p01', clip_id: '', values: {motion: 'A', stable: 'A'}, notes: ''}}))"""
    )
    go(phone, "#/rate")
    expect(hook(phone, "rating.offline-held")).to_contain_text("1 set")

    phone.context.unroute("**/api/rating/**")
    hook(phone, "core.try-again").click()
    expect(card(phone, "demo-one")).to_be_visible()
    wait_for(lambda: phone.evaluate(UNSENT) == "{}", what="the answer to be sent", page=phone)


def test_a_gateway_that_does_not_say_received_keeps_the_plain_wording(phone, gateway) -> None:
    publish(gateway, pair_task("demo-one"))
    gateway.rating_task(pair_task("demo-one", state="done"))
    pair(phone, gateway)

    def older(route: Any) -> None:
        reply = route.fetch()
        body = reply.json()
        for task in body["tasks"]:
            del task["received"]
        route.fulfill(response=reply, json=body)

    phone.context.route("**/api/rating/tasks", older)
    go(phone, "#/rate")
    expect(state(phone, "demo-one")).to_have_text("done")
