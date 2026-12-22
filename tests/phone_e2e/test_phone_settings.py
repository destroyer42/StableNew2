"""PHONE-UX-19B in a real browser: the settings kept on this phone, under Settings.

Each is kept over a reload and does what it says: the text size scales the words and leaves the picture its three
quarters, the data saver stops the next pictures from being fetched, clips start by themselves or wait for a tap,
Clear cached pictures empties the store, and the pairing is shown as the gateway knows it.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import (
    CONTROLLED,
    LOAD,
    decisions,
    hook,
    pair,
    ready,
    release_held,
    swipe,
    wait_for,
)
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


#: The milliseconds the last decision made is held, as the phone kept it.
HELD = (
    f"async () => {{ {LOAD} const {{ readList }} = await load('outbox.js');"
    """
  const left = readList("rg.unsent").map((one) => one.held_until - Date.now());
  return Math.max(...left);
}"""
)


@pytest.mark.parametrize("seconds", [5, 8, 15, 30])
def test_a_decision_is_held_as_long_as_set(phone, gateway, seconds) -> None:
    open_review(phone, gateway, SIZES[0], lists=True)
    if seconds != 8:  # 8 is what a phone starts with
        to_settings(phone)
        pick(phone, "undo", str(seconds))
        phone.reload()
        is_picked(phone, "undo", str(seconds))
        phone.go_back()
        ready(phone)

    hook(phone, "triage.keep").click()

    left = phone.evaluate(HELD)
    assert seconds * 1000 - 4000 < left <= seconds * 1000
    hook(phone, "core.undo").click()
    expect(hook(phone, "core.undo")).to_be_hidden()
    assert decisions(gateway.outbox()) == []


@pytest.mark.parametrize("size", SIZES, ids=lambda size: f"{size[0]}x{size[1]}")
def test_the_left_handed_layout_moves_the_buttons_and_keeps_the_swipes(
    phone, gateway, size
) -> None:
    open_review(phone, gateway, size, lists=True)
    place = lambda name: hook(phone, name).bounding_box()["x"]  # noqa: E731
    assert place("triage.delete") < place("triage.keep")

    to_settings(phone)
    pick(phone, "left", "on")
    phone.go_back()
    ready(phone)

    assert place("triage.keep") < place("triage.delete")
    check_room(phone, size[1], "left-handed", choices=("keep", "favorite", "delete"))
    assert phone.evaluate(CUT) == []
    swipe(phone, 220, 0)  # right still keeps
    undo, words = hook(phone, "core.undo"), hook(phone, "triage.last-word")
    expect(words).to_have_text(label("triage.kept"))
    undo_box, words_box = undo.bounding_box(), words.bounding_box()
    assert undo_box["x"] + undo_box["width"] <= words_box["x"] + 1, "Undo covers nothing"
    release_held(phone)
    sent = wait_for(lambda: decisions(gateway.outbox()), what="the decision", page=phone)
    assert [one["decision"]["verdict"] for one in sent] == ["keep"]


def test_a_decision_vibrates_only_when_set(phone, gateway) -> None:
    phone.add_init_script(
        "window.buzzed = 0; navigator.vibrate = () => { window.buzzed += 1; return true; }"
    )
    open_review(phone, gateway, SIZES[0], lists=True)
    hook(phone, "triage.keep").click()
    ready(phone)
    assert phone.evaluate("window.buzzed") == 1

    to_settings(phone)
    pick(phone, "vibrate", "off")
    phone.go_back()
    ready(phone)
    hook(phone, "triage.keep").click()

    expect(hook(phone, "triage.last-word")).to_have_text(label("triage.kept"))
    assert phone.evaluate("window.buzzed") == 1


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
    expect(phone.locator("#view")).to_contain_text("clips do not start by themselves")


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
