"""GALLERY-VIEW in a real browser: the viewing options over a phone's pictures and clips (owner, 2026-12-11) -- List or
Grid, thumbnail size - and +, and a type filter shown only where a list holds both types -- in a lane (also the system
lane) and in a run's grid. Kept per phone and shared by every lane; a bad stored value is today's look; a filter that
hides everything says so; select, Select all, Select waiting, Do and "Keep the rest" act on what is shown; a timed
refresh that brings nothing new leaves the lane screen's nodes alone; the controls are one line at 360, 375 and 412 px.

Every wait is on something the page shows. The two fixed holds are the finger's (a long press) and the phone's own
refresh period, which is the thing under test.
"""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import RUN, decisions, hook, pair, release_held, wait_for
from tests.phone_e2e.sizes import LARGE, PHONE, SMALL
from tests.phone_e2e.test_batch_select import (
    QUEUE,
    contribute,
    last_seen,
    status,
)
from tests.phone_e2e.test_clip_review import publish_video
from tests.phone_e2e.test_review_lanes_triage import long_press, publish_lists, sent
from tests.phone_e2e.test_review_lanes_view import (
    entry,
    lane,
    lib,
    publish_lanes,
    rows,
)

WIDTHS = [SMALL, PHONE, LARGE]
REFRESH_S = 22  # the phone's timed refresh is 20 s

# The one line of controls: where its buttons sit and whether it had to scroll sideways.
LINE = """() => {
  const bar = document.querySelector("#view .view-bar");
  const box = bar.getBoundingClientRect();
  const buttons = [...bar.querySelectorAll("button")];
  return {
    labels: buttons.map((button) => button.getAttribute("aria-label") || button.textContent),
    height: box.height,
    tops: [...new Set(buttons.map((button) => Math.round(button.getBoundingClientRect().top)))],
    least: Math.min(...buttons.map((button) => button.getBoundingClientRect().height)),
    scrolls: bar.scrollWidth > bar.clientWidth,
    right: box.right,
    width: window.innerWidth,
  };
}"""


def gallery(phone, gateway) -> dict[str, dict[str, str]]:
    """Rework holds waiting n0, n1 and n3, the clip n2 (started) and n4 (finished); Rate holds the picture n5 alone and
    the system lane the finished picture n6. The phone has read them all and stands on Rework."""

    refs = {
        name: gateway.publish(name, colour=index)
        for index, name in enumerate(f"n{i}" for i in range(7))
    }
    rework = [
        entry(gateway, refs["n0"], action="fix_hands", reasons=["hands"]),
        entry(gateway, refs["n1"], action="fix_face", reasons=["face"]),
        entry(gateway, refs["n2"], "started", media="clip"),
        entry(gateway, refs["n3"], action="fix_hands", reasons=["hands"]),
        entry(gateway, refs["n4"], "done", action="fix_face"),
    ]
    publish_lanes(
        gateway,
        {
            "lanes": [
                lane("rework", rework),
                lane("rate", [entry(gateway, refs["n5"])]),
                lane("gallery", []),
                lane("inbox", []),
                lane("done", [entry(gateway, refs["n6"], "done")]),
            ],
            "not_on_phone": {},
        },
    )
    publish_lists(gateway)
    pair(phone, gateway, scopes=QUEUE)
    for name in ("lanes", "review_lists"):
        wait_for(
            lambda name=name: phone.evaluate(f"Boolean(localStorage.getItem('rg.section.{name}'))"),
            what=f"{name} on the phone",
            page=phone,
        )
    phone.goto("/#/lanes/rework")
    expect(phone.locator("#title")).to_have_text("Rework (4)")
    return refs


def bar(phone, name: str):
    return phone.locator("#view .view-bar").get_by_role("button", name=name, exact=True)


def tiles(phone):
    return phone.locator(".lane-group .tile")


