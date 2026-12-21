"""Content-free event record (owner decision D7: no training-data capture).

A record may hold only the whitelisted fields below, and only short scalars: ids, codes, counts, a truncated digest and a
model hash prefix. Prompt text, suggestion text, file paths and asset names cannot be stored because no field can carry
them. There is no consent switch and no pair capture.

A follow-up record (AUDIT-09) reuses a request's ``request_id`` to say what the operator did with its suggestion:
``user_action`` is one of ``USER_ACTIONS`` and ``frame_version`` names the prompt frame. Both are checked against a closed
form, so neither can carry content.

Durability model: the file is a true append-only JSON-lines log, not a rewritten file. Each record is one complete line
written with a single OS-level append, so two writers (two ``EventLog`` objects, or two processes such as the application
and a qualification harness) never overwrite each other. On POSIX that is ``O_APPEND`` plus ``fsync``. On Windows the C
runtime emulates ``O_APPEND`` by seeking and then writing, which is *not* atomic across processes, so the Windows path
opens the file with ``FILE_APPEND_DATA`` only (the kernel then positions every write at the end of file) and
``FILE_FLAG_WRITE_THROUGH`` (no separate flush is possible without write access). A crash can leave at most a torn final
line: readers skip any line that is not valid JSON, and the next append starts a fresh line. Tail inspection, append and
rotation share one bounded cross-process writer lock, so an in-flight write is never mistaken for a torn tail. The empty
sidecar remains stable across rotation; OS closure releases the lock after a writer crash. The file is bounded by size:
past ``MAX_BYTES`` it is rotated to ``<name>.1`` (one generation kept). ``src.utils.atomic_io`` provides atomic
*replacement*, which cannot express an append, so this log is the one deliberate exception to "persisted state goes
through atomic_io".
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import threading
import time
from contextlib import AbstractContextManager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.utils.file_writer_lock import file_writer_lock

logger = logging.getLogger(__name__)

#: Rotation threshold (bytes). With the 1.2 KB worst-case record this keeps well over 1000 records in two generations.
MAX_BYTES = 256 * 1024
_MAX_LINE_BYTES = 4096
_MAX_STRING = 80
_ATTEMPTS = 5
_RETRY_BACKOFF_S = 0.02
_WRITER_LOCK_TIMEOUT_S = 2.0
#: A worker thread tries the busy writer lock this many times (about 2 s each, 6 s in all); a record that still cannot be
#: written stays in memory and goes out, in order, ahead of the next record that is written.
_LOCK_TRIES = 3
#: Upper limit of records kept in memory per file; past it the oldest is dropped and the drop is logged with a count.
_MAX_PENDING = 200
ALLOWED_FIELDS: frozenset[str] = frozenset(
    {
        "utc",
        "request_id",
        "kind",
        "outcome",
        "reason",
        "elapsed_ms",
        "input_chars",
        "output_chars",
        "request_digest",
        "model_sha256_prefix",
        "runtime_build_id",
        "strict_offline",
        "trust_tier",
        "provider",
        "fallback",
        "fallback_reason",
        "peak_private_gib",
        "priority_verified",
        "child_observed",
        "exit_code",
        "attempts",
        "first_reason",
        "user_action",
        "frame_version",
    }
)
#: What an operator did with a delivered suggestion. ``expired``: its source changed before it was applied.
USER_ACTIONS: frozenset[str] = frozenset({"applied", "undone", "dismissed", "expired"})
_FRAME_VERSION = re.compile(r"ai_assist\.frame/[0-9]{1,4}")

_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()
_PENDING: dict[str, list[bytes]] = {}
_PENDING_GUARD = threading.Lock()


def _lock_for(path: Path) -> threading.Lock:
    """One lock per file within this process, shared by every ``EventLog`` object that names it."""

    key = os.path.normcase(os.path.abspath(path))
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(key, threading.Lock())


def _on_tk_thread() -> bool:
    """True on the thread that runs the Tk interface (the main thread once a Tk root exists)."""

    tk = sys.modules.get("tkinter")
    return (
        tk is not None
        and getattr(tk, "_default_root", None) is not None
        and threading.current_thread() is threading.main_thread()
    )


def _writer_lock(path: Path, timeout: float | None = None) -> AbstractContextManager[None]:
    return file_writer_lock(path, timeout=_WRITER_LOCK_TIMEOUT_S if timeout is None else timeout)


def _append_posix(path: Path, data: bytes) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        view = memoryview(data)
        while view:
            view = view[os.write(descriptor, view) :]
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _append_windows(path: Path, data: bytes) -> None:
    """One atomic append through a ``FILE_APPEND_DATA``-only handle (the kernel ignores the file pointer)."""

    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined,unused-ignore]
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.WriteFile.argtypes = [
        wintypes.HANDLE,
        wintypes.LPCVOID,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        wintypes.LPVOID,
    ]
    kernel32.WriteFile.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    file_append_data, synchronize = 0x0004, 0x00100000
    share_all, open_always = 0x7, 4  # read | write | delete, so rotation and readers can coexist
    write_through = 0x80000000
    invalid = wintypes.HANDLE(-1).value
    handle = kernel32.CreateFileW(
        str(path), file_append_data | synchronize, share_all, None, open_always, write_through, None
    )
    if handle == invalid or handle is None:
        raise ctypes.WinError(ctypes.get_last_error())  # type: ignore[attr-defined,unused-ignore]
    try:
        written = wintypes.DWORD(0)
        if not kernel32.WriteFile(handle, data, len(data), ctypes.byref(written), None):
            raise ctypes.WinError(ctypes.get_last_error())  # type: ignore[attr-defined,unused-ignore]
        if written.value != len(data):
            raise OSError("short append to the AI assist event log")
    finally:
        kernel32.CloseHandle(handle)


class EventLog:
    def __init__(self, path: Path, *, max_bytes: int = MAX_BYTES) -> None:
        self._path = Path(path)
        self._rotated = self._path.with_name(self._path.name + ".1")
        self._max_bytes = max_bytes
        self._lock = _lock_for(self._path)

    @staticmethod
    def _check(record: dict[str, Any]) -> dict[str, Any]:
        unknown = set(record) - ALLOWED_FIELDS
        if unknown:
            raise ValueError(f"event field not allowed: {sorted(unknown)[0]}")
        for key, value in record.items():
            if value is None or isinstance(value, (bool, int, float)):
                continue
            if isinstance(value, str) and len(value) <= _MAX_STRING:
                continue
            raise ValueError(f"event field {key} must be a short scalar")
        if "user_action" in record and record["user_action"] not in USER_ACTIONS:
            raise ValueError("event field user_action is not a known code")
        if "frame_version" in record and not (
            isinstance(record["frame_version"], str)
            and _FRAME_VERSION.fullmatch(record["frame_version"])
        ):
            raise ValueError("event field frame_version is not a frame version")
        return dict(record) if "utc" in record else {"utc": datetime.now(UTC).isoformat(), **record}

    def append(self, record: dict[str, Any]) -> bool:
        """Append one record. Returns ``True`` once it is on disk (with any records kept earlier), else ``False``.

        Never raises on I/O. A record that could not be written is kept in memory (up to ``_MAX_PENDING``) and written,
        in order and before the next record, by a later successful ``append`` or ``flush_pending``. The Tk
        thread never waits: it makes one immediate try, so a busy log cannot freeze the interface; worker threads
        try the lock ``_LOCK_TRIES`` times of ``_WRITER_LOCK_TIMEOUT_S`` each.
        """

        line = (
            json.dumps(self._check(record), sort_keys=True, separators=(",", ":")) + "\n"
        ).encode("utf-8")
        if len(line) > _MAX_LINE_BYTES:
            raise ValueError("event record is too large")
        return self._write(line)

    def flush_pending(self) -> bool:
        """One last, non-waiting try to write records kept in memory. ``True`` when none is left."""

        return self._write(None, patient=False)

    def pending_count(self) -> int:
        with _PENDING_GUARD:
            return len(_PENDING.get(self._key, ()))

    def _write(self, line: bytes | None, *, patient: bool | None = None) -> bool:
        if patient is None:
            patient = not _on_tk_thread()
        if not self._lock.acquire(blocking=patient):
            if line is not None:
                self._keep([line])
            return False
        try:
            with _PENDING_GUARD:
                queue = _PENDING.setdefault(self._key, [])
                if line is not None:
                    queue.append(line)
                self._cap(queue)
            return self._drain(queue, patient)
        finally:
            self._lock.release()

    def _drain(self, queue: list[bytes], patient: bool) -> bool:
        """Write ``queue`` oldest first, removing each line only after its write succeeded (no duplicates)."""

        tries = _LOCK_TRIES if patient else 1
        timeout = _WRITER_LOCK_TIMEOUT_S if patient else 0.0
        failures = 0
        while True:
            with _PENDING_GUARD:
                if not queue:
                    return True
                head = queue[0]
            try:
                self._write_line(head, timeout)
            except TimeoutError:
                failures += 1
                if failures < tries:
                    continue
                logger.warning(
                    "AI assist event log busy; %d record(s) kept for the next write", len(queue)
                )
                return False
            except OSError:
                logger.warning("AI assist event record could not be written", exc_info=True)
                return False
            with _PENDING_GUARD:
                queue.pop(0)
            failures = 0

    def _write_line(self, line: bytes, timeout: float) -> None:
        for attempt in range(1, _ATTEMPTS + 1):
            try:
                with _writer_lock(self._path, timeout):
                    self._append_once(line)
                    self._rotate_if_needed()
                return
            except PermissionError:
                # Windows briefly denies access while an indexer, antivirus scan or another process holds the file.
                if attempt == _ATTEMPTS:
                    raise
                time.sleep(_RETRY_BACKOFF_S * attempt)

    @property
    def _key(self) -> str:
        return os.path.normcase(os.path.abspath(self._path))

    def _keep(self, lines: list[bytes]) -> None:
        with _PENDING_GUARD:
            queue = _PENDING.setdefault(self._key, [])
            queue.extend(lines)
            self._cap(queue)

    @staticmethod
    def _cap(queue: list[bytes]) -> None:
        """Call with ``_PENDING_GUARD`` held. Dropping is never silent."""

        excess = len(queue) - _MAX_PENDING
        if excess > 0:
            del queue[:excess]
            logger.warning(
                "AI assist event log: dropped %d oldest unwritten record(s) (limit %d)",
                excess,
                _MAX_PENDING,
            )

    def _append_once(self, line: bytes) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        if self._path.exists() and self._path.stat().st_size > 0 and not self._ends_with_newline():
            line = b"\n" + line  # isolate the torn final line a crash left behind
        if sys.platform == "win32":
            _append_windows(self._path, line)
        else:
            _append_posix(self._path, line)

    def _ends_with_newline(self) -> bool:
        with self._path.open("rb") as handle:
            handle.seek(-1, os.SEEK_END)
            return handle.read(1) == b"\n"

    def _rotate_if_needed(self) -> None:
        try:
            if self._path.stat().st_size > self._max_bytes:
                os.replace(self._path, self._rotated)
        except OSError:
            # Another process may hold the file open; skip. The next append tries again and no record is lost.
            logger.debug("AI assist event log rotation skipped", exc_info=True)

    def tail(self, count: int = 20) -> list[dict[str, Any]]:
        """The most recent valid records, oldest first. Torn or foreign lines are skipped."""

        lines: list[str] = []
        for path in (self._rotated, self._path):
            lines.extend(self._read_lines(path))
        records: list[dict[str, Any]] = []
        for line in lines:
            try:
                value = json.loads(line)
            except ValueError:
                continue
            if isinstance(value, dict):
                records.append(value)
        return records[-count:] if count > 0 else []

    @staticmethod
    def _read_lines(path: Path) -> list[str]:
        for attempt in range(1, _ATTEMPTS + 1):
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except FileNotFoundError:
                return []
            except PermissionError:
                if attempt == _ATTEMPTS:
                    return []
                time.sleep(_RETRY_BACKOFF_S * attempt)
            except OSError:
                return []
            else:
                return [line for line in text.splitlines() if line.strip()]
        return []


__all__ = ["ALLOWED_FIELDS", "MAX_BYTES", "USER_ACTIONS", "EventLog"]
