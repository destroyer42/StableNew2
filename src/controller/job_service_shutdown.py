"""Shutdown admission fence and runner quiescence owned at the JobService boundary (PR-RUNTIME-SHUTDOWN-140).

``JobService`` already owns continuous-dispatch policy; this module owns the *terminal* counterpart used when the
application is closing, plus the inspectable "has every worker stopped" answer that repository closure depends on.
It adds no queue, runner or lifecycle authority: SQLite stays the only lifecycle authority, the atomic claim
boundary stays in ``JobQueue``, and worker threads stay owned by the runner.
"""

from __future__ import annotations

import inspect
import logging
import time
from typing import TYPE_CHECKING, Any

from src.controller.running_rows import jobs_in_runner
from src.queue import mac_cancel, mac_return
from src.queue.serial_attempt import AttemptConflict, worker_of_job
from src.queue.serial_attempt_repository import owns_serial_attempt
from src.utils import LogContext, log_with_ctx
from src.utils.thread_registry import get_thread_registry

if TYPE_CHECKING:
    from src.controller.job_service import JobService
    from src.queue.job_model import Job
    from src.utils.watchdog_v2 import JobWatchdog

logger = logging.getLogger(__name__)

DEFAULT_STOP_TIMEOUT_SECONDS = 10.0


def is_shutting_down(service: JobService) -> bool:
    return bool(getattr(service, "_shutting_down", False))


def request_shutdown(service: JobService) -> None:
    """Close admission and signal retirement without waiting on SQLite."""
    service._shutting_down = True  # noqa: SLF001 - JobService state, owned here
    service.job_queue.request_dispatch_fence()
    close = getattr(getattr(service, "webui_outage", None), "close", None)
    if callable(close):
        close(0.0)  # no held-backend re-check may start ComfyUI from here on; never waits
    close_gpu = getattr(getattr(service, "gpu_loss", None), "close", None)
    if callable(close_gpu):
        close_gpu()  # ends the probe hold's re-check timer; never waits
    request = getattr(service.runner, "request_shutdown", None)
    if callable(request):
        request()


def begin_shutdown(service: JobService) -> None:
    """Fence the queue and synchronize with any already-admitted claim."""
    request_shutdown(service)
    fence = getattr(service.runner, "begin_shutdown", None)
    if callable(fence):
        fence()
    else:
        service.job_queue.fence_dispatch()


def start_job_watchdog(service: JobService, job: Job, watchdog: JobWatchdog) -> None:
    registry = get_thread_registry()

    watchdog.name = "JobWatchdog"
    service._active_watchdogs[job.job_id] = watchdog  # noqa: SLF001
    try:
        registry.start_tracked_thread(watchdog, "Queue watchdog and repository settlement")
    except RuntimeError:
        service._active_watchdogs.pop(job.job_id, None)  # noqa: SLF001
        if not registry.is_shutdown_requested():
            raise


def cancel_current_job(
    service: JobService, *, return_to_queue: bool, job_id: str | None = None
) -> Any:
    """Signal a fenced runner before persistence or child cleanup can delay its token.

    While the application is closing, the running job is re-queued for the next start rather than cancelled. This
    commits without waiting for the backend; the runner's own settlement makes the same idempotent transition.

    With a ``job_id`` only that job is touched, and nothing happens (``None``) when it is not running. Without one,
    Stop means the PC's job first, and closing means every running job.
    """

    def signal_runner(job_id: str | None = None) -> None:
        """Name the job, so a signal that arrives late cannot stop the next one."""
        cancel: Any = service.runner.cancel_current
        if job_id is not None and "job_id" in inspect.signature(cancel).parameters:
            cancel(return_to_queue=return_to_queue, job_id=job_id)
            return
        try:  # a runner that cannot name a job
            cancel(return_to_queue=return_to_queue)
        except TypeError:
            cancel()

    shutting_down = is_shutting_down(service)
    jobs = [job for job in service.running_jobs() if job_id in (None, job.job_id)]
    if not jobs and job_id is not None:
        return None
    jobs = jobs or jobs_in_runner(service.runner)
    running = jobs[0] if jobs else None
    if not shutting_down:
        jobs = jobs[:1]
    # A sent Mac job is detached: no remote cancellation is signalled and no local process is cleaned for it.
    ours = [
        job for job in jobs if not owns_serial_attempt(service.job_queue.repository, job.job_id)
    ]
    if shutting_down:
        if len(jobs) > 1:
            for job in ours:
                signal_runner(job.job_id)
        elif ours or not jobs:
            signal_runner(job_id)
        _requeue_for_close(service, jobs, {job.job_id for job in ours})
        return running
    mac_way = mac_return.return_mac_job if return_to_queue else mac_cancel.cancel_mac_job
    if jobs and not ours:
        if mac_cancel.own_cancel(service.job_queue, jobs[0]):
            mac_way(service, jobs[0].job_id)
        return running
    for job in ours:
        if mac_cancel.own_cancel(service.job_queue, job):
            mac_way(service, job.job_id)
            continue
        if not return_to_queue:
            try:
                service.cancel_job(job.job_id, reason="cancel_requested")
            except AttemptConflict:
                continue  # its attempt on the Mac began at this moment: the same answer as for a job that has one
        signal_runner(job.job_id)
    return running


