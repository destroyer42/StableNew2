"""A Delete's reason typed in the chip row or on a selection's sheet (owner, 2026-12-11: "a free text option in addition"
to the one-tap reasons), in a real browser. Every outcome is asserted on the records the PC would list."""

from __future__ import annotations

from playwright.sync_api import expect

from tests.phone_e2e.harness import RUN, decisions, ready, release_held, swipe, wait_for
from tests.phone_e2e.test_review_lanes_triage import (
    chip,
    long_press,
    review_all,
    sent,
    start,
    unsent,
)

NOTE = "Why it was deleted, in your words"


def deleted(revision: str, reasons: list[str], note: str) -> dict:
    return {
        "verdict": "delete",
        "favorite": False,
        "tags": [],
        "reasons": reasons,
        "note": note,
        "lists_revision": revision,
    }


def test_typing_alone_is_a_reason_and_enter_closes_the_keyboard(phone, gateway) -> None:
    revision = start(phone, gateway)
    review_all(phone, 2)
    swipe(phone, -220, 0)
    note = phone.get_by_label(NOTE)
    expect(chip(phone, "Other…")).to_have_count(0)  # the text stands in for it
    note.click()
    note.press_sequentially("melted ear")
    expect(note).to_be_focused()  # no letter closed the keyboard
    note.press("Enter")
    expect(note).not_to_be_focused()
    expect(note).to_have_value("melted ear")
    phone.wait_for_timeout(300)
    assert decisions(gateway.outbox()) == [], "still held for Undo"

    release_held(phone)
    assert sent(gateway)["lib-n0______"]["decision"] == deleted(revision, ["other"], "melted ear")


def test_a_chip_tapped_while_typing_counts_and_keeps_the_text(phone, gateway) -> None:
    revision = start(phone, gateway)
    review_all(phone, 2)
    swipe(phone, -220, 0)
    note = phone.get_by_label(NOTE)
    note.click()
    note.press_sequentially("soft")
    chip(phone, "Face").click()  # one tap, with the keyboard still open
    expect(chip(phone, "Face")).to_have_attribute("aria-pressed", "true")
    expect(note).to_have_value("soft")

    release_held(phone)
    assert sent(gateway)["lib-n0______"]["decision"] == deleted(revision, ["face", "other"], "soft")


def test_leaving_the_text_does_not_move_the_chip_being_tapped(phone, gateway) -> None:
    start(phone, gateway)
    review_all(phone, 2)
    swipe(phone, -220, 0)
    note = phone.get_by_label(NOTE)
    for typed in ("", "soft"):  # a tap that moves its own chip away is lost
        note.fill(typed)
        expect(note).to_be_focused()
        before = chip(phone, "Face").bounding_box()
        note.blur()
        assert chip(phone, "Face").bounding_box() == before


def test_the_row_stays_at_the_reason_just_tapped(phone, gateway) -> None:
    start(phone, gateway)
    review_all(phone, 2)
    swipe(phone, -220, 0)
    phone.get_by_label(NOTE).fill("soft")  # the text takes room: the last reasons are further along
    expect(chip(phone, "Artifacts")).not_to_be_in_viewport(ratio=0.5)
    chip(phone, "Artifacts").click()
    expect(chip(phone, "Artifacts")).to_have_attribute("aria-pressed", "true")
    # Not 1: the browser scrolls by whole pixels, so part of one may be cut off.
    expect(chip(phone, "Artifacts")).to_be_in_viewport(ratio=0.95)

    chip(phone, "Hands").click()  # a new rescue is at the front, where it is seen
    expect(phone.locator(".chipline .rescue")).to_be_in_viewport(ratio=0.95)


def test_text_taken_out_again_leaves_a_plain_delete(phone, gateway) -> None:
    start(phone, gateway)
    review_all(phone, 2)
    swipe(phone, -220, 0)
    phone.get_by_label(NOTE).fill("soft")
    phone.get_by_label(NOTE).fill("")
    release_held(phone)

    plain = {"verdict": "delete", "favorite": False, "tags": []}
    assert sent(gateway)["lib-n0______"]["decision"] == plain


def test_text_typed_after_the_hold_is_not_lost_by_the_next_swipe(phone, gateway) -> None:
    revision = start(phone, gateway)
    review_all(phone, 2)
    swipe(phone, -220, 0)
    release_held(phone)
    wait_for(lambda: not unsent(phone), what="the delete sent", page=phone)

    note = phone.get_by_label(NOTE)
    note.click()
    note.press_sequentially("too dark")
    expect(note).to_be_focused()
    expect(phone.locator("#undo")).to_be_visible()  # a new decision, held for Undo again
    ready(phone)
    swipe(phone, 220, 0)  # a swipe takes no focus from the text: nothing says it is finished
    expect(phone.locator(".chiprow-title")).to_have_text("Kept → Gallery (default)")
    release_held(phone)
    wait_for(lambda: not unsent(phone), what="both sent", page=phone)  # read as the PC only then

    records = sent(gateway, 2)
    assert records["lib-n0______"]["decision"] == deleted(revision, ["other"], "too dark")
    assert records["lib-n1______"]["decision"]["verdict"] == "keep"


def test_a_selection_is_deleted_with_a_typed_reason(phone, gateway) -> None:
    revision = start(phone, gateway, count=3)
    phone.goto(f"/#/run/{RUN}")
    tiles = phone.locator(".grid .tile")
    expect(tiles).to_have_count(3)
    long_press(phone, tiles.nth(0))
    tiles.nth(1).click()
    phone.get_by_role("button", name="Delete ▾").click()
    phone.get_by_label(NOTE).fill("same pose again")
    phone.locator(".sheet").get_by_role("button", name="Artifacts").click()
    expect(phone.get_by_label(NOTE)).to_have_value("same pose again")
    phone.get_by_role("button", name="Apply to 2").click()
    release_held(phone)

    records = sent(gateway, 2)
    wanted = deleted(revision, ["artifacts", "other"], "same pose again")
    assert [record["decision"] for record in records.values()] == [wanted, wanted]
