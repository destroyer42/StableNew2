"""PHONE-BATCH PB-1 in a real browser: select many with a long press in a run grid, a batch group and a lane, the header
and bar (count, Select all, Select undecided or waiting, one line at two phone widths), leaving selection (the header's
back button, Escape, ✕, an empty selection) with back still working after it, and the ``select.actions`` slot behind
Do ▾ (hidden without a contribution or the queue grant, the selection in screen order, a stage group as its final, at
most 50 at a time, Cancel keeps the selection and an answered action ends it).

No feature contributes an action yet (PB-2 and PB-3 will), so the tests contribute one through the page's own slots
module, as a feature does. Every wait is on something the page shows; the only fixed hold is the finger's, which is the
gesture itself.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import RUN, SCHEMA_VERSION, pair, wait_for
from tests.phone_e2e.test_review_lanes_triage import long_press, publish_lists
from tests.phone_e2e.test_review_lanes_view import entry, lane, lib, publish_lanes, rows
from tests.phone_e2e.test_stage_pairs import TWO, publish_group

QUEUE = ("review", "queue")

# What a feature does in ``start``: contribute to the slot. The entry says how many of the items it can do and why not
# all, and remembers what it was asked to run.
CONTRIBUTE = """async () => {
  const version = document.querySelector('script[type="module"]').src.match(/\\/s\\/([0-9a-f]+)\\//)[1];
  const { slots } = await import(`/s/${version}/core/slots.js`);
  window.seen = [];
  window.queued = null;
  slots.contribute("select.actions", (context) => {
    window.seen.push({ total: context.total, place: context.place, ids: context.items.map((item) => item.library_id) });
    const clips = context.items.filter((item) => item.kind === "video").length;
    return {
      label: "Try this",
      applies: context.items.length - clips,
      note: clips ? `${clips} ${clips === 1 ? "is a clip" : "are clips"}` : "",
      run: ({ items, done }) => {
        window.queued = items.map((item) => item.library_id);
        done();
      },
    };
  });
}"""

# The bar's buttons: their words, whether they share one line and whether any word is wider than its button.
BAR = """() => {
  const bar = document.querySelector(".selectbar");
  const box = bar.getBoundingClientRect();
  const buttons = [...bar.querySelectorAll("button")];
  return {
    labels: buttons.map((button) => button.textContent),
    height: box.height,
    right: box.right,
    width: window.innerWidth,
    tops: [...new Set(buttons.map((button) => Math.round(button.getBoundingClientRect().top)))],
    clipped: buttons.filter((button) => button.scrollWidth > button.clientWidth).map((button) => button.textContent),
  };
}"""

SIZES = [(375, 812), (412, 915)]


def status(phone):
    return phone.locator(".select-tools [role=status]")


def contribute(phone) -> None:
    phone.evaluate(CONTRIBUTE)


def last_seen(phone) -> dict[str, Any]:
    return phone.evaluate("window.seen.at(-1)")


def grid(phone, gateway, count: int, scopes: tuple[str, ...] = ("review",)) -> Any:
    """``count`` pictures in one run, the phone on its grid; returns the tiles."""

    for index in range(count):
        gateway.publish(f"n{index}", colour=index)
    pair(phone, gateway, scopes=scopes)
    phone.goto(f"/#/run/{RUN}")
    tiles = phone.locator(".grid .tile")
    expect(tiles).to_have_count(count)
    return tiles


def anchors(phone, selector: str) -> list[str]:
    return phone.eval_on_selector_all(selector, "(nodes) => nodes.map((n) => n.dataset.anchor)")


def assert_one_line(phone, labels: list[str]) -> None:
    for width, height in SIZES:
        phone.set_viewport_size({"width": width, "height": height})
        found = phone.evaluate(BAR)
        assert found["labels"] == labels, (width, found)
        assert found["height"] <= 72 and len(found["tops"]) == 1, (width, found)
        assert found["right"] <= found["width"] and not found["clipped"], (width, found)


# --- a run's grid ------------------------------------------------------------------------------------------------


def test_a_long_press_selects_taps_add_and_take_away_and_the_last_one_ends_selecting(
    phone, gateway
) -> None:
    tiles = grid(phone, gateway, 4)
    expect(phone.get_by_text("Press and hold a picture to select several.")).to_be_visible()

    long_press(phone, tiles.nth(0))
    expect(status(phone)).to_have_text("1 selected")
    tiles.nth(1).click()
    tiles.nth(2).click()
    expect(status(phone)).to_have_text("3 selected")
    tiles.nth(1).click()
    expect(status(phone)).to_have_text("2 selected")
    expect(phone.locator(".tile.selected")).to_have_count(2)
    expect(tiles.nth(0)).to_have_attribute("aria-pressed", "true")
    expect(tiles.nth(1)).to_have_attribute("aria-pressed", "false")

    phone.get_by_role("button", name="Select all", exact=True).click()
    expect(status(phone)).to_have_text("4 selected")
    for index in (0, 1, 2):
        tiles.nth(index).click()
    expect(status(phone)).to_have_text("1 selected")
    tiles.nth(3).click()  # the last one taken away is not selecting any more

    expect(phone.locator(".select-tools")).to_have_count(0)
    expect(phone.locator(".selectbar")).to_have_count(0)
    expect(phone.locator(".tile.selected")).to_have_count(0)
    expect(phone.get_by_text("Press and hold a picture to select several.")).to_be_visible()
    tiles.nth(0).click()  # and a tap opens the picture again
    expect(phone.locator(".triage")).to_be_visible()


def test_a_finger_that_moves_is_scrolling_and_selects_nothing(phone, gateway) -> None:
    tiles = grid(phone, gateway, 30)
    tile = tiles.nth(0)
    box = tile.bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    cdp = phone.context.new_cdp_session(phone)
    try:
        cdp.send(
            "Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]}
        )
        for step in range(1, 7):
            point = {"x": x, "y": y - 12 * step}
            cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [point]})
        # Held where it moved to for longer than a press takes: the finger's own time, not a wait for the page.
        phone.wait_for_timeout(700)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    finally:
        cdp.detach()

    expect(phone.locator(".select-tools")).to_have_count(0)
    # The same page does select for a press that stays where it is, so the gesture above was what stopped it.
    tile.scroll_into_view_if_needed()
    long_press(phone, tile)
    expect(status(phone)).to_have_text("1 selected")


def leave(phone, how: str) -> None:
    if how == "Escape":
        phone.keyboard.press("Escape")
    else:
        phone.get_by_role("button", name="Stop selecting" if how == "✕" else "Back").click()


@pytest.mark.parametrize("how", ["Escape", "Back", "✕"])
def test_leaving_selection_stays_on_the_grid_and_back_still_goes_back(phone, gateway, how) -> None:
    tiles = grid(phone, gateway, 3)
    title = phone.locator("#title").inner_text()

    long_press(phone, tiles.nth(0))
    expect(status(phone)).to_have_text("1 selected")
    leave(phone, how)

    expect(phone.locator(".select-tools")).to_have_count(0)
    expect(phone.locator(".tile.selected")).to_have_count(0)
    expect(phone.locator("#title")).to_have_text(title)  # the first back only left selecting
    assert phone.evaluate("location.hash") == f"#/run/{RUN}"
    expect(phone.get_by_role("button", name="Back")).to_be_visible()

    tiles.nth(0).click()  # a picture opens; its back button returns to the grid
    expect(phone.locator(".triage")).to_be_visible()
    phone.get_by_role("button", name="Back").click()
    expect(tiles).to_have_count(3)
    assert phone.evaluate("location.hash") == f"#/run/{RUN}"

    phone.get_by_role("button", name="Back").click()  # the grid's own back leaves it
    expect(phone.locator("#title")).to_have_text("Review")
    phone.get_by_role("button", name="Review all (3)").click()
    expect(phone.locator("#title")).to_have_text("To review")
    phone.get_by_role(
        "button", name="Back"
    ).click()  # "To review" leads out, as it did before selecting existed
    expect(phone.locator("#title")).to_have_text("Review")
    assert phone.evaluate("location.hash") == "#/"


def test_a_selection_ends_with_its_screen(phone, gateway) -> None:
    tiles = grid(phone, gateway, 3)
    long_press(phone, tiles.nth(0))
    expect(status(phone)).to_have_text("1 selected")

    phone.goto("/#/")
    expect(phone.locator("#title")).to_have_text("Review")
    phone.goto(f"/#/run/{RUN}")

    expect(tiles).to_have_count(3)
    expect(phone.locator(".select-tools")).to_have_count(0)


def test_a_named_batch_group_selects_like_a_run(phone, gateway) -> None:
    batch = {"batch_id": str(uuid.uuid4()), "name": "Night batch", "cell": {}}
    for index in range(3):
        gateway.publish(f"b{index}", colour=index, run_id=f"{RUN}_{index}", batch=batch)
    pair(phone, gateway)
    phone.goto(f"/#/run/batch%3A{batch['batch_id']}")
    tiles = phone.locator(".grid .tile")
    expect(tiles).to_have_count(3)

    long_press(phone, tiles.nth(1))
    expect(status(phone)).to_have_text("1 selected")
    phone.get_by_role("button", name="Select all", exact=True).click()
    expect(status(phone)).to_have_text("3 selected")
    phone.get_by_role("button", name="Select undecided").click()
    expect(status(phone)).to_have_text("3 selected")
    expect(phone.get_by_role("button", name="Delete ▾")).to_be_visible()


# --- Do ▾ --------------------------------------------------------------------------------------------------------


def test_do_is_hidden_with_no_contribution_and_without_the_queue_grant(phone, gateway) -> None:
    tiles = grid(phone, gateway, 3, QUEUE)
    long_press(phone, tiles.nth(0))
    expect(phone.locator(".selectbar").get_by_role("button")).to_have_text(["Delete ▾", "Keep ▾"])

    contribute(phone)
    tiles.nth(1).click()  # drawn again: the bar now asks the slot
    expect(phone.locator(".selectbar").get_by_role("button")).to_have_text(
        ["Delete ▾", "Do ▾", "Keep ▾"]
    )


def test_do_is_not_offered_to_a_phone_that_may_not_queue(phone, gateway) -> None:
    tiles = grid(phone, gateway, 3)  # the review grant only
    contribute(phone)
    long_press(phone, tiles.nth(0))
    expect(phone.locator(".selectbar").get_by_role("button")).to_have_text(["Delete ▾", "Keep ▾"])
    assert phone.evaluate("window.seen.length") == 0, (
        "a phone without the grant never asks the slot"
    )


def test_do_in_a_grid_is_given_the_selection_in_screen_order_and_a_group_as_its_final(
    phone, gateway
) -> None:
    members = publish_group(gateway, "gg", TWO)
    gateway.publish("p0", colour=3)
    gateway.publish("p1", colour=4)
    pair(phone, gateway, scopes=QUEUE)
    phone.goto(f"/#/run/{RUN}")
    tiles = phone.locator(".grid .tile")
    expect(tiles).to_have_count(3)  # the group is one tile
    contribute(phone)

    long_press(phone, tiles.nth(0))
    phone.get_by_role("button", name="Select all", exact=True).click()
    expect(status(phone)).to_have_text("3 selected")
    shown = anchors(phone, ".grid .tile")
    assert members[-1]["library_id"] in shown and members[0]["library_id"] not in shown
    assert last_seen(phone) == {"total": 3, "place": "grid", "ids": shown}

    phone.get_by_role("button", name="Do ▾").click()
    sheet = phone.locator(".sheet")
    expect(sheet.locator("h2")).to_have_text("Do with 3 selected")
    expect(sheet.locator(".do-entry")).to_contain_text("Try this")
    expect(sheet.locator(".do-entry")).to_contain_text("3 of 3")
    sheet.get_by_role("button", name="Cancel").click()
    expect(sheet).to_have_count(0)
    expect(status(phone)).to_have_text("3 selected")  # a cancelled sheet keeps the selection

    phone.get_by_role("button", name="Do ▾").click()
    phone.locator(".do-entry").click()
    expect(phone.locator(".select-tools")).to_have_count(0)  # an answered action ends it
    expect(phone.locator("#sheet")).to_have_count(0)
    assert phone.evaluate("window.queued") == shown


def test_the_grid_bar_is_one_line_at_both_phone_widths(phone, gateway) -> None:
    tiles = grid(phone, gateway, 3, QUEUE)
    contribute(phone)
    long_press(phone, tiles.nth(0))
    tiles.nth(1).click()
    expect(phone.get_by_role("button", name="Do ▾")).to_be_visible()

    assert_one_line(phone, ["Delete ▾", "Do ▾", "Keep ▾"])


# --- a lane ------------------------------------------------------------------------------------------------------


def lane_sections(phone, gateway, items: list[list[dict[str, Any]]], **counts: int) -> None:
    """The PC's lanes (the first page in the overview, the others as ``lanes/rework/<n>``), the lists, and a phone that
    has read them, standing on the Rework lane."""

    publish_lanes(
        gateway,
        {
            "lanes": [
                lane("rework", items[0], pages=len(items), **counts),
                lane("rate", []),
                lane("gallery", []),
                lane("inbox", []),
                lane("done", []),
            ],
            "not_on_phone": {},
        },
    )
    for page, listed in enumerate(items[1:], 2):
        body = {"lane": "rework", "page": page, "items": listed}
        publish_page(gateway, f"lanes/rework/{page}", body)
    publish_lists(gateway)
    pair(phone, gateway, scopes=QUEUE)
    for name in ("lanes", "review_lists"):
        wait_for(
            lambda name=name: phone.evaluate(f"Boolean(localStorage.getItem('rg.section.{name}'))"),
            what=f"{name} on the phone",
            page=phone,
        )
    phone.goto("/#/lanes/rework")


def publish_page(gateway, name: str, body: dict[str, Any]) -> None:
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    payload = {
        "schema_version": SCHEMA_VERSION,
        "type": "catalog_section",
        "name": name,
        "revision": hashlib.sha256(canonical.encode()).hexdigest(),
        "published_at": gateway.clock.stamp(),
        "truncated": False,
        "body": body,
    }
    response = gateway.sync.put(f"/sync/v1/catalog-sections/{name}", json=payload)
    assert response.status_code == 200, response.text


def two_pages(phone, gateway) -> None:
    """Rework: n0, n1 waiting and n2 (a clip) started on the first page; n3 waiting and n4 finished on the second."""

    refs = [gateway.publish(f"n{index}", colour=index) for index in range(5)]
    first = [
        entry(gateway, refs[0], action="fix_hands", reasons=["hands"]),
        entry(gateway, refs[1], action="fix_face", reasons=["face"]),
        entry(gateway, refs[2], "started", media="clip"),
    ]
    second = [
        entry(gateway, refs[3], action="fix_hands", reasons=["hands"]),
        entry(gateway, refs[4], "done", action="fix_face"),
    ]
    lane_sections(phone, gateway, [first, second], waiting=3, started=1, done_7d=1, count=4)
    expect(phone.locator("#title")).to_have_text("Rework (4)")
    expect(rows(phone, "Waiting")).to_have_count(3)  # the second page's waiting item is listed too


def test_a_long_press_on_a_lane_row_selects_and_select_all_and_waiting_span_the_pages(
    phone, gateway
) -> None:
    two_pages(phone, gateway)
    waiting = rows(phone, "Waiting")

    long_press(phone, waiting.nth(1))
    expect(status(phone)).to_have_text("1 selected")
    expect(phone.locator(".lane-item.selected")).to_have_count(1)
    expect(phone.get_by_role("button", name="Fix ▸")).to_have_count(0)  # a row's buttons give way
    waiting.nth(0).click()  # a tap adds, and does not open the picture
    expect(status(phone)).to_have_text("2 selected")
    assert "/lanes/rework/" not in phone.evaluate("location.hash")

    phone.get_by_role("button", name="Select all", exact=True).click()
    expect(status(phone)).to_have_text("5 selected")  # both pages, started and finished too
    phone.get_by_role("button", name="Select waiting", exact=True).click()
    expect(status(phone)).to_have_text("3 selected")
    waiting.nth(2).click()
    waiting.nth(1).click()
    expect(status(phone)).to_have_text("1 selected")
    waiting.nth(0).click()
    expect(phone.locator(".select-tools")).to_have_count(0)  # emptied: not selecting
    expect(phone.get_by_role("button", name="Select", exact=True)).to_be_visible()


def test_the_lane_keeps_its_select_button_and_ends_with_back_escape_and_the_cross(
    phone, gateway
) -> None:
    two_pages(phone, gateway)

    for how in ("Select button", "Escape", "Back", "✕"):
        if how == "Select button":
            phone.get_by_role("button", name="Select", exact=True).click()
            expect(status(phone)).to_have_text("0 selected")
            phone.get_by_role("button", name="Stop selecting").click()
        else:
            long_press(phone, rows(phone, "Waiting").first)
            expect(status(phone)).to_have_text("1 selected")
            leave(phone, how)
        expect(phone.locator(".select-tools")).to_have_count(0)
        expect(phone.locator("#title")).to_have_text("Rework (4)")  # still in the lane
        assert phone.evaluate("location.hash") == "#/lanes/rework"

    phone.get_by_role("button", name="Back").click()  # the lane's own back works after all of that
    expect(phone.locator("#title")).to_have_text("Lanes")


def test_the_lane_bar_is_one_line_at_both_phone_widths(phone, gateway) -> None:
    two_pages(phone, gateway)
    contribute(phone)
    long_press(phone, rows(phone, "Waiting").first)
    rows(phone, "Waiting").nth(1).click()
    expect(phone.get_by_role("button", name="Do ▾")).to_be_visible()

    assert_one_line(phone, ["Move to…", "Do ▾", "Mark done", "Delete"])


def test_do_in_a_lane_counts_what_it_can_do_in_screen_order(phone, gateway) -> None:
    two_pages(phone, gateway)
    contribute(phone)
    long_press(phone, rows(phone, "Waiting").first)
    phone.get_by_role("button", name="Select all", exact=True).click()
    expect(status(phone)).to_have_text("5 selected")
    # Waiting, then Started, then Finished, whatever page each came from.
    screen = [lib("n0"), lib("n1"), lib("n3"), lib("n2"), lib("n4")]
    assert last_seen(phone) == {"total": 5, "place": "lane", "ids": screen}

    phone.get_by_role("button", name="Do ▾").click()
    entry_row = phone.locator(".sheet .do-entry")
    expect(entry_row).to_contain_text("4 of 5")
    expect(entry_row).to_contain_text("1 is a clip")
    phone.keyboard.press("Escape")  # a sheet closes first
    expect(phone.locator("#sheet")).to_have_count(0)
    expect(status(phone)).to_have_text("5 selected")

    phone.get_by_role("button", name="Do ▾").click()
    phone.locator(".do-entry").click()
    expect(phone.locator(".select-tools")).to_have_count(0)
    assert phone.evaluate("window.queued") == screen


def test_actions_take_fifty_at_a_time_and_say_so(phone, gateway) -> None:
    fakes = [
        {
            "library_id": f"lib-m{index:03d}___",
            "sha256": hashlib.sha256(str(index).encode()).hexdigest(),
        }
        for index in range(52)
    ]
    listed = [entry(gateway, ref, action="fix_hands", reasons=["hands"]) for ref in fakes]
    lane_sections(phone, gateway, [listed], waiting=52, count=52)
    expect(phone.locator("#title")).to_have_text("Rework (52)")
    contribute(phone)

    long_press(phone, rows(phone, "Waiting").first)
    phone.get_by_role("button", name="Select all", exact=True).click()
    expect(status(phone)).to_have_text("52 selected")
    seen = last_seen(phone)
    assert seen["total"] == 52 and seen["ids"] == [ref["library_id"] for ref in fakes[:50]]

    phone.get_by_role("button", name="Do ▾").click()
    sheet = phone.locator(".sheet")
    expect(sheet.locator("h2")).to_have_text("Do with 52 selected")
    expect(sheet).to_contain_text("Actions take 50 at a time")
    expect(sheet.locator(".do-entry")).to_contain_text("50 of 50")
