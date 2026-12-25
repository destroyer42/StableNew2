"""TO-RATE-HISTORY: every rating set ever sent to the phone, and what came of it, from the PC's own small files.

The phone site deletes a finished set after 14 days; the records here stay, so this list is the memory of both the
phone's History page and the PC's window. ``<folder>/outcome/<task_id>.json`` holds "what came of it" in one sentence,
written by ``tools/rating_inbox.py mark-read --outcome`` and ``tools/review_gateway_rating.py record-outcome``.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from src.utils import review_gateway_flags as gateway_flags

if TYPE_CHECKING:
    from src.app.review_gateway_client import GatewayClient

log = logging.getLogger(__name__)

FEATURE = gateway_flags.RATING_HISTORY
#: What a set's row says when nobody wrote what came of it. The phone has the same words in ``labels/rating.js``.
STATUS_TEXT = {
    "open": "Not answered",
    "unread": "Answered, nobody has read it yet",
    "read": "Answered. What came of it was not written down.",
}
#: The files are read again this often, and rows go out this many to a request (64 KiB is the most it may hold).
_EVERY_SECONDS = 60.0
_ROWS_PER_REQUEST = 40
_TITLE, _OUTCOME = 200, 300

Row = dict[str, Any]


def _load(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _when(value: Any) -> str:
    """A recorded time as UTC text to the second, or empty."""

    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (ValueError, OverflowError, OSError):
        return ""


def _file_time(path: Path) -> str:
    try:
        return _when(datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat())
    except OSError:
        return ""


def _row(folder: Path, path: Path, marks: dict[str, Any]) -> Row | None:
    state = _load(path)
    manifest = _dict(state.get("manifest"))
    if not manifest:  # rated on the PC before it was ever sent
        return None
    task_id = path.stem
    applied = [
        one
        for one in _dict(state.get("submissions")).values()
        if isinstance(one, dict) and not one.get("reason")
    ]
    answered = ""
    if state.get("status") == "done":
        # Sets answered before the app kept the time have the time their record was last written.
        answered = (_when(applied[-1].get("at")) if applied else "") or _file_time(path)
    outcome = " ".join(str(_load(folder / "outcome" / path.name).get("outcome") or "").split())
    if outcome:
        status = "outcome"
    elif not answered:
        status = "open"
    elif applied and _unread(answered, marks, task_id):
        status = "unread"
    else:
        status = "read"
    items = manifest.get("items")
    return {
        "task_id": task_id,
        "title": str(manifest.get("title") or task_id)[:_TITLE],
        # Before ``sent_at`` was kept, the time the set was made is the nearest there is.
        "sent_at": _when(state.get("sent_at"))
        or _when(manifest.get("created_at"))
        or _file_time(path),
        "answered_at": answered,
        "items": len(items) if isinstance(items, list) else 0,
        "status": status,
        "outcome": outcome[:_OUTCOME],
    }


def _unread(answered: str, marks: dict[str, Any], task_id: str) -> bool:
    """As ``tools/rating_inbox.py``: answers up to the baseline, and those marked, are read."""

    at = datetime.fromisoformat(answered).timestamp()
    try:
        read = float(_dict(marks.get("read")).get(task_id, 0.0))
        # The row's time is whole seconds; the mark's may be finer.
        return at > float(marks.get("baseline", 0.0)) and at > read
    except (TypeError, ValueError):
        return True


def rows(folder: Path) -> list[Row]:
    """Every set that was sent, newest first. Reads small files: not on the Tk thread."""

    marks = _load(folder.parent / "rating_reads.json")
    found = [_row(folder, path, marks) for path in sorted((folder / "state").glob("*.json"))]
    return sorted((row for row in found if row), key=lambda row: row["sent_at"], reverse=True)


def outcome_text(row: Row) -> str:
    return row["outcome"] or STATUS_TEXT[row["status"]]


def search(found: Sequence[Row], words: str) -> list[Row]:
    """The rows whose title, id or outcome holds every word, as the phone's search."""

    wanted = words.casefold().split()
    return [
        row
        for row in found
        if all(
            word in f"{row['title']} {row['task_id']} {row['outcome']}".casefold()
            for word in wanted
        )
    ]


class HistorySender:
    """Sends the rows that changed. The gateway answers how many it holds, so one that lost them gets them all again."""

    def __init__(self, folder: Path, repeat: float) -> None:
        self._folder, self._repeat = folder, repeat
        self._sent: dict[str, Row] = {}
        self._read_at: float | None = None
        self._asked_at = 0.0

    def step(self, client: GatewayClient, now: float) -> None:
        if FEATURE not in client.features:
            return
        if self._read_at is not None and now - self._read_at < _EVERY_SECONDS:
            return
        first = self._read_at is None
        self._read_at = now
        current = rows(self._folder)
        changed = [row for row in current if self._sent.get(row["task_id"]) != row]
        if not changed and not first and now - self._asked_at < self._repeat:
            return
        # An empty request only asks how many rows the gateway holds.
        for start in range(0, max(len(changed), 1), _ROWS_PER_REQUEST):
            part = changed[start : start + _ROWS_PER_REQUEST]
            held = client.post_rating_history(part)
            if held is None:
                log.warning("The review gateway did not take the rating history")
                return
            self._sent.update({row["task_id"]: row for row in part})
        self._asked_at = now
        if (held or 0) < len(self._sent):
            self._sent.clear()  # sent whole at the next step


__all__ = [
    "FEATURE",
    "HistorySender",
    "STATUS_TEXT",
    "outcome_text",
    "rows",
    "search",
]
