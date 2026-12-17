"""Triage in a real browser: touch swipes, reason tags, Undo, the run grid, and what reaches the gateway's outbox.

Every outcome is asserted on the gateway (the records the PC would list), not only on the screen, so a refactor of
the page that changes what is sent fails here even when it looks the same.
"""

from __future__ import annotations

import re
import time

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import (
    RUN,
    decisions,
    double_tap,
    hook,
    label,
    middle,
    pair,
    pinch,
    png,
    ready,
    release_held,
    swipe,
    tap,
    wait_for,
)
from tests.phone_e2e.sizes import LARGE, SMALL


def by_item(records) -> dict[str, dict]:
    return {record["target"]["library_id"]: record for record in decisions(records)}


def test_swipes_keep_delete_and_favorite_with_tags(phone, gateway) -> None:
    for index, name in enumerate(("one", "two", "three")):
        gateway.publish(name, colour=index)
    pair(phone, gateway)
    hook(phone, "inbox.review-all").click()

    ready(phone)
    expect(hook(phone, "triage.state")).to_have_text(label("triage.not_decided"))
    swipe(phone, 220, 0)  # right: keep
    expect(hook(phone, "triage.position")).to_contain_text("2 / 3")

    ready(phone)
    hook(phone, "triage.tag-face").click()
    swipe(phone, -220, 0)  # left: delete
    expect(hook(phone, "triage.position")).to_contain_text("3 / 3")

    ready(phone)
    swipe(phone, 0, -260)  # up: favorite
    expect(hook(phone, "triage.summary")).to_contain_text(label("triage.nothing_more"))
    release_held(phone)

    sent = wait_for(
        lambda: len(decisions(gateway.outbox())) == 3 and gateway.outbox(), what="three decisions"
    )
    records = by_item(sent)
    assert records["lib-one_____"]["decision"] == {"verdict": "keep", "favorite": False, "tags": []}
    assert records["lib-two_____"]["decision"] == {
        "verdict": "delete",
        "favorite": False,
        "tags": ["face"],
    }
    assert records["lib-three___"]["decision"] == {"verdict": "keep", "favorite": True, "tags": []}
    assert len({record["idempotency_key"] for record in records.values()}) == 3


def test_undo_takes_back_the_held_decision_before_it_is_sent(phone, gateway) -> None:
    gateway.publish("one")
    gateway.publish("two", colour=1)
    pair(phone, gateway)
    hook(phone, "inbox.review-all").click()
    ready(phone)
    hook(phone, "triage.delete").click()
    hook(phone, "core.undo").click()
    expect(hook(phone, "core.toast")).to_have_text(label("core.undone"))
    expect(hook(phone, "triage.position")).to_contain_text("1 / 2")
    ready(phone)
    time.sleep(0.5)
    assert decisions(gateway.outbox()) == [], "an undone decision never leaves the phone"

    hook(phone, "triage.keep").click()
    release_held(phone)
    sent = wait_for(lambda: decisions(gateway.outbox()), what="the kept decision")
    assert [record["decision"]["verdict"] for record in sent] == ["keep"]


def test_the_run_grid_keeps_the_rest(phone, gateway) -> None:
    for index, name in enumerate(("one", "two", "three")):
        gateway.publish(name, colour=index)
    pair(phone, gateway)
    hook(phone, "inbox.section-pipeline").click()
    hook(phone, "inbox.run").first.click()
    expect(phone.locator(".grid .tile")).to_have_count(3)
    hook(phone, "inbox.keep-rest").click()
    expect(hook(phone, "core.toast")).to_have_text(label("inbox.kept", n=3))
    release_held(phone)

    sent = wait_for(
        lambda: len(decisions(gateway.outbox())) == 3 and gateway.outbox(), what="three keeps"
    )
    assert {record["decision"]["verdict"] for record in decisions(sent)} == {"keep"}
    assert {record["target"]["library_id"] for record in decisions(sent)} == {
        "lib-one_____",
        "lib-two_____",
        "lib-three___",
    }


