"""RECIPES-3 RC-4 (gap G9) in a real browser at 375 x 812: a recipe edited on the desktop while the phone has it open
reloads a clean editor and warns a dirty one; a save the PC refuses as stale offers Load theirs and Save as a copy; a
recipe deleted meanwhile offers Save as a new recipe; a rename names its revision; and the Create tab opens the list.
The PC is stood in through the real sync API."""

from __future__ import annotations

from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, pair, wait_for
from tests.phone_e2e.sizes import PHONE, viewport
from tests.phone_e2e.test_recipe_editor import (
    box,
    clip,
    names,
    publish_editor,
    recipes_screen,
)
from tests.phone_e2e.test_recipes import DESK, control, controls, publish_recipes

SEA = clip(1, "Sea", motion="waves", prompt="a lighthouse")
TWO = clip(2, "Two")
#: The desktop's later edit of Sea.
THEIRS = {
    **SEA,
    "revision": 4,
    "values": {"motion": "bows", "prompt": "a lighthouse"},
    "source": "desktop",
    "updated_at": "2026-12-04T14:05:00+00:00",
}
REFRESH = (
    "async () => {"
    " const v = document.querySelector('script[type=\"module\"]').src.match(/\\/s\\/([0-9a-f]+)\\//)[1];"
    " const book = await import(`/s/${v}/features/recipes/book.js`);"
    " await book.sync(true); }"
)


@pytest.fixture(autouse=True)
def _narrow_phone(phone) -> None:
    phone.set_viewport_size(viewport(PHONE))


def pc_sends(phone, gateway, *pages: list[dict[str, Any]]) -> None:
    """The PC publishes its list again, and this phone looks at it (its own timer would take up to a minute)."""

    publish_editor(gateway, *pages)
    phone.evaluate(REFRESH)


def open_sea(phone, gateway) -> None:
    publish_editor(gateway, [SEA, TWO])
    recipes_screen(phone, gateway, 2)
    names(phone).filter(has_text="Sea").click()
    expect(box(phone, "Motion words")).to_have_value("waves")


def refuse_stale(gateway, prepared: dict[str, Any]) -> None:
    gateway.acknowledge(
        prepared["record_id"],
        outcome="refused",
        reason_code="action_unavailable",
        receipt={"detail": "settings_stale"},
    )


def test_a_clean_editor_reloads_with_the_newer_copy(phone, gateway) -> None:
    open_sea(phone, gateway)
    pc_sends(phone, gateway, [THEIRS, TWO])

    expect(box(phone, "Motion words")).to_have_value("bows")
    expect(phone.locator(".recipe-notice")).to_contain_text("Updated from the PC")
    expect(phone.get_by_text("Revision 4", exact=False)).to_be_visible()


def test_an_edited_editor_names_what_changed_and_keeps_the_edits_until_told(phone, gateway) -> None:
    open_sea(phone, gateway)
    box(phone, "Motion words").fill("mine")
    pc_sends(phone, gateway, [THEIRS, TWO])

    banner = phone.locator(".recipe-banner")
    expect(banner).to_be_visible()
    expect(banner).to_contain_text("Updated from the PC")
    expect(banner).to_contain_text("Motion words")
    expect(box(phone, "Motion words")).to_have_value("mine")

    banner.get_by_role("button", name="Keep editing").click()
    expect(banner).to_be_hidden()
    expect(box(phone, "Motion words")).to_have_value("mine")

    # Saved over theirs, the PC refuses: theirs can be loaded, and mine is in the box until then.
    phone.get_by_role("button", name="Check on the PC").click()
    prepared = control(phone, gateway, "prepare")
    assert prepared["control_request"]["params"]["revision"] == 3
    refuse_stale(gateway, prepared)
    expect(phone.get_by_text("This recipe changed on the PC after you opened it.")).to_be_visible()
    phone.get_by_role("button", name="Load theirs").click()
    expect(box(phone, "Motion words")).to_have_value("bows")
    expect(phone.locator(".recipe-notice")).to_contain_text("Updated from the PC")


def test_load_theirs_from_the_banner_replaces_the_edits(phone, gateway) -> None:
    open_sea(phone, gateway)
    box(phone, "Motion words").fill("mine")
    pc_sends(phone, gateway, [THEIRS, TWO])
    phone.locator(".recipe-banner").get_by_role("button", name="Load theirs").click()
    expect(box(phone, "Motion words")).to_have_value("bows")
    expect(phone.locator(".recipe-banner")).to_have_count(1)
    expect(phone.locator(".recipe-banner")).to_be_hidden()


