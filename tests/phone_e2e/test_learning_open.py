"""LEARN-PHONE-OPEN in a real browser at 375 x 812: the Learned screen's "Finish or close" card lists the open
experiments; one that awaits ratings is sent to To rate in one tap (or all at once behind one confirm) and then opened
there, an experiment is closed behind the PC's summary (said to be unrated when it awaits ratings), "Close all
finished" is one confirm, a close can be undone in one tap, and a close never waits for an away PC. The PC is stood in
through the real sync API."""

from __future__ import annotations

from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import wait_for
from tests.phone_e2e.sizes import PHONE
from tests.phone_e2e.test_learned import (
    card,
    learned_body,
    of,
    opened,
    paired,
    publish_learned,
)
from tests.phone_e2e.test_learning_tests import latest, no_sideways_scroll, summary
from tests.review_gateway_service.rating_samples import publish, score_task

TASK = "learn-" + "a" * 32
FINISH = 7


def item(number: int, state: str, rate: str, **changes: Any) -> dict[str, Any]:
    return {
        "id": f"sweep-{number}",
        "name": f"Steps on a lighthouse {number}",
        "state": state,
        "label": "Awaiting ratings (3 more needed)" if state == "awaiting" else "Inconclusive",
        "unrated": 9 if state == "awaiting" else 0,
        "revision": f"{number:024x}",
        "rate": rate,
        "task": TASK if rate == "sent" else "",
        **changes,
    }


def finish_card(*items: dict[str, Any]) -> dict[str, Any]:
    awaiting = [i for i in items if i["state"] == "awaiting"]
    return card(
        FINISH,
        "finish_or_close",
        title=f"Finish or close {len(items)} open experiment(s)",
        will="From here you can send an experiment that awaits ratings to To rate and rate it blind, or close a "
        "finished one. Every close is confirmed and nothing is deleted; Undo is under Closed from the phone.",
        evidence_class="controlled",
        open={
            "awaiting": len(awaiting),
            "finished": len(items) - len(awaiting),
            "offer": sum(i["rate"] == "offer" for i in items),
            "rate_revision": "a" * 24,
            "close_revision": "b" * 24,
            "items": list(items),
            "more": 0,
        },
    )


THREE = (
    item(1, "awaiting", "offer"),
    item(2, "awaiting", "sent"),
    item(3, "finished", "none"),
)


def show_list(phone) -> Any:
    phone.get_by_text("The 3 experiments").click()
    return of(phone, FINISH)


def row(phone, number: int):
    return phone.locator(f".open-row[data-experiment='sweep-{number}']")


def asked(gateway, phone, step: str) -> dict[str, Any]:
    return latest(gateway, "learned", step, phone)["control_request"]


def test_the_card_says_what_the_phone_can_do_and_lists_each_experiment(phone, gateway) -> None:
    opened(phone, gateway, [finish_card(*THREE)])

    expect(of(phone, FINISH)).to_contain_text("send an experiment that awaits ratings to To rate")
    expect(of(phone, FINISH)).not_to_contain_text("Nothing changes from here")
    expect(of(phone, FINISH)).to_contain_text("2 await ratings · 1 finished and left open.")
    expect(of(phone, FINISH).get_by_role("button", name="Send all 1 to To rate")).to_be_visible()
    expect(of(phone, FINISH).get_by_role("button", name="Close all 1 finished")).to_be_visible()
    show_list(phone)
    expect(phone.locator(".open-row")).to_have_count(3)
    expect(row(phone, 1).get_by_role("button", name="Rate on phone")).to_be_visible()
    expect(row(phone, 1).get_by_role("button", name="Close without rating…")).to_be_visible()
    expect(row(phone, 3).get_by_role("button", name="Close…")).to_be_visible()
    expect(row(phone, 3).get_by_role("button", name="Rate on phone")).to_have_count(0)
    no_sideways_scroll(phone)


def test_a_gateway_or_pc_without_the_open_block_shows_the_card_as_it_was(phone, gateway) -> None:
    plain = card(
        FINISH, "finish_or_close", will="Nothing changes from here: rate or close these on the PC."
    )
    opened(phone, gateway, [plain])

    expect(of(phone, FINISH)).to_contain_text("Nothing changes from here")
    expect(phone.locator(".learned-open")).to_have_count(0)
    expect(of(phone, FINISH).get_by_role("button", name="Not now")).to_be_visible()


