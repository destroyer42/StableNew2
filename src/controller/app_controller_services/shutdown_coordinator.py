"""Coordinate application shutdown across the existing lifecycle owners."""

from __future__ import annotations

import inspect
import logging
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from src.config.app_config import is_debug_shutdown_inspector_enabled
from src.controller.job_service_shutdown import stop_with_timeout
from src.controller.running_rows import jobs_in_runner
from src.queue.repository_forced_close import close_within
from src.services.persistence_worker import active_persistence_thread, shutdown_persistence_worker
from src.utils.debug_shutdown_inspector import log_shutdown_state
from src.utils.gpu_survivor_telemetry import stop_gpu_session_telemetry
from src.utils.thread_registry import log_worker_stacks
from src.video.comfy_process_manager import get_global_comfy_process_manager

logger = logging.getLogger(__name__)

SHUTDOWN_BUDGET_SECONDS = 14.0
REPOSITORY_FINALIZE_FLOOR_SECONDS = 1.0  # granted even when an earlier step spent the budget
QUEUE_QUIESCE_TIMEOUT_SECONDS = 10.0
FORCED_EXIT_LOCK_SECONDS = 10.0  # for whatever holds the job repository's lock to let go of it
FORCED_EXIT_CLOSE_SECONDS = (
    15.0  # then, for a close that has the lock (SQLite itself waits up to 10 s)
)
FORCED_EXIT_DRAIN_SECONDS = 5.0  # queued file writes, which atexit would wait for without a limit
FORCED_EXIT_RELEASE_SECONDS = 10.0  # then, to stop what StableNew launched


@dataclass(slots=True)
class ShutdownOutcome:
    admission_fenced: bool = False
    cancellation_requested: bool = False
    queue_quiescent: bool = False
    background_quiescent: bool = False
    ai_quiescent: bool = False
    persistence_drained: bool = False
    repository: str = "left_open"
    webui: str = "deferred"
    comfy: str = "deferred"
    failures: list[str] = field(default_factory=list)
    remaining_workers: tuple[str, ...] = ()
    elapsed_seconds: float = 0.0
    deadline_expired: bool = False

    @property
    def completed(self) -> bool:
        return (
            self.admission_fenced
            and self.cancellation_requested
            and self.queue_quiescent
            and self.background_quiescent
            and self.ai_quiescent
            and self.persistence_drained
            and self.repository in {"closed", "absent"}
            and self.webui in {"released", "unowned_or_absent"}
            and self.comfy in {"released", "unowned_or_absent"}
            and not self.failures
            and not self.remaining_workers
        )


def fence_queue_admission(job_service: Any) -> bool:
    fence = getattr(job_service, "begin_shutdown", None)
    if not callable(fence):
        return False
    try:
        fence()
    except Exception:
        logger.exception("Error fencing queue admission during shutdown")
        return False
    return True


def queue_workers(job_service: Any) -> tuple[threading.Thread, ...]:
    active = getattr(getattr(job_service, "runner", None), "active_worker_threads", None)
    return active() if callable(active) else ()


def quiesce_job_service(job_service: Any, timeout: float | None = None) -> bool:
    if not callable(getattr(job_service, "stop", None)):
        return True
    limit = QUEUE_QUIESCE_TIMEOUT_SECONDS if timeout is None else timeout
    try:
        result = stop_with_timeout(job_service, limit)
    except Exception:
        logger.exception("Error stopping job service")
        result = None
    query = getattr(job_service, "is_quiescent", None)
    quiescent = result if isinstance(result, bool) else (bool(query()) if callable(query) else True)
    if not quiescent:
        logger.error("[shutdown] Queue worker did not quiesce within %.3fs", limit)
        log_worker_stacks(
            ((thread, "queue execution") for thread in queue_workers(job_service)),
            phase="queue_deadline",
        )
    return quiescent


def close_repository_when_quiescent(
    job_service: Any, *, other_users_quiescent: bool = True
) -> bool:
    store = getattr(job_service, "history_store", None)
    close = getattr(store, "close", None) or getattr(store, "shutdown", None)
    if not callable(close):
        return False
    query = getattr(job_service, "is_quiescent", None)
    if not other_users_quiescent or (callable(query) and not query()):
        logger.error("[shutdown] Job repository NOT closed: a repository user is still active")
        return False
    try:
        close()
    except Exception:
        logger.exception("Error closing job repository")
        return False
    logger.info("[shutdown] Job repository closed")
    return True


