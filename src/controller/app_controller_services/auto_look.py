"""The automatic look: the worker's vision model sees each new picture before the owner rates it (SMART-REVIEW-200).

Owner decisions OD-1, OD-2, OD-4 and OD-6 in ``docs/work_packages/SMART-REVIEW-200_vision_review_preview.md`` section 9.
One background thread follows the phone ledger, newest picture first, and asks the approved default vision model once per
picture; a picture it declines is asked once more of the approved uncensored model. Each answer becomes one ``ai_look``
row (``src/review/ai_looks.py``). It is an AI Assist request: no job, no queue and no file is touched, and the answer
never moves, hides or rates anything.

It always gives way: the service cancels a look when the owner asks for anything, and a cancelled look is asked again
later. While the worker is away, or an approval is missing, it waits with a growing pause and says so in one line of
state text. It starts at the newest picture on its first run, and never works through the backlog.
"""

from __future__ import annotations

import hashlib
import io
import logging
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.ai_assist.contracts import AssistOutcome, AssistRequest, OutcomeCode, SuggestionKind
from src.ai_assist.image import prepare_image
from src.ai_assist.remote_preview import (
    DEFAULT_MODEL,
    UNCENSORED_MODEL,
    RemoteApproval,
    RemoteSettings,
)
from src.controller.app_controller_services.auto_look_files import (
    Place,
    Published,
    PublishedLedger,
    load_place,
    load_switch,
    save_place,
    save_switch,
)
from src.learning.learning_paths import get_learning_records_path
from src.review.ai_looks import (
    ARM_DEFAULT,
    ARM_UNCENSORED,
    OUTCOME_DECLINED,
    OUTCOME_FAILED,
    OUTCOME_IMAGE_UNREADABLE,
    OUTCOME_MALFORMED,
    OUTCOME_SUGGESTION,
    OUTCOME_TIMEOUT,
    AiLook,
    append_look,
    is_rated,
    read_looks,
    utc_now,
)
from src.review.archive import configured_output_root
from src.review.review_evidence import EvidenceIndex
from src.utils.thread_registry import get_thread_registry

log = logging.getLogger(__name__)

#: Only the newest pictures are considered, so a long absence of the worker never becomes a backlog. The busiest day seen
#: so far sent about 1,100 stills at once, and all of those must fit.
MAX_PENDING = 2000
IDLE_SECONDS = 20.0
#: The pause after the owner's own ask cancelled or refused a look.
GIVE_WAY_SECONDS = 5.0
BACKOFF_SECONDS = (30.0, 60.0, 120.0, 300.0, 600.0)
#: How old the owner's ratings may be when a picture is chosen; reading them parses the whole records file.
RATINGS_SECONDS = 60.0
#: A picture that made the default model fail this often is recorded as "no suggestion".
MAX_ATTEMPTS = 3
#: Uncensored answers that failed in a row before it is no longer asked in this session.
MAX_FALLBACK_FAILURES = 3
#: The model stays on the worker this long when another picture is ready for it; after the last one it is unloaded at once.
KEEP_ALIVE_SECONDS = 30

_OFF = "Off."
_IDLE = "Waiting for new pictures."
_LOOKING = "Looking at a new picture."
_AWAY = "Waiting for the worker."
_YIELD = "Waiting while you use the AI."
_TOUCH_UP = "Waiting for a touch-up on the worker."
_NO_PHONE = "Waiting for the phone library."
_PREVIEW_OFF = "Waiting: Remote Preview is off."
_NOT_APPROVED = "Waiting: the default Qwen model is not approved."
_MISMATCH = "Waiting: the worker's model is not the approved one."
_UNSAVED = "Waiting: the last answer could not be saved."
_STOPPED = "Stopped."
_FALLBACK_STOPPED = "The uncensored model kept failing and is not asked again until a restart."

#: Service reasons that are about the worker or its connection, not about the picture.
_WORKER_REASONS = ("remote_disconnected", "remote_health_")


@dataclass(frozen=True, slots=True)
class _Ask:
    picture: Published
    arm: str
    approval: RemoteApproval


def _outcome_of(outcome: AssistOutcome) -> str:
    """The closed word a record keeps for what came back. Only a parsed answer is a suggestion."""

    if outcome.code is OutcomeCode.SUGGESTION:
        answer = outcome.suggestion.image_review if outcome.suggestion is not None else None
        return OUTCOME_SUGGESTION if answer is not None else OUTCOME_MALFORMED
    if outcome.code is OutcomeCode.REFUSED_BY_MODEL:
        unreadable = outcome.reason == "refused_image_unreadable"
        return OUTCOME_IMAGE_UNREADABLE if unreadable else OUTCOME_DECLINED
    return {
        OutcomeCode.MALFORMED: OUTCOME_MALFORMED,
        OutcomeCode.TIMEOUT: OUTCOME_TIMEOUT,
    }.get(outcome.code, OUTCOME_FAILED)


