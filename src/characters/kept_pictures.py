"""CTW-2: the pictures the owner kept in Review whose files are still there, newest first, to choose references from.

It reads the evidence file and writes nothing. The last decision about a picture's bytes counts, as everywhere else.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

from src.learning.decision_rates import DISPOSITION_RECORD_KIND
from src.learning.learning_record import is_set_aside

SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp"})


def kept_pictures(records_path: Path) -> list[Path]:
    """Blocking (the whole file is read): call it on a worker."""

    if not records_path.is_file():
        return []
    latest: dict[str, tuple[str, str]] = {}
    with open(records_path, encoding="utf-8", errors="replace") as stream:
        for line in stream:
            if DISPOSITION_RECORD_KIND not in line:
                continue
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                continue
            facts = row.get("metadata") if isinstance(row, Mapping) else None
            if not isinstance(facts, Mapping):
                continue
            digest = str(facts.get("artifact_sha256") or "").strip().lower()
            if not digest or facts.get("record_kind") != DISPOSITION_RECORD_KIND:
                continue
            kept = facts.get("review_disposition") == "retain" and not is_set_aside(facts)
            latest.pop(digest, None)  # the place of the last decision, not of the first
            latest[digest] = ("retain" if kept else "", str(facts.get("image_path") or ""))
    found: dict[Path, None] = {}
    for disposition, name in reversed(latest.values()):
        path = Path(name)
        if disposition and path.suffix.lower() in SUFFIXES and path.is_file():
            found.setdefault(path)
    return list(found)


__all__ = ["SUFFIXES", "kept_pictures"]
