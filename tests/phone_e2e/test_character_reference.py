"""CTW-2 in a real browser: step 2 of the walkthrough, the character and its reference pictures.

- from an older PC the step says what to do on the PC, and nothing is offered;
- a character is started; a picture shows its ticks and warnings, is chosen, sent from the phone or taken off, each after
  a check; a refusal is shown in the PC's words.

CI-only (the browser is not installed locally).
"""

from __future__ import annotations

from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.characters_fixture import coached_body, reference_body
from tests.phone_e2e.harness import hook, wait_for
from tests.phone_e2e.test_characters import controls, open_more, publish_characters

NAME = "character_reference"


def open_reference(phone, gateway, *digests: str) -> None:
    publish_characters(gateway, reference_body(*digests), NAME)
    open_more(phone, gateway, body=coached_body())
    wait_for(
        lambda: phone.evaluate(f"Boolean(localStorage.getItem('rg.section.{NAME}'))"),
        what="the reference pictures on the phone",
        page=phone,
    )
    hook(phone, "characters.row").click()


def asked(gateway) -> dict[str, Any]:
    (record,) = wait_for(lambda: controls(gateway, "prepare", NAME), what="the check")
    assert record["control_request"]["target"] == {}
    return record


def test_an_older_pc_says_what_to_do_there(phone, gateway) -> None:
    open_more(phone, gateway, body=coached_body())
    hook(phone, "characters.row").click()
    expect(hook(phone, "characters.new")).to_have_count(0)
    hook(phone, "characters.open.char-b").click()

    expect(hook(phone, "characters.next")).to_contain_text("Do this on the PC")
    expect(hook(phone, "characters.reference.choose")).to_have_count(0)
    expect(hook(phone, "characters.reference.form")).to_have_count(0)


def test_the_pictures_show_their_checks_and_one_is_taken_off(phone, gateway) -> None:
    first, second = "a" * 64, "b" * 64
    open_reference(phone, gateway, first, second)
    hook(phone, "characters.open.char-b").click()

    expect(hook(phone, "characters.next")).not_to_contain_text("Do this on the PC")
    expect(hook(phone, "characters.reference.picture.1")).to_contain_text("✓")
    expect(hook(phone, "characters.reference.picture.1")).not_to_contain_text("!")
    expect(hook(phone, "characters.reference.picture.2")).to_contain_text("! 300 pixels")
    expect(hook(phone, "characters.reference.not_checked")).to_be_visible()
    hook(phone, "characters.reference.remove.2").click()

    record = asked(gateway)
    assert record["control_request"]["params"] == {
        "step": "prepare",
        "act": "remove",
        "character": "char-b",
        "revision": 3,
        "reference": second,
    }
    why = "This picture is already taken off."
    gateway.acknowledge(
        record["record_id"],
        "refused",
        reason_code="action_unavailable",
        receipt={"detail": "no_change", "result": {NAME: {"why": why}}},
    )
    expect(hook(phone, "characters.refused")).to_contain_text(why)


def test_pictures_are_chosen_and_asked_for_by_id_and_digest(phone, gateway) -> None:
    item = gateway.publish("two", colour=1)
    open_reference(phone, gateway)
    hook(phone, "characters.open.char-b").click()
    hook(phone, "characters.reference.choose").click()
    tiles = hook(phone, "characters.reference.pick")
    expect(tiles).to_have_count(2)
    expect(tiles.first).to_be_hidden()  # nothing is kept yet
    expect(hook(phone, "characters.reference.add")).to_be_disabled()
    hook(phone, "characters.reference.only_kept").uncheck()
    tiles.nth(0).click()
    tiles.nth(1).click()
    hook(phone, "characters.reference.add").click()

    params = asked(gateway)["control_request"]["params"]
    assert (params["act"], params["character"], params["revision"]) == ("add", "char-b", 3)
    assert len(params["pictures"]) == 2 and item in params["pictures"]


def test_a_character_is_started_on_the_phone(phone, gateway) -> None:
    open_reference(phone, gateway)
    hook(phone, "characters.new").click()
    expect(hook(phone, "flow.check")).to_be_disabled()
    hook(phone, "characters.reference.name").fill("Character C")
    hook(phone, "characters.reference.trigger").fill("chr_c")
    hook(phone, "characters.reference.class_word").select_option("man")
    hook(phone, "characters.reference.confirmed_adult").check()
    hook(phone, "characters.reference.confirmed_ai_generated").check()
    hook(phone, "flow.check").click()

    record = asked(gateway)
    assert record["control_request"]["params"] == {
        "step": "prepare",
        "act": "create",
        "name": "Character C",
        "trigger": "chr_c",
        "class_word": "man",
        "build_phrase": "",
        "confirmed_adult": True,
        "confirmed_ai_generated": True,
    }
    gateway.acknowledge(
        record["record_id"],
        "refused",
        reason_code="action_unavailable",
        receipt={"detail": "setting_invalid", "result": {NAME: {"why": "The name is taken."}}},
    )
    expect(hook(phone, "characters.refused")).to_contain_text("The name is taken.")
    expect(hook(phone, "characters.reference.name")).to_have_value("Character C")
    expect(hook(phone, "characters.reference.confirmed_adult")).to_be_checked()


def test_the_details_are_saved_and_make_one_opens_the_packs(phone, gateway) -> None:
    open_reference(phone, gateway)
    hook(phone, "characters.open.char-b").click()
    expect(hook(phone, "flow.check")).to_be_disabled()  # nothing changed yet
    hook(phone, "characters.reference.confirmed_ai_generated").check()
    expect(hook(phone, "flow.check")).to_be_enabled()
    hook(phone, "characters.reference.make").click()
    assert phone.evaluate("location.hash") == "#/create/packs"
