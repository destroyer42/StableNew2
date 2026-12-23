"""RATING-ANSWERS-KEPT: what is tapped or typed in a sitting stays with it while the screen is slow to change."""

from __future__ import annotations

from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, pair, wait_for
from tests.review_gateway_service.rating_samples import pair_task, publish

ANSWERS = "**/api/rating/tasks/*/answers"
UNSENT = "localStorage.getItem('rg.rating.unsent') || '{}'"


def go(phone: Any, address: str) -> None:
    phone.evaluate("(address) => { location.hash = address; }", address)


def tap_a(phone: Any) -> None:
    rows = phone.locator(".rt-options.choice")
    for row in (0, 1):
        rows.nth(row).locator("[data-value='A']").click()


def saved(gateway: Any, phone: Any, task_id: str) -> list[dict[str, Any]]:
    wait_for(lambda: phone.evaluate(UNSENT) == "{}", what="the answers to be sent", page=phone)
    reply = phone.evaluate(
        "(id) => fetch(`/api/rating/tasks/${id}`, {headers: {'X-Review-Gateway': '1'}}).then((answer) => answer.json())",
        task_id,
    )
    return reply["answers"]


def test_next_draws_the_next_pair_while_an_answer_is_still_being_sent(phone, gateway) -> None:
    publish(gateway, pair_task("demo-one"))
    pair(phone, gateway)
    held: list[Any] = []
    phone.context.route(ANSWERS, lambda route: held.append(route))

    go(phone, "#/rate/demo-one/0")
    expect(hook(phone, "rating.position")).to_have_text("1 of 2")
    tap_a(phone)
    hook(phone, "rating.next").click()
    expect(hook(phone, "rating.position")).to_have_text("2 of 2")
    tap_a(phone)
    expect(phone.locator("#rt-submit")).to_be_enabled()

    for route in held:
        route.continue_()
    phone.context.unroute(ANSWERS)
    answers = saved(gateway, phone, "demo-one")
    assert sorted((a["item_id"], len(a["values"])) for a in answers) == [("p01", 2), ("p02", 2)]


def test_a_note_still_being_typed_stays_with_its_own_sitting(phone, gateway) -> None:
    for task_id in ("demo-one", "demo-two"):
        publish(gateway, pair_task(task_id))
    pair(phone, gateway)

    go(phone, "#/rate/demo-one/0")
    expect(hook(phone, "rating.position")).to_have_text("1 of 2")
    phone.locator(".rt-notes").press_sequentially("for the first")
    go(phone, "#/rate/demo-two/1")
    expect(hook(phone, "rating.position")).to_have_text("2 of 2")
    phone.wait_for_timeout(1200)  # the note is written a moment after the last key

    assert [a["notes"] for a in saved(gateway, phone, "demo-one")] == ["for the first"]
    assert saved(gateway, phone, "demo-two") == []


def test_a_tap_while_the_list_is_still_loading_is_kept(phone, gateway) -> None:
    publish(gateway, pair_task("demo-one"))
    pair(phone, gateway)
    go(phone, "#/rate/demo-one/0")
    expect(hook(phone, "rating.position")).to_have_text("1 of 2")

    held: list[Any] = []
    phone.context.route("**/api/rating/tasks", lambda route: held.append(route))
    go(phone, "#/rate")
    wait_for(lambda: held, what="the list to be asked for", page=phone)
    tap_a(phone)

    for route in held:
        route.continue_()
    phone.context.unroute("**/api/rating/tasks")
    answers = saved(gateway, phone, "demo-one")
    assert [(a["item_id"], len(a["values"])) for a in answers] == [("p01", 2)]


SUBMIT = "**/api/rating/tasks/*/submit"


def test_a_screen_opened_while_a_sitting_is_being_submitted_stays(phone, gateway) -> None:
    for task_id in ("demo-one", "demo-two"):
        publish(gateway, pair_task(task_id))
    pair(phone, gateway)

    go(phone, "#/rate/demo-one/0")
    expect(hook(phone, "rating.position")).to_have_text("1 of 2")
    tap_a(phone)
    hook(phone, "rating.next").click()
    expect(hook(phone, "rating.position")).to_have_text("2 of 2")
    tap_a(phone)

    held: list[Any] = []
    phone.context.route(SUBMIT, lambda route: held.append(route))
    phone.locator("#rt-submit").click()
    hook(phone, "rating.submit-confirm").click()
    wait_for(lambda: held, what="the submission to be sent", page=phone)
    go(phone, "#/rate/demo-two/1")
    expect(hook(phone, "rating.position")).to_have_text("2 of 2")

    held[0].continue_()
    expect(phone.locator("#toast")).to_contain_text("Submitted")
    expect(hook(phone, "rating.position")).to_have_text("2 of 2")
    assert phone.evaluate("location.hash") == "#/rate/demo-two/1"
