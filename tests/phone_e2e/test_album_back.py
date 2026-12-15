"""PHONE-ALBUM-BACK: the Gallery album picker on the decide screen leaves the phone's Back history as it found it.

The picker is a sheet; a sheet adds one history entry while it is open and takes it back when it closes (kit/sheet.js).
Each way out of it (an album, "run album only", Cancel, the phone's own Back) must leave exactly the entries the decide
screen had: one Back after the sheet is gone leaves the review for where it came from, with no dead press and no screen
skipped.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, release_held, swipe
from tests.phone_e2e.test_review_lanes_triage import gallery_chip, review_all, start


def open_picker(phone, gateway):
    start(phone, gateway, count=2)
    home = phone.url
    review_all(phone, 2)
    swipe(phone, 220, 0)  # a Keep: its chips offer the lanes
    entries = phone.evaluate("history.length")
    gallery_chip(phone).click()
    expect(hook(phone, "album.run-only")).to_be_visible()
    return home, entries


def assert_back_leaves_the_review(phone, home: str) -> None:
    expect(hook(phone, "core.sheet")).to_have_count(0)
    phone.wait_for_timeout(150)  # the sheet's own history.back() lands after a tick
    phone.go_back()
    expect(hook(phone, "triage.stage")).to_have_count(0)
    assert phone.url.rstrip("/#") == home.rstrip("/#")


@pytest.mark.parametrize("how", ["album", "run-only", "new-name", "cancel", "back", "tap-outside"])
def test_one_back_after_the_album_sheet_leaves_the_review(phone, gateway, how: str) -> None:
    home, entries = open_picker(phone, gateway)
    if how == "album":
        phone.locator(".sheet").get_by_role("button", name="Portraits").click()
    elif how == "run-only":
        hook(phone, "album.run-only").click()
    elif how == "new-name":
        phone.get_by_label("New album name").fill("Test")
        hook(phone, "album.add").click()
    elif how == "cancel":
        hook(phone, "album.cancel").click()
    elif how == "back":
        phone.go_back()  # the phone's Back closes the sheet and nothing under it
        expect(hook(phone, "core.sheet")).to_have_count(0)
        expect(hook(phone, "triage.stage")).to_be_visible()
    else:
        phone.mouse.click(5, 5)  # a tap on the dimmed part outside the sheet
    expect(hook(phone, "core.sheet")).to_have_count(0)
    expect(hook(phone, "triage.stage")).to_be_visible()
    phone.wait_for_timeout(150)
    assert phone.evaluate("history.length") >= entries  # nothing was dropped...
    assert (
        phone.evaluate("Boolean(history.state && history.state.rgSheet)") is False
    )  # ...and no sheet entry is left
    assert_back_leaves_the_review(phone, home)
    release_held(phone)


@pytest.mark.parametrize("how", ["album", "cancel"])
def test_the_album_sheet_over_the_batch_sheet_leaves_one_step_to_go_back(
    phone, gateway, how: str
) -> None:
    from tests.phone_e2e.harness import RUN
    from tests.phone_e2e.test_review_lanes_triage import long_press

    start(phone, gateway, count=2)
    phone.goto(f"/#/run/{RUN}")
    home = phone.url
    tiles = phone.locator(".grid .tile")
    expect(tiles).to_have_count(2)
    long_press(phone, tiles.nth(0))
    phone.get_by_role("button", name="Keep ▾").click()
    hook(phone, "chips.choice").and_(phone.locator("[data-chip='gallery']")).click()
    expect(hook(phone, "album.run-only")).to_be_visible()
    if how == "album":
        phone.locator(".sheet").get_by_role("button", name="Portraits").click()
    else:
        hook(phone, "album.cancel").click()
    expect(hook(phone, "decide.apply")).to_be_visible()  # back on the batch sheet
    hook(phone, "decide.cancel").click()
    expect(hook(phone, "core.sheet")).to_have_count(0)
    phone.wait_for_timeout(150)
    assert phone.evaluate("Boolean(history.state && history.state.rgSheet)") is False
    phone.go_back()
    assert phone.url.rstrip("/#") != home.rstrip("/#")  # one Back left the run
