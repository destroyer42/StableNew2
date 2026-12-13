"""RECIPES-2 in a real browser at 375 x 812: recipes made, edited whole, copied and ordered under More › Recipes, and
the clip sheets saving and filling every field. The PC is stood in through the real sync API."""

from __future__ import annotations

import hashlib
import json
from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import SCHEMA_VERSION, open_action, pair, wait_for
from tests.phone_e2e.sizes import PHONE, viewport
from tests.phone_e2e.test_clip_helpers import (
    TAKES,
    make_sheet,
    pick,
    publish_clip,
    publish_engines,
    reviewing,
)
from tests.phone_e2e.test_continue_clip import actions, sheet_set, summary
from tests.phone_e2e.test_recipes import (
    REVISION,
    control,
    controls,
    publish_recipes,
    recipe_summary,
)

LONG = "blurry, watermark, extra fingers, " * 12


@pytest.fixture(autouse=True)
def _narrow_phone(phone) -> None:
    phone.set_viewport_size(viewport(PHONE))


def clip(number: int, name: str, target: str = "make_video", **values: Any) -> dict[str, Any]:
    return {
        "id": f"clip-{number:012x}",
        "revision": 3,
        "name": name,
        "kind": "clip",
        "target": target,
        "applies": ["make_video", "rerun_clip"] if target != "continue_clip" else [target],
        "values": values or {"motion": name},
        "settings_version": 1,
        "updated_at": "2026-12-02T10:00:00+00:00",
        "source": "phone",
    }


SEA = clip(1, "Sea", motion="waves", prompt="a lighthouse", negative=LONG.strip(), seed=5)
TWO = clip(2, "Two")
ON = clip(
    3,
    "Carry on",
    "continue_clip",
    prompt="a harbour",
    motion="walks on",
    frame="last",
    helper_1="helper-a",
)


def _text(key: str, label: str, limit: int) -> dict[str, Any]:
    return {"key": key, "label": label, "kind": "text", "max_length": limit}


def _choice(key: str, label: str, *ids: str) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "kind": "choice",
        "choices": [{"id": i, "label": i, "warnings": []} for i in ids],
    }


def form(target: str) -> dict[str, Any]:
    return {
        "target": target,
        "action": target,
        "settings_version": 1,
        "settings": [
            _text("motion", "Motion words", 1000),
            _text("prompt", "Scene prompt", 4000),
            _text("negative", "Negative prompt", 4000),
            {"key": "seed", "label": "Seed", "kind": "seed"},
            _choice("helper_1", "Helper 1", "none", "helper-a"),
        ],
    }


def publish_section(gateway, name: str, body: dict[str, Any]) -> None:
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    response = gateway.sync.put(
        f"/sync/v1/catalog-sections/{name}",
        json={
            "schema_version": SCHEMA_VERSION,
            "type": "catalog_section",
            "name": name,
            "revision": hashlib.sha256(canonical.encode()).hexdigest(),
            "published_at": gateway.clock.stamp(),
            "truncated": False,
            "body": body,
        },
    )
    assert response.status_code == 200, response.text


def publish_editor(gateway, *pages: list[dict[str, Any]], order: int = 4) -> None:
    for number, page in enumerate(pages[1:], 1):
        publish_section(gateway, f"recipes/{number}", {"recipes": page})
    publish_section(
        gateway,
        "recipe_forms",
        {"forms": [form(t) for t in ("make_video", "rerun_clip", "continue_clip")]},
    )
    publish_section(
        gateway, "recipes", {"recipes": pages[0], "order_revision": order, "pages": len(pages)}
    )


def recipes_screen(phone, gateway, count: int) -> None:
    pair(phone, gateway, scopes=("review", "queue"))
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.section.recipes') !== null"),
        what="the recipes on the phone",
        page=phone,
    )
    phone.evaluate("location.hash = '#/recipes'")
    expect(phone.locator(".recipe-row")).to_have_count(count)


def names(phone):
    return phone.locator(".recipe-row h2")


def box(phone, name: str):
    return phone.get_by_role("textbox", name=name, exact=True)


def answer(phone, gateway, prepared: dict[str, Any], title: str) -> None:
    gateway.acknowledge(
        prepared["record_id"],
        receipt={"action_summary": recipe_summary(gateway, "recipe_save", title, f"{title}.")},
    )
    expect(phone.get_by_role("button", name="Save", exact=True)).to_be_visible()


