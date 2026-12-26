"""CONTROL-USE-COUNT: the phones' control counts, held until the PC has taken them.

Only fixed names and a count per day, never which phone. A batch a phone sends twice is counted once, and the PC's
batch stays here until the PC says it has it, so nothing is lost while the PC is asleep.
"""

from __future__ import annotations

import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any

from .store import Clock, stamp

#: Days a count or a batch key is kept.
KEPT_DAYS = 90
#: The most rows one batch to the PC holds.
PAGE = 1000
#: The most a count of one name on one day can be.
MOST = 1_000_000
_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS use_pending"
    " (day TEXT, name TEXT, count INTEGER NOT NULL, PRIMARY KEY (day, name))",
    "CREATE TABLE IF NOT EXISTS use_taking (batch TEXT, day TEXT, name TEXT, count INTEGER NOT NULL)",
    "CREATE TABLE IF NOT EXISTS use_seen (key TEXT PRIMARY KEY, at TEXT NOT NULL)",
)


class UseStore:
    def __init__(self, path: Path, clock: Clock) -> None:
        self.path, self.clock = Path(path), clock
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._write() as db:
            for statement in _SCHEMA:
                db.execute(statement)

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.execute("COMMIT")
        finally:
            db.close()  # an unfinished transaction is rolled back

    def add(self, key: str, rows: list[tuple[str, str, int]]) -> str:
        """``stored``, or ``duplicate`` for a batch sent again."""

        with self._write() as db:
            if db.execute("SELECT 1 FROM use_seen WHERE key = ?", (key,)).fetchone():
                return "duplicate"
            db.execute("INSERT INTO use_seen VALUES (?, ?)", (key, stamp(self.clock())))
            db.executemany(
                "INSERT INTO use_pending VALUES (?, ?, ?) ON CONFLICT (day, name)"
                f" DO UPDATE SET count = min({MOST}, count + excluded.count)",
                rows,
            )
        return "stored"

    def take(self) -> dict[str, Any]:
        """The batch the PC has not yet confirmed, or a new one of what is waiting; ``batch`` is "" when none is."""

        with self._write() as db:
            found = db.execute("SELECT batch FROM use_taking LIMIT 1").fetchone()
            if found is None:
                waiting = db.execute(
                    "SELECT day, name, count FROM use_pending ORDER BY day, name LIMIT ?", (PAGE,)
                ).fetchall()
                if not waiting:
                    return {"batch": "", "counts": []}
                found = (uuid.uuid4().hex,)
                db.executemany(
                    "INSERT INTO use_taking VALUES (?, ?, ?, ?)",
                    [(found[0], *row) for row in waiting],
                )
                db.executemany(
                    "DELETE FROM use_pending WHERE day = ? AND name = ?",
                    [(day, name) for day, name, _count in waiting],
                )
            rows = db.execute(
                "SELECT day, name, count FROM use_taking WHERE batch = ? ORDER BY day, name", found
            ).fetchall()
        counts = [{"day": day, "name": name, "count": count} for day, name, count in rows]
        return {"batch": found[0], "counts": counts}

    def taken(self, batch: str) -> None:
        with self._write() as db:
            db.execute("DELETE FROM use_taking WHERE batch = ?", (batch,))

    def retention(self) -> dict[str, int]:
        oldest = self.clock() - timedelta(days=KEPT_DAYS)
        day = stamp(oldest)[:10]
        with self._write() as db:
            purged = db.execute("DELETE FROM use_pending WHERE day < ?", (day,)).rowcount
            purged += db.execute("DELETE FROM use_taking WHERE day < ?", (day,)).rowcount
            db.execute("DELETE FROM use_seen WHERE at < ?", (stamp(oldest),))
        return {"control_use_rows_purged": purged}
