"""TO-RATE-FLOW in a real browser: an empty To rate list says why, and a set being made ready shows beside open ones."""

from __future__ import annotations

from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, pair
from tests.review_gateway_service.rating_samples import pair_task, publish

TASKS = "**/api/rating/tasks"


def say(phone: Any, tasks: list[dict[str, Any]] | None = None, **outlook: Any) -> None:
    """What the gateway answers; ``tests/app/test_rating_prepared.py`` checks that it does."""

    body: dict[str, Any] = {"tasks": tasks or [], "waiting": 0}
    if outlook:
        base = {"preparing": 0, "files_left": 0, "away_since": None}
        body["outlook"] = {**base, **outlook}
    phone.context.unroute(TASKS)
    phone.context.route(TASKS, lambda route: route.fulfill(json=body))
    phone.evaluate("() => { location.hash = '#/more'; }")
    phone.evaluate("() => { location.hash = '#/rate'; }")


@pytest.mark.parametrize(
    ("outlook", "words"),
    [
        ({}, "Nothing to rate. New sets appear after the PC syncs."),
        ({"reason": "none_prepared"}, "Nothing to rate. No set is prepared."),
        (
            {"reason": "preparing", "preparing": 1, "files_left": 3},
            "Nothing to rate. A set is being made ready: 3 files left.",
        ),
        (
            {"reason": "refused", "detail": "refused"},
            "Nothing to rate. A set could not be sent: the phone site did not accept it.",
        ),
        (
            {"reason": "skipped", "detail": "files_gone"},
            "Nothing to rate. A prepared set was skipped: its files are gone.",
        ),
    ],
)
def test_an_empty_list_says_why(phone, gateway, outlook: dict[str, Any], words: str) -> None:
    pair(phone, gateway)
    say(phone, **outlook)
    expect(hook(phone, "rating.empty")).to_have_text(words)


def test_an_empty_list_says_since_when_the_pc_is_away(phone, gateway) -> None:
    pair(phone, gateway)
    say(phone, reason="none_prepared", away_since="2026-12-23T10:00:00Z")
    expect(hook(phone, "rating.empty")).to_contain_text("The PC has not been heard from since ")
    expect(hook(phone, "rating.empty")).to_contain_text("2026")


def test_a_set_being_made_ready_shows_beside_an_open_one(phone, gateway) -> None:
    publish(gateway, pair_task("demo-one"))
    reply = gateway.sync.post(
        "/sync/v1/rating-outlook",
        json={
            "schema_version": "stablenew.review-gateway-sync.v1",
            "type": "rating_outlook",
            "reason": "preparing",
            "preparing": 1,
            "files_left": 1,
        },
    )
    assert reply.status_code == 200, reply.text
    assert gateway.sync.get("/sync/v1/outbox").status_code == 200
    pair(phone, gateway)
    phone.evaluate("() => { location.hash = '#/rate'; }")
    expect(hook(phone, "rating.preparing")).to_have_text("A set is being made ready: 1 file left.")
    expect(hook(phone, "rating.empty")).to_have_count(0)
    expect(hook(phone, "rating.set")).to_have_count(1)
