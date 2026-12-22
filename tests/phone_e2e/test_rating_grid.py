"""RG-RANK in a real browser: a ranking of pictures in a three-column grid with reject, anatomy and adherence answers.

Tap order, reject, undo, a reload that resumes the sitting, answers made while unreachable, a long press, and Submit
that waits until every item is whole.
"""

from __future__ import annotations

import re
from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import pair, wait_for
from tests.phone_e2e.test_rating_kinds import ANSWERS, UNSENT, open_task, submit
from tests.review_gateway_service.rating_samples import grid_task, publish

TITLE = "Demo grid"


def tile(phone: Any, clip: str) -> Any:
    return phone.locator(f".rt-tile[data-clip='{clip}']")


def badge(phone: Any, clip: str) -> Any:
    return phone.locator(f".rt-cell:has(.rt-tile[data-clip='{clip}']) .rt-badge")


def tap(phone: Any, *clips: str) -> None:
    for clip in clips:
        tile(phone, clip).click()


def mark(phone: Any, clip: str, *acts: str) -> None:
    """Open a picture's menu, press each ``name:value`` in it and close it."""

    phone.locator(f".rt-more[data-menu='{clip}']").click()
    for act in acts:
        phone.locator(f"#sheet [data-act='{act}']").click()
    phone.locator("#sheet").get_by_role("button", name="Done").click()
    expect(phone.locator("#sheet")).to_have_count(0)


def places(phone: Any, clips: str) -> list[str]:
    return [badge(phone, clip).inner_text() for clip in clips]


def start(phone: Any, gateway: Any) -> None:
    publish(gateway, grid_task())
    pair(phone, gateway)
    open_task(phone, TITLE)
    expect(phone.locator("#rt-submit")).to_have_text("0 of 2 answered")


def test_the_pictures_are_a_three_column_grid_under_the_checklist(phone, gateway) -> None:
    start(phone, gateway)

    expect(phone.locator(".rt-tile")).to_have_count(6)
    boxes = [tile(phone, clip).bounding_box() for clip in "ABCDEF"]
    assert boxes[0]["y"] == boxes[1]["y"] == boxes[2]["y"] < boxes[3]["y"] == boxes[4]["y"]
    assert boxes[0]["x"] < boxes[1]["x"] < boxes[2]["x"] and boxes[3]["x"] == boxes[0]["x"]
    checklist = phone.locator(".rt-checklist")
    expect(checklist).to_contain_text("red door")
    assert checklist.bounding_box()["y"] < boxes[0]["y"]
    # The pictures themselves have loaded, and no picture is named by anything but its letter.
    expect(tile(phone, "A").locator("img")).to_have_js_property("complete", True)


def test_a_tap_gives_the_next_place_a_second_tap_takes_it_back(phone, gateway) -> None:
    start(phone, gateway)

    tap(phone, "C", "A", "F")
    assert places(phone, "CAF") == ["1", "2", "3"]
    tap(phone, "A")  # undo the second place: F moves up
    assert places(phone, "CAF") == ["1", "", "2"]
    tap(phone, "A")
    assert places(phone, "CAF") == ["1", "3", "2"]
    expect(tile(phone, "C")).to_have_attribute("aria-label", "Picture C, place 1")
    expect(phone.locator(".rt-gridstatus")).to_contain_text("Ranked 3 of 6")


def test_a_whole_grid_is_ranked_rejected_marked_and_submitted(phone, gateway) -> None:
    start(phone, gateway)
    submit_button = phone.locator("#rt-submit")

    # The last picture takes the last place itself: five taps rank six.
    tap(phone, "C", "A", "F", "D", "B")
    assert places(phone, "CAFDBE") == ["1", "2", "3", "4", "5", "6"]
    expect(submit_button).to_be_disabled()

    # Rejecting a picture takes it out of the order; rejecting it again puts it back to be placed.
    mark(phone, "E", "reject:blocked")
    expect(tile(phone, "E")).to_have_attribute("aria-label", "Picture E, rejected")
    assert places(phone, "CAFDBE") == ["1", "2", "3", "4", "5", ""]
    mark(phone, "E", "reject:blocked")
    assert places(phone, "CAFDBE") == ["1", "2", "3", "4", "5", ""]  # kept again, not yet placed
    tap(phone, "E")
    assert places(phone, "E") == ["6"]
    mark(phone, "E", "reject:blocked")  # leave it out for good

    # The checklist marks: every kept picture needs one, and the item is not whole without them.
    expect(phone.locator(".rt-gridstatus")).to_contain_text("5 to mark against the checklist")
    mark(phone, "C", "adherence:met")
    mark(phone, "A", "adherence:partly")
    mark(phone, "F", "adherence:missed")
    mark(phone, "D", "adherence:met", "anatomy:yes")
    expect(submit_button).to_have_text("0 of 2 answered")
    mark(phone, "B", "adherence:met")
    expect(submit_button).to_have_text("1 of 2 answered")
    expect(submit_button).to_be_disabled()

    # The second item has no checklist: its order is all it needs.
    phone.get_by_role("button", name="Next").click()
    expect(phone.locator(".rt-checklist")).to_have_count(0)
    tap(phone, "B", "C")
    assert places(phone, "ABC") == ["3", "1", "2"]
    expect(submit_button).to_have_text("Submit ratings")

    answers = {(a["item_id"], a["clip_id"]): a["values"] for a in submit(phone, gateway)}
    assert answers[("s01", "")] == {"rank": "C>A>F>D>B"}
    assert answers[("s01", "E")] == {"reject": "blocked"}
    assert answers[("s01", "A")] == {"adherence": "partly"}
    assert answers[("s01", "D")] == {"adherence": "met", "anatomy": "yes"}
    assert answers[("s02", "")] == {"rank": "B>C>A"}
    assert ("s01", "") in answers and not any(
        c == "E" and "adherence" in v for (_i, c), v in answers.items()
    )


