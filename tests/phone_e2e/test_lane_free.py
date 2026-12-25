"""LANE-FREE in a real browser at 375 x 812: the lane chips are the item on screen's, whether or not it is decided.

- a lane on an item that is not decided sends a ``hold`` and the screen stays on it;
- a lane on a kept item moves it with its verdict and favourite unchanged;
- the record is always about the item on screen, also right after another decision;
- Keep on a held item leaves it in its lane; Undo takes a hold back;
- the picture keeps at least 75% of the height under the header with at most two chip lines.

The lists say ``lane_hold`` only here: every other phone test runs with lists that do not, as an older PC or gateway.
"""

from __future__ import annotations

from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import (
    RUN,
    decisions,
    hook,
    label,
    pair,
    ready,
    release_held,
    swipe,
    wait_for,
)
from tests.phone_e2e.sizes import PHONE, SIZES
from tests.phone_e2e.test_review_lanes_triage import LISTS, long_press, publish_lists
from tests.phone_e2e.test_review_lanes_view import entry, lane, lib, publish_lanes
from tests.phone_e2e.test_stage_pairs import group_ready, publish_group
from tests.phone_e2e.test_triage_space import check_room

#: With a second reason to keep a picture, so that one can be added to the other.
GREAT_LIGHT = {**LISTS["reasons"][-1], "id": "great_light", "label": "Great light", "order": 20}
HOLD_LISTS: dict[str, Any] = {
    **LISTS,
    "reasons": [*LISTS["reasons"], GREAT_LIGHT],
    "lane_hold": True,
}
SIZE = PHONE


def start(phone, gateway) -> None:
    publish_lists(gateway, HOLD_LISTS)
    pair(phone, gateway, scopes=("review", "queue"))
    wait_for(
        lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.review_lists'))"),
        what="the lists on the phone",
        page=phone,
    )
    phone.set_viewport_size({"width": SIZE[0], "height": SIZE[1]})


def review(phone, gateway, count: int = 3) -> None:
    for index in range(count):
        gateway.publish(f"n{index}", colour=index)
    start(phone, gateway)
    phone.get_by_role("button", name=f"Review all ({count})").click()
    ready(phone)


def on_screen(phone) -> str:
    source = phone.locator(".triage .stage > img").get_attribute("src")
    return next(part for part in source.split("/") if part.startswith("lib-"))


def lane_chip(phone, name: str):
    return phone.locator(".triage .laneline").get_by_role("button", name=name, exact=True)


def sent(gateway, count: int) -> list[dict[str, Any]]:
    release = decisions(gateway.outbox())
    if len(release) != count:
        release = wait_for(
            lambda: len(decisions(gateway.outbox())) == count and decisions(gateway.outbox()),
            what=f"{count} decisions, got {decisions(gateway.outbox())}",
        )
    return release


def said(record: dict[str, Any]) -> tuple[str, str, bool, str]:
    decision = record["decision"]
    return (
        record["target"]["library_id"],
        decision["verdict"],
        decision["favorite"],
        decision.get("lane", {}).get("id", ""),
    )


# Wider than any phone's font, so a long status line shows here what only a wide system font showed before.
WIDE = ".tray, .tray * { letter-spacing: 0.15em !important; }"


@pytest.mark.parametrize("size", SIZES)
def test_a_held_items_longer_status_stays_one_thin_line(phone, gateway, size) -> None:
    review(phone, gateway)
    phone.set_viewport_size({"width": size[0], "height": size[1]})
    # A constructed sheet: the page allows no inline style.
    phone.evaluate(
        "css => { const s = new CSSStyleSheet(); s.replaceSync(css); document.adoptedStyleSheets = [s]; }",
        WIDE,
    )
    row = hook(phone, "triage.tray")
    thin = row.bounding_box()["height"]
    assert thin <= 3 * 16, thin
    before = check_room(phone, size[1], "before a lane")

    lane_chip(phone, "Rework").click()
    phone.locator(".sheet").get_by_role("button", name="Close", exact=True).click()

    expect(phone.locator("#state")).to_contain_text("In Rework · not decided")
    assert row.bounding_box()["height"] == thin
    assert check_room(phone, size[1], "held")["zones"] == before["zones"]
    # The chips are one line that scrolls sideways, never a second one.
    chips = phone.locator(".laneline")
    assert chips.bounding_box()["height"] <= 3 * 16
    tops = chips.locator("button").evaluate_all("all => all.map((one) => one.offsetTop)")
    assert len(set(tops)) == 1, tops


