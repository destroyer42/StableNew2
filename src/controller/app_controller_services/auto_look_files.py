"""What the automatic look reads and keeps on disk (SMART-REVIEW-200): the owner's switch, its place in the phone ledger,
and a read-only view of that ledger.

Both files are per-user settings outside the repository. The switch is on when its file is absent (owner decision OD-2)
and off when the file is damaged. A damaged or missing place starts again at the newest picture, never at the backlog.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.ai_assist.remote_preview import reject_duplicate_json_keys
from src.app.review_gateway_protocol import utc_text
from src.utils.atomic_io import atomic_write_json
from src.utils.settings_storage import resolve_settings_dir

log = logging.getLogger(__name__)

SWITCH_FILE = "ai_auto_look.json"
PLACE_FILE = "ai_auto_look_place.json"
_SWITCH_SCHEMA = "stablenew.ai-auto-look.v1"
_PLACE_SCHEMA = "stablenew.ai-auto-look-place.v1"
_MAX_BYTES = 2048


def _read(path: Path, keys: set[str]) -> dict[str, Any] | None:
    """The document, or ``None`` when the file is absent. Raises ``OSError`` or ``ValueError`` when it is damaged."""

    try:
        with open(path, "rb") as stream:
            raw = stream.read(_MAX_BYTES + 1)
    except FileNotFoundError:
        return None
    if len(raw) > _MAX_BYTES:
        raise ValueError("too large")
    try:
        document = json.loads(raw.decode("utf-8"), object_pairs_hook=reject_duplicate_json_keys)
    except RecursionError:
        raise ValueError("not a document") from None
    if not isinstance(document, dict) or set(document) != keys:
        raise ValueError("unexpected fields")
    return document


def load_switch(settings_dir: str | Path | None = None) -> bool:
    """Whether "AI looks at new pictures" is on: on when never set, off when the file cannot be trusted."""

    try:
        document = _read(resolve_settings_dir(settings_dir) / SWITCH_FILE, {"schema", "enabled"})
        if document is None:
            return True
        if document["schema"] != _SWITCH_SCHEMA or type(document["enabled"]) is not bool:
            raise ValueError("unexpected values")
        return bool(document["enabled"])
    except (OSError, ValueError) as error:
        log.warning("The AI look setting is unreadable (%s); it stays off", type(error).__name__)
        return False


def save_switch(enabled: bool, settings_dir: str | Path | None = None) -> None:
    """Raises ``OSError`` when the choice could not be saved."""

    path = resolve_settings_dir(settings_dir) / SWITCH_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, {"schema": _SWITCH_SCHEMA, "enabled": enabled is True})


@dataclass(frozen=True, slots=True)
class Place:
    """Pictures sent to the phone up to ``at`` are finished with; a file last written before ``since`` is old backlog.

    ``at`` is the ledger's own publish time and not its row number: a picture that was skipped first and sent later, or
    sent again, keeps its old row."""

    at: str
    since: float

    @classmethod
    def now(cls) -> Place:
        moment = datetime.now(UTC)
        return cls(utc_text(moment), moment.timestamp())


def load_place(settings_dir: str | Path | None = None) -> Place | None:
    """The saved place, or ``None`` on the first run and when the file is damaged."""

    try:
        document = _read(resolve_settings_dir(settings_dir) / PLACE_FILE, {"schema", "at", "since"})
        if document is None:
            return None
        at, since = document["at"], document["since"]
        if (
            document["schema"] != _PLACE_SCHEMA
            or not isinstance(at, str)
            or utc_text(datetime.fromisoformat(at)) != at
            or type(since) not in (int, float)
            or not 0 <= since <= time.time()
        ):
            raise ValueError("unexpected values")
        return Place(at, float(since))
    except (OSError, ValueError) as error:
        log.warning(
            "The AI look place is unreadable (%s); starting at the newest picture",
            type(error).__name__,
        )
        return None


def save_place(place: Place, settings_dir: str | Path | None = None) -> None:
    path = resolve_settings_dir(settings_dir) / PLACE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, {"schema": _PLACE_SCHEMA, "at": place.at, "since": place.since})


@dataclass(frozen=True, slots=True)
class Published:
    """One still picture that reached the phone. ``file_sha256`` is the file on this PC, not the scrubbed bytes sent."""

    at: str
    rel_path: str
    file_sha256: str


#: The sent bytes differ from the file when its metadata was scrubbed; ``public_digest`` holds the file's own digest.
_NEW_PICTURES = (
    "SELECT published.at, published.rel_path,"
    " COALESCE(public_digest.file_sha256, published.sha256)"
    " FROM published LEFT JOIN public_digest"
    " ON public_digest.library_id = published.library_id"
    " AND public_digest.public_sha256 = published.sha256"
    " WHERE published.state = 'published' AND published.kind = 'image' AND published.at > ?"
    " ORDER BY published.at DESC LIMIT ?"
)


class PublishedLedger:
    """The gateway sync's ledger, opened read-only for each question, so the sync loop and its locks are untouched."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path

    def _file(self) -> Path:
        if self._path is not None:
            return self._path
        local = Path(os.environ.get("LOCALAPPDATA", ""))
        if not local.is_absolute():
            raise OSError("Windows local application data is unavailable")
        return local / "StableNew" / "review-gateway" / "ledger.sqlite3"

    def newer_than(self, at: str, limit: int) -> list[Published] | None:
        """The still pictures sent after ``at``, newest first; ``None`` without a readable ledger."""

        try:
            path = self._file()
            if not path.is_file():
                return None
            connection = sqlite3.connect(
                f"file:{path.resolve().as_posix()}?mode=ro", uri=True, timeout=2.0
            )
            try:
                rows = connection.execute(_NEW_PICTURES, (at, limit)).fetchall()
            finally:
                connection.close()
        except (OSError, sqlite3.Error):
            return None
        return [Published(str(row[0]), str(row[1]), str(row[2]).strip().lower()) for row in rows]


__all__ = [
    "PLACE_FILE",
    "SWITCH_FILE",
    "Place",
    "Published",
    "PublishedLedger",
    "load_place",
    "load_switch",
    "save_place",
    "save_switch",
]