def test_rejecting_a_marked_picture_drops_its_mark_and_a_lone_picture_is_its_own_order(
    phone, gateway
) -> None:
    start(phone, gateway)
    phone.get_by_role("button", name="Next").click()
    expect(phone.locator(".rt-tile")).to_have_count(3)
    mark(phone, "A", "anatomy:yes")
    mark(phone, "A", "reject:bad")
    mark(phone, "B", "reject:blocked")
    # Only C is left, so its own id is the order and this item is whole; the first item is not.
    expect(phone.locator("#rt-submit")).to_have_text("1 of 2 answered")
    assert places(phone, "ABC") == ["", "", "1"]
    phone.get_by_role("button", name="Previous").click()
    # Both items have a picture B, so wait for the first one's six tiles before opening its menu.
    expect(phone.locator(".rt-tile")).to_have_count(6)
    mark(phone, "B", "adherence:met")
    mark(phone, "B", "reject:bad")  # a rejected picture keeps no mark
    phone.locator(".rt-more[data-menu='B']").click()
    expect(phone.locator("#sheet [data-act='adherence:met']")).to_have_count(0)


def test_a_reload_resumes_the_order_and_the_answers_already_made(phone, gateway) -> None:
    start(phone, gateway)
    tap(phone, "C", "A")
    mark(phone, "D", "reject:bad", "anatomy:yes")
    mark(phone, "B", "adherence:partly")

    phone.context.route(ANSWERS, lambda route: route.abort("internetdisconnected"))
    mark(phone, "F", "adherence:met")  # made while the gateway is unreachable: kept on the phone
    wait_for(lambda: "F" in phone.evaluate(UNSENT), what="the answer to wait", page=phone)
    phone.context.unroute(ANSWERS)
    phone.evaluate("window.dispatchEvent(new Event('online'))")
    wait_for(lambda: phone.evaluate(UNSENT) == "{}", what="the answers to be sent", page=phone)

    phone.reload()
    expect(phone.locator(".rt-tile")).to_have_count(6)
    assert places(phone, "CA") == ["1", "2"]  # a half-made order is kept on the phone
    expect(tile(phone, "D")).to_have_attribute("aria-label", "Picture D, rejected")
    phone.locator(".rt-more[data-menu='B']").click()
    expect(phone.locator("#sheet [data-act='adherence:partly']")).to_have_attribute(
        "aria-pressed", "true"
    )
    phone.locator("#sheet").get_by_role("button", name="Done").click()
    phone.locator(".rt-more[data-menu='D']").click()
    expect(phone.locator("#sheet [data-act='anatomy:yes']")).to_have_attribute(
        "aria-pressed", "true"
    )
    phone.locator("#sheet").get_by_role("button", name="Done").click()

    # Finish it from where it was left.
    tap(phone, "F", "B")
    assert places(phone, "CAFBE") == ["1", "2", "3", "4", "5"]
    mark(phone, "C", "adherence:met")
    mark(phone, "A", "adherence:met")
    mark(phone, "E", "adherence:met")
    expect(phone.locator("#rt-submit")).to_have_text("1 of 2 answered")


def test_a_long_press_shows_the_picture_full_size_without_ranking_it(phone, gateway) -> None:
    start(phone, gateway)
    box = tile(phone, "B").bounding_box()
    phone.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    phone.mouse.down()
    phone.wait_for_timeout(700)
    phone.mouse.up()

    zoom = phone.locator(".rt-zoom")
    expect(zoom).to_be_visible()
    expect(zoom.locator("img")).to_have_attribute("alt", "Picture B, full size")
    zoom.get_by_role("button", name="Close B").click()
    expect(zoom).to_have_count(0)
    assert places(phone, "B") == [""]  # the hold was not a tap

    tap(phone, "B")  # a tap after it is a tap again
    assert places(phone, "B") == ["1"]


def test_the_grid_loads_the_small_copies_and_a_hold_opens_the_full_picture(phone, gateway) -> None:
    task = grid_task(thumbs=True)
    publish(gateway, task)
    pair(phone, gateway)
    open_task(phone, TITLE)
    first = task["items"][0]["clips"][0]
    small, full = first["thumb"]["sha256"], first["media"]["sha256"]
    expect(tile(phone, "A").locator("img")).to_have_attribute("src", re.compile(small))
    assert not [path for path in gateway.requests if full in path]

    box = tile(phone, "A").bounding_box()
    phone.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    phone.mouse.down()
    phone.wait_for_timeout(700)
    phone.mouse.up()
    expect(phone.locator(".rt-zoom img")).to_have_attribute("src", re.compile(full))
