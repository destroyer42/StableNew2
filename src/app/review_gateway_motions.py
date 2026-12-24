"""PC side of PHONE-MOTION PM-2: the Motion Library's movements out to the review gateway, previews included.

The sync worker calls ``MotionMediaSync.step`` on its own thread each full cycle, beside the rating sets; everything
here is blocking file and network work, never Tk, and outbound only. Per cycle, and only for a gateway that lists
``motion_media``:

1. Make at most one missing preview (CPU FFmpeg, ``src/video/motion_library/phone_preview.py``) and only while no job
   runs, as rating copies are. The clip is first checked to be the bytes the library recorded; a clip that changed
   is left out. A preview that cannot be made is skipped with a log line and tried again after a restart.
2. Send the ``motions`` section (``sections_motions``) when it changed, when the library's revision moved (a harvest
   just saved one) or every ten minutes, so a rebuilt gateway gets it back. A library that cannot be opened sends
   nothing, so a drive that is off never empties the phone's list.
3. Upload each preview and poster the section names that the gateway does not hold. Uploads are refused by the gateway
   unless the section names the digest, so the section always goes first.

The library is the application's one (the Video Workflow controller's store), never a second one over the same folder.
Previews are private content: files nothing lists any more are removed. No path crosses.
"""

from __future__ import annotations

import logging
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from threading import Event
from typing import Any

from src.app.phone_control.plan import Section, SectionSource
from src.app.phone_control.sections import SectionPublisher
from src.app.phone_control.sections_motions import (
    MAX_MOTIONS,
    Candidate,
    candidates,
    digests,
    is_listed,
    motions_section,
    ready_made,
)
from src.app.review_gateway_client import GatewayClient, GatewayConflict, GatewayRejected
from src.utils import review_gateway_flags as gateway_flags
from src.video.motion_library.hashing import HashCancelled, sha256_file
from src.video.motion_library.phone_preview import (
    PhonePreview,
    PreviewFailed,
    cached_preview,
    make_preview,
    preview_paths,
)
from src.video.motion_library.ready_made import (
    PREVIEW_SIZE,
    ReadyMadeRefused,
    draw,
    is_ready_made,
)
from src.video.motion_library.store import LibraryError, MotionLibraryStore

log = logging.getLogger(__name__)

FEATURE = gateway_flags.MOTION_MEDIA
#: Previews are encoded one at a time (design 4.3).
ENCODES_PER_CYCLE = 1
#: A cycle sends at most this many files, so a first sync of 100 movements never holds phone requests back for long.
UPLOADS_PER_CYCLE = 6
#: The gateway's own copies are asked about again this often (a rebuilt gateway has none).
RECHECK_SECONDS = 600.0
BUILD_SECONDS = 15.0

Library = Callable[[], MotionLibraryStore | None]
PreviewMaker = Callable[..., PhonePreview]


