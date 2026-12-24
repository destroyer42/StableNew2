# Subsystem: Queue
# Role: Record who holds graphics card and PC memory when a job fails with out of memory (OOM-SNAPSHOT).

"""Recording only. A job that failed for lack of memory gets a snapshot beside its failure evidence, and one
``OOM_SNAPSHOT`` log line. Nothing is decided from it: it runs after the hold decision, takes at most
``SNAPSHOT_LIMIT_S``, and an error in it is logged and dropped.

``memory_kind`` knows more texts than ``gpu_device_health._OOM_MARKERS`` on purpose. That list also decides whether the
graphics card is probed and quarantined, so new texts there would change what is held.

Other programs appear by program name only: never a command line, a folder or a window title.
"""

from __future__ import annotations

import ctypes
import json
import logging
import os
import re
import shutil
import subprocess
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

import psutil  # type: ignore[import-untyped]

from src.api.webui_failure_evidence import METADATA_KEY, build_failure_evidence
from src.queue.admission_holds import COMFY_REASONS
from src.queue.backend_dependency import classify_job
from src.queue.job_model_key import job_model
from src.utils import LogContext, log_with_ctx
from src.utils import process_inspector_v2 as inspector
from src.utils.error_envelope_v2 import get_attached_envelope, wrap_exception
from src.utils.gpu_device_health import PROBE_ENV, AcceleratorFault, ProbeGate
from src.utils.gpu_process_memory import card_memory_by_pid, commit_memory_mib

logger = logging.getLogger(__name__)

SNAPSHOT_KEY = "memory_snapshot"
SNAPSHOT_LIMIT_S = 3.0
NOT_AVAILABLE = "not available"
CARD, PC, UNCLEAR = "graphics_card", "pc", "unclear"
_LARGEST = 5
_MIB = 1024 * 1024
#: PC memory first: these texts are specific, and the advice differs.
_PC_MARKERS = (
    "not enough memory: you tried",
    "defaultcpuallocator",
    "paging file is too small",
)
#: Python's own error, not the end of ``OutOfMemoryError``.
_PYTHON_MEMORY_ERROR = re.compile(r"\bmemoryerror\b")
_CARD_MARKERS = (
    "cuda out of memory",
    "cuda error: out of memory",
    "outofmemoryerror",
    "allocation on device",
    "gpu ran out of memory",
)
_UNCLEAR_MARKER = "out of memory"

#: What a read, or a job that is not shaped as expected, can raise. ``MemoryError`` belongs here: memory is short.
_ERRORS: tuple[type[Exception], ...] = (
    ArithmeticError,
    AttributeError,
    ImportError,
    LookupError,
    MemoryError,
    OSError,
    RuntimeError,
    TypeError,
    ValueError,
    ctypes.ArgumentError,
    subprocess.SubprocessError,
    psutil.Error,
)

Parts = dict[str, Any]


def memory_kind(*texts: Any) -> str | None:
    """Which memory ran out according to the failure text, or ``None`` when it is not a memory failure."""

    text = " | ".join(str(item) for item in texts if item).lower()
    if any(marker in text for marker in _PC_MARKERS) or _PYTHON_MEMORY_ERROR.search(text):
        return PC
    if any(marker in text for marker in _CARD_MARKERS):
        return CARD
    return UNCLEAR if _UNCLEAR_MARKER in text else None


def failure_kind(result: Mapping[str, Any] | None, exc: BaseException | None) -> str | None:
    if exc is not None:
        evidence: Any = build_failure_evidence(exc)
        texts = [type(exc).__name__, str(exc)]
    else:
        metadata = (result or {}).get("metadata")
        evidence = metadata.get(METADATA_KEY) if isinstance(metadata, Mapping) else None
        texts = [str((result or {}).get("error") or "")]
    evidence = evidence if isinstance(evidence, Mapping) else {}
    kind = memory_kind(*texts, evidence.get("exception_type"))
    if kind is None and evidence.get("accelerator_fault") == AcceleratorFault.OUT_OF_MEMORY.value:
        return UNCLEAR  # Forge's answer said so; only the code was kept
    return kind


def _engine(job: Any) -> str:
    dependency = classify_job(job)
    if dependency.reason in COMFY_REASONS:
        return "ComfyUI"
    return "Forge" if dependency.held_by_webui_outage else dependency.reason


def _seconds_run(job: Any) -> float | None:
    started = getattr(job, "started_at", None)
    if not isinstance(started, datetime):
        return None
    now = datetime.now(UTC) if started.tzinfo else datetime.now(UTC).replace(tzinfo=None)
    return round((now - started).total_seconds(), 1)


# -- what is read ----------------------------------------------------------------------------------------------------


def _probe_enabled() -> bool:
    return os.environ.get(PROBE_ENV, "").strip().lower() not in {"0", "false", "no", "off"}