def release_owned_comfy(seconds: float) -> str:
    manager = get_global_comfy_process_manager()
    if manager is None or not manager.owns_process:
        return "unowned_or_absent"
    if (
        manager.stop(grace_seconds=min(seconds, 5.0), reason="app closing") is False
        or manager.is_running()
    ):
        return "failed"
    return "released"


def finish_webui(manager: Any, seconds: float) -> str:
    if manager is None or getattr(manager, "owns_process", None) is False:
        return "unowned_or_absent"
    stop = getattr(manager, "stop_webui", None) or getattr(manager, "shutdown", None)
    stop = stop or getattr(manager, "stop", None)
    if not callable(stop):
        return "failed"
    options = (
        {"grace_seconds": min(seconds, 10.0)}
        if "grace_seconds" in inspect.signature(stop).parameters
        else {}
    )
    result = stop(**options)
    running = getattr(manager, "is_running", None)
    return "failed" if result is False or (callable(running) and running()) else "released"


def stuck_threads(job_service: Any) -> list[tuple[threading.Thread, str]]:
    """Live threads that keep this process from ending: non-daemon ones, and the file writer atexit waits for."""
    skip = (threading.current_thread(), threading.main_thread())
    queue = queue_workers(job_service)
    stuck = [
        (thread, "queue execution" if thread in queue else "blocks process exit")
        for thread in threading.enumerate()
        if thread not in skip and not thread.daemon
    ]
    stuck.sort(key=lambda item: item[1] != "queue execution")  # the stack log is capped
    writer = active_persistence_thread()
    if writer is not None and writer.is_alive():
        stuck.append((writer, "persistence drain"))
    return stuck


def close_repository_for_forced_exit(controller: Any) -> bool:
    """Close the job repository before the process is ended, for a limited time; the exit follows either way.

    The close path re-queued the running job as soon as it cancelled it. A worker still inside that job at the
    deadline makes this no normal close: the job is left as a crash leaves it, so the next start settles it
    by the crash rule (``interrupted_recovery``).

    The close runs on its own thread, so neither a held lock nor a close that hangs can keep the process alive. A
    close that got the lock has ``FORCED_EXIT_CLOSE_SECONDS`` to finish what it writes. Without the close the database
    is left as a crash leaves it; a job that was already re-queued stays queued, and its interruption is counted.
    """
    job_service = controller.job_service
    store = getattr(job_service, "history_store", None)
    if store is None:
        return True
    requeued = getattr(getattr(job_service, "job_queue", None), "requeued_on_close", None)
    executing = jobs_in_runner(getattr(job_service, "runner", None))
    requeued_id = getattr(requeued, "job_id", None)
    hung = (
        requeued_id is not None
        and any(getattr(job, "job_id", None) == requeued_id for job in executing)
        and bool(queue_workers(job_service))
    )
    logger.error("[shutdown] Closing the job repository before the forced exit")
    if hung:
        logger.error("[shutdown] Job %s never stopped: to be left interrupted", requeued_id)
    # The Mac's job beside it was not sent, or its attempt stays open. Its row already says so, also for the next start.
    if len(executing) > 1 and queue_workers(job_service):
        for beside in {getattr(job, "job_id", None) for job in executing} - {requeued_id}:
            logger.error("[shutdown] Job %s never stopped: its saved state stands", beside)
    problem = [f"the close did not finish within {FORCED_EXIT_CLOSE_SECONDS:.0f}s"]

    def close() -> None:
        try:
            closed = close_within(
                store,
                lock_timeout=FORCED_EXIT_LOCK_SECONDS,
                interrupted=requeued if hung else None,
            )
        except Exception as exc:
            logger.exception("[shutdown] Closing the job repository failed")
            problem[0] = f"the close failed ({type(exc).__name__})"
        else:
            problem[0] = (
                "" if closed else f"its lock was still held after {FORCED_EXIT_LOCK_SECONDS:.0f}s"
            )

    worker = controller._thread_registry.spawn_shutdown_step(close, phase="forced-repository")
    worker.join(FORCED_EXIT_LOCK_SECONDS + FORCED_EXIT_CLOSE_SECONDS)
    if problem[0]:
        logger.error(
            "[shutdown] Job repository NOT closed before the forced exit: %s; the process ends anyway",
            problem[0],
        )
        return False
    logger.error("[shutdown] Job repository closed before the forced exit")
    return True