def test_rate_on_phone_is_one_tap_and_the_sitting_opens_in_to_rate(phone, gateway) -> None:
    opened(phone, gateway, [finish_card(*THREE)])
    show_list(phone)

    row(phone, 1).get_by_role("button", name="Rate on phone").click()

    request = asked(gateway, phone, "queue")
    assert request == {
        "control": "learned",
        "target": {"proposal": "prp-" + f"{FINISH:016x}"},
        "params": {
            "step": "queue",
            "act": "rate",
            "experiment": "sweep-1",
            "revision": f"{1:024x}",
        },
    }
    record = latest(gateway, "learned", "queue", phone)
    gateway.acknowledge(
        record["record_id"],
        receipt={"result": {"learned": {"act": "rate", "message": "Sent to To rate."}}},
    )
    expect(phone.get_by_text("Sent to To rate.")).to_be_visible()


def test_a_sitting_still_being_prepared_is_said_so_then_opens_in_to_rate(phone, gateway) -> None:
    opened(phone, gateway, [finish_card(*THREE)])
    show_list(phone)

    expect(row(phone, 2)).to_contain_text("Preparing the pictures for the phone")
    expect(row(phone, 2).get_by_role("button", name="Open in To rate")).to_have_count(0)

    publish(gateway, score_task(TASK))
    phone.reload()
    expect(phone.locator("#title")).to_have_text("Learned")
    show_list(phone)
    row(phone, 2).get_by_role("button", name="Open in To rate").click()

    wait_for(
        lambda: phone.url.endswith(f"#/rate/{TASK}"), what="the sitting in To rate", page=phone
    )


def test_send_all_shows_the_pcs_summary_and_is_confirmed_once(phone, gateway) -> None:
    opened(phone, gateway, [finish_card(*THREE)])

    of(phone, FINISH).get_by_role("button", name="Send all 1 to To rate").click()

    prepared = latest(gateway, "learned", "prepare", phone)
    assert prepared["control_request"]["params"] == {
        "step": "prepare",
        "act": "rate_all",
        "revision": "a" * 24,
    }
    shown = summary(gateway, "learned", "Send 1 to To rate", 0, "Sends 1 experiment(s) to To rate.")
    gateway.acknowledge(prepared["record_id"], receipt={"action_summary": shown})
    expect(phone.get_by_text("Sends 1 experiment(s) to To rate.")).to_be_visible()

    phone.get_by_role("button", name="Confirm").click()
    confirmed = latest(gateway, "learned", "confirm", phone)
    gateway.acknowledge(
        confirmed["record_id"],
        receipt={"result": {"learned": {"act": "rate_all", "message": "Sent 1 experiment(s)."}}},
    )

    expect(phone.get_by_role("heading", name="Send to To rate: done")).to_be_visible()
    expect(phone.get_by_text("Sent 1 experiment(s).")).to_be_visible()


def test_closing_an_experiment_that_awaits_ratings_is_confirmed_on_the_pcs_summary(
    phone, gateway
) -> None:
    opened(phone, gateway, [finish_card(*THREE)])
    show_list(phone)

    row(phone, 1).get_by_role("button", name="Close without rating…").click()

    prepared = latest(gateway, "learned", "prepare", phone)
    assert prepared["control_request"]["params"] == {
        "step": "prepare",
        "act": "close",
        "experiment": "sweep-1",
        "revision": f"{1:024x}",
    }
    shown = summary(
        gateway,
        "learned",
        "Close without rating",
        0,
        "Closes it unrated: insufficient evidence, closed by operator.",
    )
    gateway.acknowledge(prepared["record_id"], receipt={"action_summary": shown})
    expect(phone.get_by_text("Closes it unrated: insufficient evidence")).to_be_visible()
    phone.get_by_role("button", name="Confirm").click()
    confirmed = latest(gateway, "learned", "confirm", phone)
    assert set(confirmed["control_request"]["params"]) == {
        "step",
        "prepared_record",
        "summary_revision",
    }