def _requeue_for_close(service: JobService, jobs: list[Job], ours: set[str]) -> None:
    """Commit what the next start needs of each running job; with two of them one line names both.

    The Mac's job goes back only when it was not sent. That is decided in the commit, not by what was read before it.
    """
    queue = service.job_queue
    # Asked before the first commit: that one takes a job out of the count of running ones.
    macs = {job.job_id for job in jobs if mac_return.closes_own_way(queue, job)}
    said: list[str] = []
    for job in jobs:
        back: Job | None = None
        if job.job_id in macs:

            def inside(job_id: str = job.job_id) -> bool:
                return any(held.job_id == job_id for held in jobs_in_runner(service.runner))

            back = mac_return.return_on_close(queue, job.job_id, worker_inside=inside)
        elif job.job_id in ours:
            back = queue.requeue_for_app_close(job.job_id)
        if back is not None:
            service.cleanup_external_processes(job.job_id, reason="app_close")
            fate = "back in the queue"
        elif owns_serial_attempt(queue.repository, job.job_id):
            fate = "stays open on the Mac"
        else:
            fate = "its worker had settled it"
        said.append(f"{job.job_id} ({worker_of_job(job)}): {fate}")
    if len(said) > 1:
        logger.info("QUEUE_CLOSE_RUNNING_JOBS | %s", "; ".join(said))


def is_quiescent(service: JobService) -> bool:
    """True when no worker owned by the service's runner can still call a queue/repository method."""
    runner = service.runner
    query = getattr(runner, "is_quiescent", None)
    if callable(query):
        return bool(query())
    return not bool(
        runner.is_running()
    )  # a runner that cannot inspect its threads: best available evidence


def stop_with_timeout(target: Any, timeout: float) -> Any:
    """Call ``target.stop(timeout=...)`` when it accepts a timeout, else ``target.stop()``; return its result."""
    try:
        accepts_timeout = "timeout" in inspect.signature(target.stop).parameters
    except (TypeError, ValueError):
        accepts_timeout = False
    return target.stop(timeout=timeout) if accepts_timeout else target.stop()


def stop_runner(service: JobService, timeout: float | None = None) -> bool:
    """Stop the runner (bounded) and report whether it has definitively quiesced.

    A join that returned at its timeout is not quiescence; the result is the runner's own inspectable state.
    A one-shot (Run Now) worker is stopped too, even though the service never marked a continuous worker started.
    """
    limit = DEFAULT_STOP_TIMEOUT_SECONDS if timeout is None else max(0.0, float(timeout))
    deadline = time.monotonic() + limit
    lock = service._runner_lock  # noqa: SLF001
    if not lock.acquire(timeout=limit):
        return False
    try:
        if not service._worker_started and is_quiescent(service):  # noqa: SLF001
            return True
        log_with_ctx(
            logger,
            logging.INFO,
            "Queue worker stopping (runner=%s)",
            ctx=LogContext(subsystem="job_service"),
            extra_fields={"runner": type(service.runner).__name__},
        )
        stop_with_timeout(service.runner, max(0.0, deadline - time.monotonic()))
        service._worker_started = False  # noqa: SLF001
    finally:
        lock.release()
    return is_quiescent(service)
