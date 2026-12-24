"""The durable facts that decide what a restart does with a job the app was running when it died.

``InterruptMarks`` lives in the job row's execution metadata. A row without it (written before this existed) proves
nothing. ``JobDispatchRecorder`` writes the facts while the job runs.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from src.queue.job_model import Job
    from src.queue.job_queue import JobQueue

logger = logging.getLogger(__name__)

SENT_OWNED = "owned"
SENT_EXTERNAL = "external"
#: A job interrupted this often is failed, so a job that kills the app cannot do it for ever.
MAX_INTERRUPTIONS = 2
#: Work whose every generation request passes a transport that records it (``backend_dependency`` reason codes). Any
#: other work (native SVD, training, movie assembly, unknown) can make files without a request, so it proves nothing.
_RECORDED_WORK = frozenset(
    {
        "webui_image_backend",
        "comfy_image",
        "diffusers_image",
        "comfy_video_workflow",
        "serial_video",  # the Mac video pilot's job, which had the reason above before it had its own
    }
)


@dataclass
class InterruptMarks:
    #: Whether an absent ``sent`` or ``output`` proves that it did not happen in this attempt.
    recorded: bool = False
    #: ``""`` (nothing left the app), ``SENT_OWNED`` or ``SENT_EXTERNAL`` (which stays once set).
    sent: str = ""
    output: bool = False
    #: How often the app died, or was forced to exit, while this job ran.
    interruptions: int = 0
    #: The app close put the job back while its worker was still inside it, and the worker has not come back yet.
    closing: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Any) -> InterruptMarks | None:
        if not isinstance(raw, Mapping):
            return None
        sent = raw.get("sent")
        count = raw.get("interruptions")
        return cls(
            recorded=raw.get("recorded") is True,
            # An unreadable value is treated as the one that never runs again by itself.
            sent=sent if sent in ("", SENT_OWNED) else SENT_EXTERNAL,
            output=raw.get("output") is not False,
            interruptions=count if isinstance(count, int) and count > 0 else 0,
            closing=raw.get("closing") is True,
        )

    @property
    def made_nothing_for_certain(self) -> bool:
        return self.recorded and not self.output and self.sent != SENT_EXTERNAL


def crash_note(job: Any) -> str:
    """Plain words for a queue row, on the PC and on the phone: why this job is back in the queue."""
    from src.queue.job_history_store import CRASH_REQUEUE_CONTROL_ACTION

    metadata = getattr(job, "execution_metadata", None)
    if getattr(metadata, "last_control_action", None) != CRASH_REQUEUE_CONTROL_ACTION:
        return ""
    return "put back after a crash"


def open_attempt(candidate: Job) -> Job:
    """Start a claim with clean facts; only the number of interruptions carries over."""
    from src.queue.backend_dependency import classify_job

    metadata = candidate.execution_metadata
    earlier = metadata.interrupt
    metadata.interrupt = InterruptMarks(
        recorded=classify_job(candidate).reason in _RECORDED_WORK,
        interruptions=earlier.interruptions if earlier else 0,
    )
    return candidate


class JobDispatchRecorder:
    """Writes the marks of the one job a runner is executing."""

    def __init__(self, queue: JobQueue, job: Job) -> None:
        self._queue = queue
        self._job = job

    def sent(self, *, owned: bool) -> None:
        self._mark(sent=SENT_OWNED if owned else SENT_EXTERNAL)

    def output(self) -> None:
        try:
            self._mark(output=True)
        except (sqlite3.Error, OSError, RuntimeError, LookupError, ValueError):
            # The picture exists and must not be lost over its mark.
            logger.exception("Cannot record that job %s made output", self._job.job_id)

    def _mark(self, *, sent: str = "", output: bool = False) -> None:
        with self._queue._transition_lock:
            job = self._job
            marks = job.execution_metadata.interrupt
            if marks is not None and job.status.value == "running":
                if _merge(marks, sent, output):
                    self._queue.repository.persist_runtime_state(job)
                return
            # The close put the job back while this worker was still inside it. A forced exit may restore that copy.
            kept = self._queue.requeued_on_close
            if kept is not None and kept.job_id == job.job_id and kept.execution_metadata.interrupt:
                _merge(kept.execution_metadata.interrupt, sent, output)


def _merge(marks: InterruptMarks, sent: str, output: bool) -> bool:
    """Apply facts that only ever grow; ``False`` when nothing changed."""
    before = (marks.sent, marks.output)
    if sent and marks.sent != SENT_EXTERNAL:
        marks.sent = sent
    marks.output = marks.output or output
    return (marks.sent, marks.output) != before