def test_a_lane_on_an_item_that_is_not_decided_holds_it_and_stays_on_it(phone, gateway) -> None:
    review(phone, gateway)
    shown = on_screen(phone)
    before = check_room(phone, SIZE[1], "before a lane")

    lane_chip(phone, "Later").click()

    expect(phone.locator("#state")).to_contain_text("In Later · not decided")
    assert on_screen(phone) == shown
    expect(lane_chip(phone, "Later")).to_have_attribute("aria-pressed", "true")
    after = check_room(phone, SIZE[1], "held")
    assert after["picture"] == before["picture"]
    release_held(phone)
    [record] = sent(gateway, 1)
    assert said(record) == (shown, "hold", False, "inbox")

    # Keep leaves it in that lane.
    phone.get_by_role("button", name="Keep", exact=True).click()
    ready(phone)
    release_held(phone)
    assert said(sent(gateway, 2)[-1]) == (shown, "keep", False, "inbox")


def test_a_lane_acts_on_the_item_on_screen_not_the_one_just_decided(phone, gateway) -> None:
    review(phone, gateway)
    first = on_screen(phone)
    phone.get_by_role("button", name="Keep", exact=True).click()
    ready(phone)
    second = on_screen(phone)
    assert second != first
    # The decision before has its own line, with its thumbnail and no lane chips.
    row = phone.locator(".chiprow")
    expect(row.locator(".chiprow-title")).to_contain_text("Kept → Gallery")
    expect(row.get_by_role("button", name="Later", exact=True)).to_have_count(0)
    check_room(phone, SIZE[1], "after Keep")

    lane_chip(phone, "Later").click()

    expect(phone.locator("#state")).to_contain_text("In Later · not decided")
    release_held(phone)
    assert [said(record) for record in sent(gateway, 2)] == [
        (first, "keep", False, ""),
        (second, "hold", False, "inbox"),
    ]


def test_a_lane_on_a_kept_item_moves_it_and_keeps_its_verdict(phone, gateway) -> None:
    review(phone, gateway)
    first = on_screen(phone)
    phone.get_by_role("button", name="Favorite", exact=True).click()
    ready(phone)
    # Read the Favorite before the next record: the gateway replaces a record about an item that nothing has read.
    release_held(phone)
    sent(gateway, 1)
    phone.get_by_role("button", name="Previous item").click()
    ready(phone)
    assert on_screen(phone) == first

    lane_chip(phone, "Later").click()

    expect(phone.locator("#state")).to_contain_text("Favorite")
    expect(lane_chip(phone, "Later")).to_have_attribute("aria-pressed", "true")
    assert on_screen(phone) == first
    release_held(phone)
    assert said(sent(gateway, 2)[-1]) == (first, "keep", True, "inbox")


def test_undo_takes_a_hold_back(phone, gateway) -> None:
    review(phone, gateway)
    shown = on_screen(phone)
    lane_chip(phone, "Later").click()
    expect(phone.locator("#state")).to_contain_text("not decided")

    phone.get_by_role("button", name="Undo", exact=True).click()

    expect(phone.locator("#state")).to_have_text("Not decided")
    assert on_screen(phone) == shown
    expect(lane_chip(phone, "Later")).to_have_attribute("aria-pressed", "false")
    assert decisions(gateway.outbox()) == []


def test_rework_holds_the_item_and_opens_its_actions(phone, gateway) -> None:
    review(phone, gateway)

    lane_chip(phone, "Rework").click()

    sheet = phone.locator(".sheet")
    expect(sheet.get_by_role("heading", name="Rework", exact=True)).to_be_visible()
    sheet.get_by_role("button", name="Close", exact=True).click()
    expect(lane_chip(phone, "Fix ▸")).to_be_visible()
    expect(phone.locator("#state")).to_contain_text("In Rework · not decided")
    check_room(phone, SIZE[1], "held for Rework")


