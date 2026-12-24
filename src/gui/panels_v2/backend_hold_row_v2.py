# Subsystem: GUI
# Role: The Queue panel's "ComfyUI didn't start" row: what is wrong and a Try again button (VIDEO-BACKEND-HOLD-RECHECK).

"""One row above the job list while the video-backend hold is in force.

After two ComfyUI starts in a row that failed with no GPU fault, the queue holds every claim until the operator says
so. This row names that, and its button is the one "Try again" call the phone's queue op makes too
(``job_service_outage.try_video_backend_again``): it releases the hold, the next waiting ComfyUI job starts ComfyUI
again, and a start that fails once more puts the hold back. The repeated-failure
hold (``engine_failure_brake``) shows here too. The row reads only the queue's in-memory hold record, so it
is hidden for every other hold and while a GPU quarantine is in force (that one is released in Readiness).

After a hold for memory (``memory_first_aid``) the row also names a leftover engine of an earlier StableNew, if there is
one, with "Stop it". That asks first, and runs beside the window; the next refresh tells how it went.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import messagebox, ttk
from typing import Any

from src.controller.engine_failure_brake import engine_hold_info
from src.controller.job_service_outage import (
    stop_stray_engine,
    stray_engine,
    try_video_backend_again,
)
from src.controller.video_backend_hold import (
    GPU_QUARANTINED,
    TRIED,
)
from src.gui.theme_v2 import (
    SECONDARY_BUTTON_STYLE,
    STATUS_STRONG_LABEL_STYLE,
    SURFACE_FRAME_STYLE,
)
from src.gui.tooltip import attach_tooltip
from src.utils.stray_engine_process import FAILED, GONE, STOPPED, StrayEngine
from src.utils.thread_registry import get_thread_registry

REFRESH_MS = 2000
MESSAGES = {
    TRIED: "Trying again with the next waiting job",
    GPU_QUARANTINED: "The GPU is quarantined; confirm recovery in Readiness first",
}
STRAY_MESSAGES = {
    STOPPED: "The leftover engine was stopped",
    GONE: "The leftover engine was already gone",
    FAILED: "The leftover engine could not be stopped",
}


def _ask(parent: tk.Misc, title: str, message: str) -> bool:
    return bool(messagebox.askyesno(title, message, parent=parent))


class BackendHoldRow(ttk.Frame):
    """Hidden unless the queue is held for the video backend; then the reason, the remedy and Try again."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        controller: Any | None,
        anchor: tk.Misc | None = None,
        on_message: Callable[[str, str], None] | None = None,
        confirm: Callable[[tk.Misc, str, str], bool] = _ask,
    ) -> None:
        super().__init__(master, style=SURFACE_FRAME_STYLE)
        self.controller = controller
        self._anchor = anchor
        self._on_message = on_message
        self._confirm = confirm
        self._stray: StrayEngine | None = None
        self._stopping = False
        self._stopped: list[str] = []  # filled beside the window, read by refresh
        self._visible = False
        self._after_id: str | None = None
        self.title = ttk.Label(
            self, text="", style=STATUS_STRONG_LABEL_STYLE, wraplength=360, justify="left"
        )
        self.title.pack(side="left", fill="x", expand=True)
        self.try_again_button = ttk.Button(
            self,
            text="Try again",
            style=SECONDARY_BUTTON_STYLE,
            width=10,
            command=self._on_try_again,
        )
        self.try_again_button.pack(side="right")
        attach_tooltip(
            self.try_again_button,
            "Let the next waiting job try again. If it still fails the same way, the jobs are held again "
            "and nothing else is lost. This does not touch a GPU quarantine.",
        )
        self.stop_stray_button = ttk.Button(
            self,
            text="Stop it",
            style=SECONDARY_BUTTON_STYLE,
            width=10,
            command=self._on_stop_stray,
        )
        attach_tooltip(
            self.stop_stray_button,
            "Stop the leftover engine named here. It was started by a StableNew that no longer runs. "
            "StableNew asks first and checks again that it is the same process.",
        )
        self.bind("<Destroy>", self._on_destroy, add="+")

    # -- state -----------------------------------------------------------------------------------

    def _service(self) -> Any | None:
        return getattr(self.controller, "job_service", None)

    def read(self) -> dict[str, Any] | None:
        """The video-backend hold record, or ``None`` when nothing is held for it (or it cannot be read)."""

        queue = getattr(self._service(), "job_queue", None)
        return engine_hold_info(queue) if queue is not None else None

    def refresh(self) -> bool:
        """Show or hide the row from the queue's hold; returns whether it is shown."""

        info = self.read()
        if self._stopped:
            outcome = self._stopped.pop()
            self._stopping = False
            self._say(STRAY_MESSAGES[outcome], "info" if outcome == STOPPED else "warning")
        service = self._service()
        self._stray = stray_engine(service) if info is not None and service is not None else None
        if info is not None:
            text = f"{info['reason']}. {info['remedy']}."
            if self._stray is not None:
                text += f"\n{self._stray.label}."
            self.title.configure(text=text)
        if self._stray is not None and not self._stopping:
            self.stop_stray_button.pack(side="right", padx=(0, 6))
        else:
            self.stop_stray_button.pack_forget()
        self._set_visible(info is not None)
        return info is not None

    def start(self, first_ms: int = 500) -> None:
        if self._after_id is None:
            self._after_id = self.after(first_ms, self._tick)

    def _tick(self) -> None:
        self._after_id = None
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        self.refresh()
        self._after_id = self.after(REFRESH_MS, self._tick)

    def _on_destroy(self, event: tk.Event[tk.Misc]) -> None:
        if event.widget is self and self._after_id is not None:
            try:
                self.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None

    def _set_visible(self, visible: bool) -> None:
        if visible == self._visible:
            return
        self._visible = visible
        if visible:
            options: dict[str, Any] = {"fill": "x", "pady": (0, 6)}
            if self._anchor is not None:
                options["before"] = self._anchor
            self.pack(**options)
        else:
            self.pack_forget()

    @property
    def visible(self) -> bool:
        return self._visible

    # -- command ---------------------------------------------------------------------------------

    def _say(self, message: str, level: str = "info") -> None:
        if self._on_message is not None:
            self._on_message(message, level)

    def _on_try_again(self) -> None:
        service = self._service()
        if service is None:
            self._say("The queue is not available", "warning")
            return
        outcome = try_video_backend_again(service)
        self._say(
            MESSAGES.get(outcome, "The queue was not held any more"),
            "info" if outcome == TRIED else "warning",
        )
        self.refresh()

    def _on_stop_stray(self) -> None:
        service, stray = self._service(), self._stray
        if service is None or stray is None or self._stopping:
            return
        if not self._confirm(self, "Stop the leftover engine", f"Stop {stray.label}?"):
            return
        self._stopping = True
        self.stop_stray_button.pack_forget()

        def stop() -> None:
            outcome = FAILED
            try:
                outcome = stop_stray_engine(service, stray)
            finally:
                self._stopped.append(outcome)

        get_thread_registry().spawn(target=stop, name="stop-leftover-engine", purpose="stop stray")


__all__ = ["BackendHoldRow"]
