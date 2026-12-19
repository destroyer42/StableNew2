"""AUDIT-23B: start the background scans one after another once the window has settled.

The scans used to start together during startup and starved the GUI interpreter for 1.2 to 4.9 seconds. This
scheduler runs each registered start-up step on the Tk thread in a fixed order, one per tick, with a gap between
them. Every step only *starts* its scan (which then runs on its own tracked worker); nothing here touches a widget
off the Tk thread. ``cancel`` only sets a flag, so the shutdown coordinator may call it from any thread.
"""

from __future__ import annotations

import logging
import threading
import tkinter
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)

#: What a start-up step may raise when its scan cannot begin (missing folder, closed widget, bad state).
_STEP_ERRORS = (
    OSError,
    RuntimeError,
    ValueError,
    LookupError,
    AttributeError,
    TypeError,
    tkinter.TclError,
)

#: Quiet time after the window is first idle, then between two scans (milliseconds).
FIRST_GAP_MS = 1500
SCAN_GAP_MS = 750


class StartupScheduler:
    def __init__(
        self,
        root: Any,
        *,
        first_gap_ms: int = FIRST_GAP_MS,
        gap_ms: int = SCAN_GAP_MS,
    ) -> None:
        self._root = root
        self._first_gap_ms = first_gap_ms
        self._gap_ms = gap_ms
        self._steps: list[tuple[str, Callable[[], object]]] = []
        self._cancelled = threading.Event()
        self._timer: str | None = None
        self._started = False
        #: Names in the order they ran; ``skipped`` holds those cancelled before they ran.
        self.ran: list[str] = []
        self.skipped: list[str] = []

    def add(self, name: str, step: Callable[[], object]) -> None:
        """Queue ``step`` after the ones already added. Steps run on the Tk thread."""
        self._steps.append((name, step))

    @property
    def cancelled(self) -> bool:
        return self._cancelled.is_set()

    def start(self) -> None:
        """Begin once the window is idle (call on the Tk thread, after the window exists)."""
        if self._started or self._cancelled.is_set():
            return
        self._started = True
        self._root.after_idle(self._arm_first)

    def _arm_first(self) -> None:
        if self._cancelled.is_set():
            return
        self._timer = self._root.after(self._first_gap_ms, self._tick)

    def _tick(self) -> None:
        self._timer = None
        if self._cancelled.is_set() or not self._steps:
            self._finish_skipped()
            return
        name, step = self._steps.pop(0)
        try:
            step()
        except _STEP_ERRORS:  # one failed scan must not stop the ones after it
            logger.exception("Startup scan %s failed to start", name)
        else:
            self.ran.append(name)
        if self._steps:
            self._timer = self._root.after(self._gap_ms, self._tick)

    def _finish_skipped(self) -> None:
        self.skipped.extend(name for name, _ in self._steps)
        self._steps.clear()

    def cancel(self) -> None:
        """Stop whatever has not run. Safe from any thread: only a flag is set."""
        self._cancelled.set()

    def stop(self) -> None:
        """Tk thread only: ``cancel`` plus dropping the pending timer."""
        self.cancel()
        timer, self._timer = self._timer, None
        if timer is not None:
            try:
                self._root.after_cancel(timer)
            except tkinter.TclError:  # the window may already be gone
                logger.debug("Startup scheduler timer was already gone", exc_info=True)
        self._finish_skipped()