def _is_today(looked_at: str) -> bool:
    moment = datetime.fromisoformat(looked_at).replace(tzinfo=UTC)
    return moment.astimezone().date() == datetime.now().astimezone().date()


class AutoLook:
    """One tracked background thread. ``step`` does at most one look and returns how long to wait, so it can be tested
    without a thread or a clock."""

    def __init__(
        self,
        service: Any,
        settings: Callable[[], RemoteSettings],
        *,
        output_root: Callable[[], Path],
        records_path: Path | None = None,
        ledger: PublishedLedger | None = None,
        settings_dir: Path | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._service = service
        self._settings = settings
        self._output_root = output_root
        self._records = records_path or get_learning_records_path(create_parent=False)
        self._ledger = ledger or PublishedLedger()
        self._settings_dir = settings_dir
        self._clock = clock
        self._enabled = load_switch(settings_dir)
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._state = _IDLE if self._enabled else _OFF
        self._place: Place | None = None
        #: The switch was off: what came before it was turned on again is not looked at.
        self._start_again = not self._enabled
        self._looks: dict[tuple[str, str], AiLook] | None = None
        self._evidence: EvidenceIndex | None = None
        self._evidence_stamp: tuple[int, int] | None = None
        self._evidence_at = 0.0
        #: Pictures this session is finished with that have no row to say so (missing, changed, old or unreadable files).
        self._finished: set[str] = set()
        self._attempts: dict[str, int] = {}
        self._failed_waits = 0
        self._fallback_failures = 0
        self._unsaved: AiLook | None = None

    # -- the owner's switch -------------------------------------------------------------------------------------------

    @property
    def enabled(self) -> bool:
        return self._enabled

    def set_enabled(self, enabled: bool) -> str:
        """Set the switch; off stops new looks at once and cancels the running one. Returns a problem text or ``""``."""

        self._enabled = enabled
        if not enabled:
            self._start_again = True
            self._state = _OFF
            self._service.cancel_look()
        elif self._state == _OFF:
            self._state = _IDLE
        self._wake.set()
        try:
            save_switch(enabled, self._settings_dir)
        except OSError:
            log.warning("The AI look setting could not be saved", exc_info=True)
            return "This choice could not be saved; it holds until StableNew closes."
        return ""

    def state_text(self) -> str:
        """One line for the AI Preview window. Reads memory only, so it is safe on the GUI thread."""

        looks = self._looks or {}
        # A copy: the background thread may add a look while this counts.
        today = len(
            {look.file_sha256 for look in list(looks.values()) if _is_today(look.looked_at)}
        )
        parts = [self._state]
        if today:
            parts.append(f"Looked at {today} today.")
        if self._enabled and self._fallback_failures >= MAX_FALLBACK_FAILURES:
            parts.append(_FALLBACK_STOPPED)
        return " ".join(parts)

    # -- lifetime -----------------------------------------------------------------------------------------------------

    def start(self) -> None:
        self._thread = get_thread_registry().spawn(
            target=self._work, name="AiAutoLook", purpose="Automatic AI look at new pictures"
        )

    def begin_shutdown(self) -> None:
        """Stop without waiting. The service cancels a running look itself when it closes; this covers any order."""

        self._stop.set()
        self._wake.set()
        self._service.cancel_look()

    def join(self, timeout: float) -> bool:
        thread = self._thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(max(0.0, timeout))
        return thread is None or not thread.is_alive()

    def _work(self) -> None:
        while not self._stop.is_set():
            try:
                delay = self.step()
            except Exception as error:  # noqa: BLE001 - the look is optional; the app keeps running without it
                # The type only: exception text could name a file.
                log.warning("The automatic AI look failed (%s); waiting", type(error).__name__)
                delay = self._backoff()
            if delay > 0:
                self._wake.wait(delay)
            self._wake.clear()
        self._state = _STOPPED

    # -- one step -----------------------------------------------------------------------------------------------------

    def step(self) -> float:
        """Look at the newest waiting picture, if there is one. Returns the seconds to wait before the next step."""

        if not self._enabled:
            return self._rest(_OFF, BACKOFF_SECONDS[-1])
        place = self._current_place()
        if self._looks is None:
            self._looks = read_looks(self._records)
        if self._unsaved is not None and not self._save(self._unsaved):
            return self._rest(_UNSAVED, self._backoff())
        settings = self._settings()
        if not settings.preferred:
            return self._rest(_PREVIEW_OFF, BACKOFF_SECONDS[0])
        approvals = {approval.model: approval for approval in settings.approvals}
        default = approvals.get(DEFAULT_MODEL)
        if default is None:
            return self._rest(_NOT_APPROVED, BACKOFF_SECONDS[0])
        pictures = self._ledger.newer_than(place.at, MAX_PENDING)
        if pictures is None:
            return self._rest(_NO_PHONE, BACKOFF_SECONDS[1])
        asks = self._asks(pictures, place, default, approvals.get(UNCENSORED_MODEL))
        self._move_place(place, pictures, asks)
        if not asks:
            return self._rest(_IDLE, IDLE_SECONDS)
        # One model after the other, so a declined picture costs one model change for the batch and not one each.
        # The sort is stable, so the newest picture stays first within each group.
        asks.sort(
            key=lambda ask: (
                ask.arm == ARM_UNCENSORED,
                self._attempts.get(ask.picture.file_sha256, 0),
            )
        )
        return self._look(asks[0], more=len(asks) > 1 and asks[1].arm == asks[0].arm)

    def _rest(self, state: str, seconds: float) -> float:
        if self._enabled or state == _OFF:
            if state != self._state:
                log.info("Automatic AI look: %s", state)
            self._state = state
        return seconds

    def _backoff(self) -> float:
        seconds = BACKOFF_SECONDS[min(self._failed_waits, len(BACKOFF_SECONDS) - 1)]
        self._failed_waits += 1
        return seconds

    # -- which picture ------------------------------------------------------------------------------------------------

    def _current_place(self) -> Place:
        """The saved place; on the first run, and after the switch was off, it is now, so no backlog is looked at."""

        place = None if self._start_again else self._place or load_place(self._settings_dir)
        if place is None:
            place = Place.now()
            save_place(place, self._settings_dir)
            self._start_again = False
        self._place = place
        return place

    def _move_place(self, place: Place, pictures: list[Published], asks: list[_Ask]) -> None:
        """Everything sent before the oldest picture still waiting is finished with."""

        oldest = min((ask.picture.at for ask in asks), default=None)
        done = [item.at for item in pictures if oldest is None or item.at < oldest]
        if done:
            moved = Place(max(done), place.since)
            save_place(moved, self._settings_dir)
            self._place = moved

    def _ratings(self) -> EvidenceIndex:
        try:
            stat = self._records.stat()
            stamp = (stat.st_mtime_ns, stat.st_size)
        except OSError:
            stamp = None
        due = self._clock() - self._evidence_at >= RATINGS_SECONDS
        if self._evidence is None or (due and stamp != self._evidence_stamp):
            self._evidence = EvidenceIndex.read(self._records, strict_io=True)
            self._evidence_stamp, self._evidence_at = stamp, self._clock()
        return self._evidence

    def _asks(
        self,
        pictures: list[Published],
        place: Place,
        default: RemoteApproval,
        uncensored: RemoteApproval | None,
    ) -> list[_Ask]:
        """The pictures still waiting for an answer, each digest once."""

        if not pictures:
            return []
        if self._fallback_failures >= MAX_FALLBACK_FAILURES:
            uncensored = None
        looks, evidence = self._looks or {}, self._ratings()
        root = self._output_root()
        asks: dict[str, _Ask] = {}
        for picture in pictures:
            digest = picture.file_sha256
            if digest in self._finished or digest in asks or (digest, ARM_UNCENSORED) in looks:
                continue
            first = looks.get((digest, ARM_DEFAULT))
            if first is None:
                ask = _Ask(picture, ARM_DEFAULT, default)
            elif first.outcome == OUTCOME_DECLINED and uncensored is not None:
                ask = _Ask(picture, ARM_UNCENSORED, uncensored)
            else:
                continue
            if is_rated(evidence, digest):
                continue
            if not self._is_new(root / picture.rel_path, place):
                self._finished.add(digest)
                continue
            asks[digest] = ask
        return list(asks.values())

    @staticmethod
    def _is_new(path: Path, place: Place) -> bool:
        try:
            return path.stat().st_mtime >= place.since
        except OSError:
            return False

    # -- one look -----------------------------------------------------------------------------------------------------

    def _look(self, ask: _Ask, *, more: bool) -> float:
        digest = ask.picture.file_sha256
        jpeg = self._picture(ask.picture)
        if jpeg is None:
            self._finished.add(digest)
            return 0.0
        request = AssistRequest(
            request_id=f"look-{uuid.uuid4().hex}",
            kind=SuggestionKind.IMAGE_REVIEW,
            image_jpeg=jpeg,
            is_current=lambda: self._enabled and not self._stop.is_set(),
        )
        self._rest(_LOOKING, 0.0)
        outcome = self._service.look(
            request, ask.approval, keep_alive=KEEP_ALIVE_SECONDS if more else 0
        )
        return self._answered(ask, outcome)

    def _picture(self, picture: Published) -> bytes | None:
        """The reduced JPEG of exactly the bytes the ledger names, or ``None`` when the file is gone, changed or broken."""

        try:
            content = (self._output_root() / picture.rel_path).read_bytes()
            if hashlib.sha256(content).hexdigest() != picture.file_sha256:
                return None
            return prepare_image(io.BytesIO(content))
        except Exception as error:  # noqa: BLE001 - a decoder may raise anything for a broken file
            log.info("A new picture could not be read for the AI look (%s)", type(error).__name__)
            return None

    def _answered(self, ask: _Ask, outcome: AssistOutcome) -> float:
        digest, code = ask.picture.file_sha256, outcome.code
        if code in (OutcomeCode.CANCELLED, OutcomeCode.BUSY):
            return self._rest(_YIELD if self._enabled else _OFF, GIVE_WAY_SECONDS)
        if outcome.reason == "service_closed":
            return self._rest(_STOPPED, BACKOFF_SECONDS[-1])
        if code is OutcomeCode.GENERATION_ACTIVE:
            return self._rest(_TOUCH_UP, self._backoff())
        fallback = ask.arm == ARM_UNCENSORED
        if code is OutcomeCode.INTEGRITY_FAILED:
            if fallback:
                # The approved uncensored model is not what the worker has: asking again would only fail again.
                self._fallback_failures = MAX_FALLBACK_FAILURES
                return 0.0
            return self._rest(_MISMATCH, self._backoff())
        if code is OutcomeCode.UNAVAILABLE and outcome.reason.startswith(_WORKER_REASONS):
            return self._rest(_AWAY, self._backoff())
        word = _outcome_of(outcome)
        answered = word in (OUTCOME_SUGGESTION, OUTCOME_DECLINED, OUTCOME_IMAGE_UNREADABLE)
        if fallback:
            # One ask only, whatever comes back. It has never been tried with a picture, so it must earn its model loads.
            self._fallback_failures = 0 if answered else self._fallback_failures + 1
        elif not answered:
            self._attempts[digest] = self._attempts.get(digest, 0) + 1
            if self._attempts[digest] < MAX_ATTEMPTS:
                return self._rest(_AWAY, self._backoff())
        self._attempts.pop(digest, None)
        if answered:
            self._failed_waits = 0
        try:
            row = self._row(ask, outcome, word)
        except (
            ValueError
        ):  # an answer the record does not accept is no suggestion, never a half-saved one
            row = self._row(ask, outcome, OUTCOME_MALFORMED)
        if not self._save(row):
            return self._rest(_UNSAVED, self._backoff())
        return 0.0 if answered else self._backoff()

    @staticmethod
    def _row(ask: _Ask, outcome: AssistOutcome, word: str) -> AiLook:
        answer = outcome.suggestion.image_review if outcome.suggestion is not None else None
        told = answer if word == OUTCOME_SUGGESTION else None
        return AiLook(
            file_sha256=ask.picture.file_sha256,
            arm=ask.arm,
            model_name=ask.approval.model,
            model_digest=ask.approval.digest,
            outcome=word,
            latency_ms=max(0, int(outcome.elapsed_ms or 0)),
            looked_at=utc_now(),
            verdict=told.verdict if told else "",
            findings=tuple((item.category, item.region) for item in told.findings) if told else (),
            subject_count=told.subject_count if told else "",
        )

    def _save(self, look: AiLook) -> bool:
        """Keep the answer. One that cannot be written is tried again before the next look, so no model load is lost."""

        self._unsaved = look
        try:
            append_look(self._records, look)
        except OSError:  # TimeoutError included: another writer holds the file
            return False
        self._unsaved = None
        if self._looks is not None:
            self._looks[look.key] = look
        return True


def start_auto_look(app: Any) -> AutoLook | None:
    """Start the automatic look for the running app; called once by ``src/main.py``. A failure leaves the app without it."""

    try:
        ai = getattr(app, "ai_assist", None)
        if ai is None or ai.service is None:
            return None
        manager = getattr(app, "config_manager", None) or getattr(app, "_config_manager", None)
        look = AutoLook(
            ai.service,
            lambda: ai.remote_preview()[0],
            output_root=lambda: configured_output_root(manager),
        )
        if not ai.attach_auto_look(look):
            return None
        look.start()
        return look
    except Exception:  # noqa: BLE001 - the look is optional; the app must still start
        log.exception("The automatic AI look is unavailable")
        return None


__all__ = [
    "KEEP_ALIVE_SECONDS",
    "MAX_ATTEMPTS",
    "MAX_FALLBACK_FAILURES",
    "AutoLook",
    "start_auto_look",
]
