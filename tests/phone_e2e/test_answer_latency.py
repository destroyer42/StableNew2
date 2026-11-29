"""PHONE-LATENCY in a real browser: the phone's read of its pending request is held by the gateway, so the PC's
answer shows the moment it arrives; against an older gateway that answers at once the phone keeps its 1 s pace."""

from __future__ import annotations

import time

from playwright.sync_api import expect

from tests.phone_e2e.harness import open_action, pair, wait_for
from tests.phone_e2e.test_compare_and_actions import actions, summary


def _prepared(phone, gateway) -> dict:
    gateway.publish("one")
    pair(phone, gateway, scopes=("review", "queue"))
    phone.get_by_role("button", name="Review all (1)").click()
    open_action(phone, "Fix face")
    (prepared,) = wait_for(lambda: actions(gateway, "prepare"), what="the prepare request")
    return prepared


def test_the_pcs_answer_shows_at_once_through_a_held_read(phone, gateway) -> None:
    prepared = _prepared(phone, gateway)
    path = f"/api/actions/{prepared['record_id']}"
    wait_for(lambda: path in gateway.requests, what="the phone reading its answer")
    time.sleep(2.5)
    assert gateway.requests.count(path) <= 2, "the read is held, not repeated every second"

    answered = time.monotonic()
    gateway.acknowledge(prepared["record_id"], receipt={"action_summary": summary(gateway)})
    expect(phone.get_by_text("ADetailer face pass on this image")).to_be_visible()
    assert time.monotonic() - answered < 1.0


def test_an_older_gateway_is_read_every_second_and_the_answer_still_shows(phone, gateway) -> None:
    prepared = _prepared(phone, gateway)
    path = f"/api/actions/{prepared['record_id']}"
    # An older gateway ignores ``wait`` and answers a pending request at once.
    gateway.answers[path] = (200, {"content-type": "application/json"}, b'{"state": "pending"}', 0)
    wait_for(lambda: path in gateway.requests, what="the phone reading its answer")
    gateway.store.close_waiters()  # the read already held by this gateway ends; the next ones meet the old one
    time.sleep(0.3)
    gateway.store.open_waiters()
    before = gateway.requests.count(path)
    time.sleep(3.0)
    asked = gateway.requests.count(path) - before
    assert 2 <= asked <= 5, f"about one read a second, not a busy loop ({asked})"

    del gateway.answers[path]
    gateway.acknowledge(prepared["record_id"], receipt={"action_summary": summary(gateway)})
    expect(phone.get_by_text("ADetailer face pass on this image")).to_be_visible()
