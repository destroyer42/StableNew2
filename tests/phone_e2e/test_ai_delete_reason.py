"""AI-REASON (SR200-8) in a real browser: after a Delete, the chip row offers what the AI saw as a one-tap reason. It is
offered only for a look that was visible at the Delete, it records the normal reason and nothing else, and it adds no
line. The PC's ``ai_looks`` section is played over the sync API."""

from __future__ import annotations

from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import (
    LOAD,
    RUN,
    decisions,
    hook,
    pair,
    ready,
    release_held,
    swipe,
    wait_for,
)
from tests.phone_e2e.sizes import PHONE, SIZES
from tests.phone_e2e.test_ai_look_chip import arrived, publish_looks, suggestion
from tests.phone_e2e.test_clip_review import open_clips
from tests.phone_e2e.test_clip_review import start as start_clips
from tests.phone_e2e.test_delete_note import NOTE, deleted
from tests.phone_e2e.test_review_lanes_triage import (
    LISTS,
    chip,
    long_press,
    publish_lists,
    reason,
    sent,
    unsent,
)
from tests.phone_e2e.test_stage_pairs import group_ready, publish_group
from tests.phone_e2e.test_triage_space import check_room

COMPOSITION = reason("composition", "Composition", 50)
REASONS = {**LISTS, "lane_hold": True, "reasons": [*LISTS["reasons"], COMPOSITION]}


def offers(phone):
    return phone.locator(".chiprow .ai-offer")


def offer(phone, label: str):
    return chip(phone, f"AI: {label}?")


def begin(phone, gateway, looks: list, *, lists=REASONS) -> tuple[list, str]:
    """``looks`` are each picture's findings as ``(category, region)`` tuples, or a whole entry, or None for no look."""

    items = [gateway.publish(f"n{index}", colour=index) for index in range(len(looks))]
    revision = publish_lists(gateway, lists)
    entries = []
    for item, look in zip(items, looks, strict=True):
        if isinstance(look, dict):
            entries.append({"sha256": item["sha256"], **look})
        elif look is not None:
            entries.append(suggestion(item, *look))
    publish_looks(gateway, *entries)
    pair(phone, gateway, scopes=("review", "queue"))
    arrived(phone, "ai_looks", "review_lists")
    phone.get_by_role("button", name=f"Review all ({len(items)})").click()
    ready(phone)
    return items, revision


def delete(phone) -> None:
    swipe(phone, -220, 0)
    expect(phone.locator(".chiprow-title")).to_have_text("Deleted")


def refresh_looks(phone) -> None:
    phone.evaluate(
        f"async () => {{ {LOAD} await (await load('catalog.js')).refreshSection('ai_looks', 0); }}"
    )


HANDS = [("Hands", "left")]


def test_one_tap_records_the_normal_reason_and_nothing_else(phone, gateway) -> None:
    items, revision = begin(phone, gateway, [HANDS, None])
    delete(phone)

    expect(offers(phone)).to_have_text(["AI: Hands?"])
    expect(offer(phone, "Hands")).to_have_attribute("aria-pressed", "false")
    expect(chip(phone, "Hands")).to_have_attribute("aria-pressed", "false")  # nothing preselected
    line = phone.locator(".chipline")
    order = line.evaluate(
        "n => [...n.querySelectorAll('.ai-offer, .note-line, [data-chip]')].map(e => e.className || e.dataset.chip)"
    )
    assert order[:2] == ["ai-offer", "note-line"], order

    offer(phone, "Hands").click()
    release_held(phone)
    record = sent(gateway)["lib-n0______"]
    assert record["decision"] == {
        "verdict": "delete",
        "favorite": False,
        "tags": [],
        "reasons": ["hands"],
        "lists_revision": revision,
    }


def test_both_chips_show_one_state_and_either_takes_the_reason_off(phone, gateway) -> None:
    begin(phone, gateway, [HANDS, None])
    delete(phone)
    both = (offer(phone, "Hands"), chip(phone, "Hands"))

    for first, second in (both, both[::-1]):
        first.click()
        for one in both:
            expect(one).to_have_attribute("aria-pressed", "true")
        expect(phone.locator(".chipline > .rescue")).to_be_visible()
        assert phone.locator(".chipline > :first-child").get_attribute("class") == "rescue"
        second.click()
        for one in both:
            expect(one).to_have_attribute("aria-pressed", "false")

    release_held(phone)
    plain = {"verdict": "delete", "favorite": False, "tags": []}
    assert sent(gateway)["lib-n0______"]["decision"] == plain


