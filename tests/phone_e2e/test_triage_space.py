"""The review screen's room for the picture, in a real browser (owner, 2026-11-29; PHONE-UX-07, 2026-12-13).

"I need the images given more space. Two thin rows can be devoted to the new chips, but the old chips should be moved
to their respective workflow. [...] It should be 3/4 of more devoted to image." At every size in sizes.SIZES, in every
state of the triage (before deciding, after Delete, after Keep, with a lane chosen), with the PC's lists and without,
the screen is five zones:

- no app header; the context strip on top, its controls at least 44px;
- the stage, at least 75% of the screen's height, with nothing over the picture;
- the tray, one line;
- Delete, Favorite and Keep, in that order from the left;
- the last decision's zone at the bottom, with its chip row and Undo, and nothing overlaps;
- the item's old action buttons are not on the screen; they are on the Rework and Make clip sheets.
"""

from __future__ import annotations

from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, pair, ready, release_held, swipe, wait_for
from tests.phone_e2e.sizes import SIZES
from tests.phone_e2e.test_review_lanes_triage import chip, publish_lists

#: The per-item actions that used to sit under the picture, by the workflow that holds them now.
REWORK = [
    "Fix face",
    "Fix hands",
    "Fix both",
    "More like this",
    "Another model",
    "Aspect ratio",
    "Add words",
    "Edit prompt",
]
CLIP = ["Make clip"]

#: The screen's zones, and every visible control: its own size, and the part of it that is in view (a chip scrolled
#: past its row's end is not).
LAYOUT = """() => {
  const box = (node) => {
    const r = node.getBoundingClientRect();
    return { x: r.x, y: r.y, width: r.width, height: r.height, bottom: r.bottom, right: r.right };
  };
  const inView = (node) => {
    const r = box(node);
    for (let up = node.parentElement; up; up = up.parentElement) {
      if (getComputedStyle(up).overflowX === "visible") continue;
      const edge = up.getBoundingClientRect();
      r.x = Math.max(r.x, edge.x);
      r.right = Math.max(r.x, Math.min(r.right, edge.right));
    }
    return r;
  };
  const seen = (node) => {
    const r = node.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && getComputedStyle(node).visibility !== "hidden";
  };
  const names = ["strip", "stage", "tray", "decisions", "last"];
  const zones = Object.fromEntries(names.map((name) => [name, document.querySelector(`[data-hook="triage.${name}"]`)]));
  const controls = [...document.querySelectorAll("button, input")].filter(seen).map((node) => ({
    text: node.textContent.trim() || node.getAttribute("aria-label") || node.id,
    id: node.id,
    hook: node.dataset.hook || "",
    panel: !!node.closest(".info"),  // Info, opened by a tap
    zone: names.find((name) => zones[name]?.contains(node)) || "",
    inView: inView(node),
    ...box(node),
  }));
  const bar = document.getElementById("bar");
  return {
    header: seen(bar),
    zones: Object.fromEntries(names.map((name) => [name, box(zones[name])])),
    controls,
  };
}"""


def overlap(one: dict[str, float], other: dict[str, float]) -> bool:
    across = min(one["right"], other["right"]) - max(one["x"], other["x"])
    down = min(one["bottom"], other["bottom"]) - max(one["y"], other["y"])
    return across > 0.5 and down > 0.5