def release_before_forced_exit(controller: Any) -> None:
    """``os._exit`` runs no atexit: write what is queued and stop what StableNew launched, for a limited time."""

    def guarded(name: str, step: Callable[[], Any]) -> Callable[[], None]:
        def run() -> None:
            try:
                step()
            except Exception:
                logger.exception("[shutdown] %s failed before the forced exit", name)

        return run

    steps: tuple[tuple[str, Callable[[], Any]], ...] = (
        ("persistence", lambda: shutdown_persistence_worker(timeout=FORCED_EXIT_DRAIN_SECONDS)),
        ("comfy-release", lambda: release_owned_comfy(FORCED_EXIT_RELEASE_SECONDS)),
        ("webui-release", lambda: controller._shutdown_webui(FORCED_EXIT_RELEASE_SECONDS)),
    )
    deadline = time.monotonic() + FORCED_EXIT_RELEASE_SECONDS
    workers = [
        controller._thread_registry.spawn_shutdown_step(guarded(name, step), phase=f"forced-{name}")
        for name, step in steps
    ]
    for worker in workers:
        worker.join(max(0.0, deadline - time.monotonic()))


def watch_shutdown(controller: Any) -> None:
    """Watch the shutdown deadline; a worker still stuck at it ends the process.

    The order is fixed: log the stacks, close the job repository, stop what StableNew launched, ``os._exit``.
    Each step has a time limit and none can prevent the exit: a process left behind keeps the single-instance lock.
    ``STABLENEW_HARD_EXIT_ON_SHUTDOWN_HANG=0`` only reports the hang.
    """
    hard_exit = os.environ.get("STABLENEW_HARD_EXIT_ON_SHUTDOWN_HANG") != "0"
    # Never before the coordinator has had its whole budget, whatever the variable says.
    timeout = max(
        float(os.environ.get("STABLENEW_SHUTDOWN_WATCHDOG_DELAY", "15")),
        SHUTDOWN_BUDGET_SECONDS + REPOSITORY_FINALIZE_FLOOR_SECONDS + 1.0,
    )
    expires = time.monotonic() + timeout
    returned = controller._shutdown_finished.wait(timeout)
    if returned:
        if controller._shutdown_completed or not hard_exit:
            return
        # Something was left over. It has until the same deadline, and then one bounded drain of queued writes.
        time.sleep(max(0.0, expires - time.monotonic()))
        shutdown_persistence_worker(timeout=FORCED_EXIT_DRAIN_SECONDS)
    stuck = stuck_threads(controller.job_service)
    if returned and not stuck:
        return  # nothing keeps the process alive, so it ends by itself
    logger.error(
        "[shutdown] Watchdog deadline after %.1fs, phase=%s", timeout, controller._shutdown_phase
    )
    if not returned:
        stuck.insert(0, (threading.main_thread(), "application shutdown"))
    log_worker_stacks(stuck, phase="watchdog")
    if not hard_exit:
        return
    try:
        for name, step in (
            ("Closing the job repository", close_repository_for_forced_exit),
            ("Cleanup", release_before_forced_exit),
        ):
            try:
                step(controller)
            except Exception:
                logger.exception("[shutdown] %s before the forced exit failed", name)
        logger.error("Hard exit forced due to shutdown hang.")
    finally:
        os._exit(1)