def test_a_held_item_leaves_the_stream_and_its_run_says_so(phone, gateway) -> None:
    review(phone, gateway, count=2)
    lane_chip(phone, "Later").click()
    release_held(phone)
    sent(gateway, 1)

    phone.goto(f"/#/run/{RUN}")

    expect(phone.get_by_role("button", name="To review (1)")).to_be_visible()
    phone.get_by_role("button", name="All (2)").click()
    expect(
        phone.get_by_role("button", name="image, in a lane, not decided", exact=False)
    ).to_have_count(1)
    phone.get_by_role("button", name="Delete this run…").click()
    expect(phone.locator(".sheet")).to_contain_text("1 in lanes stay")
    expect(phone.locator(".sheet").get_by_role("heading")).to_have_text("Delete 1?")


def test_a_held_item_in_its_lane_can_be_decided_there(phone, gateway) -> None:
    refs = {name: gateway.publish(name, colour=at) for at, name in enumerate(["n0", "n1"])}
    held = [entry(gateway, refs["n0"], held=True), entry(gateway, refs["n1"], held=True)]
    publish_lanes(
        gateway,
        {
            "lanes": [lane("rework", held), lane("inbox", []), lane("gallery", [])],
            "not_on_phone": {},
        },
    )
    start(phone, gateway)
    wait_for(
        lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.lanes'))"),
        what="the lanes on the phone",
        page=phone,
    )
    phone.goto("/#/lanes/rework")
    phone.get_by_role("button", name="Select", exact=True).click()
    phone.get_by_role("button", name="Select all", exact=True).click()
    expect(phone.get_by_role("button", name="Mark done", exact=True)).to_be_disabled()

    phone.goto(f"/#/lanes/rework/{lib('n0')}")

    view = phone.locator(".lane-view")
    expect(view.locator(".status")).to_contain_text("not decided")
    for name in ("Delete", "★ Favorite", "Keep"):
        expect(view.get_by_role("button", name=name, exact=True)).to_be_visible()
    expect(view.get_by_role("button", name="Mark done")).to_have_count(0)
    picture = view.locator(".stage").bounding_box()
    # PHONE-UX-09A-2: the item screen hides the app header; the stage keeps 75% of the viewport.
    assert picture["height"] >= 0.75 * SIZE[1], picture

    swipe(phone, 220, 0)  # a held item keeps its right swipe: Keep

    expect(phone.locator("#toast")).to_contain_text("Immich waits until it leaves Rework")
    release_held(phone)
    [record] = sent(gateway, 1)
    assert said(record) == (lib("n0"), "keep", False, "rework")


def test_another_lane_from_a_lane_item_stays_on_it(phone, gateway) -> None:
    ref = gateway.publish("n0")
    publish_lanes(
        gateway,
        {"lanes": [lane("rework", [entry(gateway, ref)]), lane("inbox", [])], "not_on_phone": {}},
    )
    start(phone, gateway)
    wait_for(
        lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.lanes'))"),
        what="the lanes on the phone",
        page=phone,
    )
    phone.goto(f"/#/lanes/rework/{lib('n0')}")
    view = phone.locator(".lane-view")

    view.locator(".laneline").get_by_role("button", name="Later", exact=True).click()

    expect(view.locator(".status")).to_contain_text("Later")
    expect(view.locator(".status")).not_to_contain_text("not decided")
    release_held(phone)
    [record] = sent(gateway, 1)
    assert said(record) == (lib("n0"), "keep", False, "inbox")


