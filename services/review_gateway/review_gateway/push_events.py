"""PHONE-NOTIFY: decide when a phone notification is sent, and keep the quiet hours (PHONE_NOTIFICATIONS.md).

A loop on a thread of its own looks every ``EVERY_S`` at what the PC last sent and at the rating tasks. What it has
seen is one row in ``push.sqlite3``, written *before* anything is sent: a crash can lose a push, never repeat one.
While no phone is subscribed the row is removed, so the first subscription starts from the state it finds.
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from . import catalog_sections, deferred
from .push_sender import PushSender
from .push_store import PushStore
from .store import Clock, Store, stamp

EVERY_S = 15.0
#: The owner's quiet hours, on the clock of ``notify_zone``.
QUIET_FROM, QUIET_UNTIL = 22, 5
#: The PC asks for the outbox at least every 25 seconds or so. Older news than this says nothing about its queue.
FRESH = timedelta(minutes=3)
OFFLINE_AFTER = timedelta(minutes=10)
#: While the PC's last word was that it is updating itself.
OFFLINE_AFTER_UPDATE = timedelta(minutes=30)
QUIET_QUEUE = timedelta(minutes=5)
#: The queue section's ``held`` that wait for the owner. ``closing``, ``update`` and ``backend`` (Forge starting) pass.
OWNER_HOLDS = frozenset({"gpu", "runtime", "video"})
#: ``runtime`` and ``video`` holds are checked again by the PC and may end by themselves at once.
HELD_FOR = timedelta(minutes=2)
#: A pause is the owner's own, or a script's, and is no trouble. Left in place with jobs waiting for this long it is told
#: once: a forgotten pause looks like a working queue from everywhere else.
PAUSED_FOR = timedelta(minutes=30)
_LOG = logging.getLogger("review_gateway")


def quiet(now: datetime, zone: ZoneInfo) -> bool:
    hour = now.astimezone(zone).hour
    return hour >= QUIET_FROM or hour < QUIET_UNTIL


def _needs_owner(queue: dict[str, Any]) -> bool:
    """A hold only the owner ends, or (FARM-6A) a Mac job the PC calls late."""

    return queue.get("held") in OWNER_HOLDS or bool((queue.get("mac_hold") or {}).get("late"))


class PushEvents:
    def __init__(
        self, store: Store, pushes: PushStore, sender: PushSender, clock: Clock, zone: str
    ) -> None:
        self.store = store
        self.pushes = pushes
        self.sender = sender
        self.clock = clock
        self.zone = zone
        #: The PC cannot be called away for time in which this gateway was not there to hear it.
        self._listening_since: datetime | None = None

    def run(self, finished: threading.Event) -> None:
        failing = ""
        while not finished.is_set():
            try:
                self.step()
                failing = ""
            except Exception as error:  # noqa: BLE001 - notifications must never harm the gateway
                if failing != type(error).__name__:  # once, not every 15 seconds
                    failing = type(error).__name__
                    _LOG.exception("phone notifications failed; they are tried again")
            finished.wait(EVERY_S)

    def step(self) -> list[str]:
        """One look. Returns the codes given to the sender."""

        now = self.clock()
        if not self.pushes.subscriptions():
            self._listening_since = None
            if self.pushes.event_state() is not None:
                self.pushes.set_event_state(None)
            return []
        zone = ZoneInfo(self.zone)
        if self._listening_since is None:
            self._listening_since = now
        before = self.pushes.event_state()
        state = dict(before or {})
        codes = self._look(state, now, first=before is None)
        collected = state.get("collected", [])
        if quiet(now, zone):
            collected = sorted({*collected, *codes})
            codes = []
        elif collected:
            collected = []
            codes = ["morning_summary", *codes]
        state["collected"] = collected
        if state != before:
            self.pushes.set_event_state(state)
        for code in codes:
            self.sender.send(code)
        return codes

    def _look(self, state: dict[str, Any], now: datetime, *, first: bool) -> list[str]:
        """Bring ``state`` up to date and return the new events; the ``first`` look only takes note."""

        with self.store.connection() as db:
            seen_at = deferred.presence(db)["pc_seen_at"]
            section = catalog_sections.get(db, "queue")
            asked = db.execute(
                "SELECT max(ready_at) FROM rating_task WHERE state <> 'withdrawn'"
            ).fetchone()[0]
            row = db.execute("SELECT payload, received_at FROM pc_status WHERE id = 1").fetchone()
        status, received_at = (json.loads(row[0]), row[1]) if row else ({}, None)
        queue = section["body"] if section else {}
        codes = []

        if asked and asked > state.get("asked", ""):
            state["asked"] = asked
            codes.append("needs_you")

        runs = (status.get("runs") or {}).get("last_finished_at")
        if runs and runs != state.get("run"):
            state["run"] = runs
            codes.append("run_finished")

        seen = _at(seen_at)
        fresh = seen is not None and now - seen <= FRESH
        if first and _needs_owner(queue):
            state |= {"held_since": stamp(now), "held_told": True}  # not news to a new subscriber
        if self._trouble(state, queue, now, fresh):
            codes.append("job_trouble")
        if self._paused(state, queue, now, fresh):
            codes.append("queue_paused")
        if self._offline(state, status, seen, now, first):
            codes.append("pc_offline")
        received = _at(received_at)
        known = fresh and received is not None and now - received <= FRESH
        if self._queue_quiet(state, status.get("queue") or {}, queue, now, known):
            codes.append("queue_quiet")
        return [] if first else codes

    @staticmethod
    def _trouble(state: dict[str, Any], queue: dict[str, Any], now: datetime, fresh: bool) -> bool:
        failed = max(
            (entry["at"] for entry in queue.get("finished", []) if entry["status"] == "failed"),
            default="",
        )
        new = failed > state.get("failed", "")
        if new:
            state["failed"] = failed
        if not fresh:
            return new  # an old hold says nothing; a failure stays true
        if not _needs_owner(queue):
            state.pop("held_since", None)
            state.pop("held_told", None)
        elif now - _at(state.setdefault("held_since", stamp(now))) >= HELD_FOR:
            state["stalled"] = True
            new = new or not state.get("held_told")
            state["held_told"] = True
        return new

    @staticmethod
    def _paused(state: dict[str, Any], queue: dict[str, Any], now: datetime, fresh: bool) -> bool:
        """Once for each pause that has kept jobs waiting for ``PAUSED_FOR``, counted from when it was first seen so."""

        if not fresh:
            return False  # old news: the PC may have resumed since
        if not (queue.get("paused") and queue.get("queued_total", 0) > 0):
            state.pop("paused_since", None)
            state.pop("paused_told", None)
            return False
        waited = now - _at(state.setdefault("paused_since", stamp(now)))
        if waited < PAUSED_FOR or state.get("paused_told"):
            return False
        state["paused_told"] = True
        return True

    def _offline(
        self,
        state: dict[str, Any],
        status: dict[str, Any],
        seen: datetime | None,
        now: datetime,
        first: bool,
    ) -> bool:
        if seen is None:
            return False  # no PC was ever there
        updating = (status.get("update") or {}).get("state") == "in_progress"
        limit = OFFLINE_AFTER_UPDATE if updating else OFFLINE_AFTER
        if now - seen <= FRESH:
            state["offline"] = False
        elif first and now - seen > OFFLINE_AFTER:
            state["offline"] = True
        elif not state.get("offline") and now - max(seen, self._listening_since or now) > limit:
            state["offline"] = True
            return True
        return False

    @staticmethod
    def _queue_quiet(
        state: dict[str, Any],
        view: dict[str, Any],
        queue: dict[str, Any],
        now: datetime,
        known: bool,
    ) -> bool:
        idle = known and view.get("state") == "idle" and view.get("queued") == 0
        if known and view.get("state") == "running":
            state["busy"] = True
            state.pop("stalled", None)
        if not idle or not state.get("busy"):
            state.pop("idle_since", None)
            return False
        if now - _at(state.setdefault("idle_since", stamp(now))) <= QUIET_QUEUE:
            return False
        state["busy"] = False
        last = max(queue.get("finished", []), key=lambda entry: entry["at"], default={})
        return not state.pop("stalled", False) and last.get("status") != "failed"


def _at(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None