def widths(phone, selector: str) -> list[float]:
    """The width of the first ``selector`` on screen at each size, smallest to largest."""

    while not bar(phone, "Smaller thumbnails").is_disabled():
        bar(phone, "Smaller thumbnails").click()
    found = []
    for size in range(4):
        expect(phone.locator(f".gallery.size-{size}").first).to_be_attached()
        found.append(phone.locator(selector).first.bounding_box()["width"])
        if size < 3:
            bar(phone, "Larger thumbnails").click()
    return found


# --- a lane ------------------------------------------------------------------------------------------------------


def test_a_lane_is_a_list_as_before_until_the_owner_chooses_a_grid(phone, gateway) -> None:
    gallery(phone, gateway)

    expect(phone.locator(".gallery.list.size-1")).to_have_count(
        3
    )  # Waiting, Started, Finished (folded)
    expect(tiles(phone)).to_have_count(0)
    expect(rows(phone, "Waiting")).to_have_count(3)
    expect(bar(phone, "List")).to_have_attribute("aria-pressed", "true")
    expect(bar(phone, "Grid")).to_have_attribute("aria-pressed", "false")
    assert phone.locator(".lane-item img").first.bounding_box()["width"] == 48  # today's 3 rem

    bar(phone, "Grid").click()
    expect(bar(phone, "Grid")).to_have_attribute("aria-pressed", "true")
    expect(phone.locator(".gallery.grid.size-1")).to_have_count(3)
    expect(tiles(phone)).to_have_count(5)  # the folded group's too
    expect(phone.locator(".lane-item")).to_have_count(0)
    expect(phone.locator("#title")).to_have_text("Rework (4)")
    expect(phone.get_by_text("Waiting", exact=True)).to_be_visible()  # the groups stay
    expect(phone.get_by_text("Started", exact=True)).to_be_visible()
    expect(phone.locator("details.lane-group summary")).to_have_text("Finished this week (1)")

    bar(phone, "List").click()
    expect(rows(phone, "Waiting")).to_have_count(3)


def test_the_size_steps_work_in_both_views_and_stop_at_the_ends(phone, gateway) -> None:
    gallery(phone, gateway)

    expect(bar(phone, "Smaller thumbnails")).to_be_enabled()
    expect(bar(phone, "Larger thumbnails")).to_be_enabled()
    listed = widths(phone, ".lane-item img")
    assert listed == sorted(listed) and len(set(listed)) == 4, listed
    expect(bar(phone, "Larger thumbnails")).to_be_disabled()
    assert listed[1] == 48  # the second step is today's

    bar(phone, "Grid").click()
    gridded = widths(phone, ".lane-group .tile")
    assert gridded == sorted(gridded) and len(set(gridded)) == 4, gridded
    expect(bar(phone, "Larger thumbnails")).to_be_disabled()
    bar(phone, "Smaller thumbnails").click()
    bar(phone, "Smaller thumbnails").click()
    bar(phone, "Smaller thumbnails").click()
    expect(bar(phone, "Smaller thumbnails")).to_be_disabled()
    expect(phone.locator(".gallery.size-0")).to_have_count(3)


def test_the_choices_are_kept_on_the_phone_and_shared_by_every_lane(phone, gateway) -> None:
    gallery(phone, gateway)
    bar(phone, "Grid").click()
    bar(phone, "Larger thumbnails").click()
    bar(phone, "Clips").click()

    phone.reload()
    expect(phone.locator(".gallery.grid.size-2").first).to_be_visible()
    expect(bar(phone, "Clips")).to_have_attribute("aria-pressed", "true")
    for lane_id in ("rate", "done"):  # another lane, and the system lane
        phone.goto(f"/#/lanes/{lane_id}")
        expect(phone.locator(".gallery.grid.size-2").first).to_be_visible()
        expect(
            tiles(phone).first
        ).to_be_visible()  # a lane of pictures alone is not emptied by "Clips"
        expect(phone.locator(".view-none")).to_have_count(0)


