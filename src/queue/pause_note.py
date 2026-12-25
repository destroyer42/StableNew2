# Subsystem: Queue
# Role: The queue's pause, with who paused it and since when, kept across a restart.

"""The whole-queue pause and its note.

A paused queue says nothing about why, so a pause left behind by a script or a test looks the same as one the owner set.
The note is who asked for the pause and when. It is written with the pause, kept beside ``queue_paused`` in the
repository's settings and dropped by the resume. A queue paused by an older version has no note and says only "paused".
"""

from __future__ import annotations

from datetime import UTC, datetime
from threading import Lock
from typing import TYPE_CHECKING, Any

from src.utils.contention_lock import ContentionLock

if TYPE_CHECKING:
    from src.queue.job_repository import JobRepository

SETTING = "queue_pause_note"
#: Who paused it when nobody was named: a button on this PC.
PC = "the PC"
PHONE = "the phone"
SCRIPT = "a script"
_NAME_LIMIT = 80


def _read(value: Any) -> dict[str, str] | None:
    """A stored note, or ``None`` for anything that is not one."""

    if not isinstance(value, dict):
        return None
    by, since = value.get("by"), value.get("since")
    if not isinstance(by, str) or not by.strip() or not isinstance(since, str):
        return None
    try:
        datetime.fromisoformat(since)
    except ValueError:
        return None
    return {"by": by.strip()[:_NAME_LIMIT], "since": since}


class PauseNote:
    """The part of ``JobQueue`` that pauses it. The state is the queue's own, under the queue's own locks."""

    _lock: Lock | ContentionLock
    _transition_lock: Lock | ContentionLock
    _repository: JobRepository
    _paused: bool = False
    _pause_note: dict[str, str] | None = None
    _pause_by: str = ""

    def _notify_state_listeners(self) -> None:
        raise NotImplementedError

    def _restore_pause(self) -> None:
        self._paused = bool(self._repository.get_setting("queue_paused", False))
        self._pause_note = (
            _read(self._repository.get_setting(SETTING, None)) if self._paused else None
        )
        self._pause_by = ""

    def name_next_pause(self, by: str) -> None:
        """Say who asks for the pause that follows on this thread. Without it the pause is this PC's own."""

        self._pause_by = str(by or "").strip()[:_NAME_LIMIT]

    def pause(self) -> None:
        with self._lock:
            already = self._paused
            by, self._pause_by = self._pause_by or PC, ""
        if not already:
            # A pause is asked for twice on its usual way here (the service, then the controller): the first one names it.
            note = {"by": by, "since": datetime.now(UTC).isoformat(timespec="seconds")}
            self._repository.set_setting(SETTING, note)
        self._repository.set_setting("queue_paused", True)
        with self._transition_lock, self._lock:
            self._paused = True
            if not already:
                self._pause_note = note
        self._notify_state_listeners()

    def resume(self) -> None:
        self._repository.set_setting("queue_paused", False)
        self._repository.set_setting(SETTING, None)
        with self._lock:
            self._paused = False
            self._pause_note = None
            self._pause_by = ""
        self._notify_state_listeners()

    def is_paused(self) -> bool:
        with self._lock:
            return bool(self._paused)

    def pause_info(self) -> dict[str, str] | None:
        """Who paused the queue and since when (UTC, ISO), while it is paused and that is known."""

        with self._lock:
            return dict(self._pause_note) if self._paused and self._pause_note else None


def shown_name(caller: str) -> str:
    """The name a script gave itself, as a screen shows it; the names that say nothing become "a script"."""

    name = str(caller or "").strip()
    return SCRIPT if name.lower() in {"", "cli", "unknown"} else name[:_NAME_LIMIT]


def words_of(queue: Any, now: datetime | None = None) -> str:
    """ "by the phone since 14:05" for this PC's screens, in this PC's time; empty when it is not known."""

    info = getattr(queue, "pause_info", None)
    note = info() if callable(info) else None
    if not isinstance(note, dict):
        return ""
    try:
        since = datetime.fromisoformat(str(note["since"])).astimezone()
    except (KeyError, ValueError):
        return ""
    today = (now or datetime.now(UTC)).astimezone().date()
    when = f"{since:%H:%M}" if since.date() == today else f"{since:%d %b %H:%M}"
    return f"by {note.get('by') or PC} since {when}"
