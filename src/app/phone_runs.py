"""PHONE-NOTIFY: when the last job of a run has ended, for the gateway's "run finished" notification.

A run is what was submitted together: the jobs of one batch (Review, Video Workflow, inbox or phone batch), or else
jobs announced within ``TOGETHER_S`` of each other, which is how one submission reaches ``EVENT_JOB_SUBMITTED``.
This only watches. The queue and its database stay the authority: a run is over when the database says that all its
jobs ended. The open runs are kept in one small file, so that a run survives a restart of the application.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from src.app.review_gateway_protocol import utc_now, utc_text
from src.pipeline.phone_settings_provenance import read_phone_batch
from src.queue.batch_projection import snapshot_metadata
from src.queue.idle_batch_eligibility import batch_token_of
from src.utils.atomic_io import atomic_write_json

FILE_NAME = "phone_runs.json"
VERSION = 1
TOGETHER_S = 2.0
#: A run is not judged until its submission has surely been announced in full.
SETTLED_S = 10.0
#: Oldest first out. A run that is dropped only gives no notification.
MAX_OPEN = 200
_ENDED = frozenset({"completed", "failed", "cancelled"})
_CHUNK = 500
#: What reading the queue, the inbox or the file can raise. A notification must not cost the PC status.
_UNREADABLE = (
    sqlite3.Error,
    OSError,
    RuntimeError,
    ValueError,
    LookupError,
    TypeError,
    AttributeError,
)
log = logging.getLogger(__name__)


def read_job_ends(repository: Any, job_ids: list[str]) -> dict[str, tuple[str, str]]:
    """``{job id: (status, completed_at)}`` without reading a snapshot; a job that is gone is absent."""

    found: dict[str, tuple[str, str]] = {}
    with repository._reader() as connection:
        for start in range(0, len(job_ids), _CHUNK):
            part = job_ids[start : start + _CHUNK]
            marks = ",".join("?" * len(part))
            for row in connection.execute(
                f"SELECT job_id, status, completed_at FROM jobs WHERE job_id IN ({marks})", part
            ):
                found[row["job_id"]] = (row["status"], row["completed_at"] or "")
    return found


class RunWatch:
    def __init__(
        self,
        ends: Callable[[list[str]], dict[str, tuple[str, str]]],
        path: Path,
        *,
        more_to_come: Callable[[str], bool] = lambda _key: False,
        monotonic: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self._ends = ends
        self._path = path
        self._more_to_come = more_to_come
        self._monotonic = monotonic
        self._now = now
        self._lock = threading.Lock()
        self._open: dict[str, list[str]] = {}
        self._finished_at = ""
        self._last_key = ""
        self._last_at = float("-inf")
        self._dirty = False
        try:
            stored = json.loads(path.read_text(encoding="utf-8"))
            if stored["version"] == VERSION:
                self._open = {str(key): list(map(str, ids)) for key, ids in stored["open"].items()}
                self._finished_at = str(stored["last_finished_at"])
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            log.warning("The record of open runs could not be read; it starts anew")

    def submitted(self, job: Any, _summary: Any = None) -> None:
        """``EVENT_JOB_SUBMITTED``: one call a job, those of one submission right after each other."""

        phone = read_phone_batch(snapshot_metadata(job.snapshot))
        key = batch_token_of(job) or (f"phone:{phone[0]}" if phone else "")
        with self._lock:
            at = self._monotonic()
            if not key:
                together = self._last_key in self._open and at - self._last_at < TOGETHER_S
                key = self._last_key if together else f"job:{job.job_id}"
                self._last_key = key
            self._last_at = at
            self._open.setdefault(key, []).append(job.job_id)
            while len(self._open) > MAX_OPEN:
                del self._open[next(iter(self._open))]
            self._dirty = True

    def __call__(self) -> dict[str, Any] | None:
        """The ``pc_status`` member ``runs``, or ``None`` before the first run has finished. Never raises."""

        try:
            with self._lock:
                self._look()
        except _UNREADABLE:
            log.warning("The finished runs could not be read", exc_info=True)
        if not self._finished_at:
            return None
        return {"version": VERSION, "last_finished_at": self._finished_at}

    def _look(self) -> None:
        if self._open and self._monotonic() - self._last_at >= SETTLED_S:
            ends = self._ends([job for jobs in self._open.values() for job in jobs])
            for key, jobs in list(self._open.items()):
                known = [ends[job] for job in jobs if job in ends]
                if any(status not in _ENDED for status, _ in known) or self._more_to_come(key):
                    continue
                del self._open[key]
                self._dirty = True
                # Cancelled by the owner: the last job to end was. Made nothing: "job failed" has said so already.
                last = max(known, key=lambda end: end[1], default=("cancelled", ""))
                if last[0] != "cancelled" and any(status == "completed" for status, _ in known):
                    self._finished_at = utc_text(self._now())
        if self._dirty:
            atomic_write_json(
                self._path,
                {"version": VERSION, "last_finished_at": self._finished_at, "open": self._open},
            )
            self._dirty = False


def _inbox_waits(app: Any, key: str) -> bool:
    """An inbox batch is admitted a few jobs at a time: its run lasts until the inbox has no more of it."""

    controls = getattr(getattr(app, "batch_inbox_panel", None), "controls", None)
    if controls is None or not key.startswith("inbox:"):
        return False
    return any(
        key == f"inbox:{row.batch_id}" and row.state not in ("done", "cancelled")
        for row in controls.snapshot().rows
    )


def build_run_watch(app: Any, queue: Any, folder: Path) -> Callable[[], dict[str, Any] | None]:
    """A watch on the application's own job service; without one, nothing is ever reported."""

    service: Any = getattr(app, "job_service", None)
    if queue is None or not callable(getattr(service, "register_callback", None)):
        return lambda: None
    watch = RunWatch(
        lambda ids: read_job_ends(queue.repository, ids),
        Path(folder) / FILE_NAME,
        more_to_come=lambda key: _inbox_waits(app, key),
    )
    service.register_callback(service.EVENT_JOB_SUBMITTED, watch.submitted)
    return watch


__all__ = ["RunWatch", "build_run_watch", "read_job_ends"]