def test_a_stored_value_that_is_not_ours_is_the_default_look(phone, gateway) -> None:
    gallery(phone, gateway)
    phone.evaluate(
        """() => {
          localStorage.setItem("rg.view.mode", '"banana"');
          localStorage.setItem("rg.view.size", "9");
          localStorage.setItem("rg.view.type", "{");
        }"""
    )
    phone.reload()

    expect(phone.locator(".gallery.list.size-1")).to_have_count(3)
    expect(bar(phone, "All")).to_have_attribute("aria-pressed", "true")
    expect(rows(phone, "Waiting")).to_have_count(3)
    expect(phone.locator(".lane-item")).to_have_count(5)


def test_the_type_filter_is_there_only_where_both_types_are_held(phone, gateway) -> None:
    gallery(phone, gateway)
    for name in ("All", "Pictures", "Clips"):
        expect(bar(phone, name)).to_be_visible()

    bar(phone, "Clips").click()
    expect(phone.locator(".lane-item")).to_have_count(1)
    expect(phone.locator(".lane-item")).to_contain_text("started")
    expect(phone.get_by_text("Waiting", exact=True)).to_have_count(0)
    bar(phone, "Pictures").click()
    expect(phone.locator(".lane-item")).to_have_count(4)
    expect(phone.locator(".lane-item", has_text="started")).to_have_count(0)
    bar(phone, "All").click()
    expect(phone.locator(".lane-item")).to_have_count(5)

    phone.goto("/#/lanes/rate")  # pictures alone
    expect(phone.locator(".lane-item")).to_have_count(1)
    expect(bar(phone, "List")).to_be_visible()
    expect(bar(phone, "Smaller thumbnails")).to_be_visible()
    for name in ("All", "Pictures", "Clips"):
        expect(bar(phone, name)).to_have_count(0)


def test_a_grid_tile_has_its_rows_words_a_play_mark_for_a_clip_and_a_mark_for_a_move(
    phone, gateway
) -> None:
    refs = gallery(phone, gateway)
    bar(phone, "Grid").click()

    expect(phone.get_by_role("button", name="Picture, Hands · Fix hands")).to_have_count(2)
    expect(phone.get_by_role("button", name="Picture, Face · Fix face")).to_have_count(1)
    clip = phone.get_by_role("button", name="Clip, started")
    expect(clip).to_have_count(1)
    expect(clip.locator(".badge.play")).to_have_count(1)
    expect(tiles(phone).locator(".badge.play")).to_have_count(1)  # only the clip
    expect(phone.locator(".tile.moved")).to_have_count(0)

    gateway.stop()  # a move made offline shows on its tile, in the lane it went to
    tiles(phone).first.click()  # n0, the first of Waiting
    phone.get_by_role("button", name="Move to…").click()
    phone.locator(".sheet").get_by_role("button", name="Later", exact=True).click()
    phone.locator(".sheet").get_by_role("button", name="Move", exact=True).click()
    release_held(phone)
    phone.goto("/#/lanes/inbox")
    moved = phone.locator(".tile.moved")
    expect(moved).to_have_count(1)
    expect(moved).to_have_attribute("data-anchor", refs["n0"]["library_id"])
    expect(moved.locator(".badge.moved")).to_have_count(1)
    expect(moved).to_have_attribute("aria-label", re.compile(r"not yet sent"))
    gateway.start()
    phone.evaluate("window.dispatchEvent(new Event('online'))")
    assert sent(gateway)[refs["n0"]["library_id"]]["decision"]["lane"] == {"id": "inbox"}


