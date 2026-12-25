"""PHONE-NOTIFY: when a notification is sent, the quiet hours and what survives a restart. Nothing leaves the process."""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pytest
from review_gateway import catalog_sections, deferred, push_events
from review_gateway.push_sender import PushSender
from review_gateway.store import stamp

from tests.review_gateway_service.test_deleted_lane import entry, list_deleted, purge, seen_in_lists


class Sender:
    def __init__(self) -> None:
        self.sent: list[str] = []

    def send(self, code: str) -> dict[str, int]:
        self.sent.append(code)
        return {}


class House:
    """The PC as the gateway knows it, and one look of the loop at a time."""

    def __init__(self, rig, clock) -> None:
        self.rig, self.clock = rig, clock
        self.sender = Sender()
        self.here = True
        self.status = {"queue": {"state": "idle", "queued": 0}, "update": {"state": "idle"}}
        self.queue = {"held": "", "finished": []}
        self.restart()

    def restart(self) -> None:
        gateway = self.rig.gateway
        self.loop = push_events.PushEvents(
            gateway.store, gateway.pushes, self.sender, self.clock, "America/New_York"
        )

    def subscribe(self) -> None:
        self.rig.gateway.pushes.put("phone", ("https://fcm.googleapis.com/x", "k", "a"), "key")

    def look(self, **delta: float) -> list[str]:
        """Let ``delta`` pass with the PC reporting as it does, then look."""

        self.clock.advance(**delta)
        if self.here:
            now = stamp(self.clock())
            with self.rig.gateway.store.write() as db:
                deferred.pc_seen(db, self.clock(), now)
                catalog_sections.put(db, {"name": "queue", "body": self.queue}, now)
            self.rig.gateway.store.set_pc_status(self.status)
        self.sender.sent.clear()
        self.loop.step()
        return list(self.sender.sent)

    def state(self, state: str, queued: int = 0) -> None:
        self.status = {**self.status, "queue": {"state": state, "queued": queued}}

    def ended(self, status: str) -> None:
        entry = {"status": status, "at": stamp(self.clock())}
        self.queue = {**self.queue, "finished": [entry, *self.queue["finished"]][:20]}

    def task(self, name: str) -> None:
        now = stamp(self.clock())
        with self.rig.gateway.store.write() as db:
            columns = [row[1] for row in db.execute("PRAGMA table_info(rating_task)")]
            values = {"task_id": name, "state": "open", "ready_at": now}
            db.execute(
                f"INSERT INTO rating_task ({','.join(columns)}) VALUES ({','.join('?' * len(columns))})",
                [values.get(column, now) for column in columns],
            )


@pytest.fixture
def house(rig, clock, monkeypatch) -> House:
    # 12:00 UTC is 07:00 here; only the clock-change tests need real zone data.
    monkeypatch.setattr(push_events, "ZoneInfo", lambda _name: timezone(timedelta(hours=-5)))
    clock.now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    made = House(rig, clock)
    made.subscribe()
    assert made.look() == []
    return made


def test_nothing_runs_without_a_phone_and_nothing_old_is_told_to_the_first(
    rig, clock, monkeypatch
) -> None:
    house = House(rig, clock)
    house.task("old-task")
    house.ended("failed")
    house.queue["held"] = "gpu"
    house.status["runs"] = {"version": 1, "last_finished_at": stamp(clock())}
    assert house.look() == [] and rig.gateway.pushes.event_state() is None

    monkeypatch.setattr(push_events, "ZoneInfo", lambda _name: UTC)
    house.subscribe()
    assert house.look(seconds=15) == []
    assert house.look(minutes=1) == [] and house.look(minutes=2) == []
    rig.gateway.pushes.remove("phone")
    house.look(seconds=15)
    assert rig.gateway.pushes.event_state() is None


def test_a_new_rating_task_needs_you_once(house) -> None:
    house.task("one")
    assert house.look(seconds=15) == ["needs_you"]
    assert house.look(seconds=15) == []
    house.restart()
    assert house.look(seconds=15) == []
    house.clock.advance(seconds=1)
    house.task("two")
    assert house.look(seconds=15) == ["needs_you"]


def test_a_run_is_told_once_and_an_older_pc_gives_none(house) -> None:
    assert house.look(seconds=15) == []
    house.status["runs"] = {"version": 1, "last_finished_at": stamp(house.clock())}
    assert house.look(seconds=15) == ["run_finished"]
    house.restart()
    assert house.look(seconds=15) == []


def test_a_failed_job_is_told_once(house) -> None:
    house.ended("completed")
    assert house.look(seconds=15) == []
    house.ended("failed")
    assert house.look(seconds=15) == ["job_trouble"]
    house.ended("completed")
    house.restart()
    assert house.look(seconds=15) == []


