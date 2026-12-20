"""LEARN-LOOP LOOP-3 in a real browser at 375 x 812: the Learned row, its cards and "What changed"; Accept with the
PC's summary and Confirm, Not now in one tap, a stale card's refusal in the PC's words, Test it through the Learning
test builder; and the picture view unchanged (the picture keeps at least 75% of the screen under the header). The PC
is stood in through the real sync API."""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import SCHEMA_VERSION, hook, pair, ready, release_held, wait_for
from tests.phone_e2e.sizes import PHONE, viewport
from tests.phone_e2e.test_learning_tests import (
    body as learning_body,
)
from tests.phone_e2e.test_learning_tests import (
    latest,
    no_sideways_scroll,
    publish_learning,
    summary,
)
from tests.phone_e2e.test_stage_pairs import group_ready, publish_group, records, review_all

CHANGE = "00000000-0000-4000-8000-000000000001"


def card(number: int, kind: str = "make_default", **changes: Any) -> dict[str, Any]:
    first = {"make_default": ["accept"], "test_this": ["test"], "prompt_note": ["accept"]}
    found = {
        "id": f"prp-{number:016x}",
        "revision": f"{number:024x}",
        "kind": kind,
        "title": f"Card {number} for juggernaut",
        "will": "Makes the published Learning profile the recipe. You can undo it under What changed.",
        "why": ["Steps 40 was rated 4.50 out of 5 in 2 experiments."],
        "evidence": "24 controlled ratings in 2 experiment(s)",
        "evidence_class": "controlled" if kind == "make_default" else "observational",
        "limitation": "Observed in your own pictures only.",
        "acts": [*first.get(kind, []), "not_now", "never"],
        **changes,
    }
    if kind == "test_this":
        found["test"] = {"model": "juggernaut", "model_key": "juggernaut", "variable": "steps"}
    return found


def learned_body(cards: list[dict[str, Any]], changes: list[dict[str, Any]] | None = None) -> dict:
    return {
        "scope": "Used when this model is picked in the Pipeline tab.",
        "cards": cards,
        "more": 0,
        "hidden": 0,
        "changes": changes or [],
        "problems": [],
    }


CHANGE_ENTRY = {
    "id": CHANGE,
    "proposal": "prp-" + "0" * 15 + "1",
    "headline": "On 2026-11-30, juggernaut's recipe became Learned Steps 40.",
    "because": "Because of a controlled finding.",
    "keep": "Keep rate since: not enough yet.",
    "undo": True,
}


def publish_learned(gateway, found: dict[str, Any]) -> None:
    canonical = json.dumps(found, sort_keys=True, separators=(",", ":"))
    response = gateway.sync.put(
        "/sync/v1/catalog-sections/learned",
        json={
            "schema_version": SCHEMA_VERSION,
            "type": "catalog_section",
            "name": "learned",
            "revision": hashlib.sha256(canonical.encode()).hexdigest(),
            "published_at": gateway.clock.stamp(),
            "truncated": False,
            "body": found,
        },
    )
    assert response.status_code == 200, response.text


def paired(phone, gateway) -> None:
    phone.set_viewport_size(viewport(PHONE))
    pair(phone, gateway, scopes=("review", "queue"))
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.section.learned') !== null"),
        what="the learned section on the phone",
        page=phone,
    )


def opened(phone, gateway, cards: list[dict[str, Any]], changes=None) -> None:
    publish_learned(gateway, learned_body(cards, changes))
    paired(phone, gateway)
    phone.goto("/#/learned")
    expect(phone.locator("#title")).to_have_text("Learned")


def of(phone, number: int):
    return phone.locator(f".learned-card[data-card='prp-{number:016x}']")


