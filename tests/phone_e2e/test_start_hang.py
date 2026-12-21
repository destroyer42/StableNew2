"""PHONE-START-HANG in a real browser: a phone request the gateway never answers must not freeze Review, Queue and More.

The start-up call (``/api/start``) is what every tab's first reads wait behind (PHONE-UX-21B); one that never settles
froze the tabs that read the sections or the session. Now the call has its own short wait, a read has a limit, and a
tab that has drawn nothing yet says it is loading. The gateway here answers a request after ``STALLED`` seconds, which
is longer than the whole test waits: for the page it is a request that never comes back.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, pair, wait_for

JSON = {"content-type": "application/json"}
STALLED = (
    25  # seconds the gateway keeps a request before it answers: longer than anything below waits
)
START_WAIT_MS = 6_000  # core/start.js START_MS
READ_LIMIT_MS = 15_000  # core/api.js READ_MS
SLACK_MS = 6_000  # for a slow runner

TABS = ("#/", "#/queue", "#/more")


def cold_open(phone, address: str) -> None:
    """A phone that has no saved lists (so nothing is drawn before the answers), opened on ``address``."""

    phone.evaluate("localStorage.removeItem('rg.start')")
    phone.evaluate(f"location.hash = {address!r}")
    phone.reload()


def screen_has_drawn(phone, address: str) -> None:
    """The tab shows something of its own (or the Try again screen), and not the loading text."""

    expect(hook(phone, "core.loading")).to_have_count(0, timeout=START_WAIT_MS + SLACK_MS)
    if address == "#/":
        # Review: the home lists, or the one reply when there are none
        expect(
            phone.locator("[data-hook='inbox.nothing-yet'], [data-hook='core.try-again']")
        ).to_be_visible()
    elif address == "#/more":
        expect(hook(phone, "core.more-phone")).to_be_visible()
    else:
        expect(phone.locator("#view > *").first).to_be_visible()
        expect(hook(phone, "core.unreachable").or_(hook(phone, "core.try-again"))).to_have_count(0)


@pytest.mark.parametrize("address", TABS)
def test_a_start_call_that_never_answers_does_not_freeze_the_tab(phone, gateway, address) -> None:
    pair(phone, gateway, scopes=("review", "queue"))
    gateway.answers["/api/start"] = (200, JSON, b"{}", STALLED)
    cold_open(phone, address)
    # the person sees that it is loading while the tab waits, not the old screen or a blank one
    expect(hook(phone, "core.loading")).to_be_visible(timeout=3_000)
    screen_has_drawn(phone, address)


def test_a_session_read_that_never_answers_does_not_freeze_more_and_is_asked_again(
    phone, gateway
) -> None:
    pair(phone, gateway, scopes=("review", "queue"))
    gateway.answers["/api/start"] = (
        404,
        JSON,
        b'{"error": "not_found"}',
        0,
    )  # the grants come from their own read
    gateway.answers["/api/session"] = (200, JSON, b'{"scopes": ["review", "queue"]}', STALLED)
    cold_open(phone, "#/more")
    expect(hook(phone, "core.loading")).to_be_visible(timeout=3_000)
    expect(hook(phone, "core.more-phone")).to_be_visible(timeout=READ_LIMIT_MS + SLACK_MS)
    expect(hook(phone, "core.loading")).to_have_count(0)

    # the answer is back: the next screen asks for the grants again
    del gateway.answers["/api/session"]
    asked = gateway.requests.count("/api/session")
    hook(phone, "tabs.create").click()
    expect(phone.locator("#view > *").first).to_be_visible()
    hook(phone, "tabs.more").click()
    expect(hook(phone, "core.more-phone")).to_be_visible()
    wait_for(
        lambda: gateway.requests.count("/api/session") > asked,
        what="the grants asked for again",
        page=phone,
    )
