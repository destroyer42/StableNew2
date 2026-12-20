"""PHONE-ENGINE in a real browser: "About this engine" on the Make a clip sheet.

- nothing is offered until the PC publishes its "engine_info" section;
- the sheet says approved or experimental, the warnings and the length, and "No ratings yet" for an engine nothing was
  rated on, over the Make a clip sheet (which keeps what was typed into it);
- an engine with rated clips shows how many of its last clips were rated and good out of rated for each thing rated;
- "Align to my picture ▸" is on the Follow engine alone and opens Follow a movement.

CI-only (the browser is not installed locally).
"""

from __future__ import annotations

import hashlib
import json

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.engine_info_fixture import engine_info_body
from tests.phone_e2e.harness import SCHEMA_VERSION, hook, pair, wait_for
from tests.phone_e2e.sizes import SIZES
from tests.phone_e2e.test_clip_lab import publish_engines
from tests.phone_e2e.test_follow import ready


def publish_engine_info(gateway) -> None:
    body = engine_info_body()
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    response = gateway.sync.put(
        "/sync/v1/catalog-sections/engine_info",
        json={
            "schema_version": SCHEMA_VERSION,
            "type": "catalog_section",
            "name": "engine_info",
            "revision": hashlib.sha256(canonical.encode()).hexdigest(),
            "published_at": gateway.clock.stamp(),
            "truncated": False,
            "body": body,
        },
    )
    assert response.status_code == 200, response.text


def open_make_a_clip(phone, gateway, *, info: bool = True) -> None:
    publish_engines(gateway)
    if info:
        publish_engine_info(gateway)
    ready(phone, gateway)
    wait_for(
        lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.follow_engine'))"),
        what="the follow engine on the phone",
        page=phone,
    )
    if info:
        wait_for(
            lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.engine_info'))"),
            what="the engine info on the phone",
            page=phone,
        )
    phone.goto("/#/create/clip")
    phone.get_by_role("button", name="Make a clip from picture 1").click()
    expect(phone.get_by_role("heading", name="Make a clip")).to_be_visible()


def test_an_older_pc_has_no_engine_sheet(phone, gateway) -> None:
    open_make_a_clip(phone, gateway, info=False)

    expect(phone.get_by_role("button", name="About this engine ▸")).to_have_count(0)
    expect(phone.get_by_role("button", name="Follow a movement", exact=True)).to_be_visible()


def test_more_opens_the_engine_sheet_without_a_picture(phone, gateway) -> None:
    """PHONE-UX-19A: the PC group of More has the sheet too; with no picture to fit, it offers no Align button."""

    publish_engine_info(gateway)
    pair(phone, gateway, scopes=("review", "queue"))
    wait_for(
        lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.engine_info'))"),
        what="the engine info on the phone",
        page=phone,
    )
    hook(phone, "tabs.more").click()
    hook(hook(phone, "core.more-pc"), "engineinfo.row").click()

    panel = phone.locator("#engine-info")
    expect(panel.locator("h2")).to_be_visible()
    expect(panel.locator(".sheet-actions button")).to_have_count(1)
    expect(panel.locator("button.primary")).to_have_count(0)
    panel.locator(".sheet-actions button").click()
    expect(panel).to_have_count(0)


def test_an_engine_with_no_rated_clip_says_so_over_the_make_a_clip_sheet(phone, gateway) -> None:
    open_make_a_clip(phone, gateway)
    phone.get_by_label("Prompt", exact=True).fill("a quiet street")

    phone.get_by_role("button", name="About this engine ▸").click()

    panel = phone.locator("#engine-info")
    expect(panel.get_by_role("heading", name="A14B full picture")).to_be_visible()
    expect(panel.get_by_text("Approved", exact=True)).to_be_visible()
    expect(panel.get_by_text("No clips made on this engine yet.")).to_be_visible()
    expect(panel.get_by_role("button", name="Align to my picture ▸")).to_have_count(0)
    # The sheet under it is still there, with what was typed.
    expect(phone.locator("#sheet")).to_be_attached()
    panel.get_by_role("button", name="Close").click()
    expect(phone.locator("#engine-info")).to_have_count(0)
    expect(phone.get_by_label("Prompt", exact=True)).to_have_value("a quiet street")


def test_an_experimental_engine_shows_its_warning_and_its_results_without_ratings(
    phone, gateway
) -> None:
    open_make_a_clip(phone, gateway)
    phone.get_by_role("button", name="About this engine ▸").click()

    phone.locator("#engine-info").get_by_role("button", name="LTX-2.5").click()

    panel = phone.locator("#engine-info")
    expect(panel.get_by_text("Experimental", exact=True)).to_be_visible()
    expect(panel.get_by_text("Experimental: screened once.")).to_be_visible()
    expect(panel.get_by_text("Last 3 clips: 2 finished, 1 failed")).to_be_visible()
    expect(panel.locator(".engine-results li")).to_have_count(3)
    expect(panel.get_by_text("No ratings yet.")).to_be_visible()
    expect(panel.get_by_role("button", name="Align to my picture ▸")).to_have_count(0)


def test_the_follow_engine_shows_its_ratings_and_offers_align(phone, gateway) -> None:
    open_make_a_clip(phone, gateway)
    phone.get_by_role("button", name="About this engine ▸").click()

    phone.locator("#engine-info").get_by_role(
        "button", name="Wan-Animate-2 Driving Video Motion (follows a movement)"
    ).click()

    panel = phone.locator("#engine-info")
    expect(panel.get_by_text("Rated: 3 of these 4")).to_be_visible()
    expect(panel.get_by_text("Motion: 2 of 3 good")).to_be_visible()
    expect(panel.get_by_text("Action: 1 of 2 good, 1 partly")).to_be_visible()
    expect(panel.get_by_text("No ratings yet.")).to_have_count(0)
    # Where a request is made: nothing is asked of the PC to open the screen; Align Motion is the screen's own default.
    panel.get_by_role("button", name="Align to my picture ▸").click()

    expect(phone.locator("#title")).to_have_text("Follow a movement")
    expect(phone.locator("#engine-info")).to_have_count(0)
    expect(phone.locator("#sheet")).to_have_count(0)
    expect(phone.get_by_role("button", name="Check and queue")).to_be_visible()


@pytest.mark.parametrize("size", SIZES)
def test_the_sheet_fits_at_phone_widths(phone, gateway, size) -> None:
    phone.set_viewport_size({"width": size[0], "height": size[1]})
    open_make_a_clip(phone, gateway)

    phone.get_by_role("button", name="About this engine ▸").click()

    panel = phone.locator("#engine-info .sheet-body")
    expect(panel).to_be_visible()
    assert phone.evaluate("document.documentElement.scrollWidth") <= size[0]
    assert panel.bounding_box()["width"] <= size[0]


def test_the_picker_is_unchanged_while_the_sheet_knows_every_engine(phone, gateway) -> None:
    open_make_a_clip(phone, gateway)

    # The picker still offers only what the engines section approves; the sheet adds the rest to read about.
    expect(phone.get_by_label("Engine").locator("option")).to_have_count(1)
    phone.get_by_role("button", name="About this engine ▸").click()
    expect(phone.locator("#engine-info .chips button")).to_have_count(3)