def test_the_home_row_opens_three_cards_with_their_evidence_and_more(phone, gateway) -> None:
    cards = [card(1), card(2, "test_this"), card(3, "prompt_note"), card(4)]
    gateway.publish("one")  # "Test it" needs a picture made with the card's model
    publish_learned(gateway, learned_body(cards, [CHANGE_ENTRY]))
    paired(phone, gateway)

    phone.get_by_role("button", name="Learned · 4 to look at").click()

    expect(phone.locator("#title")).to_have_text("Learned")
    expect(phone.locator(".learned-card")).to_have_count(3)
    expect(of(phone, 1)).to_contain_text("Evidence: 24 controlled ratings in 2 experiment(s)")
    expect(of(phone, 1)).to_contain_text("Why: Steps 40 was rated 4.50 out of 5")
    expect(of(phone, 1).get_by_role("button", name="Accept")).to_be_visible()
    expect(of(phone, 2).get_by_role("button", name="Test it")).to_be_visible()
    expect(of(phone, 2).get_by_role("button", name="Accept")).to_have_count(0)  # observed
    expect(of(phone, 3).get_by_role("button", name="Got it")).to_be_visible()
    change = phone.locator(".learned-change")
    expect(change).to_contain_text("Keep rate since: not enough yet.")
    expect(change.get_by_role("button", name="Undo")).to_be_visible()
    no_sideways_scroll(phone)

    phone.get_by_role("button", name="More (1)").click()
    expect(phone.locator(".learned-card")).to_have_count(4)
    no_sideways_scroll(phone)


def test_a_model_with_no_picture_on_the_phone_offers_no_test(phone, gateway) -> None:
    opened(phone, gateway, [card(2, "test_this")])

    expect(of(phone, 2)).to_contain_text("This phone has no picture made with juggernaut")
    expect(of(phone, 2).locator(".learned-acts button")).to_have_text(["Not now", "Never"])
    no_sideways_scroll(phone)


def test_the_home_row_appears_when_the_section_arrives_after_home_is_drawn(phone, gateway) -> None:
    # Review home does not wait for the learned section; on a slow link it is drawn first. The row must still appear.
    publish_learned(gateway, learned_body([card(1)], [CHANGE_ENTRY]))

    def late(route) -> None:
        time.sleep(1.5)
        route.continue_()

    phone.route("**/api/catalog/learned", late)
    phone.set_viewport_size(viewport(PHONE))
    pair(phone, gateway, scopes=("review", "queue"))

    expect(phone.locator("#title")).to_have_text("Review")
    expect(phone.get_by_role("button", name="Learned · 1 to look at")).to_be_visible(timeout=15000)


def test_accept_shows_the_summary_is_confirmed_and_the_journal_follows(phone, gateway) -> None:
    opened(phone, gateway, [card(1)])

    of(phone, 1).get_by_role("button", name="Accept").click()
    prepared = latest(gateway, "learned", "prepare", phone)
    assert prepared["control_request"] == {
        "control": "learned",
        "target": {"proposal": "prp-" + "0" * 15 + "1"},
        "params": {"step": "prepare", "act": "accept", "revision": "0" * 23 + "1"},
    }
    shown = summary(gateway, "learned", "Make it the default", 0, "Undo is under What changed.")
    gateway.acknowledge(prepared["record_id"], receipt={"action_summary": shown})
    expect(phone.get_by_text("Undo is under What changed.")).to_be_visible()

    phone.get_by_role("button", name="Confirm").click()
    confirmed = latest(gateway, "learned", "confirm", phone)
    publish_learned(gateway, learned_body([], [CHANGE_ENTRY]))
    gateway.acknowledge(
        confirmed["record_id"],
        receipt={"result": {"learned": {"act": "accept", "message": "It is the recipe now."}}},
    )

    expect(phone.get_by_role("heading", name="Make it the default: done")).to_be_visible()
    expect(phone.get_by_text("It is the recipe now.")).to_be_visible()
    phone.get_by_role("button", name="Close").click()
    expect(phone.locator(".learned-change")).to_contain_text("not enough yet")
    expect(phone.get_by_text("No suggestions right now.")).to_be_visible()


