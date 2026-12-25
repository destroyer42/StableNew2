"""MODEL-RECIPE-EXTRAS-PHONE in a real browser: a picture recipe's added text and LoRAs are edited, saved and made the
favorite's, and a pack run switches them. The PC is stood in through the real sync API."""

from __future__ import annotations

from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e import test_run_pack as packs
from tests.phone_e2e.harness import hook
from tests.phone_e2e.sizes import PHONE, viewport
from tests.phone_e2e.test_recipe_editor import publish_editor, publish_section, recipes_screen
from tests.phone_e2e.test_recipes import DESK, control, recipe_summary

HELD = {
    "revision": 1,
    "model": 0,
    "favorite": False,
    "positive": "golden light",
    "negative": "",
    "loras": [{"name": "detail", "strength": 0.6}],
}


@pytest.fixture(autouse=True)
def _narrow_phone(phone) -> None:
    phone.set_viewport_size(viewport(PHONE))


def publish_extras(
    gateway, on: bool = True, names: tuple[str, ...] = ("detail", "soft"), **changes: Any
) -> None:
    model = {
        "takes_loras": True,
        "takes_negative": True,
        "notes": [],
        "loras": list(names),
        "not_listed": 2,
    }
    body = {"on": on, "models": [model], "recipes": {DESK["id"]: {**HELD, **changes}}}
    publish_section(gateway, "recipe_extras", body)


def applied(gateway, record: dict[str, Any], revision: int, favorite: bool) -> None:
    result = {"recipe": {"id": DESK["id"], "revision": revision}, "favorite": favorite}
    gateway.acknowledge(
        record["record_id"],
        receipt={
            "result": {"recipe_extras": result},
            "action_summary": recipe_summary(gateway, "recipe_extras", "Recipe", "Done."),
        },
    )


def summarised(phone, gateway, record: dict[str, Any], *lines: str) -> None:
    shown = recipe_summary(gateway, "recipe_extras", "Recipe text and LoRAs", *lines)
    gateway.acknowledge(record["record_id"], receipt={"action_summary": shown})
    for line in lines:
        expect(hook(phone, "recipes.extras_ask")).to_contain_text(line)


def test_extras_are_edited_saved_made_the_favorites_and_switched_for_a_run(phone, gateway) -> None:
    publish_extras(gateway)
    publish_editor(gateway, [DESK])
    packs.publish_pack(gateway)
    recipes_screen(phone, gateway, 1)
    phone.locator(".recipe-row").click()
    part = phone.locator(".recipe-extras")
    words = hook(part, "recipes.extras_positive")
    expect(words).to_have_value("golden light")
    expect(hook(part, "recipes.extras_about")).to_contain_text("Not the model's favorite.")

    words.fill("soft rain")
    hook(part, "recipes.extras_add").click()
    hook(part, "lora.find").fill("SOF")
    hook(part, "lora.option").click()
    expect(hook(part, "recipes.extras_lora").nth(1)).to_have_text("soft")
    expect(hook(part, "lora.find")).to_have_count(0)  # a pick closes the list
    hook(part, "recipes.extras_strength").nth(1).fill("9")
    hook(part, "flow.check").click()
    problem = hook(part, "recipes.extras_problem")
    expect(problem).to_have_text("A LoRA's strength is a number from -5 to 5.")
    hook(part, "recipes.extras_strength").nth(1).fill("-0.5")
    assert packs.fits_the_width(phone)
    hook(part, "flow.check").click()
    prepared = control(phone, gateway, "prepare")
    loras = [*HELD["loras"], {"name": "soft", "strength": -0.5}]
    changed = {"positive": "soft rain", "negative": "", "loras": loras}
    assert prepared["control_request"] == {
        "control": "recipe_extras",
        "target": {"recipe": DESK["id"]},
        "params": {"step": "prepare", "revision": 1, **changed},
    }
    summarised(phone, gateway, prepared, "Prompt: soft rain")
    hook(part, "flow.go").click()
    confirmed = control(phone, gateway, "confirm")
    publish_extras(gateway, revision=2, **changed)
    publish_editor(gateway, [{**DESK, "revision": 2}])
    applied(gateway, confirmed, 2, False)
    expect(hook(phone, "recipes.revision")).to_contain_text("Revision 2")  # drawn again
    expect(words).to_have_value("soft rain")

    # The favorite changes no revision; the screen still waits for the PC's new list.
    hook(part, "recipes.extras_favorite").click()
    asked = control(phone, gateway, "prepare")
    assert asked["control_request"]["params"] == {
        "step": "prepare",
        "revision": 2,
        "favorite": True,
    }
    summarised(phone, gateway, asked, "It becomes its model's favorite.")
    hook(part, "flow.go").click()
    confirmed = control(phone, gateway, "confirm")
    publish_extras(gateway, revision=2, favorite=True, **changed)
    applied(gateway, confirmed, 2, True)
    expect(hook(part, "recipes.extras_favorite")).to_have_text("Stop using as favorite")

    # A pack run starts with the PC's switch and can turn it off for itself.
    phone.evaluate(f"location.hash = '#/create/pack/{packs.PACK}'")
    switch = hook(phone, "create.extras")
    expect(switch).to_be_checked()
    switch.uncheck()
    hook(phone, "create.row_tick").first.check()
    hook(phone, "create.go").click()
    run = control(phone, gateway, "prepare")["control_request"]
    assert run["control"] == "run_pack" and run["params"]["recipe_extras"] is False


