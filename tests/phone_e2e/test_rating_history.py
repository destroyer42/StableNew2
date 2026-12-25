"""TO-RATE-HISTORY in a real browser: "Done" is folded, a finished set can be put away, and the History has them all."""

from __future__ import annotations

from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, pair
from tests.phone_e2e.test_rating_refresh import go
from tests.review_gateway_service.conftest import SCHEMA_VERSION
from tests.review_gateway_service.rating_samples import pair_task, publish


def card(phone: Any, task_id: str) -> Any:
    return phone.locator(f"[data-hook='rating.set'][data-task='{task_id}']")


def finished(gateway: Any, task_id: str) -> None:
    publish(gateway, pair_task(task_id))
    gateway.rating_task(pair_task(task_id, state="done"))


def past(number: int, **changes: Any) -> dict[str, Any]:
    return {
        "task_id": f"set-{number:03d}",
        "title": f"Placeholder {number}",
        "sent_at": f"2026-11-{1 + number // 24:02d}T{number % 24:02d}:00:00Z",
        "answered_at": "",
        "items": 2,
        "status": "open",
        "outcome": "",
        **changes,
    }


def test_done_is_folded_and_a_set_is_put_away_and_brought_back(phone, gateway) -> None:
    finished(gateway, "demo-done")
    publish(gateway, pair_task("demo-open"))
    pair(phone, gateway)
    go(phone, "#/rate")
    expect(hook(phone, "rating.set").first).to_have_attribute("data-task", "demo-open")
    expect(card(phone, "demo-open")).to_be_visible()
    expect(card(phone, "demo-done")).to_be_hidden()

    hook(phone, "rating.done").locator("summary").click()
    expect(card(phone, "demo-done")).to_be_visible()
    hook(phone, "rating.archive").click()
    expect(card(phone, "demo-done")).to_have_count(0)
    expect(card(phone, "demo-open")).to_be_visible()

    hook(phone, "kit.snackbar-undo").click()
    expect(card(phone, "demo-done")).to_be_visible()  # and "Done" is still open


def test_the_history_shows_every_set_and_finds_one(phone, gateway) -> None:
    said = past(1, status="outcome", answered_at="2026-11-02T10:00:00Z", outcome="B won, now used.")
    sets = [past(0), said, past(2, status="unread", answered_at="2026-11-02T10:00:00Z")]
    sets += [past(number) for number in range(3, 35)]
    body = {"schema_version": SCHEMA_VERSION, "type": "rating_history", "rows": sets}
    assert gateway.sync.post("/sync/v1/rating-history", json=body).status_code == 200
    pair(phone, gateway)
    go(phone, "#/rate")
    hook(phone, "rating.history").click()

    rows = hook(phone, "rating.history-row")
    expect(rows).to_have_count(30)
    expect(rows.first).to_have_attribute("data-task", "set-034")
    hook(phone, "rating.history-more").click()
    expect(rows).to_have_count(35)
    expect(hook(phone, "rating.history-more")).to_be_hidden()
    outcomes = hook(phone, "rating.history-outcome")
    expect(outcomes.nth(33)).to_have_text("B won, now used.")
    expect(outcomes.nth(32)).to_have_attribute("data-status", "unread")
    expect(outcomes.nth(34)).to_have_attribute("data-status", "open")

    hook(phone, "rating.history-find").fill("won used")
    expect(rows).to_have_count(1)
    expect(rows.first).to_have_attribute("data-task", "set-001")
    hook(phone, "rating.history-find").fill("no such words")
    expect(rows).to_have_count(0)
