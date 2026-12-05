"""Saving more than one recipe from the same clip sheet (owner report, 2026-11-29: after one save from the Continue
sheet, another never reached the PC). Each save is its own ``recipe_save`` to the PC, and the sheet's Recipes list
shows every recipe for its form once the PC lists it, even when the PC publishes its list a little after the save.
The PC is stood in through the real sync API."""

from __future__ import annotations

from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import open_action, pair, wait_for
from tests.phone_e2e.test_clip_lab import paired, publish_engines
from tests.phone_e2e.test_continue_clip import publish_clip
from tests.phone_e2e.test_recipes import controls, publish_recipes, recipe_summary


def clip_recipe(number: int, name: str, target: str, values: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": f"clip-{number:012x}",
        "revision": 1,
        "name": name,
        "kind": "clip",
        "target": target,
        "applies": ["make_video", "rerun_clip"] if target == "make_video" else [target],
        "values": values,
        "settings_version": 1,
        "updated_at": "2026-11-29T10:00:00+00:00",
        "source": "phone",
    }


def looks(gateway) -> int:
    return gateway.requests.count("/api/catalog/recipes")


def after_a_look(phone, gateway, before: int) -> None:
    """Wait until the phone looked at the recipes after the PC's answer: the list it found was the one before."""

    wait_for(lambda: looks(gateway) > before, what="the phone's look at the recipes", page=phone)


def save(
    phone,
    gateway,
    name: str,
    listed: list[dict[str, Any]],
    saved: dict[str, Any],
    *,
    line: str = "",
) -> dict[str, Any]:
    """One tap on Save as recipe, a name, then the PC's two steps. The PC answers first and publishes ``listed``
    afterwards, as it does (its recipes section goes out on a later sync cycle). Returns the prepare request."""

    phone.get_by_role("button", name="Save as recipe").click()
    tool = phone.locator(".recipe-save")
    tool.get_by_label("Recipe name").fill(name)
    tool.get_by_role("button", name="Check on the PC").click()
    [prepared] = wait_for(
        lambda: controls(gateway, "prepare"), what=f"the prepare for {name}", page=phone
    )
    line = line or f"Saves “{name}”."
    gateway.acknowledge(
        prepared["record_id"],
        receipt={"action_summary": recipe_summary(gateway, "recipe_save", "Save recipe", line)},
    )
    expect(tool.get_by_text(line)).to_be_visible()
    tool.get_by_role("button", name="Save", exact=True).click()
    [confirmed] = wait_for(
        lambda: controls(gateway, "confirm"), what=f"the confirm for {name}", page=phone
    )
    ref = {"id": saved["id"], "revision": saved["revision"]}
    before = looks(gateway)
    gateway.acknowledge(
        confirmed["record_id"],
        receipt={
            "result": {"recipe_save": {"recipe": ref, "name": name}},
            "action_summary": recipe_summary(gateway, "recipe_save", "Save recipe", line),
        },
    )
    expect(tool.get_by_text(f"Saved “{name}”.", exact=False)).to_be_visible()
    after_a_look(phone, gateway, before)
    publish_recipes(gateway, listed)
    return prepared["control_request"]


def listed_in_sheet(phone, *names: str) -> None:
    """The sheet's Recipes list, opened, shows exactly ``names``."""

    opener = phone.get_by_role("button", name=f"Recipes ({len(names)}) ▾")
    expect(opener).to_be_visible(
        timeout=20000
    )  # the phone looks again until the PC lists the new one
    if opener.get_attribute("aria-expanded") != "true":
        opener.click()
    expect(phone.locator(".recipe-pick .recipe-name")).to_have_text(list(names))


def open_sheet(phone, gateway, action: str, recipes: list[dict[str, Any]]) -> None:
    """A clip's sheet from review, or Make a clip from a picture in the Clip lab."""

    if action == "Make video":
        gateway.publish("one")
    else:
        publish_clip(gateway)
    publish_engines(gateway)
    publish_recipes(gateway, recipes)
    paired(phone, gateway)
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.section.recipes') !== null"),
        what="the recipes on the phone",
        page=phone,
    )
    if action == "Make video":
        phone.get_by_role("link", name="Create").click()
        phone.get_by_role("button", name="Clip lab").click()
        phone.get_by_role("button", name="Make a clip from picture 1").click()
        return
    phone.get_by_role("button", name="Review all (1)").click()
    open_action(phone, action)


