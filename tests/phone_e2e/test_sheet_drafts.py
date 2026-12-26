"""Words typed into a sheet and not sent are still there after the page is loaded again (core/drafts.js), with the line
that says so and a way to start over. A real browser reload, at the sizes in ``sizes.py``."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import RUN, hook, open_action, ready
from tests.phone_e2e.sizes import PHONE, SIZES, viewport
from tests.phone_e2e.test_batch_clips import select
from tests.phone_e2e.test_batch_tweak import start as start_batch
from tests.phone_e2e.test_clip_helpers import make_sheet
from tests.phone_e2e.test_form_drafts import PROMPT
from tests.phone_e2e.test_prompt_edit import POSITIVE, open_review, prepared, unanswered
from tests.phone_e2e.test_rendition_cache import revoke
from tests.phone_e2e.test_review_lanes_triage import start as start_triage
from tests.phone_e2e.test_say import in_sheet, picture

TYPED = "a blue heron at dawn"


def reload(phone) -> None:
    phone.reload()
    expect(phone.locator("#sheet")).to_have_count(0)


def kept(phone, box) -> None:
    """The words are back, the sheet says so, and nothing runs off the screen."""

    expect(box).to_have_value(TYPED)
    expect(hook(phone, "core.draft-back")).to_be_visible()
    assert phone.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def forgotten(phone, box, was: str = "") -> None:
    hook(phone, "core.draft-reset").click()
    expect(box).to_have_value(was)
    expect(hook(phone, "core.draft-back")).to_have_count(0)


@pytest.mark.parametrize("size", SIZES)
def test_a_typed_prompt_is_there_after_a_reload(phone, gateway, size) -> None:
    open_review(phone, gateway)
    phone.set_viewport_size(viewport(size))
    open_action(phone, "Edit prompt")
    prepared(gateway, unanswered(gateway, "prepare"))
    expect(phone.locator(PROMPT)).to_have_value(POSITIVE)
    phone.locator(PROMPT).fill(TYPED)

    reload(phone)
    ready(phone)
    open_action(phone, "Edit prompt")
    prepared(gateway, unanswered(gateway, "prepare"))
    kept(phone, phone.locator(PROMPT))
    forgotten(phone, phone.locator(PROMPT), POSITIVE)


def test_words_for_several_pictures_are_there_after_a_reload(phone, gateway) -> None:
    tiles = start_batch(phone, gateway)
    phone.set_viewport_size(viewport(PHONE))
    box = phone.locator("[data-edit=add]")

    def open_words(tiles) -> None:
        select(phone, tiles, 2)
        hook(phone, "core.do").click()
        phone.locator(".do-entry", has_text="Add words").click()

    open_words(tiles)
    box.fill(TYPED)
    reload(phone)
    expect(tiles).to_have_count(3)
    open_words(tiles)
    kept(phone, box)
    forgotten(phone, box)


def test_a_reason_for_deleting_several_is_there_after_a_reload(phone, gateway) -> None:
    start_triage(phone, gateway, count=3)
    phone.set_viewport_size(viewport(PHONE))
    phone.goto(f"/#/run/{RUN}")
    picture_tiles = phone.locator(".grid .tile")
    expect(picture_tiles).to_have_count(3)
    note = hook(phone, "chips.note")

    def open_delete() -> None:
        select(phone, picture_tiles, 2)
        phone.get_by_role("button", name="Delete ▾").click()

    open_delete()
    note.fill(TYPED)
    reload(phone)
    expect(picture_tiles).to_have_count(3)
    open_delete()
    kept(phone, note)
    forgotten(phone, note)


def test_a_sentence_for_the_pc_is_there_after_a_reload(phone, gateway) -> None:
    picture(phone, gateway)
    words = hook(phone, "say.words")

    def open_say() -> None:
        hook(phone, "triage.open-rework").click()
        in_sheet(phone).click()

    open_say()
    words.fill(TYPED)
    reload(phone)
    ready(phone)
    open_say()
    kept(phone, words)
    forgotten(phone, words)


def test_a_clip_forms_words_are_there_after_a_reload(phone, gateway) -> None:
    make_sheet(phone, gateway)
    box = phone.locator("#sheet textarea").first
    box.fill(TYPED)

    reload(phone)
    ready(phone)
    open_action(phone, "Make clip")
    kept(phone, phone.locator("#sheet textarea").first)
    hook(phone, "core.draft-reset").click()
    expect(hook(phone, "core.draft-back")).to_have_count(0)
    expect(phone.locator("#sheet textarea").first).to_have_value("")


def test_the_words_go_with_the_pairing(phone, gateway) -> None:
    make_sheet(phone, gateway)
    phone.locator("#sheet textarea").first.fill(TYPED)
    stored = "localStorage.getItem('rg.section.drafts')"
    assert TYPED in phone.evaluate(stored)
    revoke(gateway)
    phone.reload()
    expect(phone.locator("#title")).to_have_text("Pair this phone")
    assert phone.evaluate(stored) is None
