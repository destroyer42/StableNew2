"""FARM-2B-3 in a real browser: the switch for one job on each computer, off with its reason, and on once it may be."""

from __future__ import annotations

from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import hook
from tests.phone_e2e.test_queue_tab import (
    controls,
    next_request,
    open_queue,
    params,
    snapshot,
)

REASON = "Not yet: a reason from the PC."


def state(**changes: Any) -> dict[str, Any]:
    return {"on": False, "available": True, "reason": "", **changes}


def test_it_is_off_with_the_pcs_reason_and_cannot_be_pressed(phone, gateway) -> None:
    open_queue(phone, gateway, snapshot(two_slots=state(available=False, reason=REASON)))
    expect(hook(phone, "queue.two-slots-reason")).to_have_text(REASON)
    expect(hook(phone, "queue.two-slots-switch")).to_be_disabled()
    assert controls(gateway) == []


def test_turning_it_on_waits_for_the_owner(phone, gateway) -> None:
    open_queue(phone, gateway, snapshot(two_slots=state()))
    expect(hook(phone, "queue.two-slots-reason")).to_have_count(0)
    hook(phone, "queue.two-slots-switch").click()
    prepare = next_request(phone, gateway)
    assert params(prepare)[1] == {"step": "prepare", "op": "two_slots_on"}


def test_a_pc_that_does_not_know_it_shows_nothing(phone, gateway) -> None:
    open_queue(phone, gateway, snapshot())
    expect(hook(phone, "queue.two-slots")).to_have_count(0)