def test_extras_that_arrive_after_the_recipe_was_opened_are_drawn(phone, gateway) -> None:
    publish_editor(gateway, [DESK])
    recipes_screen(phone, gateway, 1)
    phone.locator(".recipe-row").click()
    expect(hook(phone, "recipes.revision")).to_contain_text("Revision 1")
    expect(phone.locator(".recipe-extras")).to_have_count(0)
    publish_extras(gateway)
    words = hook(phone.locator(".recipe-extras"), "recipes.extras_positive")
    expect(words).to_have_value("golden light", timeout=30_000)


def test_a_lora_is_found_among_many_changed_and_removed(phone, gateway) -> None:
    long = "a_very_long_lora_name_" * 4 + "end"
    names = (*(f"style {number:03}" for number in range(99)), long)
    publish_extras(gateway, names=names)  # the recipe's "detail" is no longer offered
    publish_editor(gateway, [DESK])
    recipes_screen(phone, gateway, 1)
    phone.locator(".recipe-row").click()
    part = phone.locator(".recipe-extras")
    chosen, find = hook(part, "recipes.extras_lora"), hook(part, "lora.find")
    options = hook(part, "lora.option")
    expect(chosen).to_have_text(["detail"])
    expect(find).to_have_count(0)

    chosen.click()
    expect(options).to_have_count(40)  # the search finds the rest
    find.fill("no such name")
    expect(hook(part, "lora.none")).to_be_visible()
    find.fill("NAME_END")
    options.click()
    expect(chosen).to_have_text([long])
    expect(hook(part, "recipes.extras_strength")).to_have_value("0.6")  # the change keeps it
    assert packs.fits_the_width(phone)

    hook(part, "recipes.extras_add").click()
    find.fill("style 09")
    expect(options).to_have_count(9)
    options.last.click()
    hook(part, "recipes.extras_add").click()  # left without a name: not sent
    hook(part, "recipes.extras_remove").first.click()
    hook(part, "flow.check").click()
    sent = control(phone, gateway, "prepare")["control_request"]["params"]
    assert sent["loras"] == [{"name": "style 098", "strength": 1}]


def test_an_older_pc_shows_neither_the_part_nor_the_switch(phone, gateway) -> None:
    publish_editor(gateway, [DESK])
    packs.publish_pack(gateway)
    recipes_screen(phone, gateway, 1)
    phone.locator(".recipe-row").click()
    expect(hook(phone, "recipes.revision")).to_contain_text("Revision 1")
    expect(phone.locator(".recipe-extras")).to_have_count(0)
    phone.evaluate(f"location.hash = '#/create/pack/{packs.PACK}'")
    expect(phone.locator(".pack-row")).to_have_count(3)
    expect(hook(phone, "create.extras")).to_have_count(0)