def test_a_recipe_is_edited_whole_and_saved_after_the_summary(phone, gateway) -> None:
    publish_editor(gateway, [SEA], [TWO])  # two pages, one list
    recipes_screen(phone, gateway, 2)
    names(phone).filter(has_text="Sea").click()

    expect(box(phone, "Scene prompt")).to_have_value("a lighthouse")
    expect(box(phone, "Negative prompt")).to_have_value(LONG.strip())
    hidden = box(phone, "Negative prompt").evaluate("node => node.scrollHeight - node.clientHeight")
    assert hidden <= 1, "all of a long prompt is on screen"
    assert phone.evaluate("document.documentElement.scrollWidth") <= PHONE[0]

    box(phone, "Motion words").fill("bows")
    box(phone, "Negative prompt").fill("")  # no longer in the recipe
    phone.get_by_role("button", name="Check on the PC").click()
    prepared = control(phone, gateway, "prepare")
    assert prepared["control_request"] == {
        "control": "recipe_save",
        "target": {"recipe": SEA["id"]},
        "params": {
            "step": "prepare",
            "name": "Sea",
            "for": "make_video",
            "values": {"motion": "bows", "prompt": "a lighthouse", "seed": 5},
            "settings_version": 1,
            "revision": 3,
        },
    }
    answer(phone, gateway, prepared, "Update recipe")
    phone.get_by_role("button", name="Save", exact=True).click()
    confirmed = control(phone, gateway, "confirm")
    assert confirmed["control_request"]["params"]["summary_revision"] == REVISION
    saved = {**SEA, "revision": 4, "values": {"motion": "bows"}}
    publish_editor(gateway, [saved], [TWO])
    gateway.acknowledge(
        confirmed["record_id"],
        receipt={
            "result": {"recipe_save": {"recipe": {"id": SEA["id"], "revision": 4}, "name": "Sea"}},
            "action_summary": recipe_summary(gateway, "recipe_save", "Update recipe", "Updates."),
        },
    )
    expect(phone.get_by_text("Revision 4", exact=False)).to_be_visible()
    expect(box(phone, "Motion words")).to_have_value("bows")


def test_new_and_copy_open_an_editor_and_a_taken_name_is_said(phone, gateway) -> None:
    publish_editor(gateway, [SEA])
    recipes_screen(phone, gateway, 1)
    phone.get_by_role("button", name="New recipe").click()
    phone.get_by_role("button", name="Continue clip", exact=True).click()

    box(phone, "Recipe name").fill("Walk")
    phone.get_by_role("button", name="Check on the PC").click()
    expect(phone.get_by_text("Fill at least one field.")).to_be_visible()
    box(phone, "Motion words").fill("walks on")
    phone.get_by_role("button", name="Check on the PC").click()
    made = control(phone, gateway, "prepare")["control_request"]
    assert (made["target"], made["params"]["for"], made["params"]["values"]) == (
        {"recipe": None},
        "continue_clip",
        {"motion": "walks on"},
    )
    gateway.acknowledge(
        controls(gateway, "prepare")[0]["record_id"],
        outcome="refused",
        reason_code="action_unavailable",
    )

    phone.evaluate(f"location.hash = '#/recipes/{SEA['id']}'")
    phone.get_by_role("button", name="Copy", exact=True).click()
    expect(box(phone, "Recipe name")).to_have_value("Sea copy")
    box(phone, "Recipe name").fill("sea")
    phone.get_by_role("button", name="Check on the PC").click()
    expect(phone.get_by_text("A recipe of that name exists.", exact=False)).to_be_visible()
    box(phone, "Recipe name").fill("Sea at night")
    phone.get_by_role("button", name="Check on the PC").click()
    copied = control(phone, gateway, "prepare")["control_request"]
    assert (copied["target"], copied["params"]["copy_of"]) == ({"recipe": None}, SEA["id"])
    assert copied["params"]["values"] == SEA["values"]