def test_in_a_grid_a_tap_opens_a_long_press_selects_and_the_finished_list_stays_as_left(
    phone, gateway
) -> None:
    gallery(phone, gateway)
    bar(phone, "Grid").click()
    first = tiles(phone).first

    first.click()  # a tap opens the picture
    expect(phone.locator(".lane-view")).to_be_visible()
    phone.locator("[data-hook='lanes.close']").click()
    expect(tiles(phone).first).to_be_visible()

    long_press(phone, tiles(phone).nth(1))
    expect(status(phone)).to_have_text("1 selected")
    selected = phone.locator(".tile.selected")
    expect(selected).to_have_count(1)
    expect(selected.locator(".badge.chosen")).to_have_count(1)
    expect(selected).to_have_attribute("aria-pressed", "true")
    expect(tiles(phone).first).to_have_attribute("aria-pressed", "false")
    assert "/lanes/rework/" not in phone.evaluate("location.hash")

    tiles(phone).nth(0).click()  # a tap adds
    expect(status(phone)).to_have_text("2 selected")
    anchor = phone.evaluate("document.activeElement.dataset.anchor")
    assert anchor == lib("n0"), anchor  # the finger's tile is still where focus is

    finished = phone.locator("details.lane-group")
    finished.locator("summary").click()
    expect(finished.locator(".tile")).to_be_visible()
    tiles(phone).nth(2).click()
    expect(status(phone)).to_have_text("3 selected")
    expect(finished.locator(".tile")).to_be_visible()  # selecting does not close it
    phone.get_by_role("button", name="Stop selecting").click()
    finished.locator("summary").click()
    expect(finished.locator(".tile")).to_be_hidden()
    phone.get_by_role("button", name="Select", exact=True).click()
    expect(finished.locator(".tile")).to_be_hidden()  # closed by hand, it stays closed


@pytest.mark.parametrize("view", ["List", "Grid"])
def test_select_all_select_waiting_and_do_act_only_on_what_is_shown(phone, gateway, view) -> None:
    gallery(phone, gateway)
    contribute(phone)
    bar(phone, view).click()
    bar(phone, "Pictures").click()

    def item():
        return phone.locator(".lane-item, .tile").first

    long_press(phone, item())
    phone.get_by_role("button", name="Select all", exact=True).click()
    expect(status(phone)).to_have_text("4 selected")  # not the clip
    ids = [lib(name) for name in ("n0", "n1", "n3", "n4")]
    assert last_seen(phone) == {"total": 4, "place": "lane", "ids": ids}
    phone.get_by_role("button", name="Select waiting", exact=True).click()
    expect(status(phone)).to_have_text("3 selected")

    hook(phone, "core.do").click()
    phone.locator(".do-entry").click()
    expect(phone.locator(".select-tools")).to_have_count(0)
    assert phone.evaluate("window.queued") == ids[:3]


@pytest.mark.parametrize("view", ["List", "Grid"])
def test_changing_the_filter_while_selecting_never_leaves_a_hidden_item_chosen(
    phone, gateway, view
) -> None:
    gallery(phone, gateway)
    bar(phone, view).click()

    def item():
        return phone.locator(".lane-item, .tile").first

    long_press(phone, item())
    phone.get_by_role("button", name="Select all", exact=True).click()
    expect(status(phone)).to_have_text("5 selected")

    bar(phone, "Pictures").click()
    expect(status(phone)).to_have_text("4 selected")  # the clip is no longer chosen
    bar(phone, "All").click()
    expect(status(phone)).to_have_text("4 selected")  # showing it again does not choose it
    bar(phone, "Clips").click()
    expect(phone.locator(".select-tools")).to_have_count(
        0
    )  # nothing chosen is shown: selecting ends
    expect(phone.locator(".lane-item, .tile")).to_have_count(1)
    expect(phone.locator(".selected")).to_have_count(0)
    expect(phone.get_by_role("button", name="Select", exact=True)).to_be_visible()

    bar(phone, "Larger thumbnails").click()  # a size is not a filter: a selection goes on
    long_press(phone, item())
    expect(status(phone)).to_have_text("1 selected")
    bar(phone, "Larger thumbnails").click()
    expect(status(phone)).to_have_text("1 selected")
    expect(phone.locator(".selected")).to_have_count(1)


def test_fix_all_counts_only_what_the_filter_shows(phone, gateway) -> None:
    gallery(phone, gateway)
    expect(phone.get_by_role("button", name="Fix all 4 ▸")).to_have_count(
        0
    )  # n4 is finished, the clip cannot
    expect(phone.get_by_role("button", name=re.compile(r"Fix all \d+ ▸"))).to_have_text(
        "Fix all 3 ▸"
    )
    bar(phone, "Clips").click()
    expect(phone.get_by_role("button", name=re.compile(r"Fix all"))).to_have_count(0)


