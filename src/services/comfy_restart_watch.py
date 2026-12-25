"""One log line when the managed ComfyUI ends or is started again while a job runs on this PC.

It runs on the watchdog's thread and only compares process ids and reads an ended process's exit code: it never
starts, stops or asks ComfyUI anything.
"""

from __future__ import annotations

import logging
import sys
import time
from collections.abc import Callable
from typing import Any

from src.utils.logger import LogContext, log_with_ctx

logger = logging.getLogger(__name__)

_MANAGER_MODULE = "src.video.comfy_process_manager"


def _loaded_manager() -> Any:
    """The newest ComfyUI manager. A module nobody has loaded has none, and is not loaded here."""

    module = sys.modules.get(_MANAGER_MODULE)
    getter = getattr(module, "get_last_comfy_process_manager", None)
    return getter() if callable(getter) else None


class ComfyRestartWatch:
    def __init__(
        self,
        manager_getter: Callable[[], Any] | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._manager_getter = manager_getter or _loaded_manager
        self._clock = clock
        self._job_id: str | None = None
        #: When this job was first looked at, which is within one watchdog period of its start.
        self._job_seen_at = 0.0
        #: The process behind ``_pid``, kept because the manager lets go of it when it stops it.
        self._process: Any = None
        #: The last process id seen running during this job, and the manager that ran it.
        self._pid: int | None = None
        self._manager: Any = None
        self._end_reported = False

    def observe(self, job_id: str | None) -> None:
        """One look. ``job_id`` is the job this PC runs now; ``None`` forgets everything."""

        if job_id != self._job_id:
            self._job_id = job_id
            self._job_seen_at = self._clock()
            self._pid = self._manager = self._process = None
            self._end_reported = False
        if job_id is None:
            return
        try:
            self._look(job_id)
        except (AttributeError, TypeError, RuntimeError, OSError):
            logger.debug("Could not look at the ComfyUI process", exc_info=True)

    def _look(self, job_id: str) -> None:
        manager = self._manager_getter()
        pid = manager.pid if manager is not None and manager.is_running() else None
        old = self._pid
        if pid == old:
            return
        if old is None:  # its first start in this job
            self._remember(pid, manager)
            return
        code = self._exit_code()
        asked = self._manager.stop_reason(old)
        if pid is None:
            if asked is None and not self._end_reported:
                self._end_reported = True
                self._report("ended", job_id, old, None, code, "not asked by StableNew")
            return
        self._remember(pid, manager)
        self._end_reported = False
        why = f"stopped by StableNew ({asked})" if asked else "the old process ended by itself"
        self._report("was started again", job_id, old, pid, code, why)

    def _remember(self, pid: int | None, manager: Any) -> None:
        self._pid, self._manager = pid, manager
        self._process = getattr(manager, "process", None)

    def _exit_code(self) -> int | None:
        """The exit code of the process last seen running; ``None`` when it cannot be known."""

        poll = getattr(self._process, "poll", None)
        return poll() if callable(poll) else None

    def _report(
        self, what: str, job_id: str, old: int, new: int | None, code: int | None, why: str
    ) -> None:
        log_with_ctx(
            logger,
            logging.WARNING,
            f"ComfyUI {what} during a job: job={job_id} ran_s={self._clock() - self._job_seen_at:.0f}"
            f" exit_code={'unknown' if code is None else code}"
            f" old_pid={old} new_pid={new or 'none'} why={why}",
            ctx=LogContext(job_id=job_id, subsystem="watchdog"),
        )
