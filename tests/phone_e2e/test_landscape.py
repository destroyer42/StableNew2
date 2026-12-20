"""PHONE-UX-33: the phone turned sideways, in a real browser. An item screen puts the context strip on top, the stage
under it with the rest of the height and at least 75% of the width, and the tray, the buttons and the last decision in a
column beside it (on the left when left-handed). Every other screen stays a centred column as wide as an upright phone.
"""

from __future__ import annotations

from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, pair, ready, release_held, swipe
from tests.phone_e2e.sizes import LANDSCAPE, SIZES
from tests.phone_e2e.test_clip_groups import open_group
from tests.phone_e2e.test_clip_groups import start as start_group
from tests.phone_e2e.test_triage_space import open_review

#: The column the other screens keep (core.css: 26rem at the normal text size).
COLUMN = 26 * 16

SIDE = ("tray", "decisions", "last")

LAYOUT = """() => {
  const box = (node) => {
    const r = node.getBoundingClientRect();
    return { x: r.x, y: r.y, width: r.width, height: r.height, bottom: r.bottom, right: r.right };
  };
  const zone = (name) => document.querySelector(`[data-hook="triage.${name}"]`);
  const names = ["strip", "stage", "tray", "decisions", "last"];
  const controls = ["strip", "tray", "decisions", "last"]
    .flatMap((name) => [...zone(name).querySelectorAll("button, input, summary")])
    .concat([...document.querySelectorAll("#undo")])
    .filter((node) => node.checkVisibility())
    .map((node) => ({ text: node.textContent.trim() || node.getAttribute("aria-label"), ...box(node) }));
  return { zones: Object.fromEntries(names.map((name) => [name, box(zone(name))])), controls };
}"""

SIZE_IDS = [f"{width}x{height}" for width, height in LANDSCAPE]


def check_sideways(phone, size: tuple[int, int], state: str, *, left: bool = False) -> None:
    width, height = size
    layout: dict[str, Any] = phone.evaluate(LAYOUT)
    zones, stage = layout["zones"], layout["zones"]["stage"]
    strip = zones["strip"]
    assert strip["y"] <= 0.5 and strip["width"] >= width - 1, (
        f"{state}: the strip is on top: {zones}"
    )
    assert stage["width"] >= width * 0.75 - 0.5, f"{state}: the stage's share of the width: {zones}"
    assert (
        abs(stage["y"] - strip["bottom"]) <= 1 and height - 1 <= stage["bottom"] <= height + 0.5
    ), f"{state}: the stage has the rest of the height: {zones}"
    for name in SIDE:
        zone = zones[name]
        beside = zone["right"] <= stage["x"] + 0.5 if left else zone["x"] >= stage["right"] - 0.5
        assert beside, f"{state}: {name} is beside the stage: {zones}"
        assert zone["y"] >= strip["bottom"] - 0.5 and zone["bottom"] <= height + 0.5, (
            f"{state}: {name} is on the screen: {zones}"
        )
    for above, below in zip(SIDE, SIDE[1:], strict=False):
        assert zones[above]["bottom"] <= zones[below]["y"] + 0.5, f"{state}: {above}, then {below}"
    assert zones["tray"]["height"] >= 43.5, f"{state}: the tray keeps a tap target: {zones}"
    for one in layout["controls"]:
        assert min(one["width"], one["height"]) >= 43.5, f"{state}: a small target: {one}"


def across(phone, *names: str) -> list[float]:
    return [hook(phone, f"triage.{name}").bounding_box()["x"] for name in names]


def left_handed(phone, on: bool) -> None:
    phone.evaluate("(on) => document.documentElement.classList.toggle('left-handed', on)", on)


@pytest.mark.parametrize("size", LANDSCAPE, ids=SIZE_IDS)
def test_a_picture_turned_sideways_has_the_width_and_a_column_beside_it(
    phone, gateway, size
) -> None:
    open_review(phone, gateway, size, lists=True)
    check_sideways(phone, size, "before deciding")
    delete, keep = across(phone, "delete", "keep")
    assert delete < keep

    swipe(phone, -220, 0)  # the swipe means what it means upright: left deletes
    ready(phone)
    expect(phone.locator(".chiprow-title")).to_have_text("Deleted · why?")
    expect(phone.locator("#undo")).to_be_visible()
    check_sideways(phone, size, "after Delete")

    left_handed(phone, True)
    check_sideways(phone, size, "left-handed", left=True)
    delete, keep = across(phone, "delete", "keep")
    assert keep < delete
    release_held(phone)


@pytest.mark.parametrize("size", LANDSCAPE, ids=SIZE_IDS)
def test_a_group_of_clips_keeps_its_four_buttons_in_the_column(phone, gateway, size) -> None:
    count = start_group(phone, gateway, size)
    open_group(phone, count)
    check_sideways(phone, size, "a group")
    left_handed(phone, True)
    check_sideways(phone, size, "a group, left-handed", left=True)


def check_column(phone, width: int, selector: str) -> None:
    box = phone.locator(selector).bounding_box()
    assert box, f"{selector} is not on screen"
    assert box["width"] <= COLUMN + 0.5, f"{selector} is as wide as an upright phone: {box}"
    assert abs(box["x"] - (width - box["x"] - box["width"])) <= 1, f"{selector} is centred: {box}"


@pytest.mark.parametrize(
    ("upright", "size"), list(zip(SIZES, LANDSCAPE, strict=True)), ids=SIZE_IDS
)
def test_the_other_screens_stay_a_centred_column_when_turned(phone, gateway, upright, size) -> None:
    width = size[0]
    gateway.publish("n0")
    pair(phone, gateway)
    for turned in (size, upright, size):
        phone.set_viewport_size({"width": turned[0], "height": turned[1]})
        assert phone.evaluate("document.documentElement.scrollWidth") <= turned[0]
    for selector in ("#bar", "#view", "#tabs"):
        check_column(phone, width, selector)
    expect(phone.get_by_role("button", name="Review all (1)")).to_be_in_viewport()

    phone.evaluate("location.hash = '#/settings'")
    expect(hook(phone, "core.screen-title")).to_be_attached()
    check_column(phone, width, "#view")
