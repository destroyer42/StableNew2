"""LEARNING-DAILY-TEN: the one ``DailyTen`` of the running app, for the phone sync worker and the PC's window."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from threading import Event
from typing import Any

from src.app.review_gateway_ratings import default_rating_folder
from src.app.site_library_index import index_for
from src.learning.daily_ten import DailyTen
from src.learning.learning_paths import get_learning_records_path
from src.pipeline.artifact_contract import OUTPUT_ROLE_RETAINED_SOURCE
from src.review.archive import configured_output_root

#: Rows read from the Output index per pick; the pick itself opens far fewer files.
_RECENT_LIMIT = 400
_ATTRIBUTE = "daily_ten"
#: ``SyncStatus.state`` values in which the phone site and this PC do not talk.
_OUT_OF_TOUCH = frozenset({"offline", "refused_secret", "certificate_mismatch", "invalid_response"})


def recent_pictures(root: Path, since: datetime) -> list[Path]:
    """The pictures the Output index knows from ``since`` on, newest first; no folder is scanned here."""

    try:
        with index_for(root).connection() as db:
            rows = db.execute(
                "SELECT path FROM media WHERE kind = 'image' AND enriched = 1 AND timestamp >= ?"
                " AND coalesce(json_extract(body, '$.role'), '') <> ? AND path NOT LIKE '|_archive/%' ESCAPE '|'"
                " ORDER BY timestamp DESC, key LIMIT ?",
                (int(since.timestamp() * 1_000_000), OUTPUT_ROLE_RETAINED_SOURCE, _RECENT_LIMIT),
            ).fetchall()
    except sqlite3.Error as error:
        raise OSError("the Output index could not be read") from error
    return [root / str(row["path"]) for row in rows]


def daily_ten_of(app: Any, *, folder: Path | None = None, records: Path | None = None) -> DailyTen:
    """The app's daily ten, made on first use. The phone sync passes the folder and records file it uses."""

    found = getattr(app, _ATTRIBUTE, None)
    if isinstance(found, DailyTen):
        return found

    def root() -> Path:
        return Path(configured_output_root(getattr(app, "_config_manager", None))).resolve()

    made = DailyTen(
        folder or default_rating_folder(),
        Path(records or get_learning_records_path(create_parent=False)),
        lambda since: recent_pictures(root(), since),
        root,
    )
    if app is not None:
        setattr(app, _ATTRIBUTE, made)
    return made


def prepare_for(daily: DailyTen) -> Callable[[bool, Event], None]:
    """``RatingTaskSync``'s ``prepare``: today's sitting is made on the phone sync worker."""

    def prepare(busy: bool, cancel: Event) -> None:
        daily.step(busy=busy, cancelled=cancel.is_set)

    return prepare


def phone_sets_text(app: Any, folder: Path) -> str:
    """TO-RATE-FLOW: why the phone has nothing to rate, for the PC's window. Reads small files: not on the Tk thread."""

    from src.app.rating_waiting import outlook, outlook_text

    away = ""
    sync = getattr(app, "review_gateway_sync", None)
    if sync is not None:
        status = sync.status()
        if status.state in _OUT_OF_TOUCH:
            away = status.ratings_reached_at
    return outlook_text(outlook(folder), away)


__all__ = ["daily_ten_of", "phone_sets_text", "prepare_for", "recent_pictures"]
