"""PHONE-CONTROL P5 in a real browser (journey J5): save a form's settings as a recipe, see it in the catalog, fill
another picture's form from it (marked, and named in the request), rename and delete it under More, and fill a clip
sheet from a clip recipe. The PC is stood in through the real sync API."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import SCHEMA_VERSION, open_action, pair, ready, wait_for
from tests.phone_e2e.sizes import PHONE, viewport
from tests.phone_e2e.test_clip_lab import FULL, publish_engines
from tests.phone_e2e.test_rework_settings import FIX_FACE, publish_catalog, summary, unanswered

REVISION = "cd" * 32
SOFT = {
    "id": "custom-0123456789ab",
    "revision": 1,
    "name": "Soft face",
    "kind": "image",
    "target": "fix_face",
    "applies": ["fix_face"],
    "values": {"ad_denoise": 0.45},
    "settings_version": 1,
    "updated_at": "2026-11-29T10:00:00+00:00",
    "source": "phone",
    "model_label": "juggernaut.safetensors",
}
OTHER_MODEL = {
    **SOFT,
    "id": "custom-ffffffffffff",
    "name": "Other model",
    "model_label": "flux.safetensors",
}
DESK = {
    **SOFT,
    "id": "custom-aaaaaaaaaaaa",
    "name": "Desk portrait",
    "target": "txt2img",
    "applies": ["txt2img", "prompt_edit", "run_pack"],
    "values": {"steps": 30, "cfg": 5.5},
    "source": "desktop",
}
WAVE = {
    "id": "clip-0123456789ab",
    "revision": 2,
    "name": "Little wave",
    "kind": "clip",
    "target": "make_video",
    "applies": ["make_video", "rerun_clip"],
    "values": {
        "preset": "gesture",
        "duration_seconds": 49 / 16,
        "motion": "she waves at the camera",
    },
    "settings_version": 1,
    "updated_at": "2026-11-29T09:00:00+00:00",
    "source": "phone",
}


def publish_recipes(gateway, recipes: list[dict[str, Any]]) -> None:
    body = {"recipes": recipes}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    response = gateway.sync.put(
        "/sync/v1/catalog-sections/recipes",
        json={
            "schema_version": SCHEMA_VERSION,
            "type": "catalog_section",
            "name": "recipes",
            "revision": hashlib.sha256(canonical.encode()).hexdigest(),
            "published_at": gateway.clock.stamp(),
            "truncated": False,
            "body": body,
        },
    )
    assert response.status_code == 200, response.text


def controls(gateway, step: str) -> list[dict[str, Any]]:
    return [
        record
        for record in gateway.outbox()
        if record["kind"] == "control_request"
        and record["control_request"]["params"]["step"] == step
    ]


def control(phone, gateway, step: str) -> dict[str, Any]:
    [record] = wait_for(lambda: controls(gateway, step), what=f"a recipe {step}", page=phone)
    return record


def recipe_summary(gateway, control_name: str, title: str, *lines: str) -> dict[str, Any]:
    return {
        "expires_at": gateway.clock.stamp(minutes=30),
        "action": control_name,
        "revision": REVISION,
        "title": title,
        "lines": list(lines),
        "job_count": 0,
        "queue_position": "none",
        "warnings": [],
    }


def open_fix_face(phone, gateway) -> None:
    open_action(phone, "Fix face")
    first = unanswered(gateway, "prepare")
    gateway.acknowledge(
        first["record_id"],
        receipt={"action_summary": summary(gateway, "a" * 64), "settings": FIX_FACE},
    )
    phone.locator(".sheet details.adjust summary").click()


def recipes_kept(phone) -> None:
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.section.recipes') !== null"),
        what="the recipes on the phone",
        page=phone,
    )


def test_a_form_is_saved_as_a_recipe_after_the_pcs_summary(phone, gateway) -> None:
    item = gateway.publish("one")
    pair(phone, gateway, scopes=("review", "queue"))
    phone.get_by_role("button", name="Review all (1)").click()
    ready(phone)
    open_fix_face(phone, gateway)

    phone.get_by_label("Denoise", exact=True).fill("0.45")
    # No recipe yet: only Save as recipe.
    expect(
        phone.locator(".sheet").get_by_role("button", name="Recipes", exact=False)
    ).to_have_count(0)
    phone.get_by_role("button", name="Save as recipe").click()
    tool = phone.locator(".recipe-save")
    expect(tool).to_contain_text("For Fix face · juggernaut")
    expect(tool).to_contain_text("Saves: Denoise 0.45")
    tool.get_by_role("button", name="Check on the PC").click()
    expect(tool.get_by_text("Give it a name (no / or \\).")).to_be_visible()
    tool.get_by_label("Recipe name").fill("  Soft   face ")
    tool.get_by_role("button", name="Check on the PC").click()

    prepared = control(phone, gateway, "prepare")
    assert prepared["control_request"] == {
        "control": "recipe_save",
        "target": {"recipe": None},
        "params": {
            "step": "prepare",
            "name": "Soft face",
            "for": "fix_face",
            "values": {"ad_denoise": 0.45},
            "settings_version": 1,
            "item": item,
        },
    }
    lines = ("Saves “Soft face” for Fix face · juggernaut.safetensors.", "Saves: Denoise 0.45.")
    gateway.acknowledge(
        prepared["record_id"],
        receipt={"action_summary": recipe_summary(gateway, "recipe_save", "Save recipe", *lines)},
    )
    expect(tool.get_by_text(lines[0])).to_be_visible()
    expect(tool.get_by_text("job", exact=False)).to_have_count(0)  # it queues nothing

    tool.get_by_role("button", name="Save", exact=True).click()
    confirmed = control(phone, gateway, "confirm")
    assert confirmed["control_request"]["params"] == {
        "step": "confirm",
        "prepared_record": prepared["record_id"],
        "summary_revision": REVISION,
    }
    publish_recipes(gateway, [SOFT])
    result = {"recipe_save": {"recipe": {"id": SOFT["id"], "revision": 1}, "name": "Soft face"}}
    gateway.acknowledge(
        confirmed["record_id"],
        receipt={
            "result": result,
            "action_summary": recipe_summary(gateway, "recipe_save", "Save recipe", *lines),
        },
    )
    expect(tool.get_by_text("Saved “Soft face”. It is under More › Recipes.")).to_be_visible()
    recipes_kept(phone)
    # The rework itself was not sent anywhere by saving.
    assert [
        r
        for r in gateway.outbox()
        if r["kind"] == "action_request" and r["action_request"]["params"]["step"] == "confirm"
    ] == []


def test_a_recipe_fills_another_pictures_form_and_is_named_in_the_request(phone, gateway) -> None:
    gateway.publish("two")
    publish_recipes(gateway, [SOFT, OTHER_MODEL, DESK])
    pair(phone, gateway, scopes=("review", "queue"))
    recipes_kept(phone)
    phone.get_by_role("button", name="Review all (1)").click()
    ready(phone)
    open_fix_face(phone, gateway)

    # Only this form's recipes of this picture's model.
    opener = phone.get_by_role("button", name="Recipes (1) ▾")
    opener.click()
    picks = phone.locator(".recipe-pick")
    expect(picks).to_have_count(1)
    expect(picks.first).to_contain_text("Soft face")
    expect(picks.first).to_contain_text("Denoise 0.45")
    picks.first.click()

    expect(phone.get_by_label("Denoise", exact=True)).to_have_value("0.45")
    expect(phone.locator(".sheet .setting-from")).to_have_text("from recipe")
    expect(phone.locator(".recipe-note")).to_contain_text("Filled from “Soft face”")

    phone.get_by_role("button", name="Check the changes").click()
    asked = wait_for(
        lambda: unanswered_with_settings(gateway), what="the rework with the recipe", page=phone
    )
    assert asked["action_request"]["params"]["settings"] == {"ad_denoise": 0.45}
    assert asked["action_request"]["params"]["recipe"] == {"id": SOFT["id"], "revision": 1}


def unanswered_with_settings(gateway) -> dict[str, Any] | None:
    found = [
        r
        for r in gateway.outbox()
        if r["kind"] == "action_request" and "settings" in r["action_request"]["params"]
    ]
    return found[0] if found else None


def test_more_lists_renames_and_deletes_recipes(phone, gateway) -> None:
    publish_recipes(gateway, [SOFT, DESK, WAVE])
    pair(phone, gateway, scopes=("review", "queue"))
    recipes_kept(phone)

    phone.locator("#tabs a", has_text="More").click()
    phone.get_by_role("button", name="Recipes (3)").click()
    expect(phone.locator("#title")).to_have_text("Recipes")
    expect(phone.get_by_role("heading", name="Pictures")).to_be_visible()
    expect(phone.get_by_role("heading", name="Clips")).to_be_visible()
    expect(phone.locator(".recipe-row", has_text="Desk portrait")).to_contain_text("from the PC")
    phone.locator(".recipe-row", has_text="Little wave").click()

    expect(phone.locator("#title")).to_have_text("Little wave")
    expect(phone.get_by_text("Fills: Make a clip, Again with changes.")).to_be_visible()
    phone.get_by_role("button", name="Rename").click()
    phone.get_by_label("New name").fill("Big wave")
    phone.get_by_role("button", name="Check on the PC").click()
    renamed = control(phone, gateway, "prepare")
    assert renamed["control_request"] == {
        "control": "recipe_save",
        "target": {"recipe": WAVE["id"]},
        "params": {"step": "prepare", "name": "Big wave", "for": "make_video", "values": {}},
    }
    gateway.acknowledge(
        renamed["record_id"],
        receipt={
            "action_summary": recipe_summary(
                gateway, "recipe_save", "Update recipe", "Renames “Little wave” to “Big wave”."
            )
        },
    )
    expect(phone.get_by_text("Renames “Little wave” to “Big wave”.")).to_be_visible()
    phone.get_by_role("button", name="Rename", exact=True).last.click()
    confirmed = control(phone, gateway, "confirm")
    publish_recipes(gateway, [SOFT, DESK, {**WAVE, "revision": 3, "name": "Big wave"}])
    gateway.acknowledge(
        confirmed["record_id"],
        receipt={
            "result": {
                "recipe_save": {"recipe": {"id": WAVE["id"], "revision": 3}, "name": "Big wave"}
            },
            "action_summary": recipe_summary(gateway, "recipe_save", "Update recipe", "Renames."),
        },
    )
    expect(phone.locator("#title")).to_have_text("Big wave")
    expect(phone.get_by_text("Revision 3", exact=False)).to_be_visible()

    phone.get_by_role("button", name="Delete").click()
    deleting = control(phone, gateway, "prepare")
    assert deleting["control_request"]["control"] == "recipe_delete"
    assert deleting["control_request"]["target"] == {"recipe": WAVE["id"]}
    gateway.acknowledge(
        deleting["record_id"],
        receipt={
            "action_summary": recipe_summary(
                gateway, "recipe_delete", "Delete recipe", "Deletes the recipe “Big wave”."
            )
        },
    )
    expect(phone.get_by_text("Deletes the recipe “Big wave”.")).to_be_visible()
    phone.get_by_role("button", name="Delete", exact=True).last.click()
    confirmed = control(phone, gateway, "confirm")
    publish_recipes(gateway, [SOFT, DESK])
    gateway.acknowledge(
        confirmed["record_id"],
        receipt={
            "result": {
                "recipe_delete": {"recipe": {"id": WAVE["id"], "revision": 3}, "deleted": True}
            },
            "action_summary": recipe_summary(gateway, "recipe_delete", "Delete recipe", "Deletes."),
        },
    )
    expect(phone.locator("#title")).to_have_text("Recipes")
    expect(phone.locator(".recipe-row")).to_have_count(2)


def test_a_clip_sheet_is_filled_from_a_clip_recipe_at_phone_width(phone, gateway) -> None:
    phone.set_viewport_size(viewport(PHONE))
    gateway.publish("one")
    publish_engines(gateway)
    publish_recipes(gateway, [WAVE, SOFT])
    pair(phone, gateway, scopes=("review", "queue"))
    recipes_kept(phone)
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.section.engines') !== null"),
        what="the engines list on the phone",
        page=phone,
    )

    phone.get_by_role("link", name="Create").click()
    phone.get_by_role("button", name="Clip lab").click()
    phone.get_by_role("button", name="Make a clip from picture 1").click()
    expect(phone.get_by_role("heading", name="Make a clip")).to_be_visible()

    phone.get_by_role("button", name="Recipes (1) ▾").click()
    phone.locator(".recipe-pick", has_text="Little wave").click()
    expect(phone.get_by_label("Motion preset")).to_have_value("gesture")
    expect(phone.get_by_label("Motion words")).to_have_value("she waves at the camera")
    expect(phone.get_by_role("button", name="3.1 s", exact=True)).to_have_attribute(
        "aria-pressed", "true"
    )

    # The tools fit the phone: nothing is wider than the screen.
    widths = phone.evaluate(
        "[document.documentElement.scrollWidth, ...[...document.querySelectorAll('.recipe-tools button')]"
        ".map((b) => b.getBoundingClientRect().right)]"
    )
    assert widths[0] <= PHONE[0] and all(right <= PHONE[0] for right in widths[1:]), widths

    phone.get_by_role("button", name="Ask the PC", exact=True).click()
    asked = wait_for(
        lambda: [r for r in gateway.outbox() if r["kind"] == "action_request"],
        what="the clip",
        page=phone,
    )[-1]
    params = asked["action_request"]["params"]
    assert params["settings"] == {
        "duration_seconds": 49 / 16,
        "preset": "gesture",
        "motion": "she waves at the camera",
    }
    assert params["recipe"] == {"id": WAVE["id"], "revision": 2}
    assert FULL not in json.dumps(params)  # the recommended engine is the PC's default, not sent


def test_a_recipe_without_smoothing_leaves_the_smooth_toggle_alone(phone, gateway) -> None:
    # RECIPES-3 G8: applying a recipe that does not name smoothing never turns it back on.
    gateway.publish("one")
    publish_engines(gateway)
    publish_recipes(gateway, [WAVE, SOFT])
    pair(phone, gateway, scopes=("review", "queue"))
    recipes_kept(phone)
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.section.engines') !== null"),
        what="the engines list on the phone",
        page=phone,
    )

    phone.get_by_role("link", name="Create").click()
    phone.get_by_role("button", name="Clip lab").click()
    phone.get_by_role("button", name="Make a clip from picture 1").click()
    smooth = phone.get_by_label("Smooth playback")
    smooth.uncheck()

    phone.get_by_role("button", name="Recipes (1) ▾").click()
    phone.locator(".recipe-pick", has_text="Little wave").click()
    expect(phone.get_by_label("Motion preset")).to_have_value("gesture")
    expect(smooth).not_to_be_checked()

    phone.get_by_role("button", name="Ask the PC", exact=True).click()
    asked = wait_for(
        lambda: [r for r in gateway.outbox() if r["kind"] == "action_request"],
        what="the clip",
        page=phone,
    )[-1]
    assert asked["action_request"]["params"]["settings"]["smooth"] is False


def test_a_review_only_phone_has_no_recipes(phone, gateway) -> None:
    publish_recipes(gateway, [SOFT])
    pair(phone, gateway)
    phone.locator("#tabs a", has_text="More").click()
    expect(phone.get_by_role("button", name="Recipes", exact=False)).to_have_count(0)


def test_a_recipe_fills_the_waiting_sheet_while_the_pc_is_away(phone, gateway) -> None:
    gateway.publish("one")
    publish_catalog(gateway)
    publish_recipes(gateway, [SOFT])
    pair(phone, gateway, scopes=("review", "queue"))
    recipes_kept(phone)
    phone.get_by_role("button", name="Review all (1)").click()
    ready(phone)
    wait_for(
        lambda: phone.evaluate("Boolean(localStorage.getItem('rg.catalog'))"),
        what="the catalog on the phone",
    )
    gateway.stop()

    open_action(phone, "Fix face")
    phone.locator(".sheet details.adjust summary").click()
    phone.get_by_role("button", name="Recipes (1) ▾").click()
    phone.locator(".recipe-pick", has_text="Soft face").click()
    expect(phone.get_by_label("Denoise", exact=True)).to_have_value("0.45")
    phone.get_by_role("button", name="Queue when the PC is back").click()
    expect(phone.locator('[data-hook="core.status-chip"]')).to_have_text(
        "Saved on this phone (1)"
    )  # review moves on, so its toast is replaced

    gateway.start()
    phone.evaluate("window.dispatchEvent(new Event('online'))")
    [queued] = wait_for(
        lambda: [r for r in gateway.outbox() if r["kind"] == "action_request"],
        what="the waiting request",
        timeout=40,
        page=phone,
    )
    assert queued["action_request"]["params"] == {
        "step": "queue",
        "settings": {"ad_denoise": 0.45},
        "recipe": {"id": SOFT["id"], "revision": 1},
    }