@pytest.mark.parametrize("held", ["gpu", "runtime", "video"])
def test_a_hold_that_needs_the_owner_is_trouble_once(house, held) -> None:
    house.queue["held"] = held
    assert house.look(seconds=15) == []
    assert house.look(minutes=2) == ["job_trouble"]
    assert house.look(minutes=2) == []
    house.queue["held"] = ""
    assert house.look(seconds=15) == []
    house.queue["held"] = held
    assert house.look(seconds=15) == [] and house.look(minutes=2) == ["job_trouble"]


def test_a_late_mac_job_is_trouble_once_and_one_in_time_is_not(house) -> None:
    house.queue["mac_hold"] = {"late": False}
    assert house.look(seconds=15) == [] and house.look(minutes=3) == []
    house.queue["mac_hold"] = {"late": True}
    assert house.look(seconds=15) == [] and house.look(minutes=2) == ["job_trouble"]
    assert house.look(minutes=2) == []


@pytest.mark.parametrize("held", ["closing", "update", "backend"])
def test_other_holds_are_not_trouble(house, held) -> None:
    house.queue["held"] = held
    assert house.look(seconds=15) == [] and house.look(minutes=30) == []


def test_the_pc_goes_away_once_an_absence(house) -> None:
    house.here = False
    assert house.look(minutes=9) == []
    assert house.look(minutes=2) == ["pc_offline"]
    assert house.look(hours=1) == []
    house.here = True
    assert house.look(seconds=15) == []
    house.here = False
    assert house.look(minutes=11) == ["pc_offline"]


def test_an_update_restart_is_not_offline(house) -> None:
    house.status["update"] = {"state": "in_progress", "phase": "restarting"}
    house.look(seconds=15)
    house.here = False
    assert house.look(minutes=20) == []
    assert house.look(minutes=11) == ["pc_offline"]


def test_the_gateways_own_absence_is_not_the_pcs(house) -> None:
    house.here = False
    house.clock.advance(hours=1)
    house.restart()
    assert house.look() == []
    house.here = True
    assert house.look(seconds=15) == []


def test_the_queue_is_quiet_after_five_minutes_once(house) -> None:
    assert house.look(minutes=6) == [] and house.look(minutes=6) == []  # it never ran
    house.state("running")
    house.look(seconds=15)
    house.ended("completed")
    house.state("idle")
    assert house.look(seconds=15) == [] and house.look(minutes=5) == []
    house.restart()
    assert house.look(seconds=15) == ["queue_quiet"]
    assert house.look(minutes=10) == []


def test_a_queue_that_waits_or_stopped_badly_is_not_quiet(house) -> None:
    house.state("running")
    house.look(seconds=15)
    house.state("idle", queued=2)
    assert house.look(seconds=15) == [] and house.look(minutes=6) == []
    house.ended("failed")
    house.state("idle")
    assert house.look(seconds=15) == ["job_trouble"]
    assert house.look(minutes=6) == []


def test_a_stalled_queue_that_is_emptied_is_not_quiet(house) -> None:
    house.state("running")
    house.look(seconds=15)
    house.state("held", queued=2)
    house.queue["held"] = "runtime"
    house.look(seconds=15)
    assert house.look(minutes=2) == ["job_trouble"]
    house.queue["held"] = ""
    house.state("idle")
    assert house.look(seconds=15) == [] and house.look(minutes=6) == []


def test_an_absent_pc_stops_the_quiet_timer(house) -> None:
    house.state("running")
    house.look(seconds=15)
    house.state("idle")
    house.look(seconds=15)
    house.here = False
    assert house.look(minutes=6) == []
    house.here = True
    assert house.look(seconds=15) == [] and house.look(minutes=4) == []


def test_quiet_hours_collect_and_one_summary_follows(house) -> None:
    house.clock.now = datetime(2026, 12, 2, 2, 59, tzinfo=UTC)  # 21:59
    house.ended("failed")
    assert house.look() == ["job_trouble"]
    house.ended("completed")
    house.task("night")
    assert house.look(minutes=1) == []  # 22:00
    house.status["runs"] = {"version": 1, "last_finished_at": "2026-12-02T04:00:00Z"}
    assert house.look(minutes=5) == []
    house.restart()
    house.clock.now = datetime(2026, 12, 2, 9, 59, tzinfo=UTC)
    assert house.look() == []
    assert house.look(minutes=1) == ["morning_summary"]  # 05:00
    assert house.look(minutes=1) == []


def test_a_night_without_events_has_no_summary(house) -> None:
    house.clock.now = datetime(2026, 12, 2, 4, 0, tzinfo=UTC)
    assert house.look() == []
    house.clock.now = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)
    assert house.look() == []


