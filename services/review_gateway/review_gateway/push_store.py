"""PHONE-NOTIFY: which phones asked for notifications, in ``push.sqlite3`` beside the review database.

One row a phone: where its push service takes messages and the phone's own public keys. An endpoint is untrusted text
from a phone, so only ``checked`` ones are stored. Losing the file only turns notifications off until the app is
opened again. The file holds no content: a sent row is a phone, a fixed code and a time, kept for a day.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .errors import GatewayError
from .push_crypto import is_public_point, unb64
from .store import Clock, stamp

#: Every push service this gateway may ever contact: Chrome's and Apple's. A phone cannot add one (PHONE_NOTIFICATIONS.md).
HOSTS = ("fcm.googleapis.com", "web.push.apple.com")
# The whole address: one of the hosts, no port, no user, no query, no fragment.
_ENDPOINT = re.compile(
    r"https://(" + "|".join(re.escape(host) for host in HOSTS) + r")(/[A-Za-z0-9._~:/=%+-]{1,1000})"
)
#: A phone may change its subscription this often in an hour, and is sent at most this many pushes in one.
CHANGES_AN_HOUR = 20
SENDS_AN_HOUR = 12
#: The same code goes to the same phone at most once in this time.
SAME_CODE = timedelta(minutes=1)
_HOUR = timedelta(hours=1)
_KEPT = timedelta(days=1)

_TABLES = """
CREATE TABLE IF NOT EXISTS subscription (
    device_id TEXT PRIMARY KEY, endpoint TEXT NOT NULL UNIQUE, p256dh TEXT NOT NULL, auth TEXT NOT NULL,
    vapid TEXT NOT NULL, created_at TEXT NOT NULL, wait_until TEXT
);
CREATE TABLE IF NOT EXISTS sent (device_id TEXT NOT NULL, code TEXT NOT NULL, at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS sent_device ON sent (device_id, at);
CREATE TABLE IF NOT EXISTS switch (id INTEGER PRIMARY KEY CHECK (id = 1), allowed INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS event_state (id INTEGER PRIMARY KEY CHECK (id = 1), payload TEXT NOT NULL);
"""
_CHANGE = "-change"  # in ``sent.code``: a change of the subscription, for its own limit


@dataclass(frozen=True)
class Subscription:
    device_id: str
    endpoint: str = field(repr=False)
    p256dh: str = field(repr=False)
    auth: str = field(repr=False)


def split_endpoint(endpoint: object) -> tuple[str, str]:
    """``(host, path)`` of an endpoint on one of ``HOSTS``; ``ValueError`` for every other text."""

    found = _ENDPOINT.fullmatch(endpoint) if isinstance(endpoint, str) else None
    if found is None:
        raise ValueError("not an allowed push endpoint")
    return found[1], found[2]


def checked(body: dict[str, Any]) -> tuple[str, str, str]:
    """``PushSubscription.toJSON()`` as ``(endpoint, p256dh, auth)``; anything else is refused without an echo."""

    keys = body.get("keys")
    try:
        if body.keys() - {"expirationTime"} != {"endpoint", "keys"}:
            raise ValueError("members")
        if not isinstance(keys, dict) or keys.keys() != {"p256dh", "auth"}:
            raise ValueError("keys")
        if not all(isinstance(value, str) and len(value) <= 100 for value in keys.values()):
            raise ValueError("keys")
        split_endpoint(body["endpoint"])
        if not is_public_point(unb64(keys["p256dh"])) or len(unb64(keys["auth"])) != 16:
            raise ValueError("keys")
    except ValueError:
        raise GatewayError(422, "invalid_subscription") from None
    return body["endpoint"], keys["p256dh"], keys["auth"]


class PushStore:
    def __init__(self, database: Path, clock: Clock) -> None:
        self.database = Path(database)
        self.database.parent.mkdir(parents=True, exist_ok=True)
        self.clock = clock
        with self._connection() as db:
            db.executescript(_TABLES)

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.database, timeout=10, isolation_level=None)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            yield db

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
            except BaseException:
                db.execute("ROLLBACK")
                raise
            db.execute("COMMIT")

    def put(self, device_id: str, subscription: tuple[str, str, str], vapid: str) -> str:
        """Add or replace this phone's subscription, made with the public key ``vapid``."""

        now = self.clock()
        with self._write() as db:
            held = db.execute(
                "SELECT endpoint, p256dh, auth, vapid FROM subscription WHERE device_id = ?",
                (device_id,),
            ).fetchone()
            if held == (*subscription, vapid):
                return "unchanged"
            changes = db.execute(
                "SELECT count(*) FROM sent WHERE device_id = ? AND code = ? AND at > ?",
                (device_id, _CHANGE, stamp(now - _HOUR)),
            ).fetchone()[0]
            if changes >= CHANGES_AN_HOUR:
                raise GatewayError(429, "too_many_changes")
            # The same browser paired again is a new phone with the endpoint it had.
            db.execute(
                "DELETE FROM subscription WHERE device_id = ? OR endpoint = ?",
                (device_id, subscription[0]),
            )
            db.execute(
                "INSERT INTO subscription VALUES (?, ?, ?, ?, ?, ?, NULL)",
                (device_id, *subscription, vapid, stamp(now)),
            )
            db.execute("INSERT INTO sent VALUES (?, ?, ?)", (device_id, _CHANGE, stamp(now)))
        return "stored" if held is None else "replaced"

    def remove(self, device_id: str, endpoint: str | None = None) -> bool:
        """Forget a phone's subscription; with ``endpoint``, only while it is still that one."""

        with self._write() as db:
            gone = db.execute(
                "DELETE FROM subscription WHERE device_id = ? AND endpoint = COALESCE(?, endpoint)",
                (device_id, endpoint),
            )
        return gone.rowcount == 1

    def subscribed(self, device_id: str, vapid: str) -> bool:
        with self._connection() as db:
            row = db.execute(
                "SELECT 1 FROM subscription WHERE device_id = ? AND vapid = ?", (device_id, vapid)
            ).fetchone()
        return row is not None

    def subscriptions(self) -> list[tuple[Subscription, str]]:
        """Every subscription with the public key it was made with."""

        with self._connection() as db:
            rows = db.execute(
                "SELECT device_id, endpoint, p256dh, auth, vapid FROM subscription ORDER BY device_id"
            ).fetchall()
        return [(Subscription(*row[:4]), row[4]) for row in rows]

    def allowed(self) -> bool:
        """The PC's switch for all phones; on until the PC turns it off."""

        with self._connection() as db:
            row = db.execute("SELECT allowed FROM switch").fetchone()
        return row is None or bool(row[0])

    def set_allowed(self, allowed: bool) -> None:
        with self._write() as db:
            db.execute("INSERT OR REPLACE INTO switch VALUES (1, ?)", (int(allowed),))

    def claim(self, device_id: str, code: str) -> bool:
        """Count one push before it is sent; ``False`` when a limit or the push service's wait says no."""

        now = self.clock()
        with self._write() as db:
            row = db.execute(
                "SELECT wait_until FROM subscription WHERE device_id = ?", (device_id,)
            ).fetchone()
            if row is None or (row[0] is not None and row[0] > stamp(now)):
                return False
            total, same = db.execute(
                "SELECT count(*), COALESCE(sum(code = ? AND at > ?), 0) FROM sent"
                " WHERE device_id = ? AND code <> ? AND at > ?",
                (code, stamp(now - SAME_CODE), device_id, _CHANGE, stamp(now - _HOUR)),
            ).fetchone()
            if same or total >= SENDS_AN_HOUR:
                return False
            db.execute("INSERT INTO sent VALUES (?, ?, ?)", (device_id, code, stamp(now)))
        return True

    def wait(self, device_id: str, until: datetime) -> None:
        with self._write() as db:
            db.execute(
                "UPDATE subscription SET wait_until = ? WHERE device_id = ?",
                (stamp(until), device_id),
            )

    def event_state(self) -> dict[str, Any] | None:
        """What ``push_events`` has already seen and told; ``None`` before the first look."""

        with self._connection() as db:
            row = db.execute("SELECT payload FROM event_state").fetchone()
        return json.loads(row[0]) if row else None

    def set_event_state(self, state: dict[str, Any] | None) -> None:
        with self._write() as db:
            db.execute("DELETE FROM event_state")
            if state is not None:
                db.execute("INSERT INTO event_state VALUES (1, ?)", (json.dumps(state),))

    def retention(self) -> dict[str, int]:
        with self._write() as db:
            removed = db.execute("DELETE FROM sent WHERE at < ?", (stamp(self.clock() - _KEPT),))
        return {"push_sends": removed.rowcount}
