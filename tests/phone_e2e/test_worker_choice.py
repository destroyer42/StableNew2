"""FARM-PHONE-WORKER-CHOICE in a real browser: This PC or the Mac in a pack run's check step."""

from __future__ import annotations

from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, wait_for
from tests.phone_e2e.test_run_pack import (
    REVISION,
    controls,
    open_pack,
    publish_pack,
    put_section,
)

WHY = "A reason in the PC's words."


def start(phone, gateway, *, offered: bool | None = True, here: bool = True) -> None:
    publish_pack(gateway)
    if offered is not None:
        put_section(gateway, "worker_choice", {"offered": offered})
    if here:
        gateway.outbox_page()  # the PC has just been there
    open_pack(phone, gateway)
    if offered is not None:
        wait_for(
            lambda: phone.evaluate("localStorage.getItem('rg.section.worker_choice') !== null"),
            what="the choice on the phone",
            page=phone,
        )
    phone.get_by_label("Row 1", exact=True).check()
    hook(phone, "create.go").click()


def prepared(phone, gateway, count: int = 1) -> dict[str, Any]:
    found = wait_for(
        lambda: len(controls(gateway, "prepare")) >= count and controls(gateway, "prepare"),
        what="the prepare",
        page=phone,
    )
    return found[-1]


def check(gateway, record: dict[str, Any], worker: dict[str, Any] | None) -> None:
    receipt: dict[str, Any] = {
        "action_summary": {
            "expires_at": gateway.clock.stamp(minutes=30),
            "action": "run_pack",
            "revision": REVISION,
            "title": "Run Forest walk",
            "lines": ["1 row of Forest walk."],
            "job_count": 1,
            "queue_position": "last",
            "warnings": [],
        }
    }
    if worker is not None:
        receipt["result"] = {"run_pack": {"worker": worker}}
    gateway.acknowledge(record["record_id"], receipt=receipt)


def test_this_pc_is_chosen_and_the_mac_is_checked_again(phone, gateway) -> None:
    start(phone, gateway)
    first = prepared(phone, gateway)
    assert first["control_request"]["params"] == {"step": "prepare", "rows": [1], "worker": "pc"}
    check(gateway, first, {"chosen": "pc", "mac": True, "why": ""})
    expect(hook(phone, "create.worker-pc")).to_have_attribute("aria-pressed", "true")
    hook(phone, "create.worker-mac").click()
    second = prepared(phone, gateway, 2)
    assert second["control_request"]["params"]["worker"] == "mac"
    check(gateway, second, {"chosen": "mac", "mac": True, "why": ""})
    expect(hook(phone, "create.worker-mac")).to_have_attribute("aria-pressed", "true")
    hook(phone, "flow.go").click()
    [confirm] = wait_for(lambda: controls(gateway, "confirm"), what="the confirm", page=phone)
    assert confirm["control_request"]["params"]["prepared_record"] == second["record_id"]


def test_a_run_the_mac_cannot_take_says_why(phone, gateway) -> None:
    start(phone, gateway)
    check(gateway, prepared(phone, gateway), {"chosen": "pc", "mac": False, "why": WHY})
    expect(hook(phone, "create.worker-why")).to_have_text(WHY)
    expect(hook(phone, "create.worker-mac")).to_be_disabled()
    expect(hook(phone, "flow.go")).to_be_enabled()


def test_with_the_pc_away_the_choice_waits_with_the_run(phone, gateway) -> None:
    start(phone, gateway, here=False)
    hook(phone, "create.worker-mac").click()
    expect(hook(phone, "create.worker-why")).to_be_visible()  # the PC decides when it is back
    hook(phone, "flow.later").click()
    [waiting] = wait_for(lambda: controls(gateway, "queue"), what="the waiting run", page=phone)
    assert waiting["control_request"]["params"] == {"step": "queue", "rows": [1], "worker": "mac"}


def test_with_the_farm_off_or_an_older_pc_there_is_no_choice(phone, gateway) -> None:
    start(phone, gateway, offered=False)
    first = prepared(phone, gateway)
    assert "worker" not in first["control_request"]["params"]
    check(gateway, first, None)
    expect(hook(phone, "flow.go")).to_be_visible()
    expect(hook(phone, "create.worker")).to_have_count(0)