def test_at_most_two_in_the_order_of_the_findings_without_duplicates(phone, gateway) -> None:
    findings = [
        ("General / local issue", "center"),
        ("Rendering artifact", "left"),
        ("Rendering artifact", "right"),
        ("Composition", "top"),
        ("Face", "top"),
    ]
    begin(phone, gateway, [findings, None])
    delete(phone)

    expect(offers(phone)).to_have_text(["AI: Artifacts?", "AI: Composition?"])
    offer(phone, "Composition").click()
    expect(chip(phone, "Composition")).to_have_attribute("aria-pressed", "true")
    expect(offer(phone, "Artifacts")).to_have_attribute("aria-pressed", "false")
    release_held(phone)


def test_no_offer_without_a_visible_finding_and_none_after_a_keep(phone, gateway) -> None:
    looks: list[Any] = [
        {"status": "held_back"},
        {"status": "no_suggestion", "reason": "declined"},
        None,
        {
            "status": "suggestion",
            "verdict": "clean",
            "findings": [],
            "looked_at": "2026-03-01T09:00:00.000Z",
        },
        [("General / local issue", "center")],
        HANDS,
    ]
    begin(phone, gateway, looks)
    for _ in looks[:-1]:
        delete(phone)
        expect(offers(phone)).to_have_count(0)
        ready(phone)

    swipe(phone, 220, 0)  # a Keep of a picture with a finding
    expect(phone.locator(".chiprow-title")).to_have_text("Kept → Gallery (default)")
    expect(offers(phone)).to_have_count(0)
    chip(phone, "Why? +").click()
    expect(offers(phone)).to_have_count(0)
    release_held(phone)


def test_a_look_hidden_at_the_delete_is_never_offered_once_revealed(phone, gateway) -> None:
    items, _ = begin(phone, gateway, [{"status": "held_back"}, None])
    delete(phone)
    expect(offers(phone)).to_have_count(0)

    publish_looks(gateway, suggestion(items[0], ("Hands", "left")))  # revealed after the rating
    refresh_looks(phone)
    chip(phone, "Face").click()  # the row is drawn again
    expect(chip(phone, "Face")).to_have_attribute("aria-pressed", "true")
    expect(offers(phone)).to_have_count(0)

    release_held(phone)
    wait_for(lambda: not unsent(phone), what="the delete sent", page=phone)
    phone.get_by_role("button", name="Previous item").click()
    ready(phone)
    delete(phone)  # decided before: its look may have been revealed by that decision
    expect(offers(phone)).to_have_count(0)
    release_held(phone)


@pytest.mark.parametrize("first", ["Keep", "Delete"])
def test_a_picture_decided_before_is_offered_nothing(phone, gateway, first) -> None:
    begin(phone, gateway, [HANDS, None])
    phone.get_by_role("button", name=first, exact=True).click()
    ready(phone)
    phone.get_by_role("button", name="Previous item").click()
    ready(phone)
    delete(phone)
    expect(offers(phone)).to_have_count(0)
    release_held(phone)


def test_a_lane_hold_and_an_undone_keep_are_not_ratings(phone, gateway) -> None:
    begin(phone, gateway, [HANDS, HANDS, None])
    phone.locator(".triage .laneline").get_by_role("button", name="Later", exact=True).click()
    wait_for(lambda: unsent(phone), what="the hold queued", page=phone)
    delete(phone)
    expect(offers(phone)).to_have_text(["AI: Hands?"])
    ready(phone)

    phone.get_by_role("button", name="Keep", exact=True).click()
    ready(phone)
    phone.locator("#undo").click()
    ready(phone)
    delete(phone)
    expect(offers(phone)).to_have_text(["AI: Hands?"])
    release_held(phone)


def test_the_owners_lists_decide_what_is_offered_and_its_label(phone, gateway) -> None:
    changed = {
        **REASONS,
        "reasons": [
            {**one, "label": "Fingers"}
            if one["id"] == "hands"
            else {**one, "hidden": True}
            if one["id"] == "face"
            else {**one, "retired": True}
            if one["id"] == "anatomy"
            else one
            for one in REASONS["reasons"]
        ],
    }
    findings = [("Face", "top"), ("Anatomy", "center"), ("Hands", "left")]
    begin(phone, gateway, [findings, None], lists=changed)
    delete(phone)
    expect(offers(phone)).to_have_text(["AI: Fingers?"])
    release_held(phone)


def test_typing_stays_as_it_was_with_an_offer_there(phone, gateway) -> None:
    _, revision = begin(phone, gateway, [HANDS, None])
    delete(phone)
    note = phone.get_by_label(NOTE)
    note.click()
    before = offer(phone, "Hands").bounding_box()
    note.press_sequentially("six fingers")
    expect(note).to_be_focused()
    assert offer(phone, "Hands").bounding_box() == before, "nothing moves while typing"
    offer(phone, "Hands").click()
    expect(chip(phone, "Hands")).to_have_attribute("aria-pressed", "true")
    expect(note).to_have_value("six fingers")

    release_held(phone)
    wanted = deleted(revision, ["hands", "other"], "six fingers")
    assert sent(gateway)["lib-n0______"]["decision"] == wanted


