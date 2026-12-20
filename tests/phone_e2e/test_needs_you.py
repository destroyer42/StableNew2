"""PHONE-UX-17B in a real browser: the "Needs you" strip on Review home. It is there only when something is, and each
entry opens its place."""

from __future__ import annotations

import json
from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, label, pair
from tests.review_gateway_service.rating_samples import choice_task

HEAD = "a" * 40
MAIN = "b" * 40
NOTICE = "The job database backup is on C: only."


def refuse(phone: Any, count: int) -> None:
    """Put refused decisions on the phone's own list, as another tab would, and let the page notice."""
    entries = [
        {
            "library_id": f"lib-{index}",
            "sha256": "a" * 64,
            "verdict": "keep",
            "favorite": False,
            "tags": [],
            "idempotency_key": f"{index:032d}",
            "reason": "invalid_record",
        }
        for index in range(count)
    ]
    phone.evaluate("(r) => localStorage.setItem('rg.rejected', JSON.stringify(r))", entries)


def status_with(phone: Any, **pc: Any) -> None:
    """The gateway's own status answer, with the PC's part filled in."""

    def answer(route: Any) -> None:
        response = route.fetch()
        body = response.json()
        shown = body if "cache" in body else body.get("status")
        if shown and shown.get("pc"):
            shown["pc"].update(pc)
        route.fulfill(response=response, body=json.dumps(body))

    phone.route("**/api/status", answer)
    phone.route("**/api/start?*", answer)


def test_home_shows_no_strip_while_nothing_needs_the_owner(phone, gateway) -> None:
    gateway.publish("one")
    with_rating = lambda response: response.url.endswith("/api/rating/tasks")  # noqa: E731
    with phone.expect_response(with_rating):
        pair(phone, gateway)

    expect(hook(phone, "inbox.review-all")).to_be_visible()
    expect(hook(phone, "inbox.needs")).to_be_hidden()
    expect(hook(phone, "rating.needs")).to_have_count(0)


def test_tests_to_rate_and_refused_decisions_stand_in_the_strip_and_open_their_place(
    phone, gateway
) -> None:
    gateway.publish("one")
    gateway.rating_task(choice_task())
    pair(phone, gateway)

    strip = hook(phone, "inbox.needs")
    expect(strip.locator("h2")).to_have_text(label("inbox.needs.title"))
    rate = hook(strip, "rating.needs")
    expect(rate).to_have_text(label("rating.waiting", n=1))
    expect(hook(strip, "inbox.needs-not-saved")).to_have_count(0)
    rate.click()
    assert phone.evaluate("location.hash") == "#/rate"
    hook(phone, "core.back").click()

    refuse(phone, 2)
    phone.reload()
    saved = hook(strip, "inbox.needs-not-saved")
    expect(saved).to_contain_text(label("inbox.needs.not_saved", n=2))
    saved.click()
    expect(hook(phone, "core.rejected-row")).to_have_count(2)


def test_the_strip_offers_the_pc_update_to_a_phone_that_may_start_it(phone, gateway) -> None:
    gateway.pc_status(HEAD, MAIN)
    pair(phone, gateway, scopes=("review", "queue", "admin"))

    update = hook(phone, "status.update-ready")
    expect(update).to_contain_text(label("status.update_changes", n=3))
    update.click()
    expect(hook(phone, "status.pc")).to_contain_text("PC last reported")


def test_a_warning_from_the_pc_is_shown_in_full_to_a_phone_that_may_not_update(
    phone, gateway
) -> None:
    gateway.pc_status(HEAD, MAIN)
    status_with(phone, notices=[NOTICE])
    pair(phone, gateway)

    warning = hook(phone, "status.pc-notice")
    expect(warning).to_contain_text(label("status.pc_warning"))
    expect(warning).to_contain_text(NOTICE)
    expect(hook(phone, "status.update-ready")).to_have_count(0)
