"""RECIPES-3 RC-4 in a real browser at 375 x 812: the shared apply cases (``tests/data/clip_recipe_apply_cases.json``,
also run against the desktop's planner), the second heading of other clip recipes, any length on Again and Continue,
the line that says what was not applied, and helpers that are not on this PC. The PC is stood in through the real sync
API."""

from __future__ import annotations

import re
from typing import Any

import pytest
from playwright.sync_api import expect

from tests.helpers.clip_recipe_cases import expected, load_cases
from tests.phone_e2e.harness import open_action, wait_for
from tests.phone_e2e.sizes import PHONE, viewport
from tests.phone_e2e.test_clip_helpers import (
    TAKES,
    again_sheet,
    make_sheet,
    publish_clip,
    publish_engines,
    reviewing,
)
from tests.phone_e2e.test_continue_clip import actions, sheet_set, summary
from tests.phone_e2e.test_recipe_editor import box, clip, publish_editor
from tests.phone_e2e.test_recipes import publish_recipes

CASES = load_cases()
#: What the sheet says it did, one entry per value: ``[key, state, text]``.
LINES = (
    "[...document.querySelectorAll('.recipe-lines li')]"
    ".map((li) => [li.dataset.key, li.dataset.state, li.textContent])"
)
OPENER = re.compile(r"^Recipes \(\d+\) ▾$")


@pytest.fixture(autouse=True)
def _narrow_phone(phone) -> None:
    phone.set_viewport_size(viewport(PHONE))


def table() -> list[dict[str, Any]]:
    return [
        clip(number, case["name"], case["target"], **case["values"])
        for number, case in enumerate(CASES, 1)
    ]


def use(phone, name: str) -> list[list[str]]:
    """Open the sheet's Recipes list if it is closed, tap one, and read what the sheet said."""

    opener = phone.get_by_role("button", name=OPENER)
    if opener.get_attribute("aria-expanded") != "true":
        opener.click()
    phone.locator(".recipe-pick", has_text=name).click()
    expect(phone.locator(".recipe-note")).to_contain_text(f"“{name}”")
    return phone.evaluate(LINES)


def continue_sheet(phone, gateway) -> None:
    publish_clip(gateway, {"model_name": TAKES})
    publish_engines(gateway)
    reviewing(phone, gateway)
    open_action(phone, "Continue clip")
    opened = wait_for(lambda: actions(gateway, "prepare"), what="the opening prepare")[-1]
    gateway.acknowledge(
        opened["record_id"], receipt={"action_summary": summary(gateway), "settings": sheet_set()}
    )
    expect(box(phone, "Scene prompt")).to_be_visible()


def run_cases(phone, form: str) -> None:
    ran = 0
    for case in CASES:
        if case["form"] != form:
            continue
        found = use(phone, case["name"])
        filled = {key for key, state, _ in found if state == "filled" and key != "helpers"}
        skipped = {key for key, state, _ in found if state == "skipped"}
        assert (filled, skipped) == expected(case, "phone"), (case["name"], found)
        for key, text in case.get("note", {}).items():
            assert any(text in said for found_key, _, said in found if found_key == key), found
        ran += 1
    assert ran >= 2, form


def test_the_shared_cases_on_make_a_clip(phone, gateway) -> None:
    publish_editor(gateway, table())
    make_sheet(phone, gateway)
    run_cases(phone, "make")


def test_the_shared_cases_on_again_with_changes(phone, gateway) -> None:
    publish_editor(gateway, table())
    again_sheet(phone, gateway, {})
    run_cases(phone, "again")


def test_the_shared_cases_on_continue(phone, gateway) -> None:
    publish_editor(gateway, table())
    continue_sheet(phone, gateway)
    run_cases(phone, "continue")


def test_the_list_has_this_forms_recipes_first_then_other_clip_recipes(phone, gateway) -> None:
    publish_editor(
        gateway,
        [clip(1, "Carry on", "continue_clip", prompt="a harbour"), clip(2, "Wave", motion="waves")],
    )
    make_sheet(phone, gateway)
    phone.get_by_role("button", name="Recipes (2) ▾").click()
    picks = phone.locator(".recipe-picks > *")
    expect(picks.nth(0)).to_contain_text("Wave")
    expect(picks.nth(1)).to_have_text("Other clip recipes")
    expect(picks.nth(2)).to_contain_text("Carry on")
    expect(phone.get_by_role("heading", name="Other clip recipes")).to_be_visible()


