"""HELP-WIKI HW-1 in a real browser: the info buttons of the finishing choices on the Make a clip sheet.

- "About Deflicker" shows the words the PC shows on hover, over the form, and "Read more" the longer page;
- closing it (Close, a tap outside, Escape, the phone's Back) leaves the form open and as it was;
- it works with no signal;
- the button is 44 px, on screen, and a tap on it does not change the tick beside it.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, open_more
from tests.phone_e2e.sizes import LANDSCAPE, SIZES, viewport
from tests.phone_e2e.test_engine_info import open_make_a_clip

STATIC = Path(__file__).resolve().parents[2] / "services/review_gateway/review_gateway/static"
BUILT = (STATIC / "help/video.js").read_text(encoding="utf-8")
PAGE = json.loads(re.search(r'^  "video\.deflicker": (\{.*\}),$', BUILT, re.MULTILINE)[1])

FORM = """() => [...document.querySelectorAll('#sheet input, #sheet select, #sheet textarea')]
  .map((one) => [one.getAttribute('aria-label'), one.type === 'checkbox' ? one.checked : one.value])"""


def changed_form(phone, gateway) -> Any:
    open_make_a_clip(phone, gateway, info=False)
    open_more(phone)
    phone.locator("#sheet textarea").first.fill("a quiet street")
    hook(phone, "clips.upscale").select_option("relayvsr")
    hook(phone, "clips.deflicker").check()
    hook(phone, "clips.deflicker-strength").fill("2.5")
    return phone.evaluate(FORM)


def about(phone, entry: str = "video.deflicker"):
    return phone.locator(f"[data-hook='core.help-info'][data-help='{entry}']")


@pytest.mark.parametrize("size", [*SIZES, *LANDSCAPE], ids=lambda size: f"{size[0]}x{size[1]}")
def test_the_help_opens_over_the_form_and_leaves_it_as_it_was(phone, gateway, size) -> None:
    phone.set_viewport_size(viewport(size))
    before = changed_form(phone, gateway)
    about(phone).scroll_into_view_if_needed()
    box = about(phone).bounding_box()
    assert box["width"] >= 44 and box["height"] >= 44
    assert box["x"] >= 0 and box["x"] + box["width"] <= size[0]

    about(phone).click()

    panel = phone.locator("#help-info")
    expect(panel.locator("#help-title")).to_have_text("Deflicker")
    assert hook(panel, "core.help-short").locator("p").all_inner_texts() == PAGE["lines"]
    hook(panel, "core.help-more").click()
    title, address = PAGE["links"][0]
    page = hook(panel, "core.help-page")
    expect(page).to_contain_text("If it does not help")
    expect(page.locator(f"a[href='{address}']").last).to_have_text(title)
    assert phone.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    hook(panel, "core.help-close").click()

    expect(panel).to_have_count(0)
    expect(phone.locator("#sheet")).to_be_visible()
    expect(about(phone)).to_be_focused()
    assert phone.evaluate(FORM) == before


@pytest.mark.parametrize("way", ["back", "escape", "outside"])
def test_every_way_out_closes_the_help_alone(phone, gateway, way) -> None:
    before = changed_form(phone, gateway)
    address = phone.url
    about(phone, "video.deflicker.strength").click()
    panel = phone.locator("#help-info")
    expect(hook(panel, "core.help-short")).to_contain_text("Default 1. From 0 to 100.")

    if way == "back":
        phone.go_back()
    elif way == "escape":
        phone.keyboard.press("Escape")
    else:
        panel.click(position={"x": 5, "y": 5})

    expect(panel).to_have_count(0)
    expect(phone.locator("#sheet")).to_be_visible()
    assert phone.url == address
    assert phone.evaluate(FORM) == before


def test_the_help_needs_no_signal_and_leads_to_related_pages(phone, gateway) -> None:
    before = changed_form(phone, gateway)
    phone.context.set_offline(True)
    try:
        about(phone).click()
        panel = phone.locator("#help-info")
        hook(panel, "core.help-more").click()
        panel.locator("[data-hook='core.help-related'][data-help='video.clip_upscale']").click()
        expect(panel.locator("#help-title")).to_have_text("Clip upscale")
        hook(panel, "core.help-close").click()
        assert phone.evaluate(FORM) == before
    finally:
        phone.context.set_offline(False)
