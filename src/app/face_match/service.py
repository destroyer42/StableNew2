"""One tracked background thread that makes face matches while nothing else runs, and what the PC and the phone may say.

First the file the Review tab shows, then the clips of answered sittings, then the newest files sent to the phone. A score
is made only while no job runs, and one under way is stopped when a job starts. Everything here is information.
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.app.face_match.failures import EXPECTED
from src.app.face_match.held import (
    FileDigests,
    RatedFile,
    Sittings,
    read_sittings,
    stoppable_digest,
)
from src.app.face_match.published import newest_files
from src.app.face_match.references import references_of
from src.app.face_match.scorer import IdentScorer, ScoreFailed, ScoreStopped
from src.app.face_match.store import FaceMatchStore
from src.app.face_match.words import FaceMatch
from src.utils.thread_registry import get_thread_registry

log = logging.getLogger(__name__)

NEWEST_FILES = 200
IDLE_SECONDS = 30.0
BUSY_SECONDS = 10.0
#: The job table is asked at most this often while a score runs.
BUSY_CHECK_SECONDS = 1.0

NOT_INSTALLED = "Face match: not installed"
HELD = "Face match: hidden until you answer its sitting"
WAITING = "Face match: waiting for the running job"
WORKING = "Face match: checking…"
FAILED = "Face match: could not be checked"
#: Nothing is known about a reference, or the switch is off: no line.
SILENT = ""


@dataclass(frozen=True, slots=True)
class PhoneRows:
    #: ``(sha256 sent, match)``, newest first.
    items: tuple[tuple[str, FaceMatch], ...]
    ratings: tuple[tuple[RatedFile, FaceMatch], ...]


def _key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(path))


class FaceMatchService:
    """``step`` scores at most one file and returns how long to wait, so it can be tested without a thread."""

    def __init__(
        self,
        store: FaceMatchStore,
        repository: Any,
        *,
        busy: Callable[[], bool],
        output_root: Callable[[], Path],
        published: Callable[[int], list[tuple[str, str, str]]],
        rating_folder: Path,
        scorer: Any = None,
        references: Callable[[Path, Any], tuple[Path, ...]] = references_of,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._store = store
        self._repository = repository
        self._busy = busy
        self._output_root = output_root
        self._published = published
        self._rating_folder = rating_folder
        self._scorer = scorer or IdentScorer()
        self._references = references
        self._clock = clock
        self._enabled = store.enabled()
        self._digests = FileDigests(self._read_digest)
        self._sitting_digests = FileDigests(self._read_digest)
        self._sitting_lock = threading.Lock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._unlisten: Callable[[], None] | None = None
        self._wanted: Path | None = None
        self._line: tuple[str, str] = ("", SILENT)
        self._busy_at = float("-inf")
        self._busy_was = True
        #: By the file's digest (and a sitting's reference): what is known this session. ``None``: nothing to compare.
        self._made: dict[tuple[str, str], FaceMatch | None] = {}
        self._failed: set[tuple[str, str]] = set()
        #: Rises whenever something the phone may show has changed.
        self.revision = 0

    # -- the PC's line and switch (memory only, safe on Tk) ------------------------------------------------------------

    @property
    def enabled(self) -> bool:
        return self._enabled

    def set_enabled(self, enabled: bool) -> str:
        """Set the switch; off stops a running score at once. Returns a problem text or ``""``."""

        self._enabled = enabled
        self.revision += 1
        self._line = ("", SILENT)
        self._wake.set()
        try:
            self._store.set_enabled(enabled)
        except OSError:
            log.warning("The face match switch could not be saved", exc_info=True)
            return "This choice could not be saved; it holds until StableNew closes."
        return ""

    def show(self, path: Path | None) -> None:
        """The file the Review tab shows now: it is looked at first."""

        self._wanted = path
        if path is not None:
            self._line = (_key(path), WORKING if self._enabled else SILENT)
            self._wake.set()

    def line_for(self, path: Path) -> str:
        key, text = self._line
        return text if self._enabled and key == _key(path) else SILENT

    # -- lifetime ------------------------------------------------------------------------------------------------------

    def start(self) -> None:
        registry = get_thread_registry()
        # The app's shutdown joins this thread before anything calls shutdown(): the registry has to signal it.
        self._unlisten = registry.add_shutdown_listener(self._signal_stop)
        self._thread = registry.spawn(
            target=self._work, name="FaceMatch", purpose="Face match of results to their reference"
        )

    def _signal_stop(self) -> None:
        """Signal only: a running score sees it and ends its own child."""

        self._stop.set()
        self._wake.set()

    def shutdown(self, timeout: float = 5.0) -> bool:
        self._signal_stop()
        if self._unlisten is not None:
            self._unlisten()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout)
        return thread is None or not thread.is_alive()

    def _work(self) -> None:
        while not self._stop.is_set():
            try:
                delay = self.step()
            except ScoreStopped:  # closing, in the middle of reading a file
                return
            except EXPECTED as error:  # information only; the app goes on without it
                log.warning("The face match paused (%s)", type(error).__name__)
                delay = IDLE_SECONDS
            # Asked again: the step clears the wake-up, and with it one that a stop has just set.
            if delay and not self._stop.is_set():
                self._wake.wait(delay)
            self._wake.clear()

    # -- work ----------------------------------------------------------------------------------------------------------

    def _check_stop(self) -> None:
        if self._stop.is_set():
            raise ScoreStopped

    def _read_digest(self, path: Path) -> str:
        return stoppable_digest(path, self._check_stop)

    def _busy_now(self) -> bool:
        now = self._clock()
        if now - self._busy_at >= BUSY_CHECK_SECONDS:
            self._busy_was, self._busy_at = bool(self._busy()), now
        return self._busy_was

    def _cancelled(self, wanted: Path | None) -> bool:
        # Another file on screen goes before the backlog, but the file being shown is finished.
        return (
            self._stop.is_set()
            or not self._enabled
            or self._busy_now()
            or (wanted is None and self._pending_wanted())
        )

    def _pending_wanted(self) -> bool:
        path = self._wanted
        return path is not None and self._line == (_key(path), WORKING)

    def _sittings(self) -> Sittings:
        with self._sitting_lock:  # the sync worker reads them too
            return read_sittings(self._rating_folder, self._sitting_digests, check=self._check_stop)

    def step(self) -> float:
        self._wake.clear()
        if not self._enabled:
            return IDLE_SECONDS
        if not self._scorer.installed():
            self._say(self._wanted, NOT_INSTALLED)
            return IDLE_SECONDS
        sittings = self._sittings()
        wanted = self._wanted
        if wanted is not None:
            waiting = self._look_at_wanted(wanted, sittings)
            if waiting:
                return waiting
        if self._busy_now():
            return BUSY_SECONDS
        return self._backlog(sittings)

    def _say(self, path: Path | None, text: str) -> None:
        # Not when the Review tab has moved on: its new file has its own line.
        if path is not None and self._line[0] == _key(path):
            self._line = (_key(path), text)

    def _look_at_wanted(self, path: Path, sittings: Sittings) -> float:
        try:
            digest = self._digests.of(path)
        except OSError:
            self._say(path, SILENT)
            return 0.0
        if digest in sittings.held:
            self._say(path, HELD)
            return 0.0
        try:
            match = self._match(path, digest, None, wanted=path)
        except ScoreStopped:
            self._say(path, WAITING)
            return BUSY_SECONDS if self._enabled and not self._stop.is_set() else 0.0
        except ScoreFailed:
            self._say(path, FAILED)
            return 0.0
        self._say(path, match.line if match is not None else SILENT)
        return 0.0

    def _backlog(self, sittings: Sittings) -> float:
        """One file not looked at yet; its absence means there is nothing to do for a while."""

        for rated in sittings.rated:
            if self._try(rated.path, rated.reference):
                return 0.01
        root = self._output_root()
        for _sent, file_sha256, rel_path in self._published(NEWEST_FILES):
            key = (file_sha256, "")
            if key in self._made or key in self._failed or file_sha256 in sittings.held:
                continue
            path = root / rel_path
            if self._try(path, None):
                return 0.01
            self._failed.add(key)  # gone, or not the bytes that were sent
        return IDLE_SECONDS

    def _try(self, path: Path, reference: Path | None) -> bool:
        """Whether anything new was learned about ``path``."""

        try:
            digest = self._digests.of(path)
        except OSError:
            return False
        key = (digest, "" if reference is None else _key(reference))
        if key in self._made or key in self._failed:
            return False
        try:
            self._match(path, digest, reference, wanted=None)
        except (ScoreFailed, ScoreStopped):
            pass
        return True

    def _match(
        self, path: Path, digest: str, reference: Path | None, *, wanted: Path | None
    ) -> FaceMatch | None:
        key = (digest, "" if reference is None else _key(reference))
        if key in self._made:
            return self._made[key]
        if key in self._failed:
            raise ScoreFailed("tried before in this session")
        references = (
            (reference,)
            if reference is not None and reference.is_file()
            else self._references(path, self._repository)
        )
        try:
            digests = sorted({self._digests.of(item) for item in references} - {digest})
            if not digests:
                self._made[key] = None
                return None
            chosen = hashlib.sha256("|".join(digests).encode()).hexdigest()
            match = self._store.get(digest, chosen)
            if match is None:
                if self._cancelled(wanted):
                    raise ScoreStopped
                match = self._scorer.score(path, references, lambda: self._cancelled(wanted))
                self._store.put(digest, chosen, match)
        except (ScoreFailed, OSError, ValueError) as error:
            log.info("A face match could not be made (%s)", type(error).__name__)
            self._failed.add(key)
            raise ScoreFailed("not scored") from error
        self._made[key] = match
        self.revision += 1
        return match

    # -- what the phone may be told (the sync worker's thread) -----------------------------------------------------------

    def phone_rows(self) -> PhoneRows:
        """Only words and numbers. A file of an unanswered sitting is left out, so its number never leaves the PC.

        Raises ``ScoreStopped`` while closing: a part of the rows would tell the phone that the others are gone.
        """

        if not self._enabled:
            return PhoneRows((), ())
        sittings = self._sittings()
        made = dict(self._made)
        items = []
        for sent, file_sha256, _path in self._published(NEWEST_FILES):
            match = made.get((file_sha256, ""))
            if match is not None and file_sha256 not in sittings.held:
                items.append((sent, match))
        ratings = []
        for rated in sittings.rated:
            try:
                digest = self._digests.of(rated.path)
            except OSError:
                continue
            match = made.get((digest, "" if rated.reference is None else _key(rated.reference)))
            # The same clip may be asked about again in a newer sitting.
            if match is not None and digest not in sittings.held:
                ratings.append((rated, match))
        return PhoneRows(tuple(items), tuple(ratings))


def start_face_match(app: Any) -> FaceMatchService | None:
    """Start it for the running app; called once by ``src/main.py``. A failure leaves the app without it."""

    try:
        from src.app.phone_control.queue_depth import jobs_running
        from src.app.review_gateway_ratings import default_rating_folder
        from src.app.review_gateway_store import _local_state_dir
        from src.review.archive import configured_output_root
        from src.review.review_lineage import repository_of

        repository = repository_of(app)
        if repository is None:
            return None
        manager = getattr(app, "config_manager", None) or getattr(app, "_config_manager", None)
        state = _local_state_dir()
        service = FaceMatchService(
            FaceMatchStore(state / "face_match"),
            repository,
            busy=lambda: jobs_running(repository),
            output_root=lambda: configured_output_root(manager),
            published=lambda limit: newest_files(state / "ledger.sqlite3", limit),
            rating_folder=default_rating_folder(),
        )
        app.face_match = service
        service.start()
        return service
    except EXPECTED:  # information only; the app must still start
        log.exception("The face match is unavailable")
        return None
