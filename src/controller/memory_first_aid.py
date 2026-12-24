# Subsystem: Controller
# Role: After an out-of-memory failure: unload and retry once, restart the owned engine once, then hold it (OOM-FIRST-AID).

"""Handle the cause of a memory failure before the engine is held.

Only a *certain* memory failure is handled: the engine itself answered with an out-of-memory error, or the in-app SVD or
the Diffusers process raised one, and the job produced nothing. A timeout, a lost connection, "may have executed", a stage
checkpoint, a finished segment or any output leaves the failure to ``EngineFailureBrake``, as before. The steps, per engine:

1. The job's first memory error: its retry is marked and saved, the owned engine is unloaded, the card gets up to
   ``WAIT_S`` to give memory back, and the unchanged job goes back to its place in the queue.
2. The retry fails too (or the unload was refused): the failure is published with who holds the memory and one suggestion.
3. Before the next job on that engine: the owned engine is restarted, once until a job succeeds on it.
4. The next job fails the same way: the engine is held with the reason, and that job goes back to the queue.

The mark is on the job, so a job has one retry even when the app restarts in between. Steps 3 and 4 are in memory only.
Called by the one queue worker; it waits there, while Cancel and closing the app end the wait. While the graphics card is
quarantined nothing here acts. Only the operator releases the hold (the shared "Try again", or a restart).
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from src.api.webui_failure_evidence import FailureCategory
from src.controller.engine_failure_brake import (
    COMFY,
    FORGE,
    HOLD_OWNER,
    EngineFailureBrake,
    certain_engine_error,
)
from src.controller.memory_engine_care import CARE_ERRORS, DIFFUSERS, SVD, EngineCare
from src.queue.admission_holds import KIND_NAMES
from src.queue.backend_dependency import classify_job
from src.queue.job_model import JobStatus
from src.queue.job_queue import JobQueue
from src.queue.memory_failure_snapshot import CARD, NOT_AVAILABLE, PC, failure_kind
from src.queue.video_backend_failure import runs_on_comfy
from src.utils import LogContext, log_with_ctx
from src.utils.error_envelope_v2 import get_attached_envelope, wrap_exception
from src.utils.gpu_device_health import ProbeGate
from src.utils.stray_engine_process import FAILED, GONE, StrayEngine
from src.utils.stray_engine_process import find as find_stray_engine
from src.utils.stray_engine_process import stop as stop_stray_engine

logger = logging.getLogger(__name__)

#: The whole step after a first failure, unload included.
WAIT_S = 30.0
_LOOK_S = 0.25
_MEASURE_EVERY_S = 1.0
#: Smaller changes of the free memory are other programs' noise.
_RISE_MIB = 64
#: "Stops rising": this many measurements in a row without a rise.
_STEADY = 3
LAUNCH_NEEDED = "launch_needed"
_MEMORY_NAMES = {CARD: "graphics card memory", PC: "PC memory"}
_HOLDERS_SHOWN = 3

Snapshot = dict[str, Any]


def engine_of(job: Any) -> str | None:
    """Forge, ComfyUI, or the kind of in-app work; ``None`` for work that runs on none of them."""

    if runs_on_comfy(job):
        return COMFY
    dependency = classify_job(job)
    if dependency.held_by_webui_outage:
        return FORGE
    return dependency.reason if dependency.reason in KIND_NAMES else None


def name_of(engine: str) -> str:
    return KIND_NAMES.get(engine, engine)


def _size(row: dict[str, Any], key: str) -> int:
    value = row.get(key)
    return value if isinstance(value, int) else 0


def holders_text(snapshot: Snapshot | None) -> str:
    """The largest holders by program name, for example ``Forge 9.1 GB, chrome.exe 1.2 GB``."""

    if not snapshot:
        return ""
    key, others = (
        ("pc_mib", "largest_other_pc_users")
        if snapshot.get("memory") == PC
        else ("card_mib", "largest_other_card_users")
    )
    sizes: list[tuple[int, str]] = []
    for rows, name in ((snapshot.get("own_processes"), "kind"), (snapshot.get(others), "program")):
        if isinstance(rows, list):
            sizes += [(_size(row, key), str(row.get(name) or "unknown")) for row in rows]
    sizes = sorted((size for size in sizes if size[0] > 0), reverse=True)[:_HOLDERS_SHOWN]
    own = {"app": "StableNew", "other": "another StableNew process"}
    return ", ".join(f"{own.get(name, name)} {size / 1024:.1f} GB" for size, name in sizes)


def driver_changed(snapshot: Snapshot | None) -> bool:
    before, now = ((snapshot or {}).get(key) for key in ("driver_at_start", "driver_now"))
    known = all(value and value != NOT_AVAILABLE for value in (before, now))
    return known and before != now


def suggestion(job: Any, engine: str, snapshot: Snapshot | None, error: str) -> str:
    """One thing the operator can change. The job itself is never changed."""

    if driver_changed(snapshot):
        return "The graphics driver changed since StableNew started: restart StableNew"
    if "decode" in error.lower():
        return "Try a smaller decode chunk or tile size"
    kind = getattr(getattr(job, "_normalized_record", None), "workload_kind", None)
    video = engine == SVD or str(getattr(kind, "value", kind) or "").lower() == "video"
    return "Try fewer frames or a smaller size" if video else "Try a smaller picture size"


class MemoryFirstAid:
    """One per queue, in front of the brake: a certain memory failure is handled here, any other goes to the brake."""

    def __init__(
        self,
        job_queue: JobQueue,
        brake: EngineFailureBrake,
        *,
        webui_manager: Callable[[], Any],
        care: Any | None = None,
        find_stray: Callable[[], StrayEngine | None] | None = None,
        stop_stray: Callable[[StrayEngine], str] = stop_stray_engine,
        clock: Callable[[], float] = time.monotonic,
        wait_s: float = WAIT_S,
        look_s: float = _LOOK_S,
        measure_every_s: float = _MEASURE_EVERY_S,
    ) -> None:
        self._queue = job_queue
        self._brake = brake
        self._care = care or EngineCare(webui_manager)
        self._find_stray = find_stray or find_stray_engine
        self._stop_stray = stop_stray
        self._clock = clock
        self._wait_s = wait_s
        self._look_s = look_s
        self._measure_every_s = measure_every_s
        self._gate = ProbeGate()
        self._pause = threading.Event()  # never set: an interruptible-by-timeout wait
        #: Engines whose retry failed too: to be restarted before their next job.
        self._restart_due: set[str] = set()
        #: Engines that had their one restart, or cannot have one. The next memory failure holds them.
        self._used_up: set[str] = set()
        #: Free card memory once the engine had given its memory back.
        self._idle_free: dict[str, int] = {}
        self._stray: StrayEngine | None = None

    # -- called by the outage coordinator -------------------------------------------------------------------------------

    def observe_success(self, job: Any) -> None:
        engine = engine_of(job)
        if engine is not None:
            self._restart_due.discard(engine)
            self._used_up.discard(engine)

    def assess(
        self,
        job: Any,
        *,
        result: dict[str, Any] | None = None,
        exc: BaseException | None = None,
        record: Callable[[], Snapshot | None],
    ) -> Any | None:
        """The assessment under which the job goes back to QUEUED, or ``None`` to publish its failure."""

        engine, error, assessment = self._memory_error(job, result, exc)
        if engine is None:
            return self._brake.assess(job, result=result, exc=exc)
        self._brake.forget_streak(engine)  # one failure is never counted twice
        if self._queue.is_gpu_quarantined() is True:
            return None
        snapshot = record()  # before anything is freed
        if engine in self._used_up or engine in self._restart_due:
            self._hold(job, engine, snapshot)
            return assessment
        if self._retry(job, engine):
            return assessment
        self._explain(job, engine, snapshot, error, result, exc)
        self._restart_due.add(engine)
        if engine == SVD:  # in-app: only restarting StableNew restarts it
            self._restart_due.discard(engine)
            self._used_up.add(engine)
        return None

    def prepare_dispatch(self, gate: Any | None, *, force: bool, allow_launch: bool) -> str:
        """The due restart first, then what the runtime handoff's ``gate`` (if there is one) does for the next job."""

        if due := self.prepare_next(allow_launch=allow_launch):
            return due
        if gate is None:
            return "not_applicable"
        return str(gate.prepare(force=force, allow_launch=allow_launch))

    def prepare_next(self, *, allow_launch: bool = True) -> str | None:
        """Restart the owned engine the next job needs, if that is due. Runs on the worker, before the claim.

        Returns ``LAUNCH_NEEDED`` when a restart is due but this caller (perhaps the GUI thread) may not block on it.
        """

        if not self._restart_due or self._queue.is_gpu_quarantined() is True:
            return None
        if self._queue.is_webui_held() and FORGE in self._restart_due:
            return None  # an outage or a start in progress: its own recovery applies
        candidate = self._queue.peek_next_dispatch_candidate()
        engine = engine_of(candidate) if candidate is not None else None
        if engine is None or engine not in self._restart_due:
            return None
        if not allow_launch:
            return LAUNCH_NEEDED
        if not self._queue.try_reserve_dispatch():
            return None  # a job runs, or the queue is closing
        try:
            self._restart_due.discard(engine)
            self._used_up.add(engine)  # whatever comes of it: there is no second one
            try:
                done = bool(self._care.restart(engine))
            except CARE_ERRORS:
                logger.warning("Memory first aid: %s could not be restarted", engine, exc_info=True)
                done = False
        finally:
            self._queue.release_dispatch_reservation()
        self._log("engine_restarted" if done else "restart_not_done", name_of(engine), None)
        return None

    # -- the operator's "Stop it" ------------------------------------------------------------------------------------

    def stray(self) -> StrayEngine | None:
        """The leftover engine found when the hold was placed; ``None`` once the hold or the engine is gone."""

        if self._stray is not None and self._queue.admission_hold_info(HOLD_OWNER) is None:
            self._stray = None
        return self._stray

    def stop_stray(self, pid: int, created: float) -> str:
        """Stop the shown leftover engine, after the operator confirmed exactly this one."""

        stray = self.stray()
        if stray is None or (stray.pid, stray.created) != (pid, created):
            return GONE
        outcome = self._stop_stray(stray)
        if outcome != FAILED:
            self._stray = None
        self._log("stray_engine", f"{stray.engine} pid {stray.pid}: {outcome}", None)
        return outcome

    # -- the steps ---------------------------------------------------------------------------------------------------

    @staticmethod
    def _memory_error(
        job: Any, result: dict[str, Any] | None, exc: BaseException | None
    ) -> tuple[str | None, str, Any]:
        """``(engine, error, assessment)`` of a certain memory failure; the engine is ``None`` for any other."""

        kind = failure_kind(result, exc)
        engine = engine_of(job) if kind is not None else None
        if engine is None:
            return None, "", None
        _engine, text, assessment = certain_engine_error(job, result, exc)
        if engine in (SVD, DIFFUSERS):
            # No engine to answer: the error itself names the memory, and nothing was produced.
            known = (
                kind in (CARD, PC)
                and assessment.safe_to_requeue
                and assessment.category
                not in (FailureCategory.TIMEOUT, FailureCategory.OUTCOME_UNKNOWN)
            )
            text = str(exc if exc is not None else (result or {}).get("error") or "")
            return (engine if known else None), text, assessment
        return (engine if text else None), text, assessment

    def _retry(self, job: Any, engine: str) -> bool:
        """Step 1. ``False``: this job has no retry (left), or the engine did not free its memory."""

        metadata = job.execution_metadata
        if metadata.memory_retry_used:
            return False
        metadata.memory_retry_used = True
        try:
            self._queue.persist_runtime_state(job)
        except CARE_ERRORS:  # not saved: a restart could give a second retry, so there is none
            logger.warning("Memory first aid: the retry could not be saved", exc_info=True)
            return False
        started = self._clock()
        if not self._unload(engine, started):
            if self._queue.is_dispatch_fenced():
                return True  # the app closes: its one retry comes after the next start
            self._log("unload_refused", name_of(engine), job.job_id)
            return False
        free = self._wait_for_memory(job, engine, started)
        self._log("retry", f"{name_of(engine)} was unloaded, {free} MiB free", job.job_id)
        return True

    def _unload(self, engine: str, started: float) -> bool:
        done: list[bool] = []

        def run() -> None:
            try:
                done.append(bool(self._care.unload(engine)))
            except CARE_ERRORS:
                logger.warning("Memory first aid: %s was not unloaded", engine, exc_info=True)

        worker = self._gate.launch(run)
        if worker is None:
            return False  # an earlier one is still stuck
        # A cancelled job still waits for the answer: the next job must not meet an unload in progress.
        while worker.is_alive() and self._clock() - started < self._wait_s:
            if self._queue.is_dispatch_fenced():
                return False
            worker.join(self._look_s)
        return done == [True]

    def _over(self, job: Any) -> bool:
        """The app closes, or the operator cancelled the job: nobody waits for this memory any more."""

        if self._queue.is_dispatch_fenced():
            return True
        current = self._queue.get_job(job.job_id)
        return current is None or current.status is not JobStatus.RUNNING

    def _wait_for_memory(self, job: Any, engine: str, started: float) -> int | None:
        """Wait until the free card memory is back at the idle level or stops rising."""

        best = self._care.free_mib()
        idle, steady = self._idle_free.get(engine), 0
        while best is not None and steady < _STEADY and (idle is None or best < idle - _RISE_MIB):
            next_look = self._clock() + self._measure_every_s
            while self._clock() < next_look:
                if self._clock() - started >= self._wait_s or self._over(job):
                    return best
                self._pause.wait(self._look_s)
            free = self._care.free_mib()
            if free is None:
                break
            steady = 0 if free > best + _RISE_MIB else steady + 1
            best = max(best, free)
        if best is not None:
            self._idle_free[engine] = max(best, idle or 0)
        return best

    def _explain(
        self,
        job: Any,
        engine: str,
        snapshot: Snapshot | None,
        error: str,
        result: dict[str, Any] | None,
        exc: BaseException | None,
    ) -> None:
        """Step 2: the plain reason beside the published failure, where the PC and the phone already show notes."""

        memory = _MEMORY_NAMES.get(str((snapshot or {}).get("memory")), "memory")
        parts = [f"{name_of(engine)} ran out of {memory}"]
        if holders := holders_text(snapshot):
            parts.append(f"In use: {holders}")
        parts.append(suggestion(job, engine, snapshot, error))
        text = ". ".join(parts) + "."
        if isinstance(exc, Exception):
            # The runner keeps an attached envelope as the job's own.
            envelope = get_attached_envelope(exc) or wrap_exception(
                exc, subsystem="queue", job_id=job.job_id
            )
            envelope.remediation = text
        elif result is not None:
            from src.video.after_clip import STEP_WARNINGS_KEY  # the video package is heavy

            metadata = result.setdefault("metadata", {})
            if isinstance(metadata, dict):
                metadata[STEP_WARNINGS_KEY] = [*metadata.get(STEP_WARNINGS_KEY, ()), text]
        self._log("not_solved", text, job.job_id)

    def _hold(self, job: Any, engine: str, snapshot: Snapshot | None) -> None:
        """Step 4."""

        memory = _MEMORY_NAMES.get(str((snapshot or {}).get("memory")), "memory")
        reason = f"{name_of(engine)} keeps running out of {memory}"
        if holders := holders_text(snapshot):
            reason += f". In use: {holders}"
        if engine == SVD or driver_changed(snapshot):
            reason += ". Restart StableNew to free it"
        if engine in KIND_NAMES:
            self._queue.hold_kind_dispatch(reason=reason, kind=engine, owner=HOLD_OWNER)
        else:
            self._queue.hold_admission_dispatch(
                reason=reason,
                webui_only=engine == FORGE,
                comfy_only=engine == COMFY,
                until_restart=True,
                owner=HOLD_OWNER,
            )
        self._used_up.add(engine)
        try:
            self._stray = self._find_stray()
        except CARE_ERRORS:  # only the button is missing then
            logger.warning("Memory first aid: leftover engines could not be read", exc_info=True)
            self._stray = None
        self._log("hold_placed", reason, job.job_id)

    @staticmethod
    def _log(event: str, detail: str, job_id: str | None) -> None:
        log_with_ctx(
            logger,
            logging.WARNING,
            f"MEMORY_FIRST_AID | {event}: {detail}",
            ctx=LogContext(job_id=job_id, subsystem="memory_first_aid"),
            extra_fields={"event": event, "detail": detail},
        )


__all__ = [
    "LAUNCH_NEEDED",
    "WAIT_S",
    "MemoryFirstAid",
    "driver_changed",
    "engine_of",
    "holders_text",
    "suggestion",
]
