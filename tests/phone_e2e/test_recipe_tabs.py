"""RECIPES-TABS in a real browser at 375 x 812: More › Recipes shows image recipes and clip recipes on two tabs, the
tab last used is kept on the phone, and a move on one tab leaves the other kind's places alone."""

from __future__ import annotations

from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, pair, ready, wait_for
from tests.phone_e2e.sizes import PHONE, viewport
from tests.phone_e2e.test_recipe_editor import clip, publish_editor, recipes_screen
from tests.phone_e2e.test_recipes import (
    DESK,
    control,
    controls,
    open_fix_face,
    publish_recipes,
    recipe_summary,
    recipes_kept,
)


@pytest.fixture(autouse=True)
def _narrow_phone(phone) -> None:
    phone.set_viewport_size(viewport(PHONE))


def image(number: int, name: str) -> dict[str, Any]:
    return {**DESK, "id": f"custom-{number:012x}", "name": name}


def tab(phone, name: str):
    return hook(phone, "recipes.tabs").locator(f"[data-segment='{name}']")


def chosen(phone, name: str) -> None:
    expect(tab(phone, name)).to_have_attribute("aria-pressed", "true")


def names(phone):
    return phone.locator(".recipe-row h2")


def test_clips_are_one_tap_away_and_the_tab_is_remembered(phone, gateway) -> None:
    images = [image(number, f"Picture {number}") for number in range(1, 41)]
    publish_editor(gateway, images[:20], [*images[20:], clip(1, "Sea"), clip(2, "Two")])
    recipes_screen(phone, gateway, 40)  # the first time: Images
    chosen(phone, "images")
    expect(tab(phone, "images")).to_have_text("Images (40)")
    expect(tab(phone, "clips")).to_have_text("Clips (2)")
    expect(phone.locator(".recipe-new")).to_be_hidden()

    tab(phone, "clips").click()
    expect(names(phone)).to_have_text(["Sea", "Two"])
    expect(names(phone).first).to_be_in_viewport()
    expect(phone.locator(".recipe-new")).to_be_visible()
    assert phone.evaluate("document.documentElement.scrollWidth") <= PHONE[0]

    names(phone).first.click()
    expect(hook(phone, "recipes.revision")).to_be_visible()
    phone.go_back()
    chosen(phone, "clips")
    expect(names(phone)).to_have_text(["Sea", "Two"])

    phone.reload()
    chosen(phone, "clips")
    expect(names(phone)).to_have_text(["Sea", "Two"])

    # Coming back from an image recipe shows Images, wherever the list was before.
    phone.evaluate(f"location.hash = '#/recipes/{images[0]['id']}'")
    expect(hook(phone, "recipes.revision")).to_be_visible()
    phone.evaluate("location.hash = '#/recipes'")
    chosen(phone, "images")
    expect(names(phone)).to_have_count(40)


def test_with_only_clips_the_first_tab_is_clips_and_an_empty_tab_says_how(phone, gateway) -> None:
    publish_editor(gateway, [clip(1, "Sea")])
    recipes_screen(phone, gateway, 1)
    chosen(phone, "clips")
    expect(tab(phone, "images")).to_have_text("Images (0)")

    tab(phone, "images").click()
    expect(names(phone)).to_have_count(0)
    expect(hook(phone, "recipes.hint")).to_contain_text("Save as recipe")
    expect(phone.locator(".recipe-new")).to_be_hidden()
    tab(phone, "clips").click()
    expect(phone.locator(".recipe-new")).to_be_visible()


def test_a_move_on_each_tab_keeps_the_other_kinds_places(phone, gateway) -> None:
    a, b = image(1, "A"), image(2, "B")
    x, y = clip(1, "X"), clip(2, "Y")
    publish_editor(gateway, [a, x, b, y])
    recipes_screen(phone, gateway, 2)

    def move_up(recipe: dict[str, Any]) -> None:
        phone.locator(f"[data-recipe='{recipe['id']}'] .recipe-handle").focus()
        phone.keyboard.press("ArrowUp")

    def save(order: list[dict[str, Any]], before: int, sent_before: int) -> None:
        phone.locator(".recipe-order-save .primary").click()
        sent = wait_for(
            lambda: controls(gateway, "queue")[sent_before:], what="the order", page=phone
        )[0]
        assert sent["control_request"]["params"] == {
            "step": "queue",
            "order": [recipe["id"] for recipe in order],
            "order_revision": before,
        }
        publish_editor(gateway, order, order=before + 1)
        gateway.acknowledge(
            sent["record_id"],
            receipt={"result": {"recipe_order": {"order_revision": before + 1, "count": 4}}},
        )
        # Empty once the list was drawn again with the PC's order; a move before that would be drawn over.
        expect(phone.locator(".recipe-order-bar p")).to_have_text("")

    move_up(b)
    expect(names(phone)).to_have_text(["B", "A"])
    tab(phone, "clips").click()
    tab(phone, "images").click()
    expect(names(phone)).to_have_text(["B", "A"])  # a look at the other tab keeps an unsaved move
    save([b, x, a, y], 4, 0)

    tab(phone, "clips").click()
    move_up(y)
    expect(names(phone)).to_have_text(["Y", "X"])
    save([b, y, a, x], 5, 1)
    chosen(phone, "clips")
    expect(names(phone)).to_have_text(["Y", "X"])


def test_a_recipe_saved_under_a_form_opens_recipes_on_its_tab(phone, gateway) -> None:
    gateway.publish("one")
    publish_recipes(gateway, [clip(1, "Sea")])
    pair(phone, gateway, scopes=("review", "queue"))
    recipes_kept(phone)
    phone.evaluate("location.hash = '#/recipes'")
    chosen(phone, "clips")
    phone.evaluate("location.hash = '#/'")
    hook(phone, "inbox.review-all").click()
    ready(phone)
    open_fix_face(phone, gateway)

    hook(phone.locator(".sheet"), "core.setting.ad_denoise").locator("input").fill("0.45")
    phone.locator(".recipe-tools button").last.click()
    tool = phone.locator(".recipe-save")
    tool.locator("input").fill("Soft face")
    hook(tool, "flow.check").click()
    prepared = control(phone, gateway, "prepare")
    gateway.acknowledge(
        prepared["record_id"],
        receipt={"action_summary": recipe_summary(gateway, "recipe_save", "Save recipe", "Saves.")},
    )
    hook(tool, "flow.go").click()
    confirmed = control(phone, gateway, "confirm")
    gateway.acknowledge(
        confirmed["record_id"],
        receipt={
            "result": {"recipe_save": {"recipe": {"id": DESK["id"], "revision": 1}, "name": "x"}},
            "action_summary": recipe_summary(gateway, "recipe_save", "Save recipe", "Saves."),
        },
    )
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.recipes.tab')") == '"images"',
        what="the images tab kept",
        page=phone,
    )