def check_room(
    phone, height: int, state: str, choices: tuple[str, ...] = ("delete", "favorite", "keep")
) -> dict[str, Any]:
    """The five zones as they are now. ``choices`` are the hooks of the decision buttons, from the left."""

    layout = phone.evaluate(LAYOUT)
    zones, controls = layout["zones"], layout["controls"]
    layout["picture"] = zones["stage"]  # what the other screens' tests compare between states
    assert not layout["header"], f"{state}: the app header is on the decide screen"
    share = zones["stage"]["height"] / height
    assert share >= 0.75, f"{state}: the stage has {share:.2%} of the screen: {zones}"

    order = ["strip", "stage", "tray", "decisions", "last"]
    for above, below in zip(order, order[1:], strict=False):
        assert zones[above]["bottom"] <= zones[below]["y"] + 0.5, f"{state}: {above}, then {below}"
    assert zones["strip"]["y"] <= 0.5 and height - 1 <= zones["last"]["bottom"] <= height + 0.5, (
        f"{state}: the screen is used from edge to edge: {zones}"
    )

    for one in controls:
        assert min(one["width"], one["height"]) >= 43.5, f"{state}: a small target: {one}"
        # Nothing lies over the picture until Info is tapped open.
        assert one["panel"] or not overlap(one["inView"], zones["stage"]), (
            f"{state}: over the picture: {one}"
        )
    middles = {round(c["y"] + c["height"] / 2) for c in controls if c["zone"] == "tray"}
    assert not middles or max(middles) - min(middles) <= 6, f"{state}: the tray is one line"

    decisions = sorted((c for c in controls if c["zone"] == "decisions"), key=lambda c: c["x"])
    assert [c["hook"].split(".")[1] for c in decisions] == list(choices), state

    for one in (c for c in controls if c["id"] == "undo"):
        assert one["y"] >= zones["decisions"]["bottom"] - 0.5, f"{state}: Undo is under the choices"
        for other in controls:
            assert other is one or not overlap(one["inView"], other["inView"]), (
                f"{state}: Undo covers {other['text']}"
            )

    triage = phone.locator(".triage")
    for name in REWORK + CLIP:
        # The workflow chip "Make clip" shares its name with the sheet's action; only the chip may be on the screen.
        chips = (
            1
            if name == "Make clip" and phone.get_by_role("button", name=name, exact=True).count()
            else 0
        )
        expect(triage.get_by_role("button", name=name, exact=True)).to_have_count(chips)
    return layout


def sheet_offers(phone, title: str, names: list[str], absent: list[str]) -> None:
    sheet = phone.locator(".sheet")
    expect(sheet.get_by_role("heading", name=title, exact=True)).to_be_visible()
    for name in names:
        expect(sheet.get_by_role("button", name=name, exact=True)).to_be_visible()
    for name in absent:
        expect(sheet.get_by_role("button", name=name, exact=True)).to_have_count(0)
    sheet.get_by_role("button", name="Close", exact=True).click()
    expect(phone.locator(".sheet")).to_have_count(0)


def open_review(phone, gateway, size: tuple[int, int], lists: bool) -> None:
    for index in range(5):
        gateway.publish(f"n{index}", colour=index)
    if lists:
        publish_lists(gateway)
    pair(phone, gateway, scopes=("review", "queue"))
    if lists:
        wait_for(
            lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.review_lists'))"),
            what="the lists on the phone",
            page=phone,
        )
    phone.set_viewport_size({"width": size[0], "height": size[1]})
    phone.get_by_role("button", name="Review all (5)").click()
    ready(phone)


@pytest.mark.parametrize("size", SIZES, ids=lambda size: f"{size[0]}x{size[1]}")
def test_with_the_pcs_lists_the_picture_has_three_quarters_in_every_state(
    phone, gateway, size
) -> None:
    open_review(phone, gateway, size, lists=True)
    height = size[1]
    empty = check_room(phone, height, "before deciding")

    swipe(phone, -220, 0)
    ready(phone)
    expect(phone.locator(".chiprow-title")).to_have_text("Deleted · why?")
    chip(phone, "Hands").click()
    expect(phone.locator(".rescue")).to_be_visible()
    shown = check_room(phone, height, "after Delete")
    assert shown["zones"] == empty["zones"], "nothing moves when the chips appear"

    hook(phone, "triage.keep").click()
    ready(phone)
    expect(phone.locator(".chiprow-title")).to_have_text("Kept → Gallery (default)")
    assert check_room(phone, height, "after Keep")["zones"] == empty["zones"]

    chip(phone, "Later").click()
    expect(phone.locator(".chiprow-title")).to_have_text("Kept → Later")
    expect(phone.locator(".sheet")).to_have_count(0)  # Later has no workflow
    check_room(phone, height, "with Later chosen")

    chip(phone, "Rework").click()  # its workflow's sheet opens with the item's actions
    sheet_offers(phone, "Rework", REWORK, CLIP)
    expect(phone.locator(".chiprow-title")).to_have_text("Kept → Rework")
    check_room(phone, height, "with Rework chosen")

    chip(phone, "Make clip").click()
    sheet_offers(phone, "Make clip", CLIP, REWORK)
    check_room(phone, height, "with Make clip chosen")

    chip(phone, "Why? +").click()
    chip(phone, "Great face").click()
    check_room(phone, height, "with the Keep reasons")
    release_held(phone)


