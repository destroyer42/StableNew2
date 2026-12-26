"""COMPOSE-SCENE-FORM in a real browser: the optional setting picture of Follow a movement."""

from __future__ import annotations

from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, wait_for
from tests.phone_e2e.test_follow import latest, open_follow_from_a_movement, summary
from tests.phone_e2e.test_run_pack import put_section


def start(phone, gateway, *, offered: bool | None = True) -> None:
    if offered is not None:
        put_section(gateway, "follow_setting", {"offered": offered})
    open_follow_from_a_movement(phone, gateway)
    if offered is not None:
        wait_for(
            lambda: phone.evaluate("localStorage.getItem('rg.section.follow_setting') !== null"),
            what="whether the PC takes a setting",
            page=phone,
        )


def asked(gateway) -> dict[str, Any]:
    return latest(gateway, "prepare")["action_request"]["params"]


def pick(phone) -> None:
    hook(phone, "follow.setting").click()
    hook(phone, "follow.setting-pick").first.click()
    expect(hook(phone, "follow.setting")).to_have_text("Setting ✓")


def test_a_chosen_setting_is_sent_by_its_id_and_digest(phone, gateway) -> None:
    start(phone, gateway)
    pick(phone)

    hook(phone, "flow.check").click()

    prepared = latest(gateway, "prepare")
    settings = prepared["action_request"]["params"]["settings"]
    target = prepared["target"]
    assert settings["setting_library_id"] == target["library_id"]  # the one published picture
    assert settings["setting_sha256"] == target["sha256"]
    gateway.acknowledge(prepared["record_id"], receipt={"action_summary": summary(gateway)})
    hook(phone, "flow.go").click()
    confirmed = latest(gateway, "confirm")
    gateway.acknowledge(
        confirmed["record_id"], receipt={"job_ids": ["a" * 32], "action_summary": summary(gateway)}
    )
    expect(phone.get_by_text("Its clip is queued by itself", exact=False)).to_be_visible()


def test_a_removed_setting_is_not_sent(phone, gateway) -> None:
    start(phone, gateway)
    pick(phone)
    hook(phone, "follow.setting").click()
    hook(phone, "follow.setting-remove").click()

    hook(phone, "flow.check").click()

    assert not {"setting_library_id", "setting_sha256"} & set(asked(gateway)["settings"])


def test_a_setting_and_variations_do_not_go_together(phone, gateway) -> None:
    start(phone, gateway)
    pick(phone)
    phone.get_by_role("button", name="Variations", exact=True).click()
    phone.get_by_role("button", name="Fit and not lined up").click()

    hook(phone, "flow.check").click()

    expect(phone.locator(".follow-error")).not_to_be_empty()


def test_a_pc_that_does_not_offer_it_shows_nothing(phone, gateway) -> None:
    start(phone, gateway, offered=False)
    expect(hook(phone, "follow.setting")).to_have_count(0)


def test_an_older_pc_shows_nothing(phone, gateway) -> None:
    start(phone, gateway, offered=None)
    expect(hook(phone, "follow.setting")).to_have_count(0)
