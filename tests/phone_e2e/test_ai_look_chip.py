"""AI-AUTO-LOOK (SR200-7) in a real browser: the chip at the front of the lane line, its sheet and the line in "More
info", with the PC's ``ai_looks`` section played over the sync API. A hidden or refused look is never a chip, ratings
and compares show nothing, and the picture keeps its room."""

from __future__ import annotations

import hashlib
import json
import re
from contextlib import contextmanager
from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import (
    LOAD,
    RUN,
    SCHEMA_VERSION,
    hook,
    pair,
    ready,
    release_held,
    swipe,
    wait_for,
)
from tests.phone_e2e.sizes import SIZES
from tests.phone_e2e.test_lane_free import HOLD_LISTS
from tests.phone_e2e.test_rating_kinds import open_task
from tests.phone_e2e.test_review_lanes_triage import LISTS, publish_lists
from tests.phone_e2e.test_triage_space import check_room
from tests.review_gateway_service.rating_samples import grid_task
from tests.review_gateway_service.rating_samples import publish as publish_sitting

MORE_INFO = re.compile("More info")


def publish_looks(gateway, *entries: dict[str, Any]) -> None:
    body = {"items": list(entries)}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    response = gateway.sync.put(
        "/sync/v1/catalog-sections/ai_looks",
        json={
            "schema_version": SCHEMA_VERSION,
            "type": "catalog_section",
            "name": "ai_looks",
            "revision": hashlib.sha256(canonical.encode()).hexdigest(),
            "published_at": gateway.clock.stamp(),
            "truncated": False,
            "body": body,
        },
    )
    assert response.status_code == 200, response.text


def suggestion(
    item: dict[str, str], *findings: tuple[str, str], verdict: str = "defective"
) -> dict[str, Any]:
    return {
        "sha256": item["sha256"],
        "status": "suggestion",
        "verdict": verdict,
        "findings": [{"category": category, "region": region} for category, region in findings],
        "subject_count": "2",
        "looked_at": "2026-03-01T09:00:00.000Z",
    }


def arrived(phone, *names: str) -> None:
    for name in names:
        wait_for(
            lambda key=f"rg.section.{name}": phone.evaluate(
                "k => Boolean(localStorage.getItem(k))", key
            ),
            what=f"the {name} section on the phone",
            page=phone,
        )


def review(phone, gateway, items: list, *entries: dict[str, Any], lists=HOLD_LISTS) -> None:
    """A paired phone that has read the looks (and the lists), on the first of ``items``."""

    publish_lists(gateway, lists)
    publish_looks(gateway, *entries)
    pair(phone, gateway, scopes=("review", "queue"))
    arrived(phone, "ai_looks", "review_lists")
    phone.get_by_role("button", name=f"Review all ({len(items)})").click()
    ready(phone)


def chip(phone):
    return phone.locator(".ailook-chip")


@contextmanager
def more_info(phone):
    """The panel in the Info sheet; the sheet is shut again so that the screen under it can be used."""

    hook(phone, "triage.info").click()
    panel = hook(phone, "triage.info-sheet").locator("[data-hook='info.panel']")
    expect(panel).to_be_visible()
    yield panel
    hook(phone, "triage.info-close").click()
    expect(hook(phone, "triage.info-sheet")).to_have_count(0)


def expect_line(phone, text: str) -> None:
    with more_info(phone) as panel:
        expect(panel.locator(".ailook-line")).to_have_text(text)


def keep_and_go_on(phone) -> None:
    phone.get_by_role("button", name="Keep", exact=True).click()
    ready(phone)


def test_the_chip_leads_the_lane_line_and_its_sheet_only_tells(phone, gateway) -> None:
    items = [gateway.publish(f"n{index}", colour=index) for index in range(2)]
    review(
        phone,
        gateway,
        items,
        suggestion(items[0], ("Hands", "bottom_left"), ("Anatomy", "center")),
        suggestion(items[1], verdict="clean"),
    )

    expect(chip(phone)).to_have_text("AI: hands? +1")
    assert phone.locator(".laneline > :first-child").get_attribute("class") == "ailook-chip"
    expect_line(phone, "AI look: Hands (bottom left), Anatomy (center) (unverified)")

    chip(phone).click()
    sheet = phone.locator(".sheet")
    expect(sheet.get_by_role("heading")).to_have_text("Preview: unverified AI suggestion")
    expect(sheet.locator("li")).to_have_text(["Hands (bottom left)", "Anatomy (center)"])
    expect(sheet.get_by_text("People seen: 2", exact=True)).to_be_visible()
    expect(sheet.get_by_text("Looked:", exact=False)).to_be_visible()
    expect(sheet.get_by_text("It changes nothing: you decide.", exact=True)).to_be_visible()
    expect(sheet.get_by_role("button")).to_have_text(["Close"])
    sheet.get_by_role("button", name="Close").click()
    expect(phone.locator("#state")).to_have_text("Not decided")

    keep_and_go_on(phone)
    expect(chip(phone)).to_have_text("AI: clean")
    expect_line(phone, "AI look: no defect found (unverified)")
    release_held(phone)


