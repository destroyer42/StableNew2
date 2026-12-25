"""HELP-WIKI HW-5 in a real browser: the info button on the forms of clips, follow, create and recipes.

Only the video pages exist, so the other pages are stood in by a help/index.js of the test's own: a page added later has
to show its button with no other code change. With the real pages a form has no button for an id without a page, and a
phone whose help holds nothing (an older PC app) has none at all.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e import test_pack_units as units
from tests.phone_e2e import test_pack_variations as variations
from tests.phone_e2e.harness import hook
from tests.phone_e2e.sizes import SMALL, viewport
from tests.phone_e2e.test_engine_info import open_make_a_clip
from tests.phone_e2e.test_follow import open_follow_from_a_movement
from tests.phone_e2e.test_recipe_editor import SEA, names, publish_editor, recipes_screen
from tests.phone_e2e.test_run_pack import RUN_SET, put_section

FORM = """() => [...document.querySelectorAll('input, select, textarea')]
  .map((one) => [one.getAttribute('aria-label'), one.type === 'checkbox' ? one.checked : one.value])"""


def page(help_id: str, keys: tuple[str, ...] = ()) -> dict[str, Any]:
    return {
        "id": help_id,
        "name": f"Page {help_id}",
        "lines": ["What it does."],
        **({"keys": list(keys)} if keys else {}),
        "settings": [],
        "blocks": [],
        "measured": [],
        "where": "Here.",
        "related": [],
        "links": [],
        "checked": "2026-12-23",
    }


def help_is(phone, *pages: dict[str, Any]) -> None:
    body = json.dumps({one["id"]: one for one in pages})
    phone.route(
        "**/help/index.js",
        lambda route: route.fulfill(
            content_type="text/javascript", body=f"export const HELP = {body};"
        ),
    )


def about(phone, help_id: str):
    return phone.locator(f"[data-hook='core.help-info'][data-help='{help_id}']")


def fits(phone) -> bool:
    return phone.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def open_and_close(phone, help_id: str) -> None:
    """The button opens its page over the form, and closing it leaves every field as it was."""

    before = phone.evaluate(FORM)
    about(phone, help_id).click()
    panel = phone.locator("#help-info")
    expect(panel.locator("#help-title")).to_have_text(f"Page {help_id}")
    hook(panel, "core.help-close").click()
    expect(panel).to_have_count(0)
    assert phone.evaluate(FORM) == before


def test_make_a_clip_has_a_button_for_each_page_and_none_for_a_hidden_field(phone, gateway) -> None:
    phone.set_viewport_size(viewport(SMALL))
    wanted = ("video.workflow", "video.workflow.frame_count", "video.motion_preset", "video.vary")
    help_is(phone, *map(page, (*wanted, "video.workflow.end_anchor")))
    open_make_a_clip(phone, gateway, info=False)
    phone.locator("#sheet textarea").first.fill("a quiet street")

    for help_id in wanted[:3]:
        open_and_close(phone, help_id)
    hook(phone, "clips.variants").click()
    open_and_close(phone, "video.vary")
    # The end picture is offered by another engine only: its button is away with it.
    expect(about(phone, "video.workflow.end_anchor")).to_be_hidden()
    assert fits(phone)


def test_follow_a_movement_has_buttons_beside_its_choices(phone, gateway) -> None:
    phone.set_viewport_size(viewport(SMALL))
    help_is(phone, page("motion.align"), page("motion.length"))
    open_follow_from_a_movement(phone, gateway)

    for help_id in ("motion.align", "motion.length"):
        open_and_close(phone, help_id)
    expect(about(phone, "motion.frame")).to_have_count(0)
    assert fits(phone)


def test_a_pack_row_has_a_button_for_its_variations(phone, gateway) -> None:
    gateway.publish("one")
    variations.publish_slot_pack(gateway)
    help_is(phone, page("prompts.pack.variations"))
    variations.edit_row_one(phone, gateway)
    phone.set_viewport_size(viewport(SMALL))

    open_and_close(phone, "prompts.pack.variations")
    assert fits(phone)


def test_the_run_settings_find_their_pages_among_those_for_pictures(phone, gateway) -> None:
    gateway.publish("one")
    units.publish(gateway)
    help_is(phone, page("image.cfg", ("cfg_scale",)), page("video.cfg", ("cfg_scale",)))
    units.open_row(phone, gateway, 2)

    expect(about(phone, "image.cfg")).to_have_count(1)
    expect(about(phone, "video.cfg")).to_have_count(0)


@pytest.mark.parametrize("pages", [(), None], ids=["no help data", "the pages of today"])
def test_no_button_where_there_is_no_page(phone, gateway, pages) -> None:
    gateway.publish("one")
    units.publish(gateway)
    # The run's own "upscale" shares its key with the clip upscale page and must not lead to it.
    upscale = {"key": "upscale", "label": "Upscale", "kind": "toggle"}
    put_section(gateway, "settings", {"sets": [{**RUN_SET, "settings": [upscale]}]})
    if pages is not None:
        help_is(phone, *pages)
    units.open_row(phone, gateway, 2)

    expect(phone.locator("[data-hook='core.setting.upscale']")).to_have_count(1)
    # The box of LoRA labels has a page of its own, so its button is not one of these.
    others = "[data-hook='core.help-info']:not([data-help='image.lora_labels'])"
    expect(phone.locator(others)).to_have_count(0)


def test_a_recipe_editor_has_buttons_and_keeps_what_was_typed(phone, gateway) -> None:
    help_is(
        phone,
        page("prompts.recipe.revision"),
        page("video.workflow.negative", ("negative",)),
    )
    phone.set_viewport_size(viewport(SMALL))
    publish_editor(gateway, [SEA])
    recipes_screen(phone, gateway, 1)
    names(phone).first.click()
    phone.locator("[aria-label='Motion words']").fill("bows")

    for help_id in ("video.workflow.negative", "prompts.recipe.revision"):
        open_and_close(phone, help_id)
    assert fits(phone)
