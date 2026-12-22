# Subsystem: Controller
# Role: Keep a ComfyUI that cannot start from failing every queued video and picture for it one after another.

"""What happens to a ComfyUI video or picture job whose backend never started.

With the GPU quarantine in force (the GPU coordinator runs first), the job goes back to QUEUED and is held by it.
Without that proof (the host probe was unavailable, or called the GPU healthy), the first failed start returns its job
to the queue too, once per job; a failed start straight after another ComfyUI backend failure also holds the queue's
ComfyUI jobs. Forge and other work keeps running. That hold is one of the queue's admission holds, and the WebUI admission
re-check says nothing about it. Two things release it: the operator's "Try again" on the PC and the phone
(``try_again``), or a restart; and an automatic re-check that really starts ComfyUI, sees it answer and stops it again.
A release is a trial, not a promise: the next ComfyUI start that fails puts the hold straight back, with the job
returned to the queue, and after an automatic release only the operator can lift that second hold, so nothing loops.
A GPU quarantine is a different hold and still wins: ``try_again`` never touches it.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Mapping
from typing import Any

from src.api.webui_failure_evidence import DispatchCertainty, FailureAssessment, FailureCategory
from src.queue.dispatch_evidence import withhold_requeue_after_progress
from src.queue.job_queue import JobQueue
from src.queue.video_backend_failure import (
    VideoBackendFault,
    comfy_backend_fault,
    runs_on_comfy,
)
from src.utils import LogContext, log_with_ctx

logger = logging.getLogger(__name__)

#: Who placed the hold; only this name may release it (``JobQueue.release_admission_dispatch``).
HOLD_OWNER = "video_backend"
#: The operator's words for it, on the PC and the phone. "Looks fine" is the absence of a GPU quarantine, nothing more.
HOLD_REASON = "ComfyUI didn't start; GPU looks fine"
HOLD_REMEDY = "Try again, or check the ComfyUI log"

TRIED = "tried"  # the hold is released: the next waiting job starts ComfyUI again
NOT_HELD = "not_held"
# A real GPU fault holds the queue: confirm recovery in Readiness first.
GPU_QUARANTINED = "gpu_quarantined"


def _completed_segments(result: Mapping[str, Any] | None) -> int:
    metadata = (result or {}).get("metadata")
    sequence = metadata.get("sequence_artifact") if isinstance(metadata, Mapping) else None
    return int(sequence.get("completed_segments") or 0) if isinstance(sequence, Mapping) else 0


#: Automatic re-checks while held: seconds to wait before each try (3 tries, 15 minutes in all). After the last,
#: the hold stays for the operator's "Try again".
RECHECK_DELAYS_S: tuple[float, ...] = (120.0, 300.0, 480.0)
#: A re-check that is due while a job runs looks again after this long, and does not count as a try.
BUSY_RECHECK_S = 60.0
DEFAULT_COMFY_URL = "http://127.0.0.1:8188"
RECHECK_THREAD_NAME = "VideoBackendHoldRecheck"


def _default_start_backend() -> bool:
    """Start the managed ComfyUI and say whether it answers; a process started only for this check is stopped again.

    A failed job's ComfyUI was released, which unregisters its manager, so the last one is asked: the same launch the
    next job uses. It is stopped because it runs without that job's own launch flags, which the job would refuse. With
    no managed launch, or automatic start off, the endpoint is only asked whether it answers.
    """

    from src.video.comfy_healthcheck import probe_comfy_endpoint
    from src.video.comfy_process_manager import get_last_comfy_process_manager
    from src.video.comfy_workflow_backend import shared_comfy_process_manager

    manager = get_last_comfy_process_manager() or shared_comfy_process_manager()
    if manager is not None and manager.is_running():
        return bool(manager.ensure_running())
    if manager is None or not manager.config.autostart_enabled:
        url = manager.config.base_url if manager is not None else None
        return probe_comfy_endpoint(url or DEFAULT_COMFY_URL, timeout=5.0) == "healthy"
    try:
        return bool(manager.ensure_running())
    finally:
        manager.stop(reason="automatic re-check finished")


def _default_schedule(delay_s: float, action: Callable[[], None]) -> Any:
    timer = threading.Timer(delay_s, action)
    timer.name = RECHECK_THREAD_NAME
    timer.daemon = True
    timer.start()
    return timer


class VideoBackendHold:
    """Tracks whether the last ComfyUI job found its backend gone. Called by the one queue worker."""

    def __init__(
        self,
        job_queue: JobQueue,
        *,
        start_backend: Callable[[], bool] | None = None,
        schedule: Callable[[float, Callable[[], None]], Any] | None = None,
        recheck_delays_s: tuple[float, ...] = RECHECK_DELAYS_S,
    ) -> None:
        self._queue = job_queue
        self._backend_failed = False
        self._start_backend = start_backend or _default_start_backend
        self._schedule = schedule or _default_schedule
        self._delays = tuple(recheck_delays_s)
        self._lock = threading.Lock()
        self._generation = 0  # a new hold or a release makes older scheduled re-checks do nothing
        self._rechecks_done = 0
        self._pending: Any = None  # the scheduled re-check's handle
        self._closed = False
        self._checking = False  # a re-check is starting ComfyUI now
        self._release_when_checked = False  # the operator tried again during that re-check
        self._auto_released = (
            False  # released by a re-check, and no ComfyUI job has succeeded since
        )
        self._returned: set[str] = set()  # jobs whose one free return (first failed start) is used

    def close(self, timeout_s: float = 2.0) -> None:
        """Terminal: cancel the pending re-check and wait for its thread. Idempotent; never releases the hold."""

        with self._lock:
            self._closed = True
            self._generation += 1
            pending = self._drop_pending()
        if isinstance(pending, threading.Timer) and pending is not threading.current_thread():
            pending.join(timeout_s)

    def _drop_pending(self) -> Any:
        """Cancel and forget the scheduled re-check, so its thread ends now. The caller holds the lock."""

        pending, self._pending = self._pending, None
        if isinstance(pending, threading.Timer):
            pending.cancel()
        return pending

    def _arm_recheck(self) -> None:
        with self._lock:
            self._drop_pending()
            self._generation += 1
            self._rechecks_done = 0
            generation = self._generation
            if self._auto_released:
                logger.warning(
                    "VIDEO_BACKEND_HOLD | ComfyUI answered the automatic re-check, but a job could not start it; "
                    "the hold now waits for Try again"
                )
                return
        self._schedule_next(generation)

    def _schedule_next(self, generation: int) -> None:
        with self._lock:
            index = self._rechecks_done
            if self._closed or index >= len(self._delays):
                return
            # Scheduled under the lock, so ``close`` cannot miss a re-check that is being armed.
            self._pending = self._schedule(self._delays[index], lambda: self._recheck(generation))

    def _recheck(self, generation: int) -> None:
        """One automatic try: start ComfyUI; when it answers, release the hold. Never raises."""

        with self._lock:
            if generation != self._generation:
                return
        if video_backend_hold_info(self._queue) is None:
            return  # released by the operator, or a GPU quarantine now outranks it
        if self._queue.dispatch_summary()["running"]:
            # Other work keeps running under this hold; starting ComfyUI beside it would take its GPU memory.
            with self._lock:
                if generation == self._generation and not self._closed:
                    self._pending = self._schedule(
                        BUSY_RECHECK_S, lambda: self._recheck(generation)
                    )
            return
        with self._lock:
            if generation != self._generation:
                return
            self._rechecks_done += 1
            self._checking = True
        answered = False
        try:
            answered = bool(self._start_backend())
        except (RuntimeError, OSError, TimeoutError):
            logger.exception("VIDEO_BACKEND_HOLD | automatic re-check raised")
        finally:
            with self._lock:
                self._checking = False
                asked, self._release_when_checked = self._release_when_checked, False
                current = generation == self._generation
        if not current:
            return  # closed meanwhile
        if asked:
            self.try_again()
            return
        if answered:
            with (
                self._lock
            ):  # before the release: the worker may claim, fail and hold again at once
                self._auto_released = True
        if answered and self._queue.release_admission_dispatch(HOLD_OWNER):
            with self._lock:
                if generation == self._generation:
                    self._generation += 1
            log_with_ctx(
                logger,
                logging.INFO,
                "VIDEO_BACKEND_HOLD | hold_released: ComfyUI answered the automatic re-check",
                ctx=LogContext(subsystem="video_backend"),
                extra_fields={"event": "hold_auto_released"},
            )
            return
        self._schedule_next(generation)

    def try_again(self) -> str:
        """Release the hold so the next waiting job starts ComfyUI again (``TRIED``), or say why not.

        ``assess`` keeps its memory of the last failed start, so a start that fails again places the hold once more.
        """

        if self._queue.is_gpu_quarantined() is True:
            return GPU_QUARANTINED
        with self._lock:
            if self._checking and video_backend_hold_info(self._queue) is not None:
                # A job now would start a second ComfyUI beside the re-check's: release when that one has stopped.
                self._release_when_checked = True
                logger.info(
                    "VIDEO_BACKEND_HOLD | Try again: the hold is released when the running re-check ends"
                )
                return TRIED
            was_automatic, self._auto_released = self._auto_released, False
        if not self._queue.release_admission_dispatch(HOLD_OWNER):
            with self._lock:
                self._auto_released = was_automatic
            return NOT_HELD
        with self._lock:
            self._drop_pending()
            self._generation += 1  # the operator took over: pending automatic re-checks do nothing
        log_with_ctx(
            logger,
            logging.INFO,
            "VIDEO_BACKEND_HOLD | hold_released: the operator tried again",
            ctx=LogContext(subsystem="video_backend"),
            extra_fields={"event": "hold_released"},
        )
        return TRIED

    def observe_success(self, job: Any) -> None:
        if runs_on_comfy(job):
            self._backend_failed = False
            self._returned.discard(str(job.job_id))
            with self._lock:
                self._auto_released = False

    def assess(
        self, job: Any, *, result: dict[str, Any] | None = None, exc: BaseException | None = None
    ) -> FailureAssessment | None:
        """The assessment under which a failed job goes back to QUEUED, or ``None`` to publish its failure."""

        if not runs_on_comfy(job):
            return None
        fault = comfy_backend_fault(job, result=result, exc=exc)
        failed_before, self._backend_failed = self._backend_failed, fault is not None
        if fault is not VideoBackendFault.START_FAILED:
            return None
        first_failure = not failed_before and self._queue.is_gpu_quarantined() is not True
        if first_failure and str(job.job_id) in self._returned:
            return None  # its one free return is used: this start is the job's own failure
        if not first_failure and self._queue.is_gpu_quarantined() is not True:
            if self._queue.hold_admission_dispatch(
                reason=HOLD_REASON, until_restart=True, owner=HOLD_OWNER, comfy_only=True
            ):
                log_with_ctx(
                    logger,
                    logging.WARNING,
                    f"VIDEO_BACKEND_HOLD | hold_placed: {HOLD_REASON}",
                    ctx=LogContext(job_id=job.job_id, subsystem="video_backend"),
                    extra_fields={"event": "hold_placed"},
                )
                self._arm_recheck()
        if _completed_segments(result):
            return (
                None  # re-running would repeat finished segments; the sequence is resumed instead
            )
        assessment = withhold_requeue_after_progress(
            FailureAssessment(
                FailureCategory.READINESS_FAILURE,
                DispatchCertainty.NOT_DISPATCHED,
                safe_to_requeue=True,
            ),
            job,
            result,
        )
        if not assessment.safe_to_requeue:
            return None
        if first_failure:
            self._returned.add(str(job.job_id))
            log_with_ctx(
                logger,
                logging.WARNING,
                "VIDEO_BACKEND_HOLD | job_returned: first failed ComfyUI start, nothing was sent",
                ctx=LogContext(job_id=job.job_id, subsystem="video_backend"),
                extra_fields={"event": "job_returned"},
            )
        return assessment


def video_backend_hold_info(queue: Any) -> dict[str, Any] | None:
    """The queue's ComfyUI hold when this module placed it (and a GPU quarantine does not outrank it), else ``None``."""

    info = queue.admission_hold_info(HOLD_OWNER)
    held = isinstance(info, Mapping)
    return dict(info) if held and queue.is_gpu_quarantined() is not True else None


__all__ = [
    "GPU_QUARANTINED",
    "HOLD_OWNER",
    "HOLD_REASON",
    "HOLD_REMEDY",
    "NOT_HELD",
    "RECHECK_DELAYS_S",
    "TRIED",
    "VideoBackendHold",
    "video_backend_hold_info",
]
