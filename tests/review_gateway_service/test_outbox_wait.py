"""PHONE-LATENCY on the gateway: the PC's outbox read and a phone's answer read are held until there is news.

Both are the existing routes with an optional ``wait``; a reader that does not ask is answered at once, as before.
"""

from __future__ import annotations

import asyncio
import threading
import time
import uuid

import pytest
from review_gateway.wakeups import ANSWER_WAITERS_PER_DEVICE, OUTBOX_WAIT_MAX, Wakeup, wait_seconds

from tests.review_gateway_service.test_actions import prepare


def _in_thread(call):
    """Run ``call`` in a thread; returns the thread and a dict filled with its result and duration."""

    out: dict = {}

    def run() -> None:
        began = time.monotonic()
        out["result"] = call()
        out["seconds"] = time.monotonic() - began

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, out


@pytest.fixture
def queue_rig(rig):
    rig.item = rig.publish()
    rig.device = rig.pair(scopes=("review", "queue"))
    return rig


def test_health_lists_the_outbox_wait(rig) -> None:
    assert "outbox_wait" in rig.sync.get("/sync/v1/health").json()["features"]


def test_a_held_outbox_read_answers_as_soon_as_a_phone_request_arrives(queue_rig) -> None:
    rig = queue_rig
    rig.outbox()  # nothing waits yet
    thread, out = _in_thread(lambda: rig.outbox("?limit=100&wait=10"))
    time.sleep(0.3)
    assert thread.is_alive(), "the read is held while nothing is pending"
    arrived = time.monotonic()
    record_id = prepare(rig, rig.item).json()["record_id"]
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert time.monotonic() - arrived < 1.0
    assert [r["record_id"] for r in out["result"]["records"]] == [record_id]


def test_a_held_outbox_read_ends_with_an_empty_page_after_its_wait(rig) -> None:
    began = time.monotonic()
    page = rig.outbox("?wait=0.4")
    assert 0.35 <= time.monotonic() - began < 3
    assert page["records"] == [] and page["type"] == "outbox_page"


def test_a_record_the_pc_has_not_read_is_answered_at_once(queue_rig) -> None:
    rig = queue_rig
    record_id = prepare(rig, rig.item).json()["record_id"]
    began = time.monotonic()
    page = rig.outbox("?wait=10")
    assert time.monotonic() - began < 1.0
    assert [r["record_id"] for r in page["records"]] == [record_id]


def test_a_read_but_unanswered_record_does_not_end_the_wait_and_is_still_listed(queue_rig) -> None:
    """An RG-160 request waiting for the PC's image backend stays pending; it must not turn the wait into a loop."""

    rig = queue_rig
    record_id = prepare(rig, rig.item).json()["record_id"]
    rig.outbox()  # delivered, not answered
    began = time.monotonic()
    page = rig.outbox("?wait=0.5")
    assert time.monotonic() - began >= 0.45
    assert [r["record_id"] for r in page["records"]] == [record_id]


def test_only_the_first_page_waits(queue_rig) -> None:
    rig = queue_rig
    began = time.monotonic()
    page = rig.outbox("?cursor=5&wait=10")
    assert time.monotonic() - began < 1.0
    assert page["records"] == []


def test_a_pc_that_does_not_ask_is_answered_at_once(rig) -> None:
    began = time.monotonic()
    rig.outbox()
    assert time.monotonic() - began < 1.0


def test_a_phone_answer_read_is_held_until_the_pc_answers(queue_rig) -> None:
    rig = queue_rig
    record_id = prepare(rig, rig.item).json()["record_id"]
    rig.outbox()
    thread, out = _in_thread(lambda: rig.phone.get(f"/api/actions/{record_id}?wait=10").json())
    time.sleep(0.3)
    assert thread.is_alive(), "a pending answer's read is held"
    answered = time.monotonic()
    assert rig.acknowledge(record_id).json() == {"status": "recorded"}
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert time.monotonic() - answered < 1.0
    assert out["result"]["state"] == "applied"