def test_the_continue_sheet_saves_one_recipe_after_another(phone, gateway) -> None:
    open_sheet(phone, gateway, "Continue clip", [])
    expect(phone.get_by_role("heading", name="Continue clip")).to_be_visible()

    first = clip_recipe(1, "Short step", "continue_clip", {"duration_seconds": 3})
    phone.get_by_role("button", name="3 s", exact=True).click()
    sent = save(phone, gateway, "Short step", [first], first)
    assert sent["target"] == {"recipe": None}
    assert sent["params"]["values"] == {"duration_seconds": 3}
    listed_in_sheet(phone, "Short step")

    # Without leaving the sheet: one more tap on Save as recipe is a new, empty form.
    second = clip_recipe(2, "Long step", "continue_clip", {"duration_seconds": 5})
    phone.get_by_role("button", name="5 s", exact=True).click()
    sent = save(phone, gateway, "Long step", [second, first], second)
    assert sent["target"] == {"recipe": None}
    assert (sent["params"]["name"], sent["params"]["values"]) == (
        "Long step",
        {"duration_seconds": 5},
    )
    listed_in_sheet(phone, "Long step", "Short step")


def test_an_applied_recipe_changed_is_saved_as_a_new_one(phone, gateway) -> None:
    head = clip_recipe(1, "Short step", "continue_clip", {"duration_seconds": 3.4})
    open_sheet(phone, gateway, "Continue clip", [head])
    phone.get_by_role("button", name="Recipes (1) ▾").click()
    phone.locator(".recipe-pick", has_text="Short step").click()
    # Any length applies since RC-4: 3.4 s is added as its own chip (the PC uses the engine's nearest).
    expect(phone.get_by_role("button", name="3.4 s", exact=True)).to_have_attribute(
        "aria-pressed", "true"
    )

    phone.get_by_role("button", name="5 s", exact=True).click()
    second = clip_recipe(2, "Long step", "continue_clip", {"duration_seconds": 5})
    sent = save(phone, gateway, "Long step", [second, head], second)
    assert sent["target"] == {"recipe": None}
    assert sent["params"]["values"] == {"duration_seconds": 5}
    listed_in_sheet(phone, "Long step", "Short step")


def test_the_save_form_sends_what_the_sheet_holds_when_sent(phone, gateway) -> None:
    open_sheet(phone, gateway, "Continue clip", [])
    # The save form is opened before the change.
    phone.get_by_role("button", name="Save as recipe").click()
    phone.get_by_role("button", name="2 s", exact=True).click()
    tool = phone.locator(".recipe-save")
    tool.get_by_label("Recipe name").fill("Tiny step")
    tool.get_by_role("button", name="Check on the PC").click()
    [prepared] = wait_for(lambda: controls(gateway, "prepare"), what="the prepare", page=phone)
    assert prepared["control_request"]["params"]["values"] == {"duration_seconds": 2}


def test_the_make_a_clip_sheet_saves_one_recipe_after_another(phone, gateway) -> None:
    open_sheet(phone, gateway, "Make video", [])
    expect(phone.get_by_role("heading", name="Make a clip")).to_be_visible()

    phone.get_by_label("Motion preset").select_option("gesture")
    first = clip_recipe(1, "Wave", "make_video", {"preset": "gesture"})
    sent = save(phone, gateway, "Wave", [first], first)
    assert (sent["params"]["for"], sent["params"]["values"]) == (
        "make_video",
        {"preset": "gesture"},
    )
    listed_in_sheet(phone, "Wave")

    phone.get_by_label("Motion words").fill("she turns around")
    second = clip_recipe(
        2, "Turn", "make_video", {"preset": "gesture", "motion": "she turns around"}
    )
    sent = save(phone, gateway, "Turn", [second, first], second)
    assert sent["params"]["values"] == {"preset": "gesture", "motion": "she turns around"}
    listed_in_sheet(phone, "Turn", "Wave")