def test_rows_are_moved_by_key_and_by_drag_and_saved_in_one_step(phone, gateway) -> None:
    three = clip(4, "Three")
    publish_editor(gateway, [SEA, TWO, three])
    recipes_screen(phone, gateway, 3)
    expect(phone.get_by_role("button", name="Save order")).to_be_hidden()

    phone.get_by_role("button", name="Move Two").focus()
    phone.keyboard.press("ArrowUp")
    expect(names(phone)).to_have_text(["Two", "Sea", "Three"])

    start = phone.get_by_role("button", name="Move Three").bounding_box()
    top = phone.locator(".recipe-line").first.bounding_box()
    phone.mouse.move(start["x"] + start["width"] / 2, start["y"] + start["height"] / 2)
    phone.mouse.down()
    phone.mouse.move(start["x"] + start["width"] / 2, top["y"] + 4, steps=10)
    phone.mouse.up()
    expect(names(phone)).to_have_text(["Three", "Two", "Sea"])

    phone.get_by_role("button", name="Save order").click()
    sent = control(phone, gateway, "queue")
    assert sent["control_request"] == {
        "control": "recipe_order",
        "target": {"recipe": None},
        "params": {
            "step": "queue",
            "order": [three["id"], TWO["id"], SEA["id"]],
            "order_revision": 4,
        },
    }
    publish_editor(gateway, [three, TWO, SEA], order=5)
    gateway.acknowledge(
        sent["record_id"],
        receipt={"result": {"recipe_order": {"order_revision": 5, "count": 3}}},
    )
    expect(names(phone)).to_have_text(["Three", "Two", "Sea"])
    expect(phone.get_by_role("button", name="Save order")).to_be_hidden()


def test_an_older_pc_has_the_list_as_it_was(phone, gateway) -> None:
    publish_recipes(gateway, [SEA])
    recipes_screen(phone, gateway, 1)
    expect(phone.get_by_role("button", name="New recipe")).to_have_count(0)
    expect(phone.locator(".recipe-handle")).to_have_count(0)
    names(phone).click()
    expect(phone.get_by_role("button", name="Rename")).to_be_visible()
    expect(phone.locator("textarea")).to_have_count(0)


def test_a_clip_sheet_saves_everything_it_holds(phone, gateway) -> None:
    publish_editor(gateway, [clip(9, "Other", "continue_clip")])
    make_sheet(phone, gateway)
    box(phone, "Negative prompt").fill("grainy")
    pick(phone, 1, "helper-a")
    phone.get_by_role("button", name="Save as recipe").click()
    box(phone, "Recipe name").fill("All of it")
    phone.locator(".recipe-save").get_by_role("button", name="Check on the PC").click()

    values = control(phone, gateway, "prepare")["control_request"]["params"]["values"]
    assert values["negative"] == "grainy" and values["helper_1"] == "helper-a"
    assert (values["preset"], values["smooth"]) == ("none", True) and values["workflow_id"]
    assert (values["helper_1_high"], values["helper_1_low"]) == (0.9, 0.9)


def test_a_continue_recipe_fills_the_prompts_the_hand_off_and_the_helpers(phone, gateway) -> None:
    publish_editor(gateway, [ON])
    publish_clip(gateway, {"model_name": TAKES})
    publish_engines(gateway)
    reviewing(phone, gateway)
    open_action(phone, "Continue clip")
    opened = wait_for(lambda: actions(gateway, "prepare"), what="the opening prepare")[-1]
    gateway.acknowledge(
        opened["record_id"], receipt={"action_summary": summary(gateway), "settings": sheet_set()}
    )
    expect(box(phone, "Scene prompt")).to_be_visible()
    phone.get_by_role("button", name="Recipes (1) ▾").click()
    phone.locator(".recipe-pick").click()

    expect(box(phone, "Scene prompt")).to_have_value("a harbour")
    expect(box(phone, "Motion")).to_have_value("walks on")
    expect(phone.get_by_role("button", name="Last frame")).to_have_attribute("aria-pressed", "true")
    expect(phone.get_by_label("Helper 1", exact=True)).to_have_value("helper-a")
    phone.get_by_role("button", name="Ask the PC", exact=True).click()
    asked = wait_for(
        lambda: [r for r in actions(gateway, "prepare") if r["record_id"] != opened["record_id"]],
        what="the prepare",
    )[0]["action_request"]["params"]
    assert asked["recipe"] == {"id": ON["id"], "revision": 3}
    assert asked["settings"] == {
        "prompt": "a harbour",
        "motion": "walks on",
        "frame": "last",
        "helper_1": "helper-a",
        "helper_1_high": 0.9,
        "helper_1_low": 0.9,
    }
