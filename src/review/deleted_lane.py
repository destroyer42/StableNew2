"""DELETE-OWN-LANE: which deleted items the "Deleted" lane shows.

The lane is made from what is discarded now (``LaneIndex.deleted``) and what is still in the archive: a restored item's
current decision is a Keep, so the index leaves it out, and one whose file is gone from the archive is left out here.
Nothing is read but the names of the newest few files.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from src.review.archive import archived_file
from src.review.review_lanes import DELETED_LANE_ITEMS, LaneEntry


def shown_deleted(
    entries: Iterable[LaneEntry], output_root: Path, *, limit: int = DELETED_LANE_ITEMS
) -> list[LaneEntry]:
    """The first ``limit`` of these deleted items (newest first) whose files are in the archive."""

    found: list[LaneEntry] = []
    for entry in entries:
        if len(found) >= limit:
            break
        try:
            if entry.image_path and archived_file(entry.image_path, entry.digest, output_root):
                found.append(entry)
        except (OSError, ValueError):
            continue
    return found


__all__ = ["shown_deleted"]