def test_a_hidden_or_refused_look_is_no_chip_and_says_only_that(phone, gateway) -> None:
    items = [gateway.publish(f"n{index}", colour=index) for index in range(3)]
    review(
        phone,
        gateway,
        items,
        {"sha256": items[0]["sha256"], "status": "held_back"},
        {"sha256": items[1]["sha256"], "status": "no_suggestion", "reason": "declined"},
    )
    hidden = "AI look: hidden until you rate this one"

    expect(phone.locator(".laneline button").first).to_be_visible()
    expect(chip(phone)).to_have_count(0)
    expect_line(phone, hidden)

    keep_and_go_on(phone)
    expect(chip(phone)).to_have_count(0)
    expect_line(phone, "AI look: the model declined")

    phone.get_by_role("button", name="Previous item").click()
    ready(phone)
    expect_line(phone, hidden)  # rated here, PC not yet

    phone.get_by_role("button", name="Next item").click()
    ready(phone)
    keep_and_go_on(phone)  # the third was never looked at
    expect(chip(phone)).to_have_count(0)
    with more_info(phone) as panel:
        expect(panel.locator(".ailook-line")).to_be_hidden()
    release_held(phone)


def test_a_section_that_arrives_shows_on_the_picture_already_on_screen(phone, gateway) -> None:
    items = [gateway.publish("n0")]
    review(phone, gateway, items, {"sha256": items[0]["sha256"], "status": "held_back"})
    with more_info(phone) as panel:
        expect(chip(phone)).to_have_count(0)

        publish_looks(gateway, suggestion(items[0], ("Face", "top")))  # as after a rating on the PC
        phone.evaluate(
            f"async () => {{ {LOAD} await (await load('catalog.js')).refreshSection('ai_looks', 0); }}"
        )

        expect(chip(phone)).to_have_text("AI: face?")
        expect(panel.locator(".ailook-line")).to_have_text("AI look: Face (top) (unverified)")


@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
def test_the_picture_keeps_its_room_with_the_chip_there(phone, gateway, size) -> None:
    items = [gateway.publish(f"n{index}", colour=index) for index in range(2)]
    phone.set_viewport_size({"width": size[0], "height": size[1]})
    both = (("Rendering artifact", "whole_image"), ("Composition", "left"))
    review(phone, gateway, items, suggestion(items[0], *both))
    expect(chip(phone)).to_have_text("AI: artifact? +1")

    with_chip = check_room(phone, size[1], "with the chip")

    swipe(phone, -220, 0)  # delete: the next picture, which was never looked at
    ready(phone)
    expect(chip(phone)).to_have_count(0)
    after = check_room(phone, size[1], "after Delete")
    assert after["picture"] == with_chip["picture"], "the chip takes none of the picture's room"

    phone.get_by_role("button", name="Previous item").click()
    ready(phone)
    expect(chip(phone)).to_be_visible()  # beside the deleted item's one sentence
    deleted = check_room(phone, size[1], "a deleted picture with the chip")
    assert deleted["picture"] == with_chip["picture"]
    release_held(phone)


def test_an_older_pc_with_no_lane_line_has_no_chip(phone, gateway) -> None:
    items = [gateway.publish("n0")]
    review(phone, gateway, items, suggestion(items[0], ("Hands", "left")), lists=LISTS)

    expect_line(phone, "AI look: Hands (left) (unverified)")
    expect(chip(phone)).to_have_count(0)


def test_a_comparison_shows_nothing_of_a_look(phone, gateway) -> None:
    original = gateway.publish("orig")
    result = gateway.publish(
        "result", run_id="20261125_120000_reprocess", parent=original, colour=2
    )
    publish_lists(gateway, HOLD_LISTS)
    publish_looks(gateway, *(suggestion(item, ("Hands", "left")) for item in (original, result)))
    pair(phone, gateway, scopes=("review", "queue"))
    arrived(phone, "ai_looks", "review_lists")

    phone.goto(f"/#/triage/{RUN}/{result['library_id']}")
    expect(phone.locator("#state")).to_have_text("Rework result: which is better?")
    phone.get_by_role("button", name=MORE_INFO).click()  # the compare screen's own panel
    expect(hook(phone, "triage.info-sheet")).to_be_visible()

    expect(chip(phone)).to_have_count(0)
    expect(phone.locator(".ailook-line")).to_have_count(0)


def test_a_rating_sitting_shows_nothing_of_a_look(phone, gateway) -> None:
    item = gateway.publish("n0")
    publish_looks(gateway, suggestion(item, ("Hands", "left")))
    publish_sitting(gateway, grid_task())
    pair(phone, gateway, scopes=("review", "queue"))
    arrived(phone, "ai_looks")

    open_task(phone, "Demo grid")

    expect(phone.locator(".rt-tile")).to_have_count(6)
    expect(chip(phone)).to_have_count(0)
    expect(phone.locator(".ailook-line")).to_have_count(0)
