"""FARM-6A in a real browser: the job open on the Mac in the Queue tab, Check again, and the release with its questions."""

from __future__ import annotations

from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import hook
from tests.phone_e2e.test_queue_tab import (
    answer,
    controls,
    next_request,
    open_queue,
    params,
    snapshot,
)

JOB = "job-mac-1"


def hold(**changes: Any) -> dict[str, Any]:
    return {
        "job": JOB,
        "reason": "The Mac has not returned a result yet",
        "since": "2026-01-01T00:00:00.000Z",
        "late": False,
        "unreadable": False,
        **changes,
    }


def test_the_hold_shows_reason_and_age_and_check_again_confirms_itself(phone, gateway) -> None:
    open_queue(phone, gateway, snapshot(mac_hold=hold()))
    box = hook(phone, "queue.mac-hold")
    expect(box).to_contain_text("The Mac has not returned a result yet.")
    expect(box).to_contain_text("open for")

    hook(phone, "queue.mac-check").click()
    prepare = next_request(phone, gateway)
    assert params(prepare) == ({"job": JOB}, {"step": "prepare", "op": "mac_check"})
    answer(gateway, prepare, "Check again")
    confirm = next_request(phone, gateway)
    assert params(confirm)[1]["step"] == "confirm"
    answer(gateway, confirm, "Check again")
    expect(phone.locator("#toast")).to_have_text("The PC is looking at the Mac")


def test_a_release_waits_for_the_owner(phone, gateway) -> None:
    open_queue(phone, gateway, snapshot(mac_hold=hold(late=True)))
    hook(phone, "queue.mac-release").click()
    prepare = next_request(phone, gateway)
    assert params(prepare)[1]["op"] == "mac_release"
    answer(gateway, prepare, "Release this Mac job")
    expect(hook(phone, "queue.mac-go")).to_have_text("Release")
    assert controls(gateway) == []  # nothing is confirmed before the press
    hook(phone, "queue.mac-go").click()
    confirm = next_request(phone, gateway)
    assert params(confirm)[1]["step"] == "confirm"
    answer(gateway, confirm, "Release this Mac job")
    expect(phone.locator("#toast")).to_have_text("Released")


def test_an_unreadable_record_is_asked_twice(phone, gateway) -> None:
    open_queue(phone, gateway, snapshot(mac_hold=hold(late=True, unreadable=True)))
    hook(phone, "queue.mac-release").click()
    first = next_request(phone, gateway)
    answer(gateway, first, "Release this Mac job")
    expect(hook(phone, "queue.mac-go")).to_have_text("Continue")
    hook(phone, "queue.mac-go").click()
    second = next_request(phone, gateway)
    assert params(second) == ({"job": JOB}, {"step": "prepare", "op": "mac_release_unreadable"})
    answer(gateway, second, "Release a job with an unreadable record")
    expect(hook(phone, "queue.mac-go")).to_have_text("Release anyway")
    hook(phone, "queue.mac-go").click()
    confirm = next_request(phone, gateway)
    assert params(confirm)[1]["op"] == "mac_release_unreadable"
    assert params(confirm)[1]["prepared_record"] == second["record_id"]


def test_an_older_pc_shows_nothing(phone, gateway) -> None:
    open_queue(phone, gateway, snapshot())
    expect(hook(phone, "queue.mac-hold")).to_have_count(0)
