"""HELP-WIKI HW-6 in a real browser: the Help place under More.

- the row is under More, and lists the shipped pages by area;
- a search for "flicker" finds the Deflicker page, also with no signal;
- pages have addresses, lead to each other, and Back returns the way one came;
- a page still marked draft says so.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import CONTROLLED, hook, label, pair
from tests.phone_e2e.sizes import SIZES, viewport

STATIC = Path(__file__).resolve().parents[2] / "services/review_gateway/review_gateway/static"
BUILT = (STATIC / "help/video.js").read_text(encoding="utf-8")
PAGE = json.loads(re.search(r'^  "video\.deflicker": (\{.*\}),$', BUILT, re.MULTILINE)[1])


def entry(phone, help_id: str):
    return phone.locator(f"[data-hook='help.entry'][data-help='{help_id}']")


def open_help(phone) -> None:
    hook(phone, "tabs.more").click()
    hook(hook(phone, "core.more-phone"), "help.row").click()
    expect(hook(phone, "core.title")).to_have_text(label("help.title"))


def fits(phone) -> bool:
    return phone.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("size", SIZES, ids=lambda size: f"{size[0]}x{size[1]}")
def test_search_opens_a_page_and_back_returns(phone, gateway, size, scheme) -> None:
    phone.emulate_media(color_scheme=scheme)
    phone.set_viewport_size(viewport(size))
    pair(phone, gateway)
    open_help(phone)
    expect(hook(phone, "help.area").first).to_be_visible()
    assert fits(phone)

    hook(phone, "help.search").fill("flicker")
    expect(entry(phone, "video.deflicker")).to_be_visible()
    expect(hook(phone, "help.area")).to_have_count(0)
    entry(phone, "video.deflicker").click()

    expect(phone).to_have_url(re.compile(r"#/help/video\.deflicker$"))
    expect(hook(phone, "core.title")).to_have_text("Deflicker")
    page = hook(phone, "help.page")
    for line in PAGE["lines"]:
        expect(page).to_contain_text(line)
    expect(page).to_contain_text("If it does not help")
    expect(hook(page, "core.help-draft")).to_have_count(0)
    assert fits(phone)

    hook(phone, "core.back").click()
    expect(hook(phone, "help.search")).to_have_value("flicker")
    expect(entry(phone, "video.deflicker")).to_be_visible()


def test_pages_lead_to_each_other_and_back_goes_the_way_it_came(phone, gateway) -> None:
    pair(phone, gateway)
    open_help(phone)
    entry(phone, "video.deflicker").click()
    related = phone.locator("[data-hook='core.help-related'][data-help='video.clip_upscale']")
    related.click()
    expect(hook(phone, "core.title")).to_have_text("Clip upscale")

    hook(phone, "core.back").click()  # the header's Back
    expect(hook(phone, "core.title")).to_have_text("Deflicker")
    related.click()
    expect(hook(phone, "core.title")).to_have_text("Clip upscale")
    phone.go_back()  # the phone's own
    expect(hook(phone, "core.title")).to_have_text("Deflicker")
    hook(phone, "core.back").click()
    expect(hook(phone, "core.title")).to_have_text(label("help.title"))
    hook(phone, "core.back").click()
    expect(hook(phone, "core.title")).to_have_text(label("core.tab.more"))


def test_a_setting_and_an_unknown_address(phone, gateway) -> None:
    pair(phone, gateway)
    phone.goto("/#/help/video.clip_upscale.detail")
    expect(hook(phone, "core.title")).to_have_text("Clip upscale")
    expect(phone.locator("p[data-help='video.clip_upscale.detail']")).to_be_in_viewport()

    phone.goto("/#/help/video.nothing")
    expect(hook(phone, "help.unknown")).to_be_visible()
    hook(phone, "help.all").click()
    open_search = hook(phone, "help.search")
    open_search.fill("zzzz")
    expect(hook(phone, "help.none")).to_be_visible()


def test_the_help_place_needs_no_signal(phone, gateway) -> None:
    pair(phone, gateway)
    phone.evaluate(CONTROLLED)
    phone.context.set_offline(True)
    try:
        phone.reload()
        open_help(phone)  # Help's own files were never asked for before the signal went
        hook(phone, "help.search").fill("flicker")
        entry(phone, "video.deflicker").click()
        expect(hook(phone, "help.page")).to_contain_text(PAGE["lines"][0])
    finally:
        phone.context.set_offline(False)


def test_a_page_marked_draft_says_so(phone, gateway) -> None:
    pair(phone, gateway)
    phone.goto("/#/help/video.deflicker")
    expect(hook(phone, "help.page")).to_be_visible()
    # No shipped page is a draft, so one is made of this one in the running page.
    phone.evaluate(
        """async () => {
          const base = document.querySelector('script[type="module"]').src.replace(/core\\/main\\.js$/, "");
          (await import(`${base}help/index.js`)).HELP["video.deflicker"].draft = true;
          location.hash = "#/help";
        }"""
    )
    entry(phone, "video.deflicker").click()
    expect(hook(phone, "core.help-draft")).to_have_text(label("core.help.draft"))
