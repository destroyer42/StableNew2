"""CTW-3 in a real browser: step 3 of the walkthrough, the angle pictures.

- from an older PC the step says what to do on the PC, and nothing is offered;
- a button is sent exactly as it was shown, and a refusal is shown in the PC's words;
- the other buttons open the sitting and the reference step.

CI-only (the browser is not installed locally).
"""

from __future__ import annotations

from playwright.sync_api import expect

from tests.phone_e2e.characters_fixture import angled_body, angles_body
from tests.phone_e2e.harness import hook, wait_for
from tests.phone_e2e.test_characters import controls, open_more, publish_characters

NAME = "character_angles"


def open_angles(phone, gateway, character: str) -> None:
    publish_characters(gateway, angles_body(), NAME)
    open_more(phone, gateway, body=angled_body())
    wait_for(
        lambda: phone.evaluate(f"Boolean(localStorage.getItem('rg.section.{NAME}'))"),
        what="the angle pictures on the phone",
        page=phone,
    )
    hook(phone, "characters.row").click()
    hook(phone, f"characters.open.{character}").click()


def test_an_older_pc_says_what_to_do_there(phone, gateway) -> None:
    open_more(phone, gateway, body=angled_body())
    hook(phone, "characters.row").click()
    hook(phone, "characters.open.char-b").click()

    expect(hook(phone, "characters.next")).to_contain_text("Do this on the PC")
    expect(hook(phone, "characters.angles.table")).to_have_count(0)


def test_more_of_one_angle_is_asked_for_as_shown(phone, gateway) -> None:
    open_angles(phone, gateway, "char-b")
    expect(hook(phone, "characters.next")).not_to_contain_text("Do this on the PC")
    expect(hook(phone, "characters.angles.table")).to_contain_text("Side left")
    hook(phone, "characters.angles.more.side_left").click()

    (record,) = wait_for(lambda: controls(gateway, "prepare", NAME), what="the check")
    assert record["control_request"]["target"] == {}
    assert record["control_request"]["params"] == {
        "step": "prepare",
        "character": "char-b",
        "act": "more",
        "run": "run-0001",
        "rows": [f"side_left-{number}" for number in range(3, 7)],
        "angle": "side_left",
        "editor": "",
    }
    why = "The pictures have changed since this was shown."
    gateway.acknowledge(
        record["record_id"],
        "refused",
        reason_code="action_unavailable",
        receipt={"detail": "settings_stale", "result": {NAME: {"why": why}}},
    )
    expect(hook(phone, "characters.refused")).to_contain_text(why)


def test_the_step_is_opened_from_another_step_and_leads_to_the_reference(phone, gateway) -> None:
    open_angles(phone, gateway, "char-b")
    hook(phone, "characters.bar.type").click()
    hook(phone, "characters.angles.open").click()
    hook(phone, "characters.angles.reference").click()
    expect(hook(phone, "characters.step.title")).to_contain_text("2.")


def test_rate_opens_the_sitting_of_the_angles(phone, gateway) -> None:
    open_angles(phone, gateway, "char-a")
    hook(phone, "characters.rate").click()
    assert phone.evaluate("location.hash") == "#/rate/character-angles-1"


def test_the_step_has_its_own_rate_button(phone, gateway) -> None:
    open_angles(phone, gateway, "char-a")
    hook(phone, "characters.angles.rate").click()
    assert phone.evaluate("location.hash") == "#/rate/character-angles-1"