# --- a timed refresh -----------------------------------------------------------------------------------------------


def test_a_timed_refresh_with_nothing_new_leaves_the_nodes_and_one_with_news_draws_again(
    phone, gateway
) -> None:
    refs = gallery(phone, gateway)
    bar(phone, "Grid").click()
    finished = phone.locator("details.lane-group")
    finished.locator("summary").click()
    expect(finished.locator(".tile")).to_be_visible()
    marker = "document.querySelector('#view .lane-group').dataset.old = 'yes'"
    phone.evaluate(marker)
    expect(phone.locator("[data-old]")).to_have_count(1)

    phone.wait_for_timeout(REFRESH_S * 1000)  # a refresh has come, and found the same
    expect(phone.locator("[data-old]")).to_have_count(1)
    expect(finished.locator(".tile")).to_be_visible()

    fresh = gateway.publish("n7", colour=7)  # the PC lists one more waiting picture
    publish_lanes(
        gateway,
        {
            "lanes": [
                lane(
                    "rework",
                    [
                        entry(gateway, refs["n0"], action="fix_hands", reasons=["hands"]),
                        entry(gateway, fresh, action="fix_hands", reasons=["hands"]),
                        entry(gateway, refs["n4"], "done", action="fix_face"),
                    ],
                ),
                lane("rate", []),
                lane("gallery", []),
                lane("inbox", []),
                lane("done", []),
            ],
            "not_on_phone": {},
        },
    )
    expect(phone.locator("[data-old]")).to_have_count(0, timeout=(REFRESH_S + 5) * 1000)
    expect(phone.locator("#title")).to_have_text("Rework (2)")
    expect(tiles(phone)).to_have_count(3)
    expect(finished.locator(".tile")).to_be_visible()  # and the fold stays as the owner left it


# --- a run's grid --------------------------------------------------------------------------------------------------


def run_grid(phone, gateway) -> None:
    """One run of two pictures and a clip, the phone on its grid."""

    gateway.publish("n0", colour=0)
    gateway.publish("n1", colour=1)
    publish_video(gateway, "n2")
    publish_lists(gateway)
    pair(phone, gateway, scopes=QUEUE)
    wait_for(
        lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.review_lists'))"),
        what="the lists on the phone",
        page=phone,
    )
    phone.goto(f"/#/run/{RUN}")
    expect(phone.locator(".grid .tile")).to_have_count(3)


def test_a_run_grid_has_the_size_and_filter_controls_and_no_list_view(phone, gateway) -> None:
    run_grid(phone, gateway)
    expect(bar(phone, "List")).to_have_count(0)
    expect(bar(phone, "Grid")).to_have_count(0)
    expect(phone.locator(".grid.gallery.size-1")).to_be_visible()

    bar(phone, "Larger thumbnails").click()
    expect(phone.locator(".grid.gallery.size-2")).to_be_visible()
    before = phone.locator(".grid .tile").first.bounding_box()["width"]
    bar(phone, "Larger thumbnails").click()
    expect(phone.locator(".grid.gallery.size-3")).to_be_visible()
    assert phone.locator(".grid .tile").first.bounding_box()["width"] > before
    expect(bar(phone, "Larger thumbnails")).to_be_disabled()

    bar(phone, "Clips").click()  # shared with the lanes
    expect(phone.locator(".grid .tile")).to_have_count(1)
    expect(phone.locator(".grid .tile .badge.play")).to_have_count(1)
    phone.goto("/#/lanes/rework")
    expect(phone.locator("#title")).to_have_text("Lanes")  # this PC has published no lanes
    phone.goto(f"/#/run/{RUN}")
    expect(phone.locator(".grid.gallery.size-3")).to_be_visible()
    expect(bar(phone, "Clips")).to_have_attribute("aria-pressed", "true")