def test_a_tap_after_the_hold_sends_the_replacing_decision(phone, gateway) -> None:
    _, revision = begin(phone, gateway, [HANDS, None])
    delete(phone)
    release_held(phone)
    wait_for(lambda: not unsent(phone), what="the delete sent", page=phone)

    offer(phone, "Hands").click()  # sent already: a new decision, held for Undo again
    expect(phone.locator("#undo")).to_be_visible()
    release_held(phone)
    wait_for(lambda: not unsent(phone), what="the second decision sent", page=phone)
    assert [record["decision"] for record in decisions(gateway.outbox())] == [
        {
            "verdict": "delete",
            "favorite": False,
            "tags": [],
            "reasons": ["hands"],
            "lists_revision": revision,
        }
    ], "the gateway lists only the newer choice (E3)"


def test_a_selections_delete_sheet_has_no_offer(phone, gateway) -> None:
    begin(phone, gateway, [HANDS, HANDS])
    phone.goto(f"/#/run/{RUN}")
    tiles = phone.locator(".grid .tile")
    expect(tiles).to_have_count(2)
    long_press(phone, tiles.nth(0))
    tiles.nth(1).click()
    phone.get_by_role("button", name="Delete ▾").click()
    sheet = phone.locator(".sheet")
    expect(sheet.get_by_role("button", name="Hands", exact=True)).to_be_visible()
    expect(sheet.get_by_role("button", name="AI:")).to_have_count(0)


def test_a_stage_group_is_offered_nothing(phone, gateway) -> None:
    group = publish_group(gateway, "ga")
    publish_lists(gateway, REASONS)
    publish_looks(gateway, *(suggestion(item, ("Hands", "left")) for item in group))
    pair(phone, gateway, scopes=("review", "queue"))
    arrived(phone, "ai_looks", "review_lists")
    phone.get_by_role("button", name="Review all (1)").click()
    group_ready(phone)

    hook(phone, "stage.neither").click()  # a swipe only flips a group (PHONE-UX-09B)
    row = phone.locator(".chiprow")
    expect(row.get_by_role("button", name="Hands", exact=True)).to_be_visible()
    expect(offers(phone)).to_have_count(0)
    release_held(phone)


def test_a_clip_is_offered_nothing(phone, gateway) -> None:
    publish_looks(gateway, {"sha256": "0" * 64, "status": "held_back"})
    start_clips(phone, gateway, PHONE)
    open_clips(phone, 3)
    swipe(phone, -220, 0)
    expect(phone.locator(".chiprow")).to_be_visible()
    expect(offers(phone)).to_have_count(0)
    release_held(phone)


@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
def test_the_picture_keeps_its_room_with_the_offers(phone, gateway, size) -> None:
    phone.set_viewport_size({"width": size[0], "height": size[1]})
    begin(phone, gateway, [[("Hands", "left"), ("Composition", "top")], None, None])
    delete(phone)
    ready(phone)
    expect(offers(phone)).to_have_count(2)
    with_offers = check_room(phone, size[1], "with two offers")

    delete(phone)
    ready(phone)
    expect(offers(phone)).to_have_count(0)
    without = check_room(phone, size[1], "without offers")
    assert with_offers["picture"] == without["picture"], (
        "the offers take none of the picture's room"
    )
    assert with_offers["zones"] == without["zones"]
    release_held(phone)


def test_a_comparison_and_neither_there_offer_nothing(phone, gateway) -> None:
    original = gateway.publish("orig")
    result = gateway.publish(
        "result", run_id="20261125_120000_reprocess", parent=original, colour=2
    )
    publish_lists(gateway, REASONS)
    publish_looks(gateway, *(suggestion(item, ("Hands", "left")) for item in (original, result)))
    pair(phone, gateway, scopes=("review", "queue"))
    arrived(phone, "ai_looks", "review_lists")
    phone.goto(f"/#/triage/{RUN}/{result['library_id']}")
    expect(phone.locator("#state")).to_have_text("Rework result: which is better?")

    ready_choice = hook(phone, "compare.neither")
    expect(ready_choice).to_be_enabled()
    phone.wait_for_timeout(300)
    ready_choice.click()
    wait_for(lambda: unsent(phone), what="the pair queued", page=phone)
    expect(offers(phone)).to_have_count(0)
    release_held(phone)
