"""CONTROL-USE-COUNT: the one place that sees the PC's clicks.

A click on a control counts for the Help id of that control, or of the nearest one around it that has one. Nothing of
the control's text or value is read.
"""

from __future__ import annotations

import atexit
import logging
import tkinter as tk
from tkinter import ttk

from src.gui.help_tooltip import help_id_of
from src.services.control_use import ControlUse, shared
from src.utils.thread_registry import get_thread_registry

logger = logging.getLogger(__name__)

#: Milliseconds between writes of what was clicked since the last one.
WRITE_EVERY_MS = 30_000
#: What Tk, the Help pages or a thread start can raise; counting never breaks the app.
_FAILURES = (tk.TclError, RuntimeError, OSError, ValueError, AttributeError, TypeError)

#: A click on these is on the background, not on a control.
_NOT_CONTROLS = (
    tk.Tk,
    tk.Toplevel,
    tk.Frame,
    tk.LabelFrame,
    tk.Label,
    tk.Canvas,
    tk.Scrollbar,
    ttk.Frame,
    ttk.Labelframe,
    ttk.Label,
    ttk.Scrollbar,
)


def watch_clicks(root: tk.Misc, use: ControlUse) -> None:
    def clicked(event: tk.Event) -> None:
        try:
            widget = event.widget
            # Tk gives a plain string for its own pop-down lists.
            if isinstance(widget, tk.Misc) and not isinstance(widget, _NOT_CONTROLS):
                help_id = help_id_of(widget)
                if help_id:
                    use.record_pc(help_id)
        except _FAILURES:  # a click must work whatever the count does
            logger.debug("A click was not counted", exc_info=True)

    root.bind_all("<ButtonRelease-1>", clicked, add="+")


def write_regularly(root: tk.Misc, use: ControlUse) -> None:
    """Every half minute, write what was clicked on a short-lived thread; the last clicks are written at exit."""

    def tick() -> None:
        try:
            if use.waiting:
                get_thread_registry().spawn(
                    use.flush, name="ControlUseWrite", purpose="Write the control use counts"
                )
        except _FAILURES:
            logger.debug("Control use was not written", exc_info=True)
        root.after(WRITE_EVERY_MS, tick)

    root.after(WRITE_EVERY_MS, tick)
    atexit.register(use.flush)


def start_control_use(root: tk.Misc) -> None:
    """Start counting; a failure leaves the app as it was."""

    try:
        use = shared()
        if not use.enabled:
            return
        watch_clicks(root, use)
        write_regularly(root, use)
    except _FAILURES:
        logger.warning("Control use is not counted", exc_info=True)
