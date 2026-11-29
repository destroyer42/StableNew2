"""REVIEW-LANES LANES-B: what the PC's published lists and lanes ask of the gateway (design 4.6).

The gateway decides nothing of its own here. It reads two catalog sections the PC publishes: ``review_lists`` says
which lanes hold their Immich upload until the item leaves (``upload: "on_leave"``) and which albums the PC lists,
and ``lanes`` says which items are in a lane that is not done, whose media retention keeps (the retention pin). A lane
or album the lists do not offer is resolved the way the PC resolves it (``src/review/review_lists.py``): the default
lane, and no album. Functions here take an open connection; the caller owns the transaction.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from . import catalog_sections

ALBUM_ACTION = "album"
DONE_LANE = "done"
GALLERY_LANE = "gallery"
ON_LEAVE = "on_leave"

TABLES = """
CREATE TABLE IF NOT EXISTS lane_pin (
    library_id TEXT NOT NULL, sha256 TEXT NOT NULL, seen_at TEXT NOT NULL, PRIMARY KEY (library_id, sha256)
);
"""


def initialize(db: sqlite3.Connection) -> None:
    db.executescript(TABLES)


def _body(db: sqlite3.Connection, name: str) -> dict[str, Any] | None:
    stored = catalog_sections.get(db, name)
    body: dict[str, Any] | None = stored["body"] if stored is not None else None
    return body


def media(db: sqlite3.Connection, key: tuple[str, str]) -> str:
    """``clip`` for a video original, else ``image`` (the lists' two media)."""

    row = db.execute(
        "SELECT content_type FROM item_media WHERE library_id = ? AND sha256 = ?"
        " AND variant = 'original'",
        key,
    ).fetchone()
    return "clip" if row is not None and str(row["content_type"]).startswith("video/") else "image"


def _offered(lists: dict[str, Any], lane_id: object, kind: str) -> dict[str, Any] | None:
    """The listed lane when it can take this media; a hidden lane still takes what an older phone sends."""

    found = next((entry for entry in lists["lanes"] if entry["id"] == lane_id), None)
    if found is None or found.get("retired") or kind not in found["media"]:
        return None
    return found


def _lane(
    lists: dict[str, Any], kind: str, asked: dict[str, Any] | None
) -> tuple[dict[str, Any] | None, bool]:
    """``(lane entry, whether it is the one asked for)``: an unknown or unfit lane becomes the default lane."""

    if asked is not None:
        found = _offered(lists, asked.get("id"), kind)
        if found is not None:
            return found, True
    default = lists["default_lane"].get(kind, GALLERY_LANE)
    entry = _offered(lists, default, kind) if default != DONE_LANE else None
    return entry or _offered(lists, GALLERY_LANE, kind), False


def held(db: sqlite3.Connection, key: tuple[str, str], decision: dict[str, Any]) -> bool:
    """Whether this Keep's Immich upload waits until a later decision moves it out of its lane (D2).

    Without the PC's lists nothing is held, as before REVIEW-LANES.
    """

    lists = _body(db, "review_lists")
    if lists is None:
        return False
    entry, _asked = _lane(lists, media(db, key), decision.get("lane"))
    return entry is not None and entry.get("upload") == ON_LEAVE


def album(db: sqlite3.Connection, key: tuple[str, str], record_id: str) -> str:
    """The Gallery album the decision ``record_id`` names (design 3.6), or ``""`` for the run album only.

    ``{id}`` is resolved through the PC's album list and ``{name}`` is taken as written. Only a lane the lists offer
    with the ``album`` action takes one, as on the PC.
    """

    row = db.execute("SELECT record FROM outbox WHERE record_id = ?", (record_id,)).fetchone()
    lists = _body(db, "review_lists")
    if row is None or lists is None:
        return ""
    asked = json.loads(row["record"]).get("decision", {}).get("lane")
    entry, as_asked = _lane(lists, media(db, key), asked)
    wanted = (asked or {}).get("album") or {}
    if entry is None or not as_asked or ALBUM_ACTION not in entry["actions"]:
        return ""
    if "id" in wanted:
        listed = next((a for a in lists["albums"] if a["id"] == wanted["id"]), None)
        return str(listed["label"]).strip() if listed is not None else ""
    return str(wanted.get("name", "")).strip()


def pinned(db: sqlite3.Connection) -> set[tuple[str, str]]:
    """Items the current ``lanes`` section lists in a lane that is not done.

    Read from the overview and its pages 2 up to ``pages`` only: a higher page the gateway still holds is stale.
    """

    overview = _body(db, "lanes")
    if overview is None or "lanes" not in overview:
        return set()
    pins: set[tuple[str, str]] = set()
    for lane in overview["lanes"]:
        if lane["id"] == DONE_LANE:
            continue
        items = list(lane["items"])
        for page in range(2, lane["pages"] + 1):
            body = _body(db, f"lanes/{lane['id']}/{page}")
            if body is not None and body.get("lane") == lane["id"]:
                items.extend(body["items"])
        pins.update((i["library_id"], i["sha256"]) for i in items if i["state"] != "done")
    return pins


def note_pins(db: sqlite3.Connection, pins: set[tuple[str, str]], at: str) -> None:
    """Remember when each pinned item was last seen in a lane, so its clock restarts from then once it leaves."""

    db.executemany(
        "INSERT INTO lane_pin VALUES (?, ?, ?) ON CONFLICT (library_id, sha256)"
        " DO UPDATE SET seen_at = excluded.seen_at",
        [(*key, at) for key in pins],
    )


def forget_pins(db: sqlite3.Connection, keys: list[tuple[str, str]]) -> None:
    db.executemany("DELETE FROM lane_pin WHERE library_id = ? AND sha256 = ?", keys)


def unsettled(db: sqlite3.Connection) -> list[tuple[str, str]]:
    """Items still cached whose upload is not done, to be reconciled again when the PC's lists change."""

    return [
        (row["library_id"], row["sha256"])
        for row in db.execute(
            "SELECT owed.library_id, owed.sha256 FROM immich_upload AS owed"
            " JOIN item USING (library_id, sha256)"
            " WHERE owed.state <> 'done' AND item.purged_at IS NULL"
        ).fetchall()
    ]