def test_close_all_finished_is_one_confirm(phone, gateway) -> None:
    opened(phone, gateway, [finish_card(*THREE)])

    of(phone, FINISH).get_by_role("button", name="Close all 1 finished").click()

    prepared = latest(gateway, "learned", "prepare", phone)
    assert prepared["control_request"]["params"] == {
        "step": "prepare",
        "act": "close_all",
        "revision": "b" * 24,
    }


def test_a_close_never_waits_for_an_away_pc(phone, gateway) -> None:
    opened(phone, gateway, [finish_card(*THREE)])
    show_list(phone)
    phone.route("**/api/controls", lambda route: route.abort())

    row(phone, 3).get_by_role("button", name="Close…").click()

    expect(phone.get_by_text("The PC cannot be reached now.")).to_be_visible()
    expect(phone.get_by_role("button", name="Wait for the PC")).to_have_count(0)


def test_rate_on_phone_may_wait_for_an_away_pc(phone, gateway) -> None:
    opened(phone, gateway, [finish_card(*THREE)])
    show_list(phone)
    phone.route("**/api/controls", lambda route: route.abort())

    row(phone, 1).get_by_role("button", name="Rate on phone").click()
    expect(phone.get_by_text("The PC cannot be reached now.")).to_be_visible()
    phone.get_by_role("button", name="Wait for the PC").click()

    phone.unroute("**/api/controls")
    phone.evaluate("window.dispatchEvent(new Event('online'))")
    waiting = latest(gateway, "learned", "queue", phone)
    assert waiting["control_request"]["params"]["act"] == "rate"


def test_a_stale_list_is_refused_in_the_pcs_words(phone, gateway) -> None:
    opened(phone, gateway, [finish_card(*THREE)])
    show_list(phone)

    row(phone, 3).get_by_role("button", name="Close…").click()
    prepared = latest(gateway, "learned", "prepare", phone)
    why = (
        "The ratings or results of that experiment changed since it was shown. Nothing was changed."
    )
    gateway.acknowledge(
        prepared["record_id"],
        outcome="refused",
        reason_code="action_unavailable",
        receipt={"detail": "choice_unavailable", "result": {"learned": {"why": why}}},
    )

    expect(phone.get_by_text(f"Not done. {why}")).to_be_visible()
    expect(phone.get_by_role("button", name="Confirm")).to_have_count(0)


def test_a_close_made_from_the_phone_is_listed_and_undone_in_one_tap(phone, gateway) -> None:
    closed = [
        {
            "id": "sweep-9",
            "proposal": "prp-" + f"{FINISH:016x}",
            "name": "Steps on a lighthouse 9",
            "date": "2026-12-05",
        }
    ]
    publish_learned(gateway, {**learned_body([]), "closed": closed})
    paired(phone, gateway)
    phone.goto("/#/learned")

    expect(phone.get_by_role("heading", name="Closed from the phone")).to_be_visible()
    expect(phone.locator(".learned-closed")).to_contain_text(
        "Steps on a lighthouse 9 · closed 2026-12-05"
    )
    phone.locator(".learned-closed").get_by_role("button", name="Undo").click()

    request = asked(gateway, phone, "queue")
    assert request["params"] == {"step": "queue", "act": "reopen", "experiment": "sweep-9"}
    assert request["target"] == {"proposal": "prp-" + f"{FINISH:016x}"}
    record = latest(gateway, "learned", "queue", phone)
    publish_learned(gateway, {**learned_body([]), "closed": []})
    gateway.acknowledge(
        record["record_id"],
        receipt={"result": {"learned": {"act": "reopen", "message": "It is open again."}}},
    )
    expect(phone.get_by_text("It is open again.")).to_be_visible()
    expect(phone.locator(".learned-closed")).to_have_count(0, timeout=40000)


def test_the_screen_keeps_its_buttons_on_the_screen_with_forty_experiments(phone, gateway) -> None:
    many = [
        item(n, "awaiting" if n % 2 else "finished", "offer" if n % 2 else "none")
        for n in range(1, 41)
    ]
    opened(phone, gateway, [finish_card(*many)])

    phone.get_by_text("The 40 experiments").click()

    expect(phone.locator(".open-row")).to_have_count(40)
    no_sideways_scroll(phone)
    box = row(phone, 1).get_by_role("button", name="Rate on phone").bounding_box()
    assert box is not None and box["x"] >= 0 and box["x"] + box["width"] <= PHONE[0]