def test_the_again_sheet_saves_one_recipe_after_another(phone, gateway) -> None:
    open_sheet(phone, gateway, "Again with changes", [])
    expect(phone.get_by_role("heading", name="Again with changes")).to_be_visible()

    phone.get_by_label("Motion preset").select_option("gesture")
    first = clip_recipe(1, "Again wave", "rerun_clip", {"preset": "gesture"})
    sent = save(phone, gateway, "Again wave", [first], first)
    assert (sent["params"]["for"], sent["params"]["values"]) == (
        "rerun_clip",
        {"preset": "gesture"},
    )
    listed_in_sheet(phone, "Again wave")

    phone.get_by_role("button", name="2 s", exact=True).click()
    second = clip_recipe(
        2, "Again short", "rerun_clip", {"preset": "gesture", "duration_seconds": 2}
    )
    sent = save(phone, gateway, "Again short", [second, first], second)
    assert sent["params"]["values"] == {"preset": "gesture", "duration_seconds": 2}
    listed_in_sheet(phone, "Again short", "Again wave")


def test_a_name_already_saved_for_the_form_is_its_next_revision(phone, gateway) -> None:
    head = clip_recipe(1, "Short step", "continue_clip", {"duration_seconds": 3})
    open_sheet(phone, gateway, "Continue clip", [head])

    phone.get_by_role("button", name="5 s", exact=True).click()
    updated = {**head, "revision": 2, "values": {"duration_seconds": 5}}
    # The PC says it updates that recipe before Save; the request is the phone's usual save.
    sent = save(
        phone,
        gateway,
        "Short step",
        [updated],
        updated,
        line="Updates “Short step” for Continue clip.",
    )
    assert sent["target"] == {"recipe": None}
    assert sent["params"]["name"] == "Short step"
    listed_in_sheet(phone, "Short step")
    expect(phone.locator(".recipe-pick .recipe-values")).to_have_text(["duration seconds 5"])


def test_more_shows_a_rename_once_the_pc_lists_it(phone, gateway) -> None:
    head = clip_recipe(1, "Short step", "continue_clip", {"duration_seconds": 3})
    publish_recipes(gateway, [head])
    pair(phone, gateway, scopes=("review", "queue"))
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.section.recipes') !== null"),
        what="the recipes on the phone",
        page=phone,
    )
    phone.locator("#tabs a", has_text="More").click()
    phone.get_by_role("button", name="Recipes (1)").click()
    phone.locator(".recipe-row", has_text="Short step").click()
    phone.get_by_role("button", name="Rename").click()
    phone.get_by_label("New name").fill("First step")
    phone.get_by_role("button", name="Check on the PC").click()
    [prepared] = wait_for(lambda: controls(gateway, "prepare"), what="the rename", page=phone)
    line = "Renames “Short step” to “First step”."
    gateway.acknowledge(
        prepared["record_id"],
        receipt={"action_summary": recipe_summary(gateway, "recipe_save", "Update recipe", line)},
    )
    expect(phone.get_by_text(line)).to_be_visible()
    phone.get_by_role("button", name="Rename", exact=True).last.click()
    [confirmed] = wait_for(lambda: controls(gateway, "confirm"), what="the confirm", page=phone)
    before = looks(gateway)
    gateway.acknowledge(
        confirmed["record_id"],
        receipt={
            "result": {
                "recipe_save": {"recipe": {"id": head["id"], "revision": 2}, "name": "First step"}
            },
            "action_summary": recipe_summary(gateway, "recipe_save", "Update recipe", line),
        },
    )
    after_a_look(phone, gateway, before)
    expect(phone.locator("#title")).to_have_text("Short step")  # the PC has not sent its list yet
    publish_recipes(gateway, [{**head, "revision": 2, "name": "First step"}])
    expect(phone.locator("#title")).to_have_text("First step", timeout=20000)
    expect(phone.get_by_text("Revision 2", exact=False)).to_be_visible()