def test_a_summary_line_says_what_was_filled_and_what_was_not(phone, gateway) -> None:
    publish_editor(gateway, table())
    make_sheet(phone, gateway)
    use(phone, "RC4 A")
    expect(phone.locator(".recipe-note")).to_have_text(
        "Filled from “RC4 A”: length (3.1 s), motion words, prompt, negative prompt. "
        "Not applied: start from (this form has no start frame)."
    )
    phone.get_by_role("button", name="What was applied").click()
    expect(phone.locator(".recipe-lines li[data-key='frame']")).to_contain_text(
        "Not applied, Start from: this form has no start frame"
    )
    assert phone.evaluate("document.documentElement.scrollWidth") <= PHONE[0]


def test_any_length_applies_on_again_and_is_sent_as_it_is(phone, gateway) -> None:
    publish_editor(gateway, table())
    again_sheet(phone, gateway, {})
    found = use(phone, "RC4 E")
    assert any("nearest length" in said for key, _, said in found if key == "duration_seconds")
    expect(phone.get_by_role("button", name="4.3 s", exact=True)).to_have_attribute(
        "aria-pressed", "true"
    )
    phone.get_by_role("button", name="Ask the PC", exact=True).click()
    asked = wait_for(lambda: actions(gateway, "prepare"), what="the prepare")[-1]["action_request"]
    assert asked["params"]["settings"]["duration_seconds"] == 4.3
    named = next(recipe for recipe in table() if recipe["name"] == "RC4 E")
    assert asked["params"]["recipe"] == {"id": named["id"], "revision": 3}


def test_any_length_applies_on_continue_without_a_third_chip_row(phone, gateway) -> None:
    publish_editor(gateway, table())
    continue_sheet(phone, gateway)
    use(phone, "RC4 G")
    expect(phone.get_by_role("button", name="4.3 s", exact=True)).to_have_attribute(
        "aria-pressed", "true"
    )
    # the rows on screen: the kind of take and a movement's length are hidden until the PC offers them (STORY-MIX-2)
    rows = phone.evaluate(
        "[...document.querySelectorAll('.sheet .clip-chips')].filter((row) => row.getClientRects().length)"
        ".map((row) => row.getBoundingClientRect().right)"
    )
    assert len(rows) <= 2 and all(right <= PHONE[0] for right in rows), rows
    phone.get_by_role("button", name="Ask the PC", exact=True).click()
    fresh = wait_for(
        lambda: [
            r for r in actions(gateway, "prepare") if "settings" in r["action_request"]["params"]
        ],
        what="the prepare",
    )[-1]
    settings = fresh["action_request"]["params"]["settings"]
    assert settings["duration_seconds"] == 4.3 and settings["prompt"] == "a harbour"


def test_a_length_the_engine_does_not_have_moves_to_the_nearest_and_says_so(phone, gateway) -> None:
    publish_editor(gateway, [clip(1, "Four", duration_seconds=4.0)])
    make_sheet(phone, gateway)
    found = use(phone, "Four")
    assert any("moved from 4.0 s" in said for key, _, said in found if key == "duration_seconds")
    expect(phone.get_by_role("button", name="3.1 s", exact=True)).to_have_attribute(
        "aria-pressed", "true"
    )


def test_a_helper_this_pc_does_not_have_is_named_and_one_it_has_is_filled(phone, gateway) -> None:
    publish_editor(
        gateway,
        [
            clip(1, "Gone", motion="waves", helper_1="helper-zzz"),
            clip(2, "Here", motion="waves", helper_1="helper-a", helper_1_high=0.8),
        ],
    )
    make_sheet(phone, gateway)
    found = use(phone, "Gone")
    assert [key for key, state, _ in found if state == "skipped"] == ["helper_1"]
    assert "pinned helpers" in [said for key, _, said in found if key == "helper_1"][0]
    found = use(phone, "Here")
    assert ("helpers", "filled") in [(key, state) for key, state, _ in found]
    expect(phone.get_by_label("Helper 1", exact=True)).to_have_value("helper-a")


def test_an_older_pc_has_no_negative_box_and_the_recipe_says_so(phone, gateway) -> None:
    # No order revision: the PC is from before RECIPES-2, so the sheet draws no negative prompt.
    publish_recipes(
        gateway,
        [
            {
                **clip(1, "Grainy", motion="waves", negative="grainy"),
                "applies": ["make_video", "rerun_clip"],
            }
        ],
    )
    make_sheet(phone, gateway)
    expect(phone.get_by_role("textbox", name="Negative prompt")).to_have_count(0)
    found = use(phone, "Grainy")
    assert ("negative", "skipped") in [(key, state) for key, state, _ in found]
    assert ("motion", "filled") in [(key, state) for key, state, _ in found]
