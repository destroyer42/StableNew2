"""LORA-SCAN-NEW: one press looks up every LoRA without a label by its hash and writes the side files.

Only the SHA-256 leaves the PC, through the same ``EvidenceRefresh`` the checkpoints use. ``DESK`` is the one run of the
app: the PC window and the phone start, stop and read the same one, and both hear when a label changed.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Final

from src.assets.registry import AssetKind, AssetRecord, AssetRegistry
from src.generation_profiles.evidence_refresh import EvidenceRefresh, Lookup
from src.image_backends.lora_labels import (
    BY_HAND,
    FROM_FILE,
    LOOKED_UP,
    LabelError,
    LoraFamily,
    file_names,
    label_of,
    write_label,
)
from src.utils.thread_registry import get_thread_registry

log = logging.getLogger(__name__)

DISCLOSURE: Final = "Sends only each new file's hash to civitai.com. No file name, folder or other data leaves this PC."
OFFLINE: Final = "The lookup service cannot be reached now. Try again later."
RATE_LIMIT: Final = "The lookup service asks to wait. Try again in a few minutes."
SERVICE_ERROR: Final = "The lookup service answered with an error. Try again later."
SCAN_FAILED: Final = "The LoRA folder could not be read. Try again."
UNKNOWN: Final = "The lookup service does not know {count} of them. Choose their model by hand."
SKIPPED: Final = "The service did not answer for every file. Look up again for the rest."
CONFLICT: Final = (
    "The file itself says it is for {own}, so the app may still refuse it until the two agree."
)
MAX_WAIT: Final = 120.0


@dataclass(frozen=True, slots=True)
class LookupState:
    running: bool = False
    text: str = ""
    done: int = 0
    total: int = 0


def new_loras(records: Any) -> list[tuple[AssetRecord, Path]]:
    """Every LoRA file without a base model, with the record that holds its hash."""

    return [
        (record, location.path)
        for record in records
        for location in record.locations
        if location.kind is AssetKind.LORA and label_of(record, location.path).missing
    ]


def _ask(
    service: EvidenceRefresh,
    sha256: str,
    stopped: Callable[[], bool],
    sleep: Callable[[float], None],
) -> dict[str, Any]:
    waited = 0.0
    while True:
        answer = service.refresh(Lookup("civitai", sha256), confirmed=True, cancelled=stopped)
        delay = float(answer.get("retry_after_seconds") or 2)
        if answer.get("status") != "rate_limited" or waited + delay > MAX_WAIT:
            return answer
        waited += delay
        while delay > 0 and not stopped():
            sleep(min(0.25, delay))
            delay -= 0.25


def look_up(
    registry: AssetRegistry,
    service: EvidenceRefresh,
    *,
    stopped: Callable[[], bool] = lambda: False,
    progress: Callable[[LookupState], None] = lambda _state: None,
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """Hash, ask and label; returns the summary in plain words. Labels already written stay when it is stopped."""

    def hashing(path: Path, read: int, size: int) -> None:
        percent = 100 * read // max(1, size)
        progress(LookupState(True, f"Reading {path.stem}: {percent}%"))

    try:
        found = registry.refresh(kinds={AssetKind.LORA}, cancelled=stopped, progress=hashing)
    except InterruptedError:
        return "Stopped. Nothing was changed."
    except (OSError, ValueError):
        log.warning("The LoRA folder could not be read for a lookup")
        return SCAN_FAILED
    waiting = new_loras(found.snapshot.records_for(AssetKind.LORA))
    if not waiting:
        return "Every LoRA has a label already."
    by_hash: dict[str, list[Path]] = {}
    for record, path in waiting:
        by_hash.setdefault(record.sha256, []).append(path)
    labelled = unknown = done = failures = 0
    problem = ""
    for sha256, paths in by_hash.items():
        progress(LookupState(True, "Looking up new LoRAs", done, len(waiting)))
        answer = _ask(service, sha256, stopped, sleep)
        status = answer.get("status")
        if stopped() or status == "cancelled":
            problem = "Stopped."
            break
        if status == "rate_limited":
            problem = RATE_LIMIT
            break
        if status == "unavailable":
            # One unreadable answer is that file's; two in a row is the connection.
            failures += 1
            problem = OFFLINE
            if failures == 2:
                break
            continue
        failures = 0
        problem = SKIPPED if problem == OFFLINE else problem
        if status == "service_error" and answer.get("http_status") != 404:
            problem = SERVICE_ERROR
            break
        done += len(paths)
        base_model = str((answer.get("identification") or {}).get("base_model") or "")
        if not answer.get("hash_matched") or not base_model:
            unknown += len(paths)
            continue
        for path in paths:
            try:
                write_label(
                    path, base_model, LOOKED_UP, trigger_words=answer.get("trained_words") or ()
                )
                labelled += 1
            except LabelError as error:
                problem = str(error)
    parts = [f"{labelled} of {len(waiting)} new LoRAs labelled."]
    if unknown:
        parts.append(UNKNOWN.format(count=unknown))
    return " ".join([*parts, problem]).strip()


class LoraLabelDesk:
    """The app's one lookup run, the labels set by hand, and who wants to know."""

    def __init__(
        self,
        registry: Callable[[], AssetRegistry] = AssetRegistry,
        service: Callable[[], EvidenceRefresh] = lambda: EvidenceRefresh(trained_words=True),
        spawn: Callable[[Callable[[], None]], Any] | None = None,
    ) -> None:
        self._registry, self._service = registry, service
        self._spawn = spawn or self._thread
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._state = LookupState()
        self._listeners: list[Callable[[], None]] = []
        #: Goes up when a label may have changed; a list built at another number is out of date.
        self.changes = 0

    @staticmethod
    def _thread(work: Callable[[], None]) -> None:
        get_thread_registry().spawn(
            target=work, name="LoRA-Lookup", daemon=False, purpose="Look up new LoRAs"
        )

    @property
    def state(self) -> LookupState:
        with self._lock:
            return self._state

    def _set(self, state: LookupState) -> None:
        with self._lock:
            self._state = state

    def listen(self, changed: Callable[[], None]) -> Callable[[], None]:
        """``changed`` is called from any thread after a label changed. Returns the way to stop listening."""

        with self._lock:
            self._listeners.append(changed)

        def forget() -> None:
            with self._lock:
                if changed in self._listeners:
                    self._listeners.remove(changed)

        return forget

    def _tell(self) -> None:
        with self._lock:
            self.changes += 1
            listeners = tuple(self._listeners)
        for changed in listeners:
            try:
                changed()
            except (
                RuntimeError,
                OSError,
                ValueError,
            ):  # one closed window: the others still hear it
                log.debug("A LoRA label listener failed", exc_info=True)

    def start(self) -> bool:
        """Start the run; False when one is running."""

        with self._lock:
            if self._state.running:
                return False
            self._stop = stop = threading.Event()
            self._state = LookupState(True, "Looking for new LoRAs")

        def work() -> None:
            forget = get_thread_registry().add_shutdown_listener(stop.set)
            text = "The lookup failed. Labels already written are kept."
            try:
                text = look_up(
                    self._registry(), self._service(), stopped=stop.is_set, progress=self._set
                )
            finally:  # also after a mistake: the run must end for the next press to work
                forget()
                self._set(replace(self.state, running=False, text=text))
                self._tell()

        try:
            self._spawn(work)
        except (RuntimeError, OSError):
            self._set(LookupState(False, "The lookup could not start. Try again."))
            return False
        return True

    def stop(self) -> None:
        self._stop.set()

    def set_family(
        self, path: Path, family: LoraFamily, *, suggested: bool = False, record: Any = None
    ) -> str:
        """The owner's choice, or a suggestion the owner confirmed. Raises ``LabelError`` in plain words."""

        write_label(path, family.base_model, FROM_FILE if suggested else BY_HAND)
        self._tell()
        own = file_names(record)
        if own is not None and own.group != family.group:
            return f"Labelled for {family.name}. {CONFLICT.format(own=own.name)}"
        return f"Labelled for {family.name}."


DESK: Final = LoraLabelDesk()
