"""PHONE-NAV in a real browser (owner, 2026-11-29, on staging):

"1. For Create, a prompt pack button that then expands the rest of the prompt packs, the way learning tests, and clip
lab behave. 2. [...] Lanes could get its own tab next to review (move Rate under the more button). 3. Make the "PC last
seen: (time)" and "Queue: Idle" smaller and in the top banner."

- the tab bar is Review · Lanes · Create · Queue · More; the Lanes tab carries the lanes' total, and its screens keep it
  marked; Rate is a row under More, and its address still opens it;
- Create shows one Prompt packs card beside Clip lab, never the list itself; the card opens the list;
- the PC's state is one small line inside the header at 375 x 812 and 412 x 915, with nothing about it in the body;
- with that line in the header, the triage picture keeps at least 75% of the height under the header.
"""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, label, pair, wait_for
from tests.phone_e2e.sizes import PHONE, viewport
from tests.phone_e2e.test_clip_lab import publish_engines
from tests.phone_e2e.test_review_lanes_view import start as start_lanes
from tests.phone_e2e.test_run_pack import publish_pack
from tests.phone_e2e.test_triage_space import SIZES, check_room, open_review
from tests.review_gateway_service.rating_samples import choice_task

HEAD = "1" * 40
MAIN = "2" * 40


def tab(phone, name: str):
    return hook(phone, f"tabs.{name.lower()}")


def current(phone, name: str) -> None:
    expect(phone.locator("#tabs a[aria-current='page']")).to_have_attribute(
        "data-tab", name.lower()
    )


# --- 2. the Lanes tab, and Rate under More ---------------------------------------------------------------------------


def test_lanes_has_its_own_tab_next_to_review_with_the_lanes_total(phone, gateway) -> None:
    start_lanes(
        phone, gateway
    )  # Rework 6, Rate 1, Later 0, Gallery 0, Inbox 0 (and Finished, not counted)

    expect(phone.locator("#tabs a")).to_have_count(5)
    assert phone.locator("#tabs a").evaluate_all(
        "links => links.map((link) => link.dataset.tab)"
    ) == [
        "review",
        "lanes",
        "create",
        "queue",
        "more",
    ]
    expect(tab(phone, "Lanes").locator(".tab-count")).to_have_text("7")

    tab(phone, "Lanes").click()
    expect(hook(phone, "core.title")).to_have_text("Lanes")
    expect(hook(phone, "core.back")).to_be_hidden()  # a tab's own screen
    current(phone, "Lanes")
    phone.locator(".lane-row[data-lane=rework]").click()
    expect(hook(phone, "core.title")).to_have_text("Rework (6)")
    current(phone, "Lanes")
    hook(phone, "core.back").click()
    expect(hook(phone, "core.title")).to_have_text("Lanes")
    current(phone, "Lanes")


def test_rate_is_under_more_and_still_opens_from_there_and_from_its_address(phone, gateway) -> None:
    gateway.rating_task(choice_task())
    pair(phone, gateway)
    expect(tab(phone, "Rate")).to_have_count(0)

    tab(phone, "More").click()
    more = phone.locator("#view")
    expect(hook(more, "rating.to-rate")).to_have_text("To rate1")
    expect(more.locator("button").last).to_have_text(label("core.settings"))  # Settings stays last
    hook(more, "rating.to-rate").click()
    expect(hook(phone, "core.title")).to_have_text("To rate")
    current(phone, "More")
    expect(phone.get_by_role("heading", name="Which step count next?")).to_be_visible()
    hook(phone, "core.back").click()
    expect(hook(phone, "core.title")).to_have_text("More")

    phone.goto("/#/rate")  # a link into Rate, as Learning tests and the lanes make
    expect(hook(phone, "core.title")).to_have_text("To rate")
    current(phone, "More")
    phone.get_by_role("heading", name="Which step count next?").click()
    expect(phone.locator("#rt-submit")).to_be_visible()


def test_more_is_grouped_by_purpose_and_shows_no_empty_group(phone, gateway) -> None:
    """PHONE-UX-19A: Improve, PC, This phone. This phone may only review: no PC action is offered to it, only the note
    saying why Update is missing (PHONE-ADMIN-GRANT-WHY)."""

    gateway.rating_task(choice_task())
    pair(phone, gateway)
    tab(phone, "More").click()

    improve = hook(phone, "core.more-improve")
    expect(improve.locator("h2")).to_have_text(label("core.more_group.improve"))
    expect(hook(improve, "rating.to-rate")).to_be_visible()
    pc = hook(phone, "core.more-pc")
    expect(pc.locator("h2")).to_have_text(label("core.more_group.pc"))
    expect(hook(pc, "status.update-why")).to_have_text(label("status.update_not_granted"))
    expect(hook(pc, "status.update-pc")).to_have_count(0)
    mine = hook(phone, "core.more-phone")
    expect(mine.locator("h2")).to_have_text(label("core.more_group.phone"))
    expect(hook(mine, "core.settings")).to_be_visible()


# --- 1. Create: one Prompt packs card ---------------------------------------------------------------------------------


