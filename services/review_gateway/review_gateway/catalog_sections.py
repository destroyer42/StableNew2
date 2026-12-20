"""PHONE-CONTROL: the catalog sections the PC publishes, kept for the phone and used for nothing else.

Called by ``store.Store`` inside its own connection or write lock. A section is one ``pc_note`` row; the latest wins.
"""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

#: The same names the schema allows (``catalog_section.name``).
NAME = re.compile(
    r"settings|engines|packs|recipes|learning|learned|queue|motion_prompts|motions|follow_engine|replay|engine_info|assist|refpack|pose_set|ai_looks|pack/[0-9a-f]{16}(?:/[0-9]{1,3})?"
    r"|review_lists|lanes|lanes/[a-z][a-z0-9_]{1,31}/[0-9]{1,3}"  # REVIEW-LANES
    r"|recipes/[0-9]{1,3}|recipe_forms"  # RECIPES-2
)
#: A technical bound on stored documents; the oldest per-pack ones are dropped first.
MAX_SECTIONS = 500
_PREFIX = "section:"


def body_definition(name: str) -> str:
    """The schema definition of ``name``'s body: one for all the pages of every pack."""

    return f"section_body_{name.split('/')[0]}"


def put(db: sqlite3.Connection, section: dict[str, Any], received_at: str) -> None:
    db.execute(
        "INSERT INTO pc_note VALUES (?, ?, ?) ON CONFLICT (name) DO UPDATE SET"
        " payload = excluded.payload, received_at = excluded.received_at",
        (_PREFIX + section["name"], json.dumps(section), received_at),
    )
    stored = db.execute(
        "SELECT count(*) FROM pc_note WHERE name LIKE ?", (_PREFIX + "%",)
    ).fetchone()[0]
    if stored > MAX_SECTIONS:
        db.execute(
            "DELETE FROM pc_note WHERE name IN (SELECT name FROM pc_note WHERE name LIKE ?"
            " ORDER BY received_at, name LIMIT ?)",
            (_PREFIX + "pack/%", stored - MAX_SECTIONS),
        )


def get(db: sqlite3.Connection, name: str) -> dict[str, Any] | None:
    """The stored document with when it arrived, or ``None``."""

    row = db.execute(
        "SELECT payload, received_at FROM pc_note WHERE name = ?", (_PREFIX + name,)
    ).fetchone()
    if row is None:
        return None
    return {**json.loads(row["payload"]), "received_at": row["received_at"]}
