"""The one background-work runner for view_contracts-style GUI code (P4-7).

``BackgroundWorkRunner`` runs one unit of work off the Tk thread and delivers its outcome back ON the UI thread.  Panels
no longer hand-build a spawn lambda: they pass ``pooled_spawn(purpose)``, which queues the job on the single bounded pool
(``src.utils.bounded_work_pool``) whose workers are all ``ThreadRegistry``-tracked.  It was previously defined in
``video_experiment_contract``, which still re-exports it so existing imports keep working.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from src.utils.bounded_work_pool import BoundedWorkPool, get_gui_work_pool


@dataclass(frozen=True)
class WorkOutcome:
    value: Any = None
    error: str = ""


def pooled_spawn(
    purpose: str, *, pool: BoundedWorkPool | None = None
) -> Callable[[str, Callable[[], None]], Any]:
    """A ``spawn`` for ``BackgroundWorkRunner`` that queues on the shared bounded pool.

    ``pool`` is resolved at call time when omitted, so a test can swap the shared pool.  ``purpose`` is kept for the
    call site's own documentation of what the work is; the pool names each worker itself.
    """

    del purpose  # documentation only: the worker thread outlives any single job's purpose

    def spawn(name: str, target: Callable[[], None]) -> Any:
        return (pool or get_gui_work_pool()).spawn(target=target, name=name)

    return spawn


class BackgroundWorkRunner:
    """Runs one unit of work off the UI thread and delivers its outcome back ON the UI thread.

    ``spawn`` starts an owned worker (panels inject ``pooled_spawn``) and ``dispatch`` marshals a callable onto the UI
    thread (``TkUiDispatcher.invoke``); this class has no scheduler, queue or lifecycle of its own.
    """

    def __init__(
        self,
        *,
        spawn: Callable[[str, Callable[[], None]], Any],
        dispatch: Callable[[Callable[[], None]], None],
    ) -> None:
        self._spawn = spawn
        self._dispatch = dispatch

    def start(
        self,
        name: str,
        work: Callable[[], WorkOutcome],
        on_done: Callable[[WorkOutcome], None],
    ) -> None:
        def worker() -> None:
            try:
                outcome = work()
            except BaseException as exc:  # noqa: BLE001 - a worker must always report back
                outcome = WorkOutcome(error=str(exc) or type(exc).__name__)
            try:
                self._dispatch(lambda: on_done(outcome))
            except Exception:  # noqa: BLE001,S110
                pass  # the UI is gone; nothing to render

        self._spawn(name, worker)


__all__ = ["BackgroundWorkRunner", "WorkOutcome", "pooled_spawn"]