def test_deleting_a_run_asks_first(phone, gateway) -> None:
    gateway.publish("one")
    gateway.publish("two", colour=1)
    pair(phone, gateway)
    phone.goto(f"/#/run/{RUN}")
    hook(phone, "inbox.delete-run").click()
    expect(hook(phone, "inbox.delete-title")).to_have_text(label("inbox.delete_question", n=2))
    assert decisions(gateway.outbox()) == [], "nothing is deleted before the owner confirms"
    hook(phone, "inbox.delete-confirm").click()
    release_held(phone)
    sent = wait_for(
        lambda: len(decisions(gateway.outbox())) == 2 and gateway.outbox(), what="two deletes"
    )
    assert {record["decision"]["verdict"] for record in decisions(sent)} == {"delete"}


def overlaps(one: dict[str, float], other: dict[str, float]) -> bool:
    return (
        one["x"] < other["x"] + other["width"]
        and other["x"] < one["x"] + one["width"]
        and one["y"] < other["y"] + other["height"]
        and other["y"] < one["y"] + one["height"]
    )


@pytest.mark.parametrize("width", (LARGE[0], SMALL[0]))
def test_undo_sits_below_the_choices_and_covers_no_tag(phone, gateway, width) -> None:
    gateway.publish("one")
    gateway.publish("two", colour=1)
    pair(phone, gateway, scopes=("review", "queue"))  # with the action row, as on the owner's phone
    phone.set_viewport_size({"width": width, "height": phone.viewport_size["height"]})
    hook(phone, "inbox.review-all").click()
    ready(phone)
    keep = hook(phone, "triage.keep")
    before = keep.bounding_box()
    keep.click()
    ready(phone)

    undo = hook(phone, "core.undo")
    expect(undo).to_be_visible()
    box = undo.bounding_box()
    for tag in hook(phone, "triage.tags").locator("button").all():
        assert not overlaps(box, tag.bounding_box()), tag.inner_text()
    for choice in phone.locator(".actions button").all():
        under = choice.bounding_box()
        assert box["y"] >= under["y"] + under["height"]
    assert box["y"] + box["height"] <= phone.viewport_size["height"]
    assert box["x"] >= 0 and box["x"] + box["width"] <= width
    assert box["height"] < before["height"], "a short button"
    assert keep.bounding_box() == before, "the choices do not move when Undo appears"


def test_one_tap_on_the_picture_leaves_it_uncovered(phone, gateway) -> None:
    gateway.publish("one")
    pair(phone, gateway)
    hook(phone, "inbox.review-all").click()
    ready(phone)

    tap(phone, *middle(phone))
    phone.wait_for_timeout(600)  # longer than the two taps of a double tap may be apart

    expect(hook(phone, "info.panel")).to_be_hidden()
    expect(hook(phone, "triage.viewer")).to_have_count(0)
    expect(hook(phone, "core.sheet")).to_have_count(0)


def open_pictures(phone, gateway) -> dict[str, str]:
    """Two pictures under review; returns the first one's ``item_ref``."""

    first = gateway.publish("one")
    gateway.publish("two", colour=1)
    pair(phone, gateway)
    hook(phone, "inbox.review-all").click()
    ready(phone)
    return first


def picture(phone):
    return hook(phone, "triage.stage").locator("img")


def zoom_of(phone) -> str:
    return picture(phone).evaluate("(node) => node.style.transform")


def test_info_opens_in_a_half_sheet_and_back_closes_it(phone, gateway) -> None:
    gateway.publish("one")
    gateway.publish("two", colour=1)
    pair(phone, gateway)
    home = phone.url
    hook(phone, "inbox.review-all").click()
    ready(phone)
    room = hook(phone, "triage.stage").bounding_box()

    hook(phone, "triage.info").click()

    sheet = hook(phone, "triage.info-sheet")
    expect(hook(sheet, "info.panel")).to_be_visible()
    height = phone.viewport_size["height"]
    body = sheet.locator(".sheet-body").bounding_box()
    assert abs(body["height"] - height / 2) <= 2, body

    phone.go_back()  # the phone's Back
    expect(hook(phone, "core.sheet")).to_have_count(0)
    expect(hook(phone, "info.panel")).to_be_hidden()
    assert hook(phone, "triage.stage").bounding_box() == room

    hook(phone, "triage.info").click()  # and again, closed by its button
    expect(hook(sheet, "info.panel")).to_be_visible()
    hook(phone, "triage.info-close").click()
    expect(hook(phone, "core.sheet")).to_have_count(0)

    phone.go_back()  # the sheet left no history of its own: this leaves the review
    expect(hook(phone, "triage.stage")).to_have_count(0)
    assert phone.url.rstrip("/#") == home.rstrip("/#")


