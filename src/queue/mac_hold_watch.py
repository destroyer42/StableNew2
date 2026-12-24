"""How long a Mac job has been open and whether it still moves. It only reports: no cancel, release or retry.

No thread and no database read of its own: ``refresh_serial_projection`` tells it what the stored attempt says, and
whoever shows the hold, or the queue worker while it waits, asks.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

logger = logging.getLogger(__name__)

#: The one place for the limits. A clip was measured at 17 to 200 s on the Mac, so both are generous: no new state
#: for 9 times the slowest clip, and open for 36 times that long.
STALL_SECONDS = 1800.0
AGE_SECONDS = 7200.0

UNREADABLE_WORDS = "StableNew cannot read its record of this job. The Mac may still be working on it, or have finished"


@dataclass(frozen=True, slots=True)
class MacHold:
    """One open Mac job, for the PC's hold line and the phone."""

    job_id: str
    since: datetime
    unreadable: bool
    #: Plain words once a limit has passed (at once for an unreadable record), else nothing.
    late: str

    def age_words(self) -> str:
        return f"open for {_length((datetime.now(UTC) - self.since).total_seconds())}"


@dataclass(slots=True)
class _Seen:
    since: datetime
    moved: float
    #: ``None``: the record cannot be read.
    progress: tuple[object, ...] | None
    told: str = ""


def _length(seconds: float) -> str:
    minutes = max(0, int(seconds // 60))
    return f"{minutes} min" if minutes < 120 else f"{minutes // 60} h"


class MacHoldWatch:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._seen: dict[str, _Seen] = {}

    def observe(
        self, attempts: Mapping[str, tuple[datetime | None, tuple[object, ...] | None]]
    ) -> None:
        """All open attempts now: when each job started, and what its record says (``None``: unreadable)."""
        now, wall = self._clock(), datetime.now(UTC)
        with self._lock:
            for job_id in set(self._seen) - set(attempts):
                del self._seen[job_id]
            for job_id, (started, progress) in attempts.items():
                known = self._seen.get(job_id)
                if known is not None and known.progress == progress:
                    continue
                since = known.since if known is not None else _aware(started) or wall
                self._seen[job_id] = _Seen(since, now, progress)

    def holds(self) -> tuple[MacHold, ...]:
        """Every open Mac job. The first look past a limit also writes one line to the log."""
        with self._lock:
            found = []
            for job_id, seen in sorted(self._seen.items()):
                kind, words = self._late(seen)
                if kind and kind != seen.told:
                    seen.told = kind
                    logger.warning("MAC_HOLD_LATE | job %s: %s", job_id, words)
                found.append(MacHold(job_id, seen.since, seen.progress is None, words))
            return tuple(found)

    def _late(self, seen: _Seen) -> tuple[str, str]:
        if seen.progress is None:
            return "unreadable", UNREADABLE_WORDS
        age = datetime.now(UTC) - seen.since
        if age >= timedelta(seconds=AGE_SECONDS):
            return "age", f"The job on the Mac has been open for {_length(age.total_seconds())}"
        still = self._clock() - seen.moved
        if still >= STALL_SECONDS:
            return "stall", f"The job on the Mac has not moved for {_length(still)}"
        return "", ""


def _aware(value: datetime | None) -> datetime | None:
    """Job times are stored in UTC without a zone."""
    return value.replace(tzinfo=UTC) if value is not None and value.tzinfo is None else value
