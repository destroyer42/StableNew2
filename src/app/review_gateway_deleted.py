"""DELETE-OWN-LANE: the copies the gateway needs for the "Deleted" lane.

The gateway drops a deleted item's copy after its undo window. While the lane lists the item, the PC sends one again
from the archive, under the id and SHA-256 the item always had: one item a sync cycle, only when no job runs. The
gateway takes it only for an item the lane lists, and drops it again when the item leaves the lane.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from threading import Event
from typing import Any

from src.app.review_gateway_client import GatewayConflict, GatewayRejected
from src.app.site_media_files import SiteOutputError
from src.review.archive import archived_file
from src.review.review_lanes import LaneEntry

log = logging.getLogger(__name__)

#: The ledger's note of the listed items whose copy the gateway is known to have.
COPIES_META = "deleted_lane_copies"
#: An item that could not be sent is tried again after this long.
RETRY_SECONDS = 600.0

Ref = tuple[str, str]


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
            return bool(publisher.send_archived(client, ref, entry.digest, path, cancel))
        except (GatewayConflict, GatewayRejected, SiteOutputError, OSError, ValueError) as error:
            log.info("A deleted item's copy was not sent (%s)", type(error).__name__)
            return False


__all__ = ["COPIES_META", "RETRY_SECONDS", "DeletedCopies"]
