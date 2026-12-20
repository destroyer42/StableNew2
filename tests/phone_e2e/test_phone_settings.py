"""PHONE-UX-19B in a real browser: the settings kept on this phone, under Settings.

Each is kept over a reload and does what it says: the text size scales the words and leaves the picture its three
quarters, the data saver stops the next pictures from being fetched, clips start by themselves or wait for a tap,
Clear cached pictures empties the store, and the pairing is shown as the gateway knows it.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import CONTROLLED, hook, pair, ready, wait_for
from tests.phone_e2e.sizes import SIZES
from tests.phone_e2e.test_rendition_cache import emptied, fetch_ahead, kept, path, previews
from tests.phone_e2e.test_triage_space import check_room, open_review
from tests.review_gateway_service.labels_file import label

ROOT_SIZE = "parseFloat(getComputedStyle(document.documentElement).fontSize)"
#: Whether a clip's player, made by the app's own module, starts by itself.
STARTS = """async () => {
  const version = document.querySelector('meta[name="rg-version"]').content;
  const { mediaElement } = await import(`/s/${version}/core/media.js`);
  return mediaElement({ library_id: "lib-x", sha256: "0", kind: "video", variants: [] }).autoplay;
}"""
#: The decision buttons whose words do not fit in them.
CUT = """() => [...document.querySelectorAll(".item-bar button")]
  .filter((one) => one.scrollHeight > one.clientHeight + 1 || one.scrollWidth > one.clientWidth + 1)
  .map((one) => one.textContent)"""


def to_settings(phone) -> None:
    phone.evaluate("location.hash = '#/settings'")
    expect(hook(phone, "settings.text")).to_be_visible()


def pick(phone, setting: str, choice: str) -> None:
    one = hook(phone, f"settings.{setting}").locator(f"[data-segment='{choice}']")
    one.click()
    expect(one).to_have_attribute("aria-pressed", "true")


def is_picked(phone, setting: str, choice: str) -> None:
    pressed = hook(phone, f"settings.{setting}").locator("[aria-pressed='true']")
    expect(pressed).to_have_count(1)
    expect(pressed).to_have_attribute("data-segment", choice)


def test_each_setting_is_kept_over_a_reload(phone, gateway) -> None:
    pair(phone, gateway)
    to_settings(phone)
    for setting, choice in (("text", "normal"), ("autoplay", "on"), ("saver", "off")):
        is_picked(phone, setting, choice)
    assert phone.evaluate(ROOT_SIZE) == 16
    assert phone.evaluate(STARTS) is True

    pick(phone, "text", "largest")
    pick(phone, "autoplay", "off")
    pick(phone, "saver", "on")
    assert phone.evaluate(ROOT_SIZE) == 20, "it is used at once"

    phone.reload()

    for setting, choice in (("text", "largest"), ("autoplay", "off"), ("saver", "on")):
        is_picked(phone, setting, choice)
    assert phone.evaluate(ROOT_SIZE) == 20
    assert phone.evaluate(STARTS) is False
    small = phone.evaluate(
        "[...document.querySelectorAll('#view button')].filter((one) => one.offsetHeight < 44).length"
    )
    assert small == 0
    assert phone.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


@pytest.mark.parametrize("size", SIZES, ids=lambda size: f"{size[0]}x{size[1]}")
def test_the_picture_keeps_its_room_at_the_largest_text(phone, gateway, size) -> None:
    open_review(phone, gateway, size, lists=True)
    phone.evaluate("localStorage.setItem('rg.pref.text', '\"largest\"')")
    phone.reload()
    ready(phone)
    assert phone.evaluate(ROOT_SIZE) == 20

    check_room(phone, size[1], "largest text")
    assert phone.evaluate(CUT) == []


def test_the_data_saver_fetches_no_picture_before_it_is_opened(phone, gateway) -> None:
    items = [gateway.publish(f"n{index}", colour=index) for index in range(3)]
    pair(phone, gateway)
    assert phone.evaluate(CONTROLLED)
    to_settings(phone)
    pick(phone, "saver", "on")
    gateway.requests.clear()

    phone.evaluate("location.hash = '#/'")
    hook(phone, "inbox.review-all").click()
    ready(phone)
    phone.wait_for_timeout(1000)

    fetched = [item for item in items if path(item) in gateway.requests]
    assert len(fetched) == 1, "only the picture on screen"


def test_the_data_saver_holds_a_clip_still(phone, gateway) -> None:
    pair(phone, gateway)
    to_settings(phone)
    pick(phone, "autoplay", "on")
    pick(phone, "saver", "on")

    assert phone.evaluate(STARTS) is False


def test_clear_cached_pictures_empties_the_store_and_says_so(phone, gateway) -> None:
    item = gateway.publish("one")
    pair(phone, gateway)
    assert phone.evaluate(CONTROLLED)
    emptied(phone)
    fetch_ahead(phone, path(item))
    phone.reload()
    line = phone.locator("#about-pictures")
    expect(line).to_contain_text("phone: 1 (")
    wait_for(lambda: previews(phone) == [path(item)], what="the saved picture", page=phone)

    hook(phone, "settings.clear").click()

    expect(hook(phone, "core.toast")).to_have_text(label("settings.cleared"))
    expect(line).to_contain_text("phone: 0 (")
    assert kept(phone) == []
    expect(hook(phone, "settings.clear")).to_be_enabled()


def test_the_pairing_is_shown_and_can_be_made_again(phone, gateway) -> None:
    pair(phone, gateway, scopes=("review", "queue"))
    to_settings(phone)

    device = hook(phone, "settings.device")
    may = ", ".join(label(f"settings.may_{scope}") for scope in ("review", "queue"))
    expect(device).to_contain_text(label("settings.may", list=may))
    expect(device).to_contain_text(label("settings.paired_as", name=""))

    hook(phone, "settings.pair").click()
    expect(hook(phone, "pairing.code")).to_be_visible()
