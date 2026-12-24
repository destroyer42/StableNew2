"""RATING-TO-RATE-REFRESH in a real browser: the open To Rate list follows the PC; a set being answered is left alone."""

from __future__ import annotations

from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, pair
from tests.phone_e2e.test_live_updates import BLOCKED, EVENTS, SEEN, SOON, live
from tests.review_gateway_service.rating_samples import acknowledgement, pair_task, publish


def go(phone: Any, address: str) -> None:
    phone.evaluate("(address) => { location.hash = address; }", address)


def state(phone: Any, task_id: str) -> Any:
    card = phone.locator(f"[data-hook='rating.set'][data-task='{task_id}']")
    return card.locator("[data-hook='rating.state']")


def test_the_open_list_follows_what_the_pc_confirms_and_closes(phone, gateway) -> None:
    for task_id in ("demo-one", "demo-two"):
        publish(gateway, pair_task(task_id))
    pair(phone, gateway)
    live(phone, gateway)
    status = phone.evaluate(
        """async () => {
          const post = (path, body) => fetch(`/api/rating/tasks/demo-one/${path}`, { method: "POST",
            headers: { "X-Review-Gateway": "1", "Content-Type": "application/json" },
            body: JSON.stringify(body) });
          for (const item_id of ["p01", "p02"])
            await post("answers", { item_id, clip_id: "", values: { motion: "A", stable: "A" }, notes: "" });
          return (await post("submit", { idempotency_key: "rating-refresh-test-0001" })).status;
        }"""
    )
    assert status == 200
    go(phone, "#/rate")
    expect(state(phone, "demo-one")).to_have_text("on its way")

    [sent] = gateway.rating_submissions()
    reply = gateway.sync.post(
        "/sync/v1/rating-acknowledgements", json=acknowledgement(sent["submission_id"])
    )
    assert reply.status_code == 200, reply.text
    expect(state(phone, "demo-one")).to_have_text("sent, the PC has it", timeout=SOON)

    phone.wait_for_timeout(2_500)  # the change before this one is told and done with
    gateway.rating_task(pair_task("demo-two", state="done"))
    expect(state(phone, "demo-two")).to_have_text("done", timeout=SOON)


def test_a_set_being_answered_is_not_redrawn_and_keeps_its_notes(phone, gateway) -> None:
    for task_id in ("demo-one", "demo-two"):
        publish(gateway, pair_task(task_id))
    pair(phone, gateway)
    live(phone, gateway)
    go(phone, "#/rate/demo-one/0")
    expect(hook(phone, "rating.position")).to_have_text("1 of 2")
    notes = phone.locator(".rt-notes")
    notes.fill("half a thought")
    notes.evaluate("(box) => { box.dataset.same = 'yes'; box.focus(); }")

    def left_alone() -> None:
        expect(notes).to_have_value("half a thought")
        expect(notes).to_have_attribute("data-same", "yes")
        expect(notes).to_be_focused()
        expect(hook(phone, "rating.position")).to_have_text("1 of 2")

    # Another set closes, then this one: both are told, neither touches the screen.
    for task_id in ("demo-two", "demo-one"):
        asked = gateway.requests.count("/api/rating/tasks/demo-one")
        gateway.rating_task(pair_task(task_id, state="done"))
        phone.wait_for_timeout(2_500)
        left_alone()
        assert gateway.requests.count("/api/rating/tasks/demo-one") == asked

    # The timers' way to the same screen: back from the background.
    phone.evaluate(SEEN, True)
    phone.evaluate(SEEN, False)
    phone.wait_for_timeout(1_000)
    left_alone()


def test_the_list_is_read_again_on_coming_back_without_the_stream(phone, gateway) -> None:
    publish(gateway, pair_task("demo-one"))
    gateway.answers[EVENTS] = BLOCKED  # no stream: only the phone's own refresh is left
    pair(phone, gateway)
    go(phone, "#/rate")
    expect(state(phone, "demo-one")).to_have_text("to rate")

    phone.evaluate(SEEN, True)
    gateway.rating_task(pair_task("demo-one", state="done"))
    phone.evaluate(SEEN, False)
    expect(state(phone, "demo-one")).to_have_text("done")