def test_a_double_tap_zooms_in_place_and_loads_the_original_once(phone, gateway) -> None:
    item = open_pictures(phone, gateway)
    original = f"/media/{item['library_id']}/{item['sha256']}/original"
    assert gateway.requests.count(original) == 0
    stage = hook(phone, "triage.stage")
    room = stage.bounding_box()

    double_tap(phone, *middle(phone))

    expect(stage).to_have_attribute("data-zoomed", "")
    expect(picture(phone)).to_have_attribute("src", original)
    assert "scale(2.5)" in zoom_of(phone)
    expect(hook(phone, "triage.zoom-status")).to_have_count(0)
    expect(hook(phone, "triage.viewer")).to_have_count(0)  # in place, not over the screen
    assert stage.bounding_box() == room

    before = zoom_of(phone)
    swipe(phone, -60, 40)  # a drag pans
    assert zoom_of(phone) != before
    assert "scale(2.5)" in zoom_of(phone)

    double_tap(phone, *middle(phone))  # back to fit
    expect(stage).not_to_have_attribute("data-zoomed", "")
    assert zoom_of(phone) == ""

    double_tap(phone, *middle(phone))
    expect(stage).to_have_attribute("data-zoomed", "")
    assert gateway.requests.count(original) == 1


def test_a_swipe_while_zoomed_decides_nothing(phone, gateway) -> None:
    open_pictures(phone, gateway)
    double_tap(phone, *middle(phone))
    expect(hook(phone, "triage.stage")).to_have_attribute("data-zoomed", "")

    swipe(phone, 220, 0)
    swipe(phone, -220, 0)
    swipe(phone, 0, -260)
    release_held(phone)
    phone.wait_for_timeout(500)

    assert decisions(gateway.outbox()) == []
    expect(hook(phone, "triage.position")).to_contain_text("1 / 2")

    double_tap(phone, *middle(phone))  # at fit a swipe decides again
    swipe(phone, 220, 0)
    expect(hook(phone, "triage.position")).to_contain_text("2 / 2")


def test_a_pinch_zooms_and_pinching_back_fits(phone, gateway) -> None:
    open_pictures(phone, gateway)
    stage = hook(phone, "triage.stage")

    pinch(phone, *middle(phone), 80, 240)

    expect(stage).to_have_attribute("data-zoomed", "")
    assert "scale(3)" in zoom_of(phone)

    pinch(phone, *middle(phone), 240, 40)
    expect(stage).not_to_have_attribute("data-zoomed", "")
    assert zoom_of(phone) == ""
    release_held(phone)
    phone.wait_for_timeout(300)
    assert decisions(gateway.outbox()) == [], "a pinch is never a swipe"
    expect(hook(phone, "triage.position")).to_contain_text("1 / 2")


def test_an_original_that_cannot_load_says_so_and_keeps_the_picture(phone, gateway) -> None:
    item = open_pictures(phone, gateway)
    original = f"/media/{item['library_id']}/{item['sha256']}/original"
    gateway.answers[original] = (404, {}, b"", 0)
    shown = picture(phone).get_attribute("src")

    double_tap(phone, *middle(phone))

    expect(hook(phone, "triage.zoom-status")).to_have_text(label("triage.full_failed"))
    expect(picture(phone)).to_have_attribute("src", shown)