def test_not_now_is_one_tap(phone, gateway) -> None:
    opened(phone, gateway, [card(1)])

    of(phone, 1).get_by_role("button", name="Not now").click()
    asked = latest(gateway, "learned", "queue", phone)
    assert asked["control_request"]["params"]["act"] == "not_now"
    gateway.acknowledge(
        asked["record_id"],
        receipt={"result": {"learned": {"act": "not_now", "message": "Hidden until it changes."}}},
    )

    expect(phone.get_by_text("Hidden until it changes.")).to_be_visible()
    expect(phone.locator("#sheet")).to_have_count(0)


def test_a_finish_or_close_card_has_no_never_button(phone, gateway) -> None:
    finish = card(1, "finish_or_close", acts=["accept", "not_now"])
    opened(phone, gateway, [finish])

    expect(of(phone, 1).get_by_role("button", name="Not now")).to_be_visible()
    expect(of(phone, 1).get_by_role("button", name="Never")).to_have_count(0)
    expect(of(phone, 1)).to_contain_text("There is no Never for this card")


def test_hidden_cards_offer_restore_which_asks_the_pc_to_show_them_again(phone, gateway) -> None:
    body = learned_body([card(1)])
    body["hidden"] = 2
    publish_learned(gateway, body)
    paired(phone, gateway)
    phone.goto("/#/learned")

    phone.get_by_role("button", name="Restore hidden cards").click()
    asked = latest(gateway, "learned", "prepare", phone)

    assert asked["control_request"]["target"] == {"proposal": "all"}
    assert asked["control_request"]["params"]["act"] == "restore"


def test_a_stale_card_is_refused_in_the_pcs_words(phone, gateway) -> None:
    opened(phone, gateway, [card(1)])

    of(phone, 1).get_by_role("button", name="Never").click()
    prepared = latest(gateway, "learned", "prepare", phone)
    why = "The evidence or the favourite changed since this card was shown. Nothing was changed."
    gateway.acknowledge(
        prepared["record_id"],
        outcome="refused",
        reason_code="action_unavailable",
        receipt={"detail": "choice_unavailable", "result": {"learned": {"why": why}}},
    )

    expect(phone.get_by_text(f"Not done. {why}")).to_be_visible()
    expect(phone.get_by_role("button", name="Confirm")).to_have_count(0)


def test_with_the_gateway_out_of_reach_the_act_waits_for_the_pc(phone, gateway) -> None:
    opened(phone, gateway, [card(1)])
    phone.route("**/api/controls", lambda route: route.abort())

    of(phone, 1).get_by_role("button", name="Not now").click()
    expect(phone.get_by_text("The PC cannot be reached now.")).to_be_visible()
    phone.get_by_role("button", name="Wait for the PC").click()
    expect(phone.get_by_text("Saved; the PC does it when it is back")).to_be_visible()

    phone.unroute("**/api/controls")
    phone.evaluate("window.dispatchEvent(new Event('online'))")
    waiting = latest(gateway, "learned", "queue", phone)
    assert waiting["control_request"]["params"]["act"] == "not_now"


def test_test_it_picks_a_picture_of_the_model_and_the_builder_names_the_card(
    phone, gateway
) -> None:
    item = gateway.publish("one")
    publish_learning(gateway, learning_body())
    opened(phone, gateway, [card(2, "test_this")])

    of(phone, 2).get_by_role("button", name="Test it").click()
    expect(phone.locator("#title")).to_have_text("Test it")
    expect(phone.get_by_text("Pick a picture made with juggernaut. At most 16")).to_be_visible()
    no_sideways_scroll(phone)
    phone.get_by_role("button", name="Test with picture 1").click()

    expect(phone.get_by_text("For: Card 2 for juggernaut")).to_be_visible()
    expect(phone.get_by_label("Vary")).to_have_value("steps")
    phone.get_by_label("From").fill("20")
    phone.get_by_label("To").fill("40")
    phone.get_by_label("Step").fill("10")
    phone.get_by_role("button", name="Ask the PC").click()
    prepared = latest(gateway, "learning_experiment", "prepare", phone)
    assert prepared["control_request"]["target"] == {"item": item}
    params = prepared["control_request"]["params"]
    assert params["card"] == {"id": "prp-" + "0" * 15 + "2", "revision": "0" * 23 + "2"}
    assert params["values"] == [20, 30, 40]


