"""The review screen's room for the picture, in a real browser (owner, 2026-11-29).

"I need the images given more space. Two thin rows can be devoted to the new chips, but the old chips should be moved
to their respective workflow. [...] It should be 3/4 of more devoted to image." At every size in sizes.SIZES, in every
state of the triage (before deciding, after Delete, after Keep, with a lane chosen), with the PC's lists and without:

- the picture has at least 75% of the height under the header;
- the band under it is at most two thin lines;
- the item's old action buttons are not on the screen; they are on the Rework and Make clip sheets;
- Delete, Favorite and Keep are the last row at the bottom, with only Undo's thin strip under them, and nothing
  overlaps.
"""

from __future__ import annotations

from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import pair, ready, release_held, swipe, wait_for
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
    "Tweak prompt",
    "Edit prompt",
]
CLIP = ["Make video"]

#: Every visible control's box, and the band's lines (the distinct middles of what it shows).
LAYOUT = """() => {
  const box = (node) => {
    const r = node.getBoundingClientRect();
    return { x: r.x, y: r.y, width: r.width, height: r.height, bottom: r.bottom, right: r.right };
  };
  const seen = (node) => {
    const r = node.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && getComputedStyle(node).visibility !== "hidden";
  };
  const slot = document.querySelector(".triage .chipslot");
  const band = slot ? [...slot.querySelectorAll("button, input, img, .chiprow-title")].filter(seen) : [];
  const middles = [...new Set(band.map((node) => Math.round(box(node).y + box(node).height / 2)))].sort((a, b) => a - b);
  const lines = middles.filter((m, i) => i === 0 || m - middles[i - 1] > 6).length;
  const controls = [...document.querySelectorAll("button, input")].filter(seen).map((node) => ({
    text: node.textContent.trim() || node.getAttribute("aria-label") || node.id,
    id: node.id,
    choice: Boolean(node.closest(".actions")),
    ...box(node),
  }));
  return {
    header: box(document.getElementById("bar")).bottom,
    picture: box(document.querySelector(".triage .stage > img")),
    band: slot ? box(slot) : null,
    lines,
    actions: box(document.querySelector(".triage .actions")),
    controls,
  };
}"""


def overlap(one: dict[str, float], other: dict[str, float]) -> bool:
    return (
        one["x"] < other["right"] - 0.5
        and other["x"] < one["right"] - 0.5
        and one["y"] < other["bottom"] - 0.5
        and other["y"] < one["bottom"] - 0.5
    )


def check_room(phone, height: int, state: str) -> dict[str, Any]:
    """The owner's rule for the screen as it is now."""

    layout = phone.evaluate(LAYOUT)
    below = height - layout["header"]
    share = layout["picture"]["height"] / below
    assert share >= 0.75, (
        f"{state}: the picture has {share:.0%} of the screen under the header: {layout}"
    )
    assert layout["lines"] <= 2, f"{state}: the band is {layout['lines']} lines"
    assert layout["band"]["height"] <= 4.25 * 16, f"{state}: the band is thin: {layout['band']}"
    assert layout["band"]["bottom"] <= layout["actions"]["y"] + 1, (
        f"{state}: the band is above the choices"
    )

    choices = [c for c in layout["controls"] if c["choice"]]
    assert [c["text"] for c in choices] == ["‹", "Delete", "★ Favorite", "Keep", "›"], state
    lowest = max(c["bottom"] for c in choices)
    assert lowest >= height - 2.25 * 16, (
        f"{state}: the choices are at the bottom ({lowest} of {height})"
    )
    for other in layout["controls"]:
        if other["choice"]:
            continue
        if other["id"] == "undo":
            assert other["y"] >= lowest, f"{state}: Undo is in its strip under the choices"
            assert other["bottom"] <= height, state
        else:
            assert other["bottom"] <= min(c["y"] for c in choices) + 1, (
                f"{state}: nothing but Undo below the choices: {other}"
            )
        for choice in choices:
            assert not overlap(other, choice), f"{state}: {other['text']} covers {choice['text']}"
    undo = [c for c in layout["controls"] if c["id"] == "undo"]
    for one in undo:
        for other in layout["controls"]:
            assert other is one or not overlap(one, other), f"{state}: Undo covers {other['text']}"

    triage = phone.locator(".triage")
    for name in REWORK + CLIP:
        expect(triage.get_by_role("button", name=name, exact=True)).to_have_count(0)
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
    assert shown["picture"] == empty["picture"], "the picture does not move when the chips appear"

    phone.get_by_role("button", name="Keep", exact=True).click()
    ready(phone)
    expect(phone.locator(".chiprow-title")).to_have_text("Kept → Gallery (default)")
    assert check_room(phone, height, "after Keep")["picture"] == empty["picture"]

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
def test_an_older_pc_gives_the_same_room_and_the_workflows_on_the_second_line(
    phone, gateway, size
) -> None:
    open_review(phone, gateway, size, lists=False)
    height = size[1]
    expect(phone.locator(".tags button")).to_have_count(6)
    empty = check_room(phone, height, "before deciding")

    phone.get_by_role("button", name="Rework ▸", exact=True).click()
    sheet_offers(phone, "Rework", REWORK, CLIP)
    phone.get_by_role("button", name="Make clip ▸", exact=True).click()
    sheet_offers(phone, "Make clip", CLIP, REWORK)

    phone.get_by_role("button", name="Hands", exact=True).click()
    swipe(phone, -220, 0)
    ready(phone)
    assert check_room(phone, height, "after Delete")["picture"] == empty["picture"]
    phone.get_by_role("button", name="Keep", exact=True).click()
    ready(phone)
    expect(phone.locator("#undo")).to_be_visible()
    assert check_room(phone, height, "after Keep")["picture"] == empty["picture"]
    release_held(phone)


def test_the_rework_sheet_acts_on_the_item_the_chips_are_for(phone, gateway) -> None:
    """After a Keep the screen shows the next item; Rework's sheet is for the one just kept, as its thumbnail says."""

    open_review(phone, gateway, SIZES[0], lists=True)
    phone.get_by_role("button", name="Keep", exact=True).click()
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
    expect(phone.locator(".status button")).to_contain_text(
        "2 / 5"
    )  # the screen stayed on the next item