def test_a_refused_save_can_be_kept_as_a_copy(phone, gateway) -> None:
    open_sea(phone, gateway)
    box(phone, "Motion words").fill("mine")
    # This phone has not heard yet: it asks, and the PC says the recipe changed.
    phone.get_by_role("button", name="Check on the PC").click()
    refuse_stale(gateway, control(phone, gateway, "prepare"))
    phone.get_by_role("button", name="Save as a copy").click()

    wait_for(
        lambda: [
            r
            for r in controls(gateway, "prepare")
            if r["control_request"]["target"] == {"recipe": None}
        ],
        what="the copy",
        page=phone,
    )
    [copied] = [
        r
        for r in controls(gateway, "prepare")
        if r["control_request"]["target"] == {"recipe": None}
    ]
    params = copied["control_request"]["params"]
    assert (params["name"], params["copy_of"], params["for"]) == (
        "Sea copy",
        SEA["id"],
        "make_video",
    )
    assert params["values"] == {"motion": "mine", "prompt": "a lighthouse"}
    assert "revision" not in params


def test_a_recipe_deleted_meanwhile_can_be_saved_as_a_new_one(phone, gateway) -> None:
    open_sea(phone, gateway)
    box(phone, "Motion words").fill("mine")
    pc_sends(phone, gateway, [TWO])

    banner = phone.locator(".recipe-banner")
    expect(banner).to_contain_text("This recipe is no longer on the PC.")
    banner.get_by_role("button", name="Save as a new recipe").click()
    made = control(phone, gateway, "prepare")["control_request"]
    assert made["target"] == {"recipe": None}
    assert (made["params"]["name"], made["params"]["values"]) == (
        "Sea",
        {"motion": "mine", "prompt": "a lighthouse"},
    )
    assert "copy_of" not in made["params"] and "revision" not in made["params"]


def test_a_clean_editor_of_a_deleted_recipe_offers_close(phone, gateway) -> None:
    open_sea(phone, gateway)
    pc_sends(phone, gateway, [TWO])
    banner = phone.locator(".recipe-banner")
    expect(banner).to_contain_text("This recipe is no longer on the PC.")
    banner.get_by_role("button", name="Close").click()
    expect(phone.locator("#title")).to_have_text("Recipes")


def test_a_rename_names_its_revision_and_a_stale_one_is_refused(phone, gateway) -> None:
    publish_editor(gateway, [DESK])
    recipes_screen(phone, gateway, 1)
    phone.locator(".recipe-row", has_text="Desk portrait").click()
    phone.get_by_role("button", name="Rename").click()
    phone.get_by_label("New name").fill("Desk two")
    phone.get_by_role("button", name="Check on the PC").click()

    prepared = control(phone, gateway, "prepare")
    assert prepared["control_request"] == {
        "control": "recipe_save",
        "target": {"recipe": DESK["id"]},
        "params": {
            "step": "prepare",
            "name": "Desk two",
            "for": "txt2img",
            "values": {},
            "revision": 1,
        },
    }
    refuse_stale(gateway, prepared)
    expect(phone.get_by_text("changed on the PC", exact=False).first).to_be_visible()
    publish_editor(gateway, [{**DESK, "revision": 2, "name": "Desk renamed"}])
    phone.get_by_role("button", name="Load theirs").click()
    expect(phone.locator("#title")).to_have_text("Desk renamed")


def test_an_older_pc_is_sent_the_rename_it_always_was(phone, gateway) -> None:
    publish_recipes(gateway, [DESK])  # no order revision: from before RECIPES-2
    pair(phone, gateway, scopes=("review", "queue"))
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.section.recipes') !== null"),
        what="the recipes on the phone",
        page=phone,
    )
    phone.evaluate("location.hash = '#/recipes'")
    phone.locator(".recipe-row", has_text="Desk portrait").click()
    phone.get_by_role("button", name="Rename").click()
    phone.get_by_label("New name").fill("Desk two")
    phone.get_by_role("button", name="Check on the PC").click()
    sent = control(phone, gateway, "prepare")["control_request"]["params"]
    assert sent == {"step": "prepare", "name": "Desk two", "for": "txt2img", "values": {}}


def test_the_create_tab_opens_the_recipes_once_the_pc_keeps_them(phone, gateway) -> None:
    publish_editor(gateway, [SEA])
    pair(phone, gateway, scopes=("review", "queue"))
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.section.recipes') !== null"),
        what="the recipes on the phone",
        page=phone,
    )
    phone.get_by_role("link", name="Create").click()
    phone.get_by_role("button", name="Recipes (1)").click()
    expect(phone.locator("#title")).to_have_text("Recipes")
    expect(phone.locator(".recipe-row")).to_have_count(1)


def test_the_create_tab_has_no_recipes_card_for_an_older_pc(phone, gateway) -> None:
    publish_recipes(gateway, [DESK])
    pair(phone, gateway, scopes=("review", "queue"))
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.section.recipes') !== null"),
        what="the recipes on the phone",
        page=phone,
    )
    phone.get_by_role("link", name="Create").click()
    expect(hook(phone, "create.recipes")).to_contain_text("has not sent its recipes")
    expect(phone.get_by_role("button", name="Recipes", exact=False)).to_have_count(0)