def test_without_the_section_nothing_is_offered(phone, gateway) -> None:
    gateway.publish("one")
    phone.set_viewport_size(viewport(PHONE))
    pair(phone, gateway, scopes=("review", "queue"))

    expect(phone.get_by_role("button", name="Review all (1)")).to_be_visible()
    expect(phone.locator(".learned-row")).to_have_count(0)
    phone.goto("/#/learned")
    expect(phone.get_by_text("The PC has not offered anything here yet.")).to_be_visible()


def test_the_picture_keeps_its_three_quarters_with_cards_waiting(phone, gateway) -> None:
    gateway.publish("one")
    phone.set_viewport_size(viewport(PHONE))
    pair(phone, gateway, scopes=("review", "queue"))
    phone.get_by_role("button", name="Review all (1)").click()
    ready(phone)
    before = phone.locator(".stage").bounding_box()

    publish_learned(gateway, learned_body([card(1)], [CHANGE_ENTRY]))
    phone.goto("/")
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.section.learned') !== null"),
        what="the learned section on the phone",
        page=phone,
    )
    phone.get_by_role("button", name="Review all (1)").click()
    ready(phone)
    after = phone.locator(".stage").bounding_box()

    assert after == before
    expect(phone.locator(".learned-row")).to_have_count(0)
    expect(phone.locator("#bar")).to_be_hidden()
    assert after["height"] >= 0.75 * PHONE[1], f"{after['height']} of {PHONE[1]} px"
    no_sideways_scroll(phone)


def test_test_it_offers_the_kept_stage_of_each_picture_and_never_a_deleted_one(
    phone, gateway
) -> None:
    kept_final = publish_group(gateway, "la")
    kept_base = publish_group(gateway, "lb", colour=2)
    publish_group(gateway, "lc", colour=4)
    publish_learning(gateway, learning_body())
    publish_learned(gateway, learned_body([card(2, "test_this")]))
    paired(phone, gateway)
    review_all(phone, 3)
    for choice in ("stage.final", "stage.this", "stage.neither"):
        group_ready(phone)
        hook(phone, choice).click()
    release_held(phone)
    records(gateway, 6)

    phone.goto("/#/learned/test/prp-" + "0" * 15 + "2")

    tiles = phone.locator(".learn-pick")
    expect(tiles).to_have_count(2)  # neither of the third was kept: its files are gone from the PC
    expect(tiles.locator("span")).to_have_text(["Kept", "Kept +ADetailer"])  # newest first
    expect(phone.get_by_text("Deleted pictures are not shown.")).to_be_visible()
    no_sideways_scroll(phone)

    phone.get_by_role("button", name="Test with picture 1").click()
    phone.get_by_role("button", name="Ask the PC").click()
    base = latest(gateway, "learning_experiment", "prepare", phone)
    assert base["control_request"]["target"] == {"item": kept_base[0]}
    # The file left the PC's folder after the phone listed it: the refusal says so.
    gateway.acknowledge(base["record_id"], outcome="refused", reason_code="unknown_item")
    expect(
        phone.get_by_text(
            "Not possible: That picture is no longer in the PC's output folder "
            "(it was deleted or moved). Pick another picture."
        )
    ).to_be_visible()
    phone.get_by_role("button", name="Close").click()

    phone.get_by_role("button", name="Test with picture 2").click()
    phone.get_by_role("button", name="Ask the PC").click()
    final = latest(
        gateway, "learning_experiment", "prepare", phone
    )  # the answered one has left the list
    assert final["control_request"]["target"] == {"item": kept_final[1]}
    why = "The PC did not record the seed this picture was made with."
    gateway.acknowledge(
        final["record_id"],
        outcome="refused",
        reason_code="action_unavailable",
        receipt={"detail": "recipe_not_variable", "result": {"learning_experiment": {"why": why}}},
    )
    expect(phone.get_by_text(f"Not possible: {why}")).to_be_visible()
