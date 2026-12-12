"""One bounded, tracked worker pool for GUI background work (P4-7, audit D6).

Before this, every panel started its own ``ThreadRegistry`` thread per job (about 25 hand-built spawn lambdas) and three
Photo Optimize/ADetailer helpers owned private ``ThreadPoolExecutor`` instances the registry could not account for.  The
pool keeps the same guarantees (non-daemon, every worker spawned through ``ThreadRegistry`` so shutdown can account for
it) and adds a hard ceiling: at most ``max_workers`` jobs run at once, the rest wait in FIFO order.

Workers are started lazily, exit after ``idle_seconds`` without work, and stop when the registry begins shutdown (queued
jobs that never started are dropped, as the old per-job threads were refused by the registry at that point).  The pool
never touches Tk; callers marshal results back through ``TkUiDispatcher``.
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future
from typing import Any

from src.utils.thread_registry import ThreadRegistry, get_thread_registry

logger = logging.getLogger(__name__)

DEFAULT_MAX_WORKERS = 6
DEFAULT_IDLE_SECONDS = 20.0


class BoundedWorkPool:
    """FIFO job queue served by at most ``max_workers`` registry-tracked threads."""

    def __init__(
        self,
        *,
        max_workers: int = DEFAULT_MAX_WORKERS,
        idle_seconds: float = DEFAULT_IDLE_SECONDS,
        registry: ThreadRegistry | None = None,
        name_prefix: str = "gui-work",
    ) -> None:
        if max_workers < 1:
            raise ValueError("max_workers must be at least 1")
        self._max_workers = int(max_workers)
        self._idle_seconds = float(idle_seconds)
        self._registry = registry
        self._name_prefix = name_prefix
        self._condition = threading.Condition()
        self._queue: deque[tuple[str, Callable[[], None]]] = deque()
        self._workers = 0
        self._idle = 0
        self._started = 0
        self._running = 0
        self._peak_running = 0
        self._stopped = False
        self._unsubscribe: Callable[[], None] | None = None

    # ------------------------------------------------------------------ public

    @property
    def max_workers(self) -> int:
        return self._max_workers

    def stats(self) -> dict[str, int]:
        with self._condition:
            return {
                "max_workers": self._max_workers,
                "workers": self._workers,
                "idle": self._idle,
                "queued": len(self._queue),
                "running": self._running,
                "peak_running": self._peak_running,
                "threads_started": self._started,
            }

    def spawn(
        self,
        target: Callable[..., Any],
        args: tuple[Any, ...] = (),
        kwargs: dict[str, Any] | None = None,
        name: str | None = None,
        daemon: bool = False,  # noqa: ARG002 - signature parity with ThreadRegistry.spawn; pool threads are never daemons
        purpose: str | None = None,  # noqa: ARG002
        suppress_daemon_warning: bool = False,  # noqa: ARG002
    ) -> None:
        """Queue ``target(*args, **kwargs)``; drop-in for ``ThreadRegistry.spawn`` call sites."""

        if name is None:
            raise ValueError("A job name is required for tracking")
        call_kwargs = dict(kwargs or {})
        self._enqueue(name, lambda: target(*args, **call_kwargs))

    def submit(self, fn: Callable[..., Any], *args: Any, name: str, **kwargs: Any) -> Future[Any]:
        """Queue ``fn`` and return a ``Future`` (a queued job can still be cancelled)."""

        future: Future[Any] = Future()

        def job() -> None:
            if not future.set_running_or_notify_cancel():
                return
            try:
                future.set_result(fn(*args, **kwargs))
            except BaseException as exc:  # noqa: BLE001 - the future carries it to whoever polls it
                future.set_exception(exc)

        self._enqueue(name, job)
        return future

    def executor(self, name_prefix: str) -> PoolExecutor:
        """A ``ThreadPoolExecutor``-shaped handle (``submit`` / ``shutdown``) that runs on this pool."""

        return PoolExecutor(self, name_prefix)

    def stop(self) -> None:
        """Refuse new jobs, drop jobs that have not started and let idle workers exit."""

        with self._condition:
            self._stopped = True
            self._queue.clear()
            self._condition.notify_all()

    def reset(self) -> None:
        """Accept jobs again after ``stop`` (a registry that is shutting down still refuses worker threads)."""

        with self._condition:
            self._stopped = False

    # ------------------------------------------------------------------ internals

    def _enqueue(self, name: str, job: Callable[[], None]) -> None:
        registry = self._registry or get_thread_registry()
        with self._condition:
            if self._stopped and not registry.is_shutdown_requested():
                self._stopped = (
                    False  # the registry was re-armed (tests, a restarted app): accept work again
                )
                self._unsubscribe = None
            if self._stopped:
                raise RuntimeError("Work pool is stopped")
            self._ensure_shutdown_hook(registry)
            self._queue.append((name, job))
            # an idle worker that has been notified still counts as idle until it wakes, so each waiting job
            # needs one of its own
            if self._idle >= len(self._queue) or self._workers >= self._max_workers:
                self._condition.notify()
                return
            self._workers += 1
            self._started += 1
            worker_name = f"{self._name_prefix}-{self._started}"
        try:
            registry.spawn(
                target=self._serve,
                name=worker_name,
                daemon=False,
                purpose=f"Bounded GUI background work (first job: {name})",
            )
        except Exception:
            with self._condition:
                self._workers -= 1
                try:
                    self._queue.remove((name, job))
                except ValueError:
                    pass
            raise

    def _ensure_shutdown_hook(self, registry: ThreadRegistry) -> None:
        if self._unsubscribe is None:
            self._unsubscribe = registry.add_shutdown_listener(self.stop)

    def _serve(self) -> None:
        while True:
            with self._condition:
                while not self._queue and not self._stopped:
                    self._idle += 1
                    try:
                        signalled = self._condition.wait(timeout=self._idle_seconds)
                    finally:
                        self._idle -= 1
                    if not signalled and not self._queue:
                        self._workers -= 1
                        return
                if self._stopped:
                    self._workers -= 1
                    return
                name, job = self._queue.popleft()
                self._running += 1
                self._peak_running = max(self._peak_running, self._running)
            try:
                job()
            except BaseException:  # a job reports to its own caller; the worker must survive
                logger.exception("[bounded_work_pool] job '%s' raised", name)
            finally:
                with self._condition:
                    self._running -= 1


class PoolExecutor:
    """Drop-in for the private single-thread executors views used to own, but running on the shared pool.

    Only the surface those views used is provided: ``submit`` and ``shutdown(wait=False, cancel_futures=...)``.  A queued
    job can be cancelled; a running one finishes unobserved, as with ``ThreadPoolExecutor``.
    """

    def __init__(self, pool: BoundedWorkPool, name_prefix: str) -> None:
        self._pool = pool
        self._name_prefix = name_prefix
        self._lock = threading.Lock()
        self._futures: set[Future[Any]] = set()
        self._closed = False

    def submit(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Future[Any]:
        with self._lock:
            if self._closed:
                raise RuntimeError("cannot schedule new futures after shutdown")
            future = self._pool.submit(fn, *args, name=self._name_prefix, **kwargs)
            self._futures.add(future)
        future.add_done_callback(self._forget)
        return future

    def _forget(self, future: Future[Any]) -> None:
        with self._lock:
            self._futures.discard(future)

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        del wait  # never blocks: the pool owns the threads
        with self._lock:
            self._closed = True
            pending = list(self._futures) if cancel_futures else []
        for future in pending:
            future.cancel()


_pool: BoundedWorkPool | None = None
_pool_lock = threading.Lock()


def get_gui_work_pool() -> BoundedWorkPool:
    """The process-wide pool every GUI panel shares."""

    global _pool
    if _pool is None:
        with _pool_lock:
            if _pool is None:
                _pool = BoundedWorkPool()
    return _pool


__all__ = ["BoundedWorkPool", "DEFAULT_MAX_WORKERS", "PoolExecutor", "get_gui_work_pool"]