def read_cards() -> tuple[str, list[dict[str, int]]] | None:
    """``(driver version, [{total, used, free} in MiB])`` from one bounded ``nvidia-smi`` query."""

    executable = shutil.which("nvidia-smi")
    if not executable:
        return None
    fields = "driver_version,memory.total,memory.used,memory.free"
    done = subprocess.run(
        [executable, f"--query-gpu={fields}", "--format=csv,noheader,nounits"],
        capture_output=True,
        text=True,
        timeout=2.0,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    driver, cards = "", []
    for line in done.stdout.splitlines() if done.returncode == 0 else ():
        driver, *sizes = (part.strip() for part in line.split(","))
        total, used, free = (round(float(size)) for size in sizes)
        cards.append({"total_mib": total, "used_mib": used, "free_mib": free})
    return (driver, cards) if cards else None


def free_card_mib() -> int | None:
    """Free memory of the first card, or ``None`` when it cannot be read or the read is switched off."""

    try:
        found = read_cards() if _probe_enabled() else None
    except _ERRORS:  # a measurement only
        logger.debug("The free graphics card memory could not be read", exc_info=True)
        return None
    return found[1][0]["free_mib"] if found else None


def _pc_memory() -> dict[str, int]:
    memory = psutil.virtual_memory()
    found = {"total_mib": round(memory.total / _MIB), "free_mib": round(memory.available / _MIB)}
    if commit := commit_memory_mib():
        found.update(commit_limit_mib=commit[0], commit_free_mib=commit[1])
    return found


def _process_kind(process: inspector.ProcessInfo) -> str:
    if process.pid == os.getpid() or inspector._is_stablenew_main_process(process.cmdline):
        return "app"
    if inspector._is_comfyui_process(process.cmdline, process.cwd):
        return "ComfyUI"
    if inspector._is_webui_process(process.cmdline, process.cwd):
        return "Forge"
    return "test run" if inspector._is_pytest_process(process.cmdline) else "other"


def _own_processes(card: Mapping[int, int] | None) -> list[dict[str, Any]]:
    now = time.time()
    rows = [
        {
            "pid": process.pid,
            "kind": _process_kind(process),
            "age_s": round(now - process.create_time) if process.create_time else None,
            "pc_mib": round(process.rss_mb) if process.rss_mb is not None else None,
            "card_mib": card.get(process.pid, 0) if card is not None else NOT_AVAILABLE,
        }
        for process in inspector.iter_stablenew_like_processes()
    ]
    return sorted(rows, key=lambda row: -(row["pc_mib"] or 0))


def _program(process: Any) -> str:
    """The bare program name of another process."""

    try:
        return str(process.name()).replace("\\", "/").rpartition("/")[2] or "unknown"
    except (psutil.Error, OSError):
        return "unknown"


def _other_card_users(card: Mapping[int, int], own: set[int]) -> list[dict[str, Any]]:
    others = sorted(
        ((size, pid) for pid, size in card.items() if pid not in own and size > 0), reverse=True
    )
    rows = []
    for size, pid in others[:_LARGEST]:
        try:
            name = _program(psutil.Process(pid))
        except (psutil.Error, OSError):
            name = "unknown"
        rows.append({"program": name, "card_mib": size})
    return rows


def _other_pc_users(own: set[int]) -> list[dict[str, Any]]:
    sizes = []
    with inspector.hold_process_scan_lock():
        for process in psutil.process_iter():
            if process.pid in own:
                continue
            try:
                sizes.append((process.memory_info().rss, process.pid, process))
            except (psutil.Error, OSError):
                continue
    sizes.sort(key=lambda item: item[:2], reverse=True)
    return [
        {"program": _program(process), "pc_mib": round(size / _MIB)}
        for size, _pid, process in sizes[:_LARGEST]
    ]


def collect_holders(parts: Parts) -> None:
    """Fill ``parts`` step by step, quickest first, so that a slow step costs only itself and what follows it."""

    def step(name: str, read: Callable[[], Any]) -> Any:
        try:
            value = read()
        except _ERRORS:  # one unreadable source must not cost the others
            logger.debug("Memory snapshot: %s could not be read", name, exc_info=True)
            value = None
        parts[name] = NOT_AVAILABLE if value is None else value
        return value

    step("pc", _pc_memory)
    driver_and_cards: list[Any] = []

    def cards() -> list[dict[str, int]] | None:
        driver_and_cards.extend(read_cards() or ())
        return driver_and_cards[1] if driver_and_cards else None

    step("cards", cards)
    parts["driver_now"] = driver_and_cards[0] if driver_and_cards else NOT_AVAILABLE
    per_process: dict[int, int] = {}

    def card_sum() -> int | None:
        per_process.update(card_memory_by_pid() or {})
        return sum(per_process.values()) if per_process else None

    # Far below the card's "used" means that the figures per process miss something.
    known = step("card_sum_of_processes_mib", card_sum) is not None
    own_rows = step("own_processes", lambda: _own_processes(per_process if known else None))
    own = {row["pid"] for row in own_rows or ()} | {os.getpid()}
    if own_rows is not None:
        step(
            "largest_other_card_users",
            lambda: _other_card_users(per_process, own) if known else None,
        )
        step("largest_other_pc_users", lambda: _other_pc_users(own))


# -- the recorder ----------------------------------------------------------------------------------------------------


class MemoryFailureRecorder:
    """One per queue; called by the one queue worker after each finished job."""

    def __init__(
        self,
        *,
        collect: Callable[[Parts], None] | None = None,
        limit_s: float = SNAPSHOT_LIMIT_S,
    ) -> None:
        self._collect = collect
        self._limit_s = limit_s
        self._gate = ProbeGate()
        self._start_gate = ProbeGate()
        self._driver_at_start: str | None = None
        self._previous: dict[str, str] | None = None
        self._read_driver_at_start()

    def _read_driver_at_start(self) -> None:
        """Remember the driver version the app started with (the queue is built then). Does not wait for it."""

        def read() -> None:
            try:
                found = read_cards()
            except _ERRORS:  # evidence only
                logger.debug("The driver version at start could not be read", exc_info=True)
                return
            self._driver_at_start = found[0] if found else None

        if _probe_enabled():
            self._start_gate.launch(read)

    def observe_success(self, job: Any) -> None:
        """Remember what ran, for the next job's snapshot. A cancelled job is not seen here."""

        try:
            self._previous = {"engine": _engine(job), "model": job_model(job)[1]}
        except _ERRORS:  # recording must never touch the job's outcome
            self._previous = None
            logger.debug("Memory snapshot: the finished job could not be named", exc_info=True)

    @contextmanager
    def recording_after(
        self, job: Any, *, result: dict[str, Any] | None = None, exc: BaseException | None = None
    ) -> Iterator[Callable[[], Parts | None]]:
        """Record once the body has decided: these seconds must not count towards the brake's time limit.

        The body gets a call that records at once and returns the snapshot: the memory first aid must see who holds the
        memory before it frees any. A failure is recorded once either way.
        """

        recorded: list[Parts | None] = []

        def record() -> Parts | None:
            if not recorded:
                recorded.append(self.record_failure(job, result=result, exc=exc))
            return recorded[0]

        try:
            yield record
        finally:
            record()

    def record_failure(
        self, job: Any, *, result: dict[str, Any] | None = None, exc: BaseException | None = None
    ) -> Parts | None:
        """Store and log a snapshot when this failure is a memory failure, and return it. Never raises."""

        snapshot = None
        try:
            kind = failure_kind(result, exc)
            if kind is not None and (self._collect is not None or _probe_enabled()):
                snapshot = self._record(job, kind, result, exc)
        except _ERRORS:  # recording must never touch the job's outcome
            logger.warning("The memory snapshot of a failed job could not be taken", exc_info=True)
        self.observe_success(job)  # the previous job of the next one, though it failed
        return snapshot

    def _record(
        self, job: Any, kind: str, result: dict[str, Any] | None, exc: BaseException | None
    ) -> Parts:
        snapshot: Parts = {
            "taken_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "memory": kind,
            "engine": _engine(job),
            "model": job_model(job)[1],
            "previous_job": self._previous or NOT_AVAILABLE,
            "seconds_to_failure": _seconds_run(job),
            **self._holders(),
            "driver_at_start": self._driver_at_start or NOT_AVAILABLE,
        }
        # Log first: the line is there even if storing goes wrong or the job returns to the queue.
        log_with_ctx(
            logger,
            logging.WARNING,
            f"OOM_SNAPSHOT | {json.dumps(snapshot, separators=(',', ':'), ensure_ascii=False)}",
            ctx=LogContext(job_id=getattr(job, "job_id", None), subsystem="memory_snapshot"),
            extra_fields={"event": "oom_snapshot", "memory": kind},
        )
        if isinstance(exc, Exception):
            # The runner keeps an attached envelope as the job's own, and makes this same one when there is none.
            envelope = get_attached_envelope(exc) or wrap_exception(
                exc, subsystem="queue", job_id=getattr(job, "job_id", None)
            )
            envelope.context[SNAPSHOT_KEY] = snapshot
        elif result is not None and isinstance(result.setdefault("metadata", {}), dict):
            result["metadata"][SNAPSHOT_KEY] = snapshot
        return snapshot

    def _holders(self) -> Parts:
        """What could be read within the limit; a stuck read is abandoned and never stacked under a second one."""

        parts: Parts = {}
        finished: list[bool] = []
        collect = self._collect or collect_holders

        def run() -> None:
            try:
                collect(parts)
                finished.append(True)
            except _ERRORS:  # reported as "failed" below
                logger.warning("The memory snapshot failed", exc_info=True)

        worker = self._gate.launch(run)
        if worker is None:
            return {"status": "busy"}
        worker.join(self._limit_s)
        status = "timeout" if worker.is_alive() else "ok" if finished else "failed"
        # A copy: an abandoned read may still add to ``parts``. Each value is complete when it is put in.
        return {"status": status, **parts.copy()}


__all__ = [
    "CARD",
    "NOT_AVAILABLE",
    "PC",
    "SNAPSHOT_KEY",
    "UNCLEAR",
    "MemoryFailureRecorder",
    "collect_holders",
    "failure_kind",
    "free_card_mib",
    "memory_kind",
]
