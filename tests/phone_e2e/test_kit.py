"""PHONE-UX-03 in a real browser: the kit page (#/kit) shows every component; its sheet takes and returns the focus and
closes on Back, on Escape and on a tap outside; the snackbar's Undo counts down and is 44px tall; nothing on the page is
smaller than that; a screen names itself in the page's title."""

from __future__ import annotations

from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, label, pair

#: What can be tapped or typed in and is under 44px either way, by hook. Half a pixel is rounding.
TOO_SMALL = """(root) => [...document.querySelectorAll(`${root} button, ${root} a, ${root} input`)]
  .filter((node) => !node.hidden)
  .map((node) => [node.dataset.hook, node.getBoundingClientRect()])
  .filter(([, box]) => box.width < 43.5 || box.height < 43.5)
  .map(([name, box]) => `${name} ${box.width}x${box.height}`)"""
FOCUS_IN_SHEET = "() => document.getElementById('sheet').contains(document.activeElement)"


def open_kit(phone: Any, gateway: Any) -> None:
    """To the kit page the way a person gets there: Settings, then the row under About."""

    pair(phone, gateway)
    phone.evaluate("location.hash = '#/settings'")
    hook(phone, "core.kit-page").click()
    expect(hook(phone, "core.title")).to_have_text(label("kit.title"))


def settled(phone: Any) -> None:
    """The sheet's history entry has been taken back."""

    phone.wait_for_function("() => !history.state?.rgSheet")


def test_the_page_shows_every_component_in_its_states(phone: Any, gateway: Any) -> None:
    open_kit(phone, gateway)

    for name in (
        "button-primary",
        "button-off",
        "button-icon",
        "button-large",
        "chip-off",
        "chip-on",
        "chip-opens",
        "chip-disabled",
        "row-plain",
        "row-opens",
        "card",
        "tile",
        "tile-badge",
        "tile-chosen",
        "decide-delete",
        "decide-favorite",
        "decide-keep",
        "segmented",
        "snackbar-open",
        "open-half",
        "open-full",
        "empty",
        "empty-action",
    ):
        expect(hook(phone, f"kit.{name}")).to_be_visible()
    expect(hook(phone, "kit.status")).to_have_count(4)
    expect(hook(phone, "kit.status").first).to_have_text(label("kit.state.waiting"))
    expect(hook(phone, "kit.icon")).to_have_count(17)
    expect(hook(phone, "kit.chip-on")).to_have_attribute("aria-pressed", "true")
    hook(phone, "kit.chip-off").click()
    expect(hook(phone, "kit.chip-off")).to_have_attribute("aria-pressed", "true")
    expect(phone).to_have_title(label("core.page_title", screen=label("kit.title")))
    assert phone.evaluate(TOO_SMALL, "#view") == []


def test_escape_closes_the_sheet_and_the_focus_goes_back(phone: Any, gateway: Any) -> None:
    open_kit(phone, gateway)
    opener = hook(phone, "kit.open-half")

    opener.click()

    sheet = hook(phone, "core.sheet")
    expect(sheet).to_have_attribute("aria-labelledby", "sheet-title")
    expect(phone.locator("#sheet-title")).to_have_text(label("kit.sheet_title.half"))
    assert phone.evaluate(FOCUS_IN_SHEET)
    assert phone.evaluate(TOO_SMALL, "#sheet") == []
    height = sheet.locator(".sheet-body").bounding_box()["height"]
    assert abs(height - phone.viewport_size["height"] / 2) < 2
    for _ in range(5):  # Tab stays among the sheet's own controls
        phone.keyboard.press("Tab")
        assert phone.evaluate(FOCUS_IN_SHEET)
    assert phone.evaluate("() => getComputedStyle(document.activeElement).outlineStyle") == "solid"
    phone.keyboard.press("Escape")

    expect(sheet).to_have_count(0)
    expect(opener).to_be_focused()
    settled(phone)


def test_back_closes_the_sheet_and_stays_on_the_screen(phone: Any, gateway: Any) -> None:
    open_kit(phone, gateway)
    opener = hook(phone, "kit.open-full")
    opener.click()
    height = hook(phone, "core.sheet").locator(".sheet-body").bounding_box()["height"]
    assert height > phone.viewport_size["height"] * 0.9

    phone.go_back()

    expect(hook(phone, "core.sheet")).to_have_count(0)
    expect(hook(phone, "core.title")).to_have_text(label("kit.title"))
    expect(opener).to_be_focused()
    phone.go_back()
    expect(hook(phone, "core.title")).to_have_text(label("core.settings"))


def test_a_sheet_over_a_sheet_leaves_one_step_to_go_back(phone: Any, gateway: Any) -> None:
    open_kit(phone, gateway)
    hook(phone, "kit.open-half").click()
    hook(phone, "kit.sheet-replace").click()
    expect(phone.locator("#sheet-title")).to_have_text(label("kit.sheet_title.fit"))

    hook(phone, "kit.sheet-close").click()

    expect(hook(phone, "core.sheet")).to_have_count(0)
    expect(hook(phone, "kit.open-half")).to_be_focused()
    settled(phone)
    phone.go_back()  # the sheet left nothing behind: one Back leaves the page
    expect(hook(phone, "core.title")).to_have_text(label("core.settings"))


def test_a_tap_outside_closes_the_sheet(phone: Any, gateway: Any) -> None:
    open_kit(phone, gateway)
    hook(phone, "kit.open-half").click()

    phone.mouse.click(20, 20)

    expect(hook(phone, "core.sheet")).to_have_count(0)
    settled(phone)


def test_the_snackbar_offers_undo_while_it_counts_down(phone: Any, gateway: Any) -> None:
    open_kit(phone, gateway)
    region = hook(phone, "kit.snackbar-region")
    expect(region).to_have_attribute("role", "status")
    expect(region).to_have_attribute("aria-live", "polite")

    hook(phone, "kit.snackbar-open").click()
    hook(phone, "kit.snackbar-open").click()

    expect(hook(phone, "kit.snackbar")).to_have_count(1)  # one at a time
    undo = hook(phone, "kit.snackbar-undo")
    assert undo.bounding_box()["height"] >= 43.5
    count = hook(phone, "kit.snackbar-count")
    expect(count).to_have_attribute("aria-hidden", "true")
    first = int(count.inner_text())
    expect(count).to_have_text(str(first - 1), timeout=3000)
    undo.click()
    expect(hook(phone, "kit.snackbar")).to_have_count(0)
    expect(hook(phone, "core.toast")).to_have_text(label("kit.put_back"))

    hook(phone, "kit.snackbar-open").click()
    expect(hook(phone, "kit.snackbar")).to_have_count(0, timeout=9000)  # it goes by itself


def test_reduced_motion_stops_the_sheet_sliding(phone: Any, gateway: Any) -> None:
    open_kit(phone, gateway)
    slide = "() => getComputedStyle(document.querySelector('#sheet .sheet-body')).animationDuration"

    hook(phone, "kit.open-half").click()
    assert phone.evaluate(slide) == "0.18s"
    phone.keyboard.press("Escape")
    phone.emulate_media(reduced_motion="reduce")
    hook(phone, "kit.open-half").click()

    assert phone.evaluate(slide) == "0.001s"
