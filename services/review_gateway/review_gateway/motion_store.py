"""Movement previews: the looping clips and posters the PC uploads for its ``motions`` section (PHONE-MOTION PM-2).

A third media directory beside the review one and the rating one, so review retention never sees it and nothing here
touches review media. The latest ``motions`` section the PC sent is the authority: only a digest it names is accepted
(a preview up to 1 MiB, a poster up to 64 KiB) and shown, the whole directory is capped, and a file the section no
longer names is removed once it is a day old. Nothing here knows a path or a file name.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .errors import GatewayError
from .media import MediaStore, MediaWriter
from .store import STALE_FILE_S, Store

#: What one file may be, by what the section names it as (OD-M4).
PREVIEW_MAX_BYTES = 1024 * 1024
POSTER_MAX_BYTES = 64 * 1024
#: Everything stored here together.
TOTAL_MAX_BYTES = 128 * 1024 * 1024
SECTION = "motions"
_TYPES = {"preview": "video/mp4", "poster": "image/jpeg"}
_LIMITS = {"preview": PREVIEW_MAX_BYTES, "poster": POSTER_MAX_BYTES}


class MotionStore:
    def __init__(self, store: Store) -> None:
        self.store = store
        self.media = MediaStore(store.media.blobs.parent / "motion")

    def named(self) -> dict[str, str]:
        """``{digest: "preview" | "poster"}`` for what the latest ``motions`` section names."""

        section = self.store.catalog_section(SECTION)
        found: dict[str, str] = {}
        for entry in (section or {}).get("body", {}).get("motions", []):
            for kind in _TYPES:
                digest = entry.get(kind)
                if isinstance(digest, str):
                    found[digest] = kind
        return found

    def used_bytes(self) -> int:
        total = 0
        for path in self.media.blobs.glob("*/*"):
            try:
                total += path.stat().st_size
            except FileNotFoundError:
                continue
        return total

    def upload(self, digest: str, size: int) -> MediaWriter | None:
        """A writer for a named digest of ``size`` bytes, or ``None`` when it is already stored."""

        kind = self.named().get(digest)
        if kind is None:
            raise GatewayError(409, "unknown_media")
        if not 0 < size <= _LIMITS[kind]:
            raise GatewayError(413, "too_large")
        if self.media.size(digest) is not None:
            return None
        if self.used_bytes() + size > TOTAL_MAX_BYTES:
            raise GatewayError(507, "motion_media_full")
        return self.media.writer(digest, size)

    def media_file(self, digest: str) -> tuple[Path, str]:
        """The stored file and its type, only while the latest section names it."""

        kind = self.named().get(digest)
        if kind is None or self.media.size(digest) is None:
            raise GatewayError(404, "not_found")
        return self.media.path(digest), _TYPES[kind]

    def retention(self) -> dict[str, Any]:
        """Remove files the latest section does not name once they are a day old (and abandoned partial uploads)."""

        now = self.store.clock().timestamp()
        removed = self.media.sweep(set(self.named()), STALE_FILE_S, now)
        return {"motion_files_removed": removed}