def test_a_favourite_moved_from_its_lane_stays_one(phone, gateway) -> None:
    ref = gateway.publish("n0")
    kept = entry(gateway, ref, favorite=True)
    publish_lanes(
        gateway, {"lanes": [lane("rework", [kept]), lane("inbox", [])], "not_on_phone": {}}
    )
    start(phone, gateway)
    wait_for(
        lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.lanes'))"),
        what="the lanes on the phone",
        page=phone,
    )
    phone.goto(f"/#/lanes/rework/{lib('n0')}")
    view = phone.locator(".lane-view")

    view.locator(".laneline").get_by_role("button", name="Later", exact=True).click()
    expect(view.locator(".status")).to_contain_text("Later")
    release_held(phone)
    assert said(sent(gateway, 1)[-1]) == (lib("n0"), "keep", True, "inbox")


def test_a_stage_group_takes_a_lane_for_its_final_without_deciding(phone, gateway) -> None:
    members = publish_group(gateway, "pair")
    final = members[-1]["library_id"]
    start(phone, gateway)
    phone.get_by_role("button", name="Review all (1)").click()
    group_ready(phone)
    height = phone.locator(".stage").bounding_box()["height"]

    phone.get_by_role("button", name="Lane for the final").click()
    phone.locator(".sheet").get_by_role("button", name="Later", exact=True).click()

    expect(phone.locator("#state")).to_contain_text("In Later · not decided")
    assert phone.locator(".stage").bounding_box()["height"] == height
    release_held(phone)
    [record] = sent(gateway, 1)
    assert said(record) == (final, "hold", False, "inbox")

    hook(phone, "stage.final").click()
    release_held(phone)
    kept = [said(r) for r in sent(gateway, 3)[1:]]
    assert (final, "keep", False, "inbox") in kept


def last_for(gateway, library_id: str, **wanted: Any) -> dict[str, Any]:
    """The newest decision sent for the item, once it says what is ``wanted``."""

    def found() -> dict[str, Any] | None:
        mine = [r for r in decisions(gateway.outbox()) if r["target"]["library_id"] == library_id]
        fits = mine and all(mine[-1]["decision"].get(key) == value for key, value in wanted.items())
        return mine[-1] if fits else None

    return wait_for(found, what=f"a decision for {library_id} with {wanted}")


def test_a_favorite_on_a_kept_item_keeps_why_it_was_kept(phone, gateway) -> None:
    review(phone, gateway, 2)
    first = on_screen(phone)
    hook(phone, "triage.keep").click()
    ready(phone)
    hook(phone, "chips.why").click()
    reason = hook(phone, "chips.why-kept").locator("[data-chip]").first
    why = reason.get_attribute("data-chip")
    reason.click()
    release_held(phone)
    assert last_for(gateway, first, verdict="keep")["decision"]["reasons"] == [why]

    hook(phone, "triage.previous").click()
    ready(phone)
    assert on_screen(phone) == first
    hook(phone, "triage.favorite").click()
    release_held(phone)

    again = last_for(gateway, first, favorite=True)["decision"]
    assert again["reasons"] == [why], "the Keep before it said why; this one must not drop that"


def newest_in(gateway, library_id: str, lane_id: str, after: str = "") -> dict[str, Any] | None:
    """The newest decision sent for the item when it names the lane and is not the record ``after``."""

    mine = [r for r in decisions(gateway.outbox()) if r["target"]["library_id"] == library_id]
    if not mine or mine[-1]["record_id"] == after or said(mine[-1])[3] != lane_id:
        return None
    return mine[-1]


def test_a_favorite_keeps_its_star_until_it_is_taken_off(phone, gateway) -> None:
    review(phone, gateway, 2)
    first = on_screen(phone)
    favorite = hook(phone, "triage.favorite")
    favorite.click()
    ready(phone)
    release_held(phone)
    last_for(gateway, first, favorite=True)

    # A lane, then Keep to move on: neither says anything about the star.
    hook(phone, "triage.previous").click()
    ready(phone)
    lane_chip(phone, "Later").click()
    expect(lane_chip(phone, "Later")).to_have_attribute("aria-pressed", "true")
    release_held(phone)
    moved = wait_for(lambda: newest_in(gateway, first, "inbox"), what="the lane")
    assert said(moved) == (first, "keep", True, "inbox")
    hook(phone, "triage.keep").click()
    ready(phone)
    release_held(phone)
    kept = wait_for(
        lambda: newest_in(gateway, first, "inbox", after=moved["record_id"]), what="the Keep"
    )
    assert said(kept) == (first, "keep", True, "inbox")

    # The button of a favourite takes the star off, and says so.
    hook(phone, "triage.previous").click()
    ready(phone)
    expect(favorite).to_have_text(label("triage.unfavorite_button"))
    favorite.click()
    release_held(phone)
    assert said(last_for(gateway, first, favorite=False)) == (first, "keep", False, "inbox")