def test_another_answer_does_not_end_a_phone_read_early(queue_rig) -> None:
    rig = queue_rig
    mine = prepare(rig, rig.item).json()["record_id"]
    other = prepare(rig, rig.item, key=uuid.uuid4().hex).json()["record_id"]
    rig.outbox()
    thread, out = _in_thread(lambda: rig.phone.get(f"/api/actions/{mine}?wait=1.5").json())
    time.sleep(0.2)
    rig.acknowledge(other)
    time.sleep(0.3)
    assert thread.is_alive(), "it looked again and kept waiting for its own answer"
    thread.join(timeout=5)
    assert out["result"]["state"] == "pending" and out["seconds"] >= 1.4


def test_an_older_phone_is_answered_at_once(queue_rig) -> None:
    rig = queue_rig
    record_id = prepare(rig, rig.item).json()["record_id"]
    began = time.monotonic()
    assert rig.phone.get(f"/api/actions/{record_id}").json()["state"] == "pending"
    assert time.monotonic() - began < 1.0


def test_an_answered_request_is_read_at_once_even_with_a_wait(queue_rig) -> None:
    rig = queue_rig
    record_id = prepare(rig, rig.item).json()["record_id"]
    rig.outbox()
    rig.acknowledge(record_id)
    began = time.monotonic()
    assert rig.phone.get(f"/api/actions/{record_id}?wait=10").json()["state"] == "applied"
    assert time.monotonic() - began < 1.0


def test_a_phone_with_its_share_of_waits_is_answered_at_once_and_another_is_held(queue_rig) -> None:
    rig = queue_rig
    record_id = prepare(rig, rig.item).json()["record_id"]
    places = rig.gateway.store.answer_places
    for _ in range(ANSWER_WAITERS_PER_DEVICE):
        assert places.enter(rig.device)
    began = time.monotonic()
    answer = rig.phone.get(f"/api/actions/{record_id}?wait=10")
    assert (answer.status_code, answer.json()["state"]) == (200, "pending")
    assert time.monotonic() - began < 1.0

    second = rig.new_phone()
    rig.pair(second, code="M7RX3N9D", scopes=("review", "queue"))
    other = prepare(rig, rig.item, key=uuid.uuid4().hex, phone=second).json()["record_id"]
    began = time.monotonic()
    assert second.get(f"/api/actions/{other}?wait=0.5").json()["state"] == "pending"
    assert time.monotonic() - began >= 0.4
    assert places.taken == ANSWER_WAITERS_PER_DEVICE  # its place came back


def test_a_stop_releases_held_reads(queue_rig) -> None:
    rig = queue_rig
    thread, out = _in_thread(lambda: rig.outbox("?wait=20"))
    time.sleep(0.3)
    rig.gateway.store.close_waiters()
    thread.join(timeout=5)
    assert not thread.is_alive() and out["seconds"] < 3
    began = time.monotonic()
    rig.outbox("?wait=20")  # stopping: no read is held any more
    assert time.monotonic() - began < 1.0
    rig.gateway.store.open_waiters()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (None, 0.0),
        ("", 0.0),
        ("x", 0.0),
        ("nan", 0.0),
        ("-3", 0.0),
        ("0", 0.0),
        ("2.5", 2.5),
        ("999", OUTBOX_WAIT_MAX),
    ],
)
def test_a_wait_is_a_bounded_number_of_seconds(text, expected) -> None:
    assert wait_seconds(text, OUTBOX_WAIT_MAX) == expected


def test_waiters_are_bounded_and_a_change_before_the_wait_is_never_missed() -> None:
    async def scenario() -> None:
        wakeup = Wakeup(limit=1)
        generation = wakeup.generation
        wakeup.notify()  # committed after the reader looked, before it waited
        assert await wakeup.wait(generation, 5) is True
        generation = wakeup.generation
        first = asyncio.ensure_future(wakeup.wait(generation, 5))
        await asyncio.sleep(0.05)
        began = time.monotonic()
        assert await wakeup.wait(generation, 5) is False  # one more than the bound answers at once
        assert time.monotonic() - began < 0.5
        threading.Thread(target=wakeup.notify).start()  # notified from a store thread
        assert await asyncio.wait_for(first, 2) is True
        assert wakeup.waiting == 0
        assert await wakeup.wait(wakeup.generation, 0.05) is False  # the timeout

    asyncio.run(scenario())
