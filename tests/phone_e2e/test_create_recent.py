"""PHONE-UX-18C in a real browser: Create > Recent, and "Ask the AI for variations" on a pack row.

CI-only (the browser is not installed locally).
"""

from __future__ import annotations

from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, pair, wait_for
from tests.phone_e2e.sizes import PHONE, viewport
from tests.phone_e2e.test_pack_variations import publish_slot_pack
from tests.phone_e2e.test_phone_replay_job import (
    REVISION,
    open_review,
    open_run_again,
    receipt_settings,
    summary,
    unanswered,
)
from tests.phone_e2e.test_run_pack import PACK, controls, fits_the_width, publish_pack


def open_pack(phone, gateway) -> None:
    phone.set_viewport_size(viewport(PHONE))
    pair(phone, gateway, scopes=("review", "queue"))
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.section.packs') !== null"),
        what="the pack list on the phone",
        page=phone,
    )
    phone.goto(f"/#/create/pack/{PACK}")


def test_a_pack_run_is_listed_and_set_up_again(phone, gateway) -> None:
    publish_pack(gateway)  # the PC has not been there, so the first run waits for it
    open_pack(phone, gateway)
    hook(phone, "create.row_tick").nth(2).check()
    hook(phone, "create.go").click()
    wait_for(lambda: controls(gateway, "queue"), what="the waiting run", page=phone)

    phone.goto("/#/create/recent")
    phone.reload()  # kept on the phone
    expect(hook(phone, "create.recent-row")).to_have_count(1)
    assert fits_the_width(phone)
    hook(phone, "create.recent-again").click()
    expect(hook(phone, "create.row_tick").nth(2)).to_be_checked()
    hook(phone, "create.row_tick").nth(0).check()  # the change
    hook(phone, "create.go").click()

    # Reading the outbox above was the PC's first visit, so this run is checked with it at once.
    [asked] = wait_for(lambda: controls(gateway, "prepare"), what="the second run", page=phone)
    assert asked["control_request"]["params"]["rows"] == [1, 3]


def test_a_picture_run_again_is_listed_and_asked_again(phone, gateway) -> None:
    open_review(phone, gateway)
    open_run_again(phone)
    first = unanswered(gateway, "prepare")
    gateway.acknowledge(
        first["record_id"],
        receipt={
            "action_summary": summary(gateway, REVISION, title="Run this again"),
            "settings": receipt_settings(),
        },
    )
    phone.locator("#sheet button.primary:visible").click()
    unanswered(gateway, "confirm")
    # The gateway has the request before the phone reads that it was taken; only then does the phone list it.
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.start.recent') !== null"),
        what="the listed request",
        page=phone,
    )

    phone.goto("/#/create/recent")
    phone.reload()
    expect(hook(phone, "create.recent-row")).to_have_count(1)
    hook(phone, "create.recent-again").click()
    # An answered request leaves the outbox, so the second ask is the only one left there.
    second = unanswered(gateway, "prepare", page=phone)
    assert second["record_id"] != first["record_id"]


def test_a_row_asks_the_ai_for_variations_at_once(phone, gateway) -> None:
    publish_slot_pack(gateway)
    gateway.outbox_page()
    open_pack(phone, gateway)

    hook(phone, "create.row_ask").first.click()

    [asked] = wait_for(lambda: controls(gateway, "prepare"), what="the ask", page=phone)
    assert asked["control_request"]["params"]["ask"] == "slot_proposal"
    assert asked["control_request"]["params"]["row"] == 1
    expect(hook(phone, "create.ask_ai")).to_be_visible()
    assert fits_the_width(phone)