def test_full_size_under_more_still_opens_the_viewer(phone, gateway) -> None:
    open_pictures(phone, gateway)
    hook(phone, "triage.more").click()
    hook(phone, "triage.full-size").click()
    viewer = hook(phone, "triage.viewer")
    expect(viewer).to_be_visible()

    double_tap(phone, *middle(phone, "[data-hook='triage.viewer']"))  # from fit it closes
    expect(viewer).to_have_count(0)


def test_more_shows_the_pcs_line_when_it_arrives_after_the_sheet_opens(phone, gateway) -> None:
    open_pictures(phone, gateway)
    # The first status answer has not come yet: the header's line is empty and hidden.
    phone.evaluate(
        "() => { const n = document.getElementById('pc-line'); n.textContent = ''; n.hidden = true; }"
    )
    hook(phone, "triage.more").click()
    expect(hook(phone, "triage.more-pc-line")).to_be_hidden()

    phone.evaluate(
        "() => { const n = document.getElementById('pc-line'); n.textContent = 'PC last seen just now'; n.hidden = false; }"
    )
    expect(hook(phone, "triage.more-pc-line")).to_have_text("PC last seen just now")


def test_the_small_picture_stands_in_until_the_large_one_arrives(phone, gateway) -> None:
    item = gateway.publish("one")
    address = f"/media/{item['library_id']}/{item['sha256']}/preview"
    large = png(120, 180, (200, 60, 60))
    gateway.answers[address] = (200, {"content-type": "image/png"}, large, 3.0)
    pair(phone, gateway)
    hook(phone, "inbox.review-all").click()

    small = hook(phone, "triage.small")
    expect(small).to_be_visible()
    expect(small).to_have_css("background-image", re.compile(r"/thumb"))
    expect(small).to_have_css("background-size", "contain")
    stage = hook(phone, "triage.stage").bounding_box()
    assert small.bounding_box()["height"] == pytest.approx(stage["height"], abs=1), (
        "fills the stage"
    )
    expect(hook(phone, "triage.keep")).to_be_disabled()

    expect(hook(phone, "triage.keep")).to_be_enabled()
    expect(small).to_have_count(0)


def test_a_run_ends_on_its_counts_and_goes_on_to_the_next_run(phone, gateway) -> None:
    for index, name in enumerate(("one", "two", "three")):
        gateway.publish(name, colour=index)
    gateway.publish("four", run_id="20261124_090000_next", colour=3)
    pair(phone, gateway)
    phone.goto(f"/#/triage/{RUN}")
    for choice in ("delete", "favorite", "keep"):
        ready(phone)
        hook(phone, f"triage.{choice}").click()

    expect(hook(phone, "triage.summary-kept")).to_have_text(label("triage.summary_kept", n=1))
    expect(hook(phone, "triage.summary-favorited")).to_have_text(
        label("triage.summary_favorited", n=1)
    )
    expect(hook(phone, "triage.summary-deleted")).to_have_text(label("triage.summary_deleted", n=1))
    # The last decision is still held for Undo.
    expect(hook(phone, "triage.summary-unsent")).to_have_text(label("triage.summary_unsent", n=1))
    release_held(phone)
    expect(hook(phone, "triage.summary-unsent")).to_have_count(0)

    go = hook(phone, "triage.summary-go")
    expect(go).to_have_text(label("triage.summary_next"))
    go.click()
    expect(hook(phone, "triage.position")).to_contain_text("1 / 1")
    ready(phone)
    hook(phone, "triage.keep").click()
    release_held(phone)

    expect(go).to_have_text(label("triage.summary_back"))
    go.click()
    expect(hook(phone, "inbox.section-pipeline")).to_be_visible()


def test_undo_on_the_summary_brings_the_last_item_back(phone, gateway) -> None:
    gateway.publish("one")
    pair(phone, gateway)
    hook(phone, "inbox.review-all").click()
    ready(phone)
    hook(phone, "triage.delete").click()
    expect(hook(phone, "triage.summary")).to_be_visible()

    hook(phone, "core.undo").click()

    expect(hook(phone, "triage.position")).to_contain_text("1 / 1")
    assert decisions(gateway.outbox()) == []