def test_the_original_kept_in_a_compare_stays_in_its_lane(phone, gateway) -> None:
    original = gateway.publish("orig")
    start(phone, gateway)
    phone.goto(f"/#/triage/{RUN}/{original['library_id']}")
    ready(phone)
    lane_chip(phone, "Later").click()
    release_held(phone)
    assert said(last_for(gateway, original["library_id"], verdict="hold"))[3] == "inbox"

    result = gateway.publish(
        "result", run_id="20261125_120000_reprocess", parent=original, colour=2
    )
    phone.goto(f"/#/triage/{RUN}/{result['library_id']}")
    keep_original = hook(phone, "compare.original")
    expect(keep_original).to_be_enabled()
    keep_original.click()
    release_held(phone)

    kept = last_for(gateway, original["library_id"], verdict="keep")
    assert said(kept) == (original["library_id"], "keep", False, "inbox")


def test_the_original_kept_over_its_rework_leaves_the_rework_lane(phone, gateway) -> None:
    original = gateway.publish("orig")
    start(phone, gateway)
    phone.goto(f"/#/triage/{RUN}/{original['library_id']}")
    ready(phone)
    lane_chip(phone, "Rework").click()
    release_held(phone)
    assert said(last_for(gateway, original["library_id"], verdict="hold"))[3] == "rework"

    result = gateway.publish(
        "result", run_id="20261125_120000_reprocess", parent=original, colour=2
    )
    phone.goto(f"/#/triage/{RUN}/{result['library_id']}")
    keep_original = hook(phone, "compare.original")
    expect(keep_original).to_be_enabled()
    keep_original.click()
    release_held(phone)

    kept = last_for(gateway, original["library_id"], verdict="keep")
    assert said(kept) == (original["library_id"], "keep", False, "")


def keep_with_why(phone, gateway) -> tuple[str, str]:
    """The first item kept with one reason from the chip row, and sent; its id and the reason."""

    review(phone, gateway, 2)
    first = on_screen(phone)
    hook(phone, "triage.keep").click()
    ready(phone)
    hook(phone, "chips.why").click()
    reason = hook(phone, "chips.why-kept").locator("[data-chip]").first
    why = reason.get_attribute("data-chip")
    reason.click()
    release_held(phone)
    assert last_for(gateway, first, verdict="keep")["decision"]["reasons"] == [why]
    return first, why


def test_a_chip_after_a_repeated_keep_adds_to_the_reasons_it_carries(phone, gateway) -> None:
    first, why = keep_with_why(phone, gateway)
    hook(phone, "triage.previous").click()
    ready(phone)
    hook(phone, "triage.favorite").click()
    hook(phone, "chips.why").click()
    other = hook(phone, "chips.why-kept").locator("[data-chip]").nth(1)
    added = other.get_attribute("data-chip")
    other.click()
    release_held(phone)

    again = last_for(gateway, first, favorite=True)["decision"]
    assert sorted(again["reasons"]) == sorted([why, added])


def test_a_batch_keep_into_a_chosen_lane_keeps_why_it_was_kept(phone, gateway) -> None:
    first, why = keep_with_why(phone, gateway)
    phone.goto(f"/#/run/{RUN}")
    hook(phone, "inbox.grid-all").click()
    long_press(phone, phone.locator(f".grid .tile[data-anchor='{first}']"))
    hook(phone, "inbox.select-keep").click()
    hook(phone, "chips.choice").and_(phone.locator("[data-chip='inbox']")).click()
    hook(phone, "decide.apply").click()
    release_held(phone)

    moved = last_for(gateway, first, lane={"id": "inbox"})["decision"]
    assert moved["reasons"] == [why]