def shutdown_app(controller: Any, reason: str) -> ShutdownOutcome:
    """Signal participants, then spend one monotonic budget on their shutdown."""
    started = time.monotonic()
    deadline = started + SHUTDOWN_BUDGET_SECONDS
    outcome = ShutdownOutcome()
    active_steps: list[tuple[threading.Thread, str]] = []
    controller._shutdown_phase = "admission"
    watchdog = controller._start_shutdown_watchdog()
    registry = controller._thread_registry

    def remaining() -> float:
        return max(0.0, deadline - time.monotonic())

    def attempt(phase: str, operation: Callable[[], Any], default: Any = False) -> Any:
        controller._shutdown_phase = phase
        try:
            return operation()
        except Exception:
            outcome.failures.append(phase)
            logger.exception("[shutdown] %s failed", phase)
            return default

    def start_step(phase: str, operation: Callable[[], Any]) -> tuple[threading.Thread, list[Any]]:
        # Existing owners retain teardown authority. A synchronous call that
        # outlasts the budget remains visible with its dependencies intact.
        controller._shutdown_phase = phase
        result: list[Any] = []

        def run() -> None:
            try:
                result.append(operation())
            except Exception:
                logger.exception("[shutdown] %s failed", phase)

        worker = registry.spawn_shutdown_step(run, phase=phase)
        return worker, result

    def finish_step(
        phase: str,
        step: tuple[threading.Thread, list[Any]],
        default: Any = False,
        floor: float = 0.0,
    ) -> Any:
        worker, result = step
        worker.join(max(remaining(), floor))
        if worker.is_alive():
            active_steps.append((worker, phase))
        elif result:
            return result[0]
        outcome.failures.append(phase)
        return default

    def bounded(phase: str, operation: Callable[[], Any], default: Any = False) -> Any:
        if remaining() > 0:
            return finish_step(phase, start_step(phase, operation), default)
        outcome.failures.append(phase)
        return default

    job_service = controller.job_service
    background = controller._background_tasks
    ai = getattr(controller, "ai_assist", None)
    legacy_worker = controller._worker_thread
    scanner = controller.process_auto_scanner
    system_watchdog = getattr(controller, "_system_watchdog", None)

    request_fence = getattr(job_service, "request_shutdown", None)
    if callable(request_fence):
        attempt("queue-fence-request", request_fence)
    fence = start_step("queue-admission", lambda: fence_queue_admission(job_service))
    background.begin_shutdown()
    controller.detach_presentation_actions()
    registry.begin_shutdown()
    ai_shutdown = (
        None if ai is None else start_step("ai-worker", lambda: ai.shutdown(timeout=remaining()))
    )
    if scanner is not None:
        scanner.begin_shutdown()
    if system_watchdog is not None:
        system_watchdog.begin_shutdown()
    telemetry = start_step("gpu-telemetry", lambda: stop_gpu_session_telemetry(reason))

    if callable(request_fence):
        cancellation = start_step("cancellation", lambda: controller._cancel_active_jobs(reason))
        outcome.admission_fenced = finish_step("queue-admission", fence)
    else:
        outcome.admission_fenced = finish_step("queue-admission", fence)
        cancellation = start_step("cancellation", lambda: controller._cancel_active_jobs(reason))
    attempt("learning-hooks", controller._shutdown_learning_hooks)
    attempt(
        "diagnostics",
        lambda: controller._diagnostics_coordinator.uninstall(main_window=controller.main_window),
    )
    outcome.queue_quiescent = attempt(
        "queue-worker",
        lambda: quiesce_job_service(job_service, min(remaining(), QUEUE_QUIESCE_TIMEOUT_SECONDS)),
    )
    outcome.ai_quiescent = ai_shutdown is None or finish_step("ai-worker", ai_shutdown) is True
    if scanner is not None and not attempt(
        "process-scanner", lambda: scanner.stop(timeout=remaining())
    ):
        outcome.failures.append("process-scanner-not-stopped")
    if system_watchdog is not None and not attempt(
        "system-watchdog", lambda: system_watchdog.stop(timeout=remaining())
    ):
        outcome.failures.append("system-watchdog-not-stopped")
    if legacy_worker is not None and legacy_worker is not threading.current_thread():
        legacy_worker.join(remaining())

    outcome.cancellation_requested = finish_step("cancellation", cancellation)
    cancel_requested = getattr(getattr(job_service, "runner", None), "is_cancel_requested", None)
    if not outcome.cancellation_requested and callable(cancel_requested):
        outcome.cancellation_requested = cancel_requested()
    finish_step("gpu-telemetry", telemetry)

    def surviving_registry_workers() -> list[tuple[threading.Thread, str]]:
        # Output pumps and the instance-lock listener never use the repository.
        return [
            (item.thread, item.purpose or "tracked background worker")
            for item in registry.get_active_threads()
            if not item.name.startswith("Shutdown-")
            and (
                not item.suppress_daemon_warning
                or (item.name.startswith("WebUI-") and not item.name.endswith("-reader"))
            )
        ]

    attempt("tracked-threads", lambda: registry.shutdown_all(timeout=remaining()))
    tracked = surviving_registry_workers()
    # The startup/connection workers are daemon threads but can still launch an owned runtime.
    for worker, _role in tracked:
        if worker.daemon and worker is not threading.current_thread():
            worker.join(remaining())
    tracked = surviving_registry_workers()
    outcome.background_quiescent = background.is_quiescent() and not tracked
    owners_stopped = (
        outcome.admission_fenced
        and outcome.queue_quiescent
        and outcome.background_quiescent
        and not any(
            failure in outcome.failures
            for failure in (
                "system-watchdog-not-stopped",
                "process-scanner-not-stopped",
            )
        )
        and (legacy_worker is None or not legacy_worker.is_alive())
        and not active_steps
    )
    if owners_stopped:
        # Each runtime still goes through its original process owner.
        outcome.webui = bounded(
            "webui-release", lambda: controller._shutdown_webui(remaining()), "incomplete"
        )
        outcome.comfy = bounded(
            "comfy-release", lambda: release_owned_comfy(remaining()), "incomplete"
        )

        def attempt_save() -> None:
            try:
                controller._save_queue_state()
            except Exception:
                outcome.failures.append("queue-state")
                logger.exception(
                    "[shutdown] queue-state save failed; closing the repository anyway"
                )

        def finalize_repository() -> str:
            attempt_save()
            if getattr(job_service, "history_store", None) is None:
                return "absent"
            return "closed" if close_repository_when_quiescent(job_service) else "left_open"

        # The repository does not depend on the file writer or on a slow runtime release: always finalize it.
        outcome.repository = finish_step(
            "repository",
            start_step("repository", finalize_repository),
            "incomplete",
            floor=REPOSITORY_FINALIZE_FLOOR_SECONDS,
        )
        if not active_steps:
            attempt("api-client", controller._close_shutdown_api_client)
        # Last, so a stuck write cannot spend the time the steps above need.
        outcome.persistence_drained = (
            attempt("persistence", lambda: shutdown_persistence_worker(timeout=remaining())) is True
        )
    if outcome.repository == "left_open":
        logger.error("[shutdown] Job repository NOT closed: cleanup dependencies have not quiesced")
    if is_debug_shutdown_inspector_enabled():
        attempt("inspector", lambda: log_shutdown_state(logger, reason))

    workers = surviving_registry_workers() + active_steps
    workers.extend((thread, "queue execution") for thread in queue_workers(job_service))
    persistence_thread = active_persistence_thread()
    for thread, role in (
        (legacy_worker, "legacy pipeline"),
        (persistence_thread, "persistence drain"),
        (getattr(scanner, "_thread", None), "process scanner"),
        (getattr(system_watchdog, "_thread", None), "system watchdog"),
    ):
        if thread is not None and thread.is_alive():
            workers.append((thread, role))
    outcome.remaining_workers = tuple(thread.name for thread, _role in workers if thread.is_alive())
    log_worker_stacks(workers, phase="final_assessment")
    outcome.elapsed_seconds = time.monotonic() - started
    outcome.deadline_expired = outcome.elapsed_seconds >= SHUTDOWN_BUDGET_SECONDS
    controller._shutdown_completed = outcome.completed
    controller._shutdown_finished.set()
    watchdog.join(min(0.2, remaining()))
    logger.log(
        logging.INFO if outcome.completed else logging.ERROR,
        "[shutdown] result=%s %s",
        "COMPLETE"
        if outcome.completed
        else ("INCOMPLETE_TIMEOUT" if outcome.deadline_expired else "INCOMPLETE"),
        outcome,
    )
    return outcome