@pytest.mark.parametrize(
    ("starts", "ends"),
    [
        ("2027-03-14T03:00", "2027-03-14T09:00"),  # the night of 6 hours: 22:00 EST to 05:00 EDT
        ("2026-11-01T02:00", "2026-11-01T10:00"),  # the night of 8 hours: 22:00 EDT to 05:00 EST
        ("2026-12-02T03:00", "2026-12-02T10:00"),
        ("2026-07-02T02:00", "2026-07-02T09:00"),
    ],
)
def test_quiet_hours_follow_both_clock_changes(starts, ends) -> None:
    try:
        zone = ZoneInfo("America/New_York")
    except ZoneInfoNotFoundError:
        pytest.skip("no zone data here; requirements-dev.txt brings it")
    first, last = (datetime.fromisoformat(text).replace(tzinfo=UTC) for text in (starts, ends))
    minute = timedelta(minutes=1)
    assert not push_events.quiet(first - minute, zone) and not push_events.quiet(last, zone)
    while first < last:
        assert push_events.quiet(first, zone), first
        first += minute


def test_a_failing_look_ends_in_the_log_once(house, monkeypatch, caplog) -> None:
    finished = threading.Event()
    looks = []

    def fail() -> None:
        looks.append(1)
        if len(looks) == 3:
            finished.set()
        raise RuntimeError("broken")

    monkeypatch.setattr(push_events, "EVERY_S", 0)
    monkeypatch.setattr(house.loop, "step", fail)
    house.loop.run(finished)
    assert len(looks) == 3
    assert caplog.text.count("phone notifications failed") == 1


def test_what_was_seen_is_kept_before_it_is_sent(house, monkeypatch) -> None:
    def crash(_code: str) -> None:
        raise OSError

    house.task("one")
    with monkeypatch.context() as patch:
        patch.setattr(house.sender, "send", crash)
        with pytest.raises(OSError):
            house.look(seconds=15)
    house.restart()
    assert house.look(seconds=15) == []


def test_the_contract_takes_runs_and_the_gateway_says_so(rig) -> None:
    from review_gateway.phone_contract import FEATURES

    assert "pc_runs" in FEATURES
    status = {
        "schema_version": "stablenew.review-gateway-sync.v1",
        "type": "pc_status",
        "published_at": rig.clock.stamp(),
        "checkout": {},
        "queue": {"state": "idle", "queued": 0},
        "remote_update_enabled": False,
        "update": {"state": "idle"},
        "runs": {"version": 1, "last_finished_at": rig.clock.stamp()},
    }
    answer = rig.sync.put("/sync/v1/pc-status", json=status)
    assert answer.status_code < 300, answer.text


def test_the_deleted_lane_and_its_new_copies_notify_nobody(house) -> None:
    house.rig.pair(scopes=("review", "queue"))
    item = purge(house.rig, "one")
    house.look()

    assert list_deleted(house.rig, entry(item, note="private words")).status_code == 200
    assert house.look(seconds=15) == []
    house.rig.publish("one")
    assert house.look(seconds=15) == [] and house.look(minutes=6) == []
    assert seen_in_lists(house.rig) == []

    list_deleted(house.rig)
    house.rig.gateway.retention()
    assert house.look(seconds=15) == []


def test_a_delete_note_is_in_no_notification(house) -> None:
    messages: list[bytes] = []

    class Recorder(PushSender):
        def _send_one(self, subscription, message: bytes) -> str:
            messages.append(message)
            return "sent"

    pushes = house.rig.gateway.pushes
    house.rig.pair(scopes=("review", "queue"))
    item = purge(house.rig, "one")
    house.look()
    list_deleted(house.rig, entry(item, note="private words"))
    house.rig.publish("one")
    house.loop.sender = Recorder(
        SimpleNamespace(enrolled=lambda _device: True),
        pushes,
        SimpleNamespace(public=lambda: "key"),
        house.clock,
    )

    house.task("another")  # something else to tell, while the lane and its note are here
    house.look(seconds=15)

    assert messages and all(b"private" not in message for message in messages)
    assert "private" not in json.dumps(pushes.event_state())


def test_a_pause_left_with_jobs_waiting_is_told_once_after_half_an_hour(house) -> None:
    house.queue |= {"paused": True, "queued_total": 3}
    assert house.look(seconds=15) == [] and house.look(minutes=29) == []
    assert house.look(minutes=1) == ["queue_paused"]
    assert house.look(minutes=40) == []
    house.restart()
    assert house.look(minutes=40) == []

    house.queue["paused"] = False
    assert house.look(seconds=15) == []
    house.queue["paused"] = True
    assert house.look(seconds=15) == [] and house.look(minutes=30) == ["queue_paused"]


def test_a_pause_with_nothing_waiting_or_a_short_one_is_not_told(house) -> None:
    house.queue |= {"paused": True, "queued_total": 0}
    assert house.look(seconds=15) == [] and house.look(minutes=45) == []
    house.queue["queued_total"] = 2  # the half hour starts when work is first seen waiting
    assert house.look(seconds=15) == [] and house.look(minutes=20) == []
    house.queue["paused"] = False
    assert house.look(minutes=20) == []


def test_a_pause_seen_before_the_pc_went_away_is_not_told_from_old_news(house) -> None:
    house.queue |= {"paused": True, "queued_total": 3}
    assert house.look(seconds=15) == []
    house.here = False
    assert "queue_paused" not in house.look(minutes=45)
