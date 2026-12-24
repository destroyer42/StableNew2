"""PHONE-CREATE-REDRAW in a real browser: a Create screen drawn before the page knows what this phone may do.

The start-up call is answered as an older gateway would (404) and the session is held back, so the screen is drawn
with no grants; then the session answers, and nothing else changes.
"""

from __future__ import annotations

from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, pair, wait_for


def drawn_without_grants(phone: Any, gateway: Any, scopes: tuple[str, ...]) -> list[Any]:
    """Create on screen with the session's answer still out. Returns the held reads."""

    gateway.publish("one")
    pair(phone, gateway, scopes=scopes)
    hook(phone, "tabs.create").click()
    expect(hook(phone, "create.item")).to_be_visible()
    held: list[Any] = []
    phone.route("**/api/start*", lambda route: route.fulfill(status=404, json={"error": "none"}))
    phone.route("**/api/session", lambda route: held.append(route))
    phone.evaluate("localStorage.removeItem('rg.start')")  # the last start's grants
    phone.reload()
    expect(hook(phone, "create.item")).to_have_attribute("aria-disabled", "true")
    wait_for(lambda: held, what="the session read", page=phone)
    return held


def answer(phone: Any, held: list[Any]) -> None:
    with phone.expect_response("**/api/session"):
        for route in held:
            route.continue_()
    phone.evaluate("new Promise((done) => setTimeout(done, 100))")


@pytest.mark.parametrize("scopes", [("review", "queue"), ("review",)])
def test_the_cards_follow_the_grants_when_they_arrive(phone, gateway, scopes) -> None:
    answer(phone, drawn_without_grants(phone, gateway, scopes))
    card = hook(phone, "create.item")
    if "queue" in scopes:
        expect(card).not_to_have_attribute("aria-disabled", "true")
    else:
        expect(card).to_have_attribute("aria-disabled", "true")


def test_a_field_with_text_is_not_drawn_over(phone, gateway) -> None:
    held = drawn_without_grants(phone, gateway, ("review", "queue"))
    phone.evaluate(
        "document.getElementById('view').append(Object.assign(document.createElement('textarea'), {value: 'kept'}))"
    )
    answer(phone, held)
    expect(phone.locator("#view textarea")).to_have_value("kept")
