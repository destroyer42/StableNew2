"""PHONE-UX-21B in a real browser: a warm open makes the one start-up call and not the dozens it made before.

Before: 17 ``/api/*`` calls with the review grant and 34 with queue access (the count of PHONE-UX-21A's session), 13 of
them ``/api/session``. The bounds below are what the page may make now; they are upper bounds with room, and a new
read at start-up has to be made part of ``/api/start`` instead of raising them.
"""

from __future__ import annotations

import time

from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, label, pair

REVIEW_ONLY_MOST = 10
QUEUE_ACCESS_MOST = 14
QUIET = (
    "/api/events",
    "/api/media",
    "/api/start-pictures",
)  # the stream and the pictures are not start-up reads


def warm_open(phone, gateway) -> list[str]:
    """The ``/api/*`` paths asked for by one reload of an already paired phone, once its home is on screen."""

    before = len(gateway.requests)
    phone.reload()
    expect(hook(phone, "core.title")).to_have_text(label("core.review"))
    time.sleep(1.5)  # what is asked for just after the first screen counts too
    return [
        path
        for path in gateway.requests[before:]
        if path.startswith("/api/") and not path.startswith(QUIET)
    ]


def test_a_warm_open_with_review_access_makes_the_one_start_call(phone, gateway) -> None:
    pair(phone, gateway)
    time.sleep(1.0)
    calls = warm_open(phone, gateway)
    assert calls.count("/api/start") == 1, calls
    assert calls.count("/api/session") == 0, calls  # the start call brings it
    assert calls.count("/api/status") <= 1, calls
    assert not [path for path in calls if path.startswith("/api/catalog/")], calls
    assert len(calls) <= REVIEW_ONLY_MOST, calls


def test_a_warm_open_with_queue_access_makes_the_one_start_call(phone, gateway) -> None:
    pair(phone, gateway, scopes=("review", "queue"))
    time.sleep(1.0)
    calls = warm_open(phone, gateway)
    assert calls.count("/api/start") == 1, calls
    assert calls.count("/api/session") == 0, calls  # the start call brings it
    assert len(calls) <= QUEUE_ACCESS_MOST, calls


def test_a_gateway_without_the_start_call_is_read_as_before(phone, gateway) -> None:
    pair(phone, gateway)
    gateway.answers["/api/start"] = (
        404,
        {"content-type": "application/json"},
        b'{"error": "not_found"}',
        0,
    )
    calls = warm_open(phone, gateway)
    assert calls.count("/api/start") == 1, calls
    assert "/api/sections" in calls and "/api/status" in calls, calls
    assert calls.count("/api/session") == 1, calls  # one read, shared by all who ask
