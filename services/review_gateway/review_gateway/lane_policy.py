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
from datetime import datetime, timedelta
from typing import Any

from . import catalog_sections

ALBUM_ACTION = "album"
DONE_LANE = "done"
GALLERY_LANE = "gallery"
ON_LEAVE = "on_leave"
#: DELETE-OWN-LANE: the PC's lane of deleted items (the feature is ``lane_item_note``), and the most of them held here.
DELETED_LANE = "deleted"
DELETED_LIMIT = 60
#: How long a copy made for that lane stays once the lane lists it no more. The PC sends the lane's pages one after the
#: other, so an item that moves between two pages is on neither for a while, and the PC sends a copy only once.
DELETED_GRACE = timedelta(days=1)

TABLES = """
CREATE TABLE IF NOT EXISTS lane_pin (
    library_id TEXT NOT NULL, sha256 TEXT NOT NULL, seen_at TEXT NOT NULL, PRIMARY KEY (library_id, sha256)
);
CREATE TABLE IF NOT EXISTS deleted_item (
    library_id TEXT NOT NULL, sha256 TEXT NOT NULL, listed INTEGER NOT NULL, revived INTEGER NOT NULL,
    PRIMARY KEY (library_id, sha256)
);
"""

#: A condition on ``item`` for every list of things to look at. A deleted item is in its lane only: when its copy was
#: made again for the lane, or when no phone decided it (it was deleted on the PC, so here it would read as undecided).
#: One deleted on a phone stays in its run, as the Delete it is, until its undo window ends.
NOT_DELETED = """NOT EXISTS (
        SELECT 1 FROM deleted_item WHERE deleted_item.library_id = item.library_id
        AND deleted_item.sha256 = item.sha256
        AND (deleted_item.revived OR (deleted_item.listed AND item.latest_record_id IS NULL)))"""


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


def _listed(db: sqlite3.Connection, overview: dict[str, Any], lane_id: str) -> list[dict[str, Any]]:
    """A lane's items: the overview's and those of its pages 2 up to ``pages`` (a higher one held here is stale)."""

    items: list[dict[str, Any]] = []
    for lane in overview["lanes"]:
        if lane["id"] != lane_id:
            continue
        items.extend(lane["items"])
        for page in range(2, lane["pages"] + 1):
            body = _body(db, f"lanes/{lane_id}/{page}")
            if body is not None and body.get("lane") == lane_id:
                items.extend(body["items"])
    return items


def note_deleted(db: sqlite3.Connection, at: str) -> list[tuple[str, str]]:
    """Bring ``deleted_item`` up to the "Deleted" lane the PC lists now, ``at`` this time. Returns the items that joined
    or left it."""

    overview = _body(db, "lanes") or {"lanes": []}
    listed: set[tuple[str, str]] = set()
    if "lanes" in overview:
        found = _listed(db, overview, DELETED_LANE)[:DELETED_LIMIT]
        listed = {(item["library_id"], item["sha256"]) for item in found}
    before = {
        (row["library_id"], row["sha256"])
        for row in db.execute("SELECT library_id, sha256 FROM deleted_item WHERE listed")
    }
    db.executemany(
        "UPDATE deleted_item SET listed = 0 WHERE library_id = ? AND sha256 = ?", before - listed
    )
    note_pins(db, before - listed, at)  # the grace time counts from here
    db.executemany(
        "INSERT INTO deleted_item VALUES (?, ?, 1, 0)"
        " ON CONFLICT (library_id, sha256) DO UPDATE SET listed = 1",
        listed - before,
    )
    db.execute("DELETE FROM deleted_item WHERE NOT listed AND NOT revived")
    return sorted(before ^ listed)


def revive(db: sqlite3.Connection, key: tuple[str, str]) -> bool:
    """Whether a purged item may have a copy here again: only while the "Deleted" lane lists it."""

    return bool(
        db.execute(
            "UPDATE deleted_item SET revived = 1 WHERE library_id = ? AND sha256 = ? AND listed",
            key,
        ).rowcount
    )


def is_deleted(db: sqlite3.Connection, key: tuple[str, str]) -> bool:
    """Whether the "Deleted" lane lists the item now."""

    return _marked(db, key, "listed")


def is_noted(db: sqlite3.Connection, key: tuple[str, str]) -> bool:
    """Whether the lane lists the item, or its media here was sent again for the lane."""

    return _marked(db, key, "(listed OR revived)")


def _marked(db: sqlite3.Connection, key: tuple[str, str], column: str) -> bool:
    found = db.execute(
        f"SELECT 1 FROM deleted_item WHERE library_id = ? AND sha256 = ? AND {column}",  # noqa: S608
        key,
    ).fetchone()
    return found is not None


def left_deleted(db: sqlite3.Connection, now: datetime) -> list[tuple[str, str]]:
    """Copies made for the "Deleted" lane that it has not listed for ``DELETED_GRACE``, with nothing waiting for the
    PC."""

    return [
        (row["library_id"], row["sha256"])
        for row in db.execute(
            "SELECT library_id, sha256, seen_at FROM deleted_item LEFT JOIN lane_pin USING (library_id, sha256)"
            " WHERE revived AND NOT listed"
            " AND NOT EXISTS (SELECT 1 FROM outbox WHERE outbox.library_id = deleted_item.library_id"
            " AND outbox.sha256 = deleted_item.sha256 AND outbox.status = 'pending')"
        ).fetchall()
        if row["seen_at"] is None or now - datetime.fromisoformat(row["seen_at"]) >= DELETED_GRACE
    ]


def not_deleted(db: sqlite3.Connection, keys: list[tuple[str, str]]) -> None:
    """These items are ordinary ones again (restored, or their copy is gone)."""

    db.executemany("DELETE FROM deleted_item WHERE library_id = ? AND sha256 = ?", keys)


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
        items = _listed(db, {"lanes": [lane]}, lane["id"])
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