class MotionMediaSync:
    def __init__(
        self,
        folder: Path,
        library: Library,
        *,
        maker: PreviewMaker = make_preview,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.folder = Path(folder)
        self._library = library
        self._maker = maker
        self._monotonic = monotonic
        self._publisher = SectionPublisher(
            [
                SectionSource(
                    self._build, build_every=BUILD_SECONDS, due=self._changed, feature=FEATURE
                )
            ],
            timer=monotonic,
        )
        #: ``asset sha256 -> its copies`` for this run; ``failed`` are the clips left without a preview until a restart.
        self._previews: dict[str, PhonePreview] = {}
        self._failed: set[str] = set()
        self._revision: int | None = None
        self._dirty = True
        self._uploaded: set[str] = set()
        self._refused: set[str] = set()
        self._checked_at = float("-inf")
        self._encodes_left = 0
        self._cancel: Event | None = None
        self._store: MotionLibraryStore | None = None
        self._found: list[Candidate] = []
        self._last: tuple[Section, dict[str, Path]] | None = None

    def forget(self) -> None:
        """After a failed cycle or a gateway that went away: everything is sent and asked about again."""

        self._publisher.forget()
        self._uploaded.clear()
        self._checked_at = float("-inf")
        self._dirty = True

    # -- the cycle ------------------------------------------------------------------------------------------------

    def step(self, client: GatewayClient, *, busy: bool, cancel: Event) -> None:
        """Previews, the section, then uploads. Gateway outages propagate to the sync worker."""

        if FEATURE not in client.features:
            return
        store = self._open()
        if store is None:
            return
        self._store, self._cancel = store, cancel
        ready = ready_made()
        self._found = found = [*ready, *candidates(store)][:MAX_MOTIONS]
        self._encodes_left = ENCODES_PER_CYCLE
        for item in found:
            if cancel.is_set():
                return
            self._ensure(item, busy)
        listed = {asset.sha256 for asset in store.assets() if is_listed(asset)}
        self._remove_unlisted(listed | {item.asset.sha256 for item in ready})
        self._publisher.step(client, self._monotonic())
        if self._last is None:
            return
        self._upload(client, *self._last, cancel)

    def _open(self) -> MotionLibraryStore | None:
        try:
            return self._library()
        except (LibraryError, OSError) as error:
            log.debug("The Motion Library is not open for the phone (%s)", type(error).__name__)
            return None

    # -- previews -------------------------------------------------------------------------------------------------

    def _ensure(self, item: Candidate, busy: bool) -> None:
        sha = item.asset.sha256
        if sha in self._previews or sha in self._failed:
            return
        found = cached_preview(self.folder, sha)
        if found is None:
            if busy or self._encodes_left <= 0:
                return  # waits for a quiet cycle; its entry shows no preview meanwhile
            self._encodes_left -= 1
            found = self._make(item)
            if found is None:
                return
        self._previews[sha] = found
        self._dirty = True

    def _make(self, item: Candidate) -> PhonePreview | None:
        sha = item.asset.sha256
        cancel = self._cancel
        try:
            if is_ready_made(item.asset.asset_id):
                with tempfile.TemporaryDirectory(prefix="stablenew-movement-") as folder:
                    drawn = Path(folder) / "movement.mp4"
                    draw(item.asset.asset_id, drawn, PREVIEW_SIZE)
                    return self._maker(drawn, self.folder, sha, cancel=cancel)
            # The preview is of the bytes the library recorded, never of a file that was swapped under its name.
            if sha256_file(item.path, cancel) != sha:
                self._failed.add(sha)
                log.warning("A movement's file no longer matches the library; it has no preview")
                return None
            return self._maker(item.path, self.folder, sha, cancel=cancel)
        except HashCancelled:
            return None
        except PreviewFailed as error:
            if error.code != "cancelled":
                self._failed.add(sha)
                log.warning("A movement preview was not made (%s)", error.code)
        except (OSError, ReadyMadeRefused) as error:
            self._failed.add(sha)
            log.warning("A movement preview was not made (%s)", type(error).__name__)
        return None

    def _remove_unlisted(self, listed: set[str]) -> None:
        """Previews are private content: keep the copies of clips the library would list, and nothing else.

        A listed clip whose file is away for now keeps its copies; only a clip that is no longer harvested or marked,
        or no longer in the library, loses them.
        """

        keep = {path.name for sha in listed for path in preview_paths(self.folder, sha)}
        try:
            names = [path for path in self.folder.glob("*") if path.is_file()]
        except OSError:
            return
        for path in names:
            if path.name not in keep:
                path.unlink(missing_ok=True)
        for sha in set(self._previews) - listed:
            del self._previews[sha]

    # -- the section and the files --------------------------------------------------------------------------------

    def _changed(self) -> bool:
        """What the section shows changed: a preview was made, or the library's revision moved (a harvest saved)."""

        store = self._store
        return self._dirty or (store is not None and store.revision != self._revision)

    def _build(self) -> tuple[Section, ...]:
        store = self._store
        if store is None:
            return ()
        self._revision, self._dirty = store.revision, False
        section = motions_section(self._found, self._previews)
        listed = {item.asset.sha256 for item in self._found}
        files: dict[str, Path] = {}
        for sha, preview in self._previews.items():
            if sha in listed:
                files[preview.preview_sha256] = preview.preview
                if preview.poster is not None:
                    files[preview.poster_sha256] = preview.poster
        self._last = (section, files)
        return (section,)

    def _upload(
        self, client: GatewayClient, section: Section, files: dict[str, Path], cancel: Event
    ) -> None:
        now = self._monotonic()
        if now - self._checked_at >= RECHECK_SECONDS:
            self._uploaded.clear()
            self._refused.clear()
            self._checked_at = now
        sent = 0
        for digest in digests(section):
            if cancel.is_set() or sent >= UPLOADS_PER_CYCLE:
                return
            path = files.get(digest)
            if path is None or digest in self._uploaded or digest in self._refused:
                continue
            try:
                if client.has_motion_media(digest):
                    self._uploaded.add(digest)
                    continue
                with path.open("rb") as stream:
                    client.upload_motion_media(digest, stream, path.stat().st_size)
            except (GatewayRejected, GatewayConflict):
                self._refused.add(digest)
                log.warning("The review gateway refused a movement preview")
                continue
            except OSError as error:
                log.warning("A movement preview could not be sent (%s)", type(error).__name__)
                continue
            self._uploaded.add(digest)
            sent += 1


def library_of(video: Any) -> Library:
    """The application's Motion Library through its one Video Workflow controller (``None`` when unavailable)."""

    def opened() -> MotionLibraryStore | None:
        if video is None:
            return None
        try:
            store: MotionLibraryStore = video.motion_library()
        except (LibraryError, OSError):
            return None
        return store

    return opened


__all__ = ["FEATURE", "MotionMediaSync", "library_of"]