def test_create_shows_a_prompt_packs_card_that_opens_the_whole_list(phone, gateway) -> None:
    publish_pack(gateway)
    publish_engines(gateway)
    phone.set_viewport_size(viewport(PHONE))
    pair(phone, gateway, scopes=("review", "queue"))
    wait_for(
        lambda: phone.evaluate(
            "['packs', 'engines'].every((name) => localStorage.getItem(`rg.section.${name}`) !== null)"
        ),
        what="the packs and engines on the phone",
        page=phone,
    )

    tab(phone, "Create").click()
    cards = phone.locator("#view > button")
    expect(cards).to_have_text(
        [re.compile(r"^From a picture"), re.compile(r"^Clip lab"), re.compile(r"^Prompt packs1")]
    )  # Clip lab is not buried under the packs
    expect(phone.locator("#view .pack-open")).to_have_count(0)  # no pack is listed on Create itself
    for box in cards.evaluate_all(
        "nodes => nodes.map((node) => node.getBoundingClientRect().height)"
    ):
        assert box <= 96, "a compact card"

    hook(phone, "create.packs").click()
    expect(hook(phone, "core.title")).to_have_text("Prompt packs")
    current(phone, "Create")
    expect(phone.locator(".pack-open")).to_have_count(1)
    expect(hook(phone, "create.pack")).to_contain_text("Forest walk")
    hook(phone, "create.pack").click()
    expect(hook(phone, "core.title")).to_have_text("Forest walk")
    hook(phone, "core.back").click()
    expect(hook(phone, "core.title")).to_have_text("Prompt packs")
    hook(phone, "core.back").click()
    expect(hook(phone, "core.title")).to_have_text("Create")


# --- 3. the PC's state in the header ---------------------------------------------------------------------------------

#: The header, the PC's line and the title, and whether the body says anything about the PC's queue.
HEADER = """() => {
  const box = (node) => { const r = node.getBoundingClientRect(); return { top: r.top, bottom: r.bottom, left: r.left,
    right: r.right, height: r.height }; };
  const line = document.getElementById("pc-line");
  return {
    bar: box(document.getElementById("bar")),
    line: box(line),
    title: box(document.getElementById("title")),
    lineFont: parseFloat(getComputedStyle(line).fontSize),
    titleFont: parseFloat(getComputedStyle(document.getElementById("title")).fontSize),
    wraps: getComputedStyle(line).whiteSpace,
    inBar: document.getElementById("bar").contains(line),
    bodySays: [...document.querySelectorAll("#view p")].some((p) => /Queue:|PC last seen/.test(p.textContent)),
    width: document.documentElement.clientWidth,
    scrolls: document.documentElement.scrollWidth > document.documentElement.clientWidth,
  };
}"""


@pytest.mark.parametrize("size", SIZES, ids=lambda size: f"{size[0]}x{size[1]}")
def test_the_pcs_state_is_one_small_line_inside_the_header(phone, gateway, size) -> None:
    gateway.publish("one")
    gateway.pc_status(HEAD, MAIN)
    phone.set_viewport_size({"width": size[0], "height": size[1]})
    pair(phone, gateway, scopes=("review", "queue"))

    line = hook(phone, "core.pc-line")
    expect(line).to_have_text("PC last seen just now · Queue: Idle")
    for screen in ("#/", "#/queue", "#/more"):
        phone.evaluate(f"location.hash = '{screen}'")
        expect(line).to_be_visible()
        found = phone.evaluate(HEADER)
        assert found["inBar"] and not found["bodySays"], (screen, found)
        assert found["bar"]["height"] <= 48 + 1, f"{screen}: the header is no taller: {found}"
        assert found["line"]["top"] >= found["title"]["bottom"] - 1, (
            f"{screen}: under the title: {found}"
        )
        assert found["line"]["bottom"] <= found["bar"]["bottom"], (
            f"{screen}: inside the header: {found}"
        )
        assert found["line"]["height"] <= 16, f"{screen}: one line: {found}"
        assert found["lineFont"] < found["titleFont"] and found["lineFont"] <= 12, found
        assert found["wraps"] == "nowrap" and not found["scrolls"], found
        assert found["line"]["right"] <= found["width"], found


def test_a_long_pc_line_is_cut_short_not_wrapped(phone, gateway) -> None:
    gateway.pc_status(HEAD, MAIN)
    phone.set_viewport_size(viewport(PHONE))
    pair(phone, gateway, scopes=("review", "queue"))
    line = hook(phone, "core.pc-line")
    expect(line).to_be_visible()
    line.evaluate(
        "node => (node.textContent = 'PC last seen 5 min ago · Queue: Running · 1234 left '.repeat(3))"
    )
    found = phone.evaluate(HEADER)
    assert (
        found["line"]["height"] <= 16 and found["bar"]["height"] <= 49 and not found["scrolls"]
    ), found
    assert line.evaluate("node => node.scrollWidth > node.clientWidth"), (
        "the end is cut off with an ellipsis"
    )


@pytest.mark.parametrize("size", SIZES, ids=lambda size: f"{size[0]}x{size[1]}")
def test_with_the_pc_line_in_the_header_the_picture_keeps_three_quarters(
    phone, gateway, size
) -> None:
    gateway.pc_status(HEAD, MAIN)
    open_review(phone, gateway, size, lists=True)
    expect(hook(phone, "core.pc-line")).to_contain_text("Queue: Idle")
    check_room(phone, size[1], "with the PC's line in the header")