def test_a_filter_that_hides_everything_says_so_and_all_brings_them_back(phone, gateway) -> None:
    run_grid(phone, gateway)
    bar(phone, "Clips").click()
    phone.get_by_role("button", name="Keep the rest (1)").click()  # the clip alone: what is shown
    release_held(phone)
    assert list(sent(gateway)) == [lib("n2")]

    expect(phone.locator(".view-none")).to_have_text(
        re.compile(r"No clips here\.")
    )  # the pictures are to review
    expect(phone.locator(".grid .tile")).to_have_count(0)
    expect(phone.get_by_role("button", name=re.compile(r"Keep the rest"))).to_have_count(0)
    phone.get_by_role("button", name="Show all", exact=True).click()
    expect(phone.locator(".grid .tile")).to_have_count(2)
    expect(bar(phone, "All")).to_have_attribute("aria-pressed", "true")
    assert len(decisions(gateway.outbox())) == 1  # nothing else was decided


def test_select_all_in_a_run_grid_takes_only_the_shown_and_the_filter_narrows_it(
    phone, gateway
) -> None:
    run_grid(phone, gateway)
    long_press(phone, phone.locator(".grid .tile").first)
    phone.get_by_role("button", name="Select all", exact=True).click()
    expect(status(phone)).to_have_text("3 selected")
    bar(phone, "Pictures").click()
    expect(status(phone)).to_have_text("2 selected")
    bar(phone, "Clips").click()
    expect(phone.locator(".select-tools")).to_have_count(0)


def test_delete_this_run_says_how_many_of_them_the_filter_hides(phone, gateway) -> None:
    run_grid(phone, gateway)
    delete = phone.get_by_role("button", name="Delete this run…")
    delete.click()
    expect(phone.locator(".sheet h2")).to_have_text("Delete 3?")
    expect(phone.locator(".sheet .hidden-too")).to_have_count(0)  # everything is shown
    phone.locator(".sheet").get_by_role("button", name="Close", exact=True).click()

    bar(phone, "Clips").click()
    delete.click()
    expect(phone.locator(".sheet h2")).to_have_text("Delete 3?")  # the whole run, as it says
    expect(phone.locator(".sheet .hidden-too")).to_contain_text("2 of these are hidden")
    phone.locator(".sheet").get_by_role("button", name="Close", exact=True).click()
    assert decisions(gateway.outbox()) == []


# --- one line ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("width,height", WIDTHS, ids=[f"{w}px" for w, _ in WIDTHS])
def test_the_lane_controls_are_one_compact_line_with_finger_sized_buttons(
    phone, gateway, width, height
) -> None:
    gallery(phone, gateway)
    phone.set_viewport_size({"width": width, "height": height})
    expect(bar(phone, "Clips")).to_be_visible()

    found = phone.evaluate(LINE)
    labels = ["List", "Grid", "Smaller thumbnails", "Larger thumbnails", "All", "Pictures", "Clips"]
    assert found["labels"] == labels, (width, found)
    assert len(found["tops"]) == 1 and found["height"] <= 48, (
        width,
        found,
    )  # one line, one compact row
    assert not found["scrolls"] and found["right"] <= found["width"], (width, found)
    assert found["least"] >= 36, (width, found)  # a finger fits


@pytest.mark.parametrize("width,height", WIDTHS, ids=[f"{w}px" for w, _ in WIDTHS])
def test_the_run_grid_controls_are_one_compact_line(phone, gateway, width, height) -> None:
    run_grid(phone, gateway)
    phone.set_viewport_size({"width": width, "height": height})
    expect(bar(phone, "Clips")).to_be_visible()

    found = phone.evaluate(LINE)
    assert found["labels"] == [
        "Smaller thumbnails",
        "Larger thumbnails",
        "All",
        "Pictures",
        "Clips",
    ], found
    assert len(found["tops"]) == 1 and found["height"] <= 48, (width, found)
    assert not found["scrolls"] and found["least"] >= 36, (width, found)
