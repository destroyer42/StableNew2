"""PHONE-UX-26A: every published clip gets a phone-sized version, made only while the PC is not generating.

A new clip gets it as it is published (``GatewayPublisher._extra_bodies``). One published without it (sent while a job
ran, or before this) is filled in here, ``CLIP_BACKFILL_PER_PASS`` at a time, newest first. The ledger's
``renditions`` table holds the clips that are done, including those no version can be made for.
"""

from __future__ import annotations

from collections.abc import Callable
from threading import Event

from src.app.review_gateway_client import GatewayConflict, GatewayRejected
from src.app.review_gateway_store import SyncLedger
from src.app.site_media_files import SiteOutputError
from src.app.site_output_library import LibraryItem

#: Older clips given a phone-sized version in one publish pass. The sync worker waits for each transcode.
CLIP_BACKFILL_PER_PASS = 2
#: A clip that could not be finished for a passing reason is left this long.
CLIP_RETRY_S = 3600.0
#: How often a running transcode asks whether a job has started (the test reads the queue).
BUSY_CHECK_S = 1.0

#: What one attempt says (``GatewayPublisher._publish_one`` with ``clip_only``).
PUBLISHED = "published"
PENDING = "pending"  # try again later
INTERRUPTED = "interrupted"  # a job started, or the app is closing


def stop_when_busy(
    cancel: Event, allow: Callable[[], bool], monotonic: Callable[[], float]
) -> Callable[[], bool]:
    """``True`` once the app is closing or a job has started, asking at most every ``BUSY_CHECK_S``."""

    checked = monotonic()
    busy = False

    def stop() -> bool:
        nonlocal checked, busy
        if not busy and monotonic() - checked >= BUSY_CHECK_S:
            checked = monotonic()
            busy = not allow()
        return busy or cancel.is_set()

    return stop


class ClipBackfill:
    def __init__(self, ledger: SyncLedger, monotonic: Callable[[], float]) -> None:
        self._ledger = ledger
        self._monotonic = monotonic
        #: key -> not before. In memory: a restart tries each once more.
        self._later: dict[str, float] = {}

    def run(
        self,
        limit: int,
        cancel: Event,
        allow: Callable[[], bool],
        item_of: Callable[[str], LibraryItem | None],
        send: Callable[[str, LibraryItem], str],
    ) -> int:
        """Up to ``limit`` (never more than ``CLIP_BACKFILL_PER_PASS``) clips; returns how many were sent again."""

        limit = min(limit, CLIP_BACKFILL_PER_PASS)
        now = self._monotonic()
        self._later = {key: due for key, due in self._later.items() if due > now}
        sent = tried = 0
        for key in self._ledger.without_rendition(limit + len(self._later), kind="video"):
            if tried >= limit or cancel.is_set() or not allow():
                break
            if key in self._later:
                continue
            tried += 1
            item = item_of(key)
            if item is None:  # gone, changed or now excluded: it stays as published
                self._ledger.set_rendition(key)
                continue
            try:
                state = send(key, item)
            except (GatewayConflict, GatewayRejected):
                self._ledger.set_rendition(key)
                continue
            except (SiteOutputError, OSError):
                state = PENDING
            if state == INTERRUPTED:
                break
            if state == PENDING:
                self._later[key] = self._monotonic() + CLIP_RETRY_S
                continue
            sent += state == PUBLISHED
            # Sent with its version, or never possible (the transcode failed, other bytes than were sent, skipped).
            self._ledger.set_rendition(key)
        return sent
