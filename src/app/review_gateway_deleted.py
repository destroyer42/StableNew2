"""DELETE-OWN-LANE: the copies the gateway needs for the "Deleted" lane.

The gateway drops a deleted item's copy after its undo window. While the lane lists the item, the PC sends one again
from the archive, under the id and SHA-256 the item always had: one item a sync cycle, only when no job runs. The
gateway takes it only for an item the lane lists, and drops it again when the item leaves the lane.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from threading import Event
from typing import Any

from src.app.review_gateway_client import GatewayClient, GatewayConflict, GatewayRejected
from src.app.review_gateway_protocol import (
    CONTENT_TYPES,
    ItemRef,
    MediaVariant,
    item_manifest,
)
from src.app.review_gateway_publish import IMAGE_LIMIT, GatewayPublisher, _Body, run_id_for
from src.app.site_library_reconcile import version_of
from src.app.site_media_files import SiteOutputError, checked_digest, inside, open_scoped
from src.app.site_output_library import LibraryItem
from src.app.site_video_playback import VIDEO_LIMIT
from src.review.archive import archived_file
from src.review.review_lanes import LaneEntry

log = logging.getLogger(__name__)

#: The ledger's note of the listed items whose copy the gateway is known to have.
COPIES_META = "deleted_lane_copies"
#: An item that could not be sent is tried again after this long.
RETRY_SECONDS = 600.0
#: The media types of archived files, by extension (``send_archived``).
_ARCHIVED_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
}

Ref = tuple[str, str]


def send_archived(
    publisher: GatewayPublisher,
    client: GatewayClient,
    ref: tuple[str, str],
    file_digest: str,
    path: Path,
    cancel: Event,
) -> bool:
    """DELETE-OWN-LANE: send a deleted item's media again from the archive, under the id and SHA-256 the gateway
    knows it by. ``True`` once the gateway has it. The gateway keeps what it knew about the item, so the manifest
    says no more than it must; a clip goes without its phone-sized version (the phone then plays the original)."""

    path = inside(publisher.root, path)
    info = path.stat()
    mime = _ARCHIVED_TYPES.get(path.suffix.lower(), "")
    kind = mime.partition("/")[0]
    if not mime or not 0 < info.st_size <= (IMAGE_LIMIT if kind == "image" else VIDEO_LIMIT):
        return False
    item = LibraryItem(path.relative_to(publisher.root).as_posix(), mime, version_of(info))
    with open_scoped(publisher.root, path) as stream:
        if checked_digest(stream, size_limit=info.st_size) != file_digest:
            return False
    thumb = publisher._library.grid_preview(item, cancel=cancel)
    if thumb is None or not thumb.ready or thumb.mime not in CONTENT_TYPES:
        return False
    with (
        publisher._original(
            item, path, file_digest, info.st_size, cancel, ref[1] == file_digest
        ) as original,
        publisher._extra_bodies(item, path, cancel, lambda: False) as extra,
    ):
        if original is None or original.variant.sha256 != ref[1]:
            return False  # other bytes than were sent would be another item
        preview = MediaVariant(hashlib.sha256(thumb.data).hexdigest(), len(thumb.data), thumb.mime)
        bodies = {"thumb_320": _Body(preview, data=thumb.data), "original": original, **extra}
        created = datetime.fromtimestamp(item.effective_time / 1_000_000, UTC)
        manifest = item_manifest(
            item=ItemRef(*ref),
            kind=kind,
            run_id=run_id_for(item.path, created),
            created_at=created,
            media={name: body.variant for name, body in bodies.items()},
        )
        state, missing = client.post_manifest(manifest)
        if state == "incomplete":
            for body in bodies.values():
                if cancel.is_set():
                    return False
                if body.variant.sha256 in missing:
                    publisher._send(client, body)
            state, _missing = client.post_manifest(manifest)
    return state == "ready"


class DeletedCopies:
    def __init__(
        self, ledger: Any, root: Path, *, timer: Callable[[], float] = time.monotonic
    ) -> None:
        self._ledger = ledger
        self._root = root
        self._timer = timer
        self._retry: dict[Ref, float] = {}

    def _there(self) -> set[Ref]:
        try:
            return {
                (str(key), str(sha)) for key, sha in json.loads(self._ledger.get_meta(COPIES_META))
            }
        except (ValueError, TypeError):
            return set()

    def _remember(self, refs: set[Ref]) -> None:
        self._ledger.set_meta({COPIES_META: json.dumps(sorted(refs))})

    def step(
        self,
        client: Any,
        publisher: Any,
        listed: Sequence[tuple[LaneEntry, Ref]],
        cancel: Event,
    ) -> None:
        """Send at most one listed item's copy."""

        wanted = {ref for _entry, ref in listed}
        there = self._there()
        if there - wanted:  # it left the lane, so the gateway drops its copy
            there &= wanted
            self._remember(there)
        now = self._timer()
        self._retry = {ref: at for ref, at in self._retry.items() if ref in wanted and at > now}
        for entry, ref in listed:
            if ref in there or ref in self._retry:
                continue
            if cancel.is_set():
                return
            if self._sent(client, publisher, entry, ref, cancel):
                self._remember(there | {ref})
            else:
                self._retry[ref] = now + RETRY_SECONDS
            return

    def _sent(self, client: Any, publisher: Any, entry: LaneEntry, ref: Ref, cancel: Event) -> bool:
        try:
            path = archived_file(entry.image_path, entry.digest, self._root)
            if path is None:
                return False
            return send_archived(publisher, client, ref, entry.digest, path, cancel)
        except (GatewayConflict, GatewayRejected, SiteOutputError, OSError, ValueError) as error:
            log.info("A deleted item's copy was not sent (%s)", type(error).__name__)
            return False


__all__ = ["COPIES_META", "RETRY_SECONDS", "DeletedCopies", "send_archived"]
