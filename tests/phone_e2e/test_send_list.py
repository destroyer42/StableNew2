"""PHONE-UX-23: the send list in a real browser: moved from the old store, kept over a restart, and sent by the service
worker. The failures halfway and the races are in ``tests/review_gateway_service/test_outbox_js.py``."""

from __future__ import annotations

from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import WAITING, decisions, pair, ready, release_held, wait_for

CHIP = '[data-hook="core.status-chip"]'


def keys(gateway: Any) -> list[str]:
    return [record["idempotency_key"] for record in decisions(gateway.outbox())]


def test_what_an_older_version_left_waiting_is_moved_and_sent_once(phone, gateway) -> None:
    item = gateway.publish("one")
    pair(phone, gateway)
    entry = {"library_id": item["library_id"], "sha256": item["sha256"], "verdict": "keep"}
    entry |= {"favorite": False, "tags": [], "idempotency_key": "e" * 32}
    phone.route("**/api/decisions", lambda route: route.abort("internetdisconnected"))
    phone.evaluate("(e) => localStorage.setItem('rg.unsent', JSON.stringify([e]))", entry)

    phone.reload()
    expect(phone.locator(CHIP)).to_have_text("Saved on this phone (1)")
    assert phone.evaluate("localStorage.getItem('rg.unsent')") is None
    phone.reload()  # and from the new store
    expect(phone.locator(CHIP)).to_have_text("Saved on this phone (1)")

    phone.unroute("**/api/decisions")
    phone.evaluate("window.dispatchEvent(new Event('online'))")
    expect(phone.locator(CHIP)).to_be_hidden()
    assert keys(gateway) == [entry["idempotency_key"]]


def test_the_worker_sends_what_the_page_could_not_and_the_page_hears_of_it(phone, gateway) -> None:
    gateway.publish("one")
    pair(phone, gateway)
    phone.evaluate("async () => { await navigator.serviceWorker.ready; }")
    phone.route("**/api/decisions", lambda route: route.abort("internetdisconnected"))  # the page's
    phone.get_by_role("button", name="Review all (1)").click()
    ready(phone)
    phone.get_by_role("button", name="Keep", exact=True).click()
    release_held(phone)
    expect(phone.locator(CHIP)).to_have_text("Saved on this phone (1)")
    (waiting,) = phone.evaluate(WAITING, "rg.unsent")

    (worker,) = phone.context.service_workers
    worker.evaluate("() => sendWaiting()")  # what Background Sync calls

    expect(phone.locator(CHIP)).to_be_hidden()
    phone.unroute("**/api/decisions")
    phone.evaluate("window.dispatchEvent(new Event('online'))")
    wait_for(lambda: phone.evaluate(WAITING, "rg.unsent") == [], what="an empty list", page=phone)
    assert keys(gateway) == [waiting["idempotency_key"]]
