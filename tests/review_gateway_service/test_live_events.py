"""PHONE-UX-20: ``GET /api/events`` tells a phone which part of the gateway changed, and is bounded in every way.

The stream itself is driven at the ASGI level (the test client only returns whole responses); what each write raises
is read from ``Store.events``, which is all the stream sends.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid

import pytest
from review_gateway import event_routes
from review_gateway.events import NAMES, STREAMS, STREAMS_PER_DEVICE, TOPICS, Events

from tests.review_gateway_service import rating_samples
from tests.review_gateway_service.conftest import SCHEMA_VERSION
from tests.review_gateway_service.test_actions import prepare
from tests.review_gateway_service.test_catalog_sections import put, section
from tests.review_gateway_service.test_offline_queue import send_catalog
from tests.review_gateway_service.test_remote_update import request, status

RUN = "20261125_101500_pack"
LISTS = {"lists", f"run/{RUN}"}


class Stream:
    """One open ``/api/events`` request against the phone app, as the server would run it."""

    def __init__(self, rig, phone=None) -> None:
        phone = phone or rig.phone
        cookie = "; ".join(f"{c.name}={c.value}" for c in phone.cookies.jar)
        self.app = rig.gateway.phone_app()
        self.scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "https",
            "path": "/api/events",
            "raw_path": b"/api/events",
            "root_path": "",
            "query_string": b"",
            "headers": [
                (b"host", b"gateway.test"),
                (b"x-review-gateway", b"1"),
                (b"cookie", cookie.encode()),
            ],
            "client": ("127.0.0.1", 1),
            "server": ("gateway.test", 443),
        }
        self.sent: asyncio.Queue = asyncio.Queue()
        self.hang_up = asyncio.Event()
        self.stalled = False

    async def __aenter__(self) -> Stream:
        asked = False

        async def receive():
            nonlocal asked
            if not asked:
                asked = True
                return {"type": "http.request", "body": b"", "more_body": False}
            await self.hang_up.wait()
            return {"type": "http.disconnect"}

        async def send(message) -> None:
            if self.stalled:
                await asyncio.Event().wait()
            await self.sent.put(message)

        self.task = asyncio.create_task(self.app(self.scope, receive, send))
        self.start = await asyncio.wait_for(self.sent.get(), 5)
        return self

    async def __aexit__(self, *_exc) -> None:
        self.hang_up.set()
        await asyncio.wait_for(self.task, 5)

    async def frame(self, timeout: float = 5) -> tuple[str, dict]:
        message = await asyncio.wait_for(self.sent.get(), timeout)
        text = message["body"].decode()
        assert text.endswith("\n\n")
        if text.startswith(":"):
            return "beat", {}
        event, data = text.strip().split("\n")
        return event.removeprefix("event: "), json.loads(data.removeprefix("data: "))


def told(rig, write) -> set[str]:
    """The topics that ``write`` raises."""

    events = rig.gateway.store.events
    number, _counters = events.counters()
    write()
    return set(events.since(number)[1])


@pytest.fixture
def paired(rig):
    rig.device = rig.pair(scopes=("review", "queue", "admin"))
    return rig


# --- the session check --------------------------------------------------------------------------------------------


def test_the_stream_needs_the_header_and_an_enrolled_phone(rig) -> None:
    assert rig.phone.get("/api/events").status_code == 401
    item = rig.publish()
    device = rig.pair()
    bare = rig.client(rig.gateway.phone_app())
    bare.cookies.update(rig.phone.cookies)
    assert bare.get("/api/events").status_code == 403
    assert rig.decide(item).is_success
    rig.gateway.store.revoke_device(device)
    assert rig.phone.get("/api/events").status_code == 401
    assert rig.gateway.store.events.streams == 0


def test_the_sync_side_has_no_stream(rig) -> None:
    assert rig.sync.get("/api/events").status_code == 404


def test_a_head_request_holds_no_stream(paired) -> None:
    assert paired.phone.head("/api/events").status_code == 200
    assert paired.gateway.store.events.streams == 0


# --- the stream ---------------------------------------------------------------------------------------------------


def test_a_change_is_told_at_once_by_topic_and_number_only(paired) -> None:
    async def scenario() -> None:
        async with Stream(paired) as stream:
            assert stream.start["status"] == 200
            headers = dict(stream.start["headers"])
            assert headers[b"content-type"].startswith(b"text/event-stream")
            assert b"no-store" in headers[b"cache-control"]
            assert b"content-length" not in headers
            event, counters = await stream.frame()
            assert event == "hello" and set(counters) == set(TOPICS)
            began = time.monotonic()
            item = await asyncio.to_thread(paired.publish)
            event, changed = await stream.frame()
            assert time.monotonic() - began < 2
            assert event == "changed" and set(changed) == LISTS
            assert all(type(number) is int for number in changed.values())
            assert item["library_id"] not in json.dumps(changed)

    asyncio.run(scenario())


def test_a_change_between_two_frames_is_told_in_the_next(paired) -> None:
    async def scenario() -> None:
        events = paired.gateway.store.events
        async with Stream(paired) as stream:
            await stream.frame()
            events.raised("queue")
            assert set((await stream.frame())[1]) == {"queue"}
            events.raised("lists")  # within GAP of the last frame
            events.raised("status")
            assert set((await stream.frame())[1]) == {"lists", "status"}

    asyncio.run(scenario())


def test_a_quiet_stream_shows_signs_of_life_and_ends_with_bye(paired, monkeypatch) -> None:
    monkeypatch.setattr(event_routes, "HEARTBEAT", 0.1)
    monkeypatch.setattr(event_routes, "LIFE", 0.5)
    response = paired.phone.get("/api/events")
    assert response.status_code == 200
    frames = response.text.split("\n\n")
    assert frames[0].startswith("event: hello\n")
    assert frames.count(": beat") >= 2
    assert frames[-2:] == ["event: bye\ndata: {}", ""]
    assert paired.gateway.store.events.streams == 0


def test_the_bounds_are_the_ones_the_phone_counts_on() -> None:
    assert event_routes.HEARTBEAT == 20
    assert event_routes.LIFE == 300
    assert (STREAMS_PER_DEVICE, STREAMS) == (4, 24)


def test_one_phone_and_the_gateway_have_a_limited_number_of_streams(paired) -> None:
    async def scenario() -> None:
        events = paired.gateway.store.events
        async with Stream(paired):
            for _ in range(STREAMS_PER_DEVICE - 1):
                assert events.enter(paired.device)
            refused = await asyncio.to_thread(paired.phone.get, "/api/events")
            assert refused.status_code == 429
            assert refused.json()["error"] == "too_many_streams"
            for _ in range(STREAMS_PER_DEVICE - 1):
                events.leave(paired.device)
            for number in range(STREAMS - 1):
                assert events.enter(f"other-{number}")
            assert (await asyncio.to_thread(paired.phone.get, "/api/events")).status_code == 429
            # A phone without a stream still gets its first, however many the others hold.
            assert events.enter("newcomer")
            assert not events.enter("newcomer")

    asyncio.run(scenario())


def test_a_phone_that_hangs_up_gives_its_place_back(paired) -> None:
    async def scenario() -> None:
        async with Stream(paired) as stream:
            await stream.frame()
            assert paired.gateway.store.events.streams == 1
        assert paired.gateway.store.events.streams == 0
        assert paired.gateway.store.events.changed.waiting == 0

    asyncio.run(scenario())


def test_a_phone_that_stops_reading_is_dropped_at_the_end_of_its_life(paired, monkeypatch) -> None:
    monkeypatch.setattr(event_routes, "HEARTBEAT", 0.1)
    monkeypatch.setattr(event_routes, "LIFE", 0.3)

    async def scenario() -> None:
        async with Stream(paired) as stream:
            stream.stalled = True
            await asyncio.wait_for(asyncio.shield(stream.task), 5)
            assert paired.gateway.store.events.streams == 0

    asyncio.run(scenario())


def test_revoking_the_phone_ends_its_stream_without_telling_it_more(paired) -> None:
    async def scenario() -> None:
        async with Stream(paired) as stream:
            await stream.frame()
            await asyncio.to_thread(paired.gateway.store.revoke_device, paired.device)
            assert await stream.frame() == ("bye", {})
            await asyncio.wait_for(asyncio.shield(stream.task), 5)

    asyncio.run(scenario())


def test_stopping_the_service_ends_the_stream(paired) -> None:
    async def scenario() -> None:
        async with Stream(paired) as stream:
            await stream.frame()
            paired.gateway.store.close_waiters()
            assert await stream.frame() == ("bye", {})
        paired.gateway.store.open_waiters()

    asyncio.run(scenario())


# --- an event for each kind of write ------------------------------------------------------------------------------


def test_a_published_item_is_told_once_it_can_be_shown(paired) -> None:
    manifest, blobs = paired.manifest()
    assert told(paired, lambda: paired.sync.post("/sync/v1/items", json=manifest)) == set()
    *first, last = blobs.items()
    for digest, data in first:
        assert (
            told(paired, lambda d=digest, b=data: paired.sync.put(f"/sync/v1/media/{d}", content=b))
            == set()
        )
    assert (
        told(paired, lambda: paired.sync.put(f"/sync/v1/media/{last[0]}", content=last[1])) == LISTS
    )
    assert told(paired, lambda: paired.sync.post("/sync/v1/items", json=manifest)) == set()
    manifest["display"]["seed"] = 43
    assert told(paired, lambda: paired.sync.post("/sync/v1/items", json=manifest)) == LISTS


def test_a_batch_item_names_its_batch_list(paired) -> None:
    batch = {"batch_id": str(uuid.uuid4()), "name": "Lighthouses"}
    topics = told(paired, lambda: paired.publish("two", batch=batch))
    assert topics == {"lists", f"run/batch:{batch['batch_id']}"}


def test_a_decision_and_its_answer_are_told(paired) -> None:
    item = paired.publish()
    sent = {}
    assert told(paired, lambda: sent.update(paired.decide(item).json())) == LISTS
    paired.outbox()
    assert told(paired, lambda: paired.acknowledge(sent["record_id"])) == LISTS | {"actions"}
    assert "actions" in told(paired, lambda: paired.decide(item, "delete"))


def test_a_withdrawn_item_and_a_new_label_are_told(paired) -> None:
    item = paired.publish()
    named = {"library_id": item["library_id"], "source": "learning"}
    body = {"schema_version": SCHEMA_VERSION, "type": "item_sources", "items": [named]}
    assert told(paired, lambda: paired.sync.post("/sync/v1/item-sources", json=body)) == {
        "lists",
        "run",
    }
    assert told(paired, lambda: paired.sync.post("/sync/v1/item-sources", json=body)) == set()
    assert told(paired, lambda: paired.gateway.store.withdraw([item["library_id"]])) == LISTS


def test_a_request_is_told_when_made_read_by_the_pc_and_answered(paired) -> None:
    item = paired.publish()
    paired.outbox()  # the PC is there
    sent = {}
    assert told(paired, lambda: sent.update(prepare(paired, item).json())) == {"actions"}
    assert told(paired, paired.outbox) == {"actions"}
    assert told(paired, paired.outbox) == set(), "the PC's next look changes nothing"
    assert told(paired, lambda: paired.acknowledge(sent["record_id"])) == {"actions"}


def test_the_pc_coming_back_is_told(paired) -> None:
    assert told(paired, paired.outbox) == {"status"}
    paired.clock.advance(seconds=30)
    assert told(paired, paired.outbox) == set()
    paired.clock.advance(minutes=10)
    assert told(paired, paired.outbox) == {"status"}


def test_the_pc_s_state_and_an_update_request_are_told(paired) -> None:
    def send(**changes):
        return lambda: paired.sync.put("/sync/v1/pc-status", json=status(paired, **changes))

    assert told(paired, send()) == {"status"}
    assert told(paired, send(published_at=paired.clock.stamp(seconds=60))) == set()
    assert told(paired, send(queue={"state": "paused", "queued": 2})) == {"status"}
    assert told(paired, lambda: request(paired)) == {"status", "actions"}


def test_the_pc_s_lists_are_told_by_name_when_they_change(paired) -> None:
    for name, topic in (("settings", "catalog/settings"), ("queue", "queue")):
        sent = section(paired, name=name, body=None if name == "settings" else {})
        call = lambda s=sent: paired.gateway.store.set_catalog_section(s)  # noqa: E731
        assert told(paired, call) == {topic}
        assert told(paired, call) == set(), "the same revision again"
        sent["revision"] = "f" * 64
        assert told(paired, call) == {topic}
    assert put(paired, section(paired)).status_code == 200


def test_the_choice_catalog_is_told_when_more_than_its_dates_change(paired) -> None:
    assert told(paired, lambda: send_catalog(paired)) == {"catalog/choices", "status"}
    later = {"published_at": "2026-11-25T12:05:00Z", "models_as_of": "2026-11-25T12:04:00Z"}
    assert told(paired, lambda: send_catalog(paired, **later)) == set()
    assert told(paired, lambda: send_catalog(paired, image_backend_ready=False)) == {
        "catalog/choices",
        "status",
    }


def test_a_rating_task_is_told_when_it_can_be_opened(paired) -> None:
    task = rating_samples.pair_task()
    assert told(paired, lambda: rating_samples.publish(paired, task)) == {"lists"}
    assert told(paired, lambda: rating_samples.publish(paired, task)) == set()


def test_the_pc_answer_to_a_rating_set_is_told_once(paired) -> None:
    task = rating_samples.pair_task()
    rating_samples.publish(paired, task)
    for item_id in ("p01", "p02"):
        answer = {"item_id": item_id, "clip_id": "", "values": {"motion": "A", "stable": "A"}}
        path = f"/api/rating/tasks/{task['task_id']}/answers"
        assert paired.phone.post(path, json=answer).is_success
    key = {"idempotency_key": "told-once-test-0001"}
    sent = paired.phone.post(f"/api/rating/tasks/{task['task_id']}/submit", json=key).json()
    answer = rating_samples.acknowledgement(sent["submission_id"])

    def acknowledge() -> None:
        assert paired.sync.post("/sync/v1/rating-acknowledgements", json=answer).is_success

    assert told(paired, acknowledge) == {"lists"}
    assert told(paired, acknowledge) == set()


# --- the counters -------------------------------------------------------------------------------------------------


def test_numbers_only_grow_and_start_at_the_clock() -> None:
    events = Events()
    number, counters = events.counters()
    assert abs(number - time.time() * 1000) < 60_000, "a restarted gateway never repeats a number"
    events.raised("lists", "run/a")
    latest, changed = events.since(number)
    assert latest > number and changed == {"lists": latest, "run/a": latest}
    assert events.since(latest) == (latest, {})
    assert events.counters()[1]["queue"] == counters["queue"]


def test_a_reader_too_far_behind_for_the_names_is_told_only_the_topic() -> None:
    events = Events()
    number, _counters = events.counters()
    for index in range(NAMES + 1):
        events.raised(f"run/{index}")
    latest, changed = events.since(number)
    assert changed == {"run": latest}
    assert events.since(latest - 1) == (latest, {f"run/{NAMES}": latest})
    events.raised("run", "run/x")
    assert set(events.since(latest)[1]) == {"run"}, "an unnamed change stands for every list"