@pytest.mark.parametrize("size", SIZES, ids=lambda size: f"{size[0]}x{size[1]}")
def test_an_older_pc_gives_the_same_room_and_the_workflows_after_the_tags(
    phone, gateway, size
) -> None:
    open_review(phone, gateway, size, lists=False)
    height = size[1]
    tags = hook(phone, "triage.tags").locator("button")
    expect(tags).to_have_count(6)
    empty = check_room(phone, height, "before deciding")

    hook(phone, "triage.open-rework").click()
    sheet_offers(phone, "Rework", REWORK, CLIP)
    hook(phone, "triage.open-clip").click()
    sheet_offers(phone, "Make clip", CLIP, REWORK)

    hook(phone, "triage.tag-hands").click()
    swipe(phone, -220, 0)
    ready(phone)
    assert check_room(phone, height, "after Delete")["zones"] == empty["zones"]
    hook(phone, "triage.keep").click()
    ready(phone)
    expect(phone.locator("#undo")).to_be_visible()
    assert check_room(phone, height, "after Keep")["zones"] == empty["zones"]
    release_held(phone)


def test_the_rework_sheet_acts_on_the_item_the_chips_are_for(phone, gateway) -> None:
    """After a Keep the screen shows the next item; Rework's sheet is for the one just kept, as its thumbnail says."""

    open_review(phone, gateway, SIZES[0], lists=True)
    hook(phone, "triage.keep").click()
    ready(phone)
    chip(phone, "Rework").click()
    thumb = phone.locator(".chiprow-head img").get_attribute("src")
    assert thumb.startswith("/media/lib-n0______/")
    expect(phone.locator(".tool-sheet-head img")).to_have_attribute("src", thumb)
    phone.locator(".sheet").get_by_role("button", name="Close", exact=True).click()
    phone.locator(".chiprow").get_by_role(
        "button", name="Fix ▸", exact=True
    ).click()  # the lane's way back in
    phone.locator(".tool-sheet").get_by_role("button", name="Fix face", exact=True).click()
    prepared = wait_for(
        lambda: [r for r in gateway.outbox() if r["kind"] == "action_request"],
        what="the prepare request",
    )
    assert prepared[0]["target"]["library_id"] == "lib-n0______"
    assert prepared[0]["action_request"]["action"] == "fix_face"
    expect(hook(phone, "triage.position")).to_have_text(
        "2 / 5"
    )  # the screen stayed on the next item


@pytest.mark.parametrize("size", SIZES, ids=lambda size: f"{size[0]}x{size[1]}")
def test_the_strip_says_what_is_unsent_and_holds_what_the_header_did(phone, gateway, size) -> None:
    open_review(phone, gateway, size, lists=False)
    strip = hook(phone, "triage.strip")
    expect(strip.locator(".strip-status > *")).to_have_count(0)  # all sent: no chip

    phone.context.set_offline(True)
    swipe(phone, 220, 0)  # right: keep
    release_held(phone)
    expect(strip.locator(".strip-status")).to_have_text("1 saved on this phone")
    check_room(phone, size[1], "with something unsent")

    hook(phone, "triage.more").click()
    expect(hook(phone, "triage.full-size")).to_be_visible()
    hook(phone, "triage.more-close").click()
    expect(phone.locator(".sheet")).to_have_count(0)

    hook(phone, "triage.close").click()
    expect(phone.locator("#bar")).to_be_visible()  # off the decide screen the header is back
