"""The worker for the job in Preview: this PC (always the default) or the approved Mac. One job at a time."""

from __future__ import annotations

import logging
import tkinter as tk
from collections.abc import Callable
from tkinter import messagebox, ttk
from typing import Any

from src.gui.theme_v2 import STATUS_LABEL_STYLE, SURFACE_FRAME_STYLE
from src.gui.ui_dispatcher import tk_dispatcher_for
from src.gui.view_contracts.background_work import (
    BackgroundWorkRunner,
    WorkOutcome,
    pooled_spawn,
)
from src.gui.view_contracts.serial_pilot import queue_mac_picture

logger = logging.getLogger(__name__)

THIS_PC = "This PC"
THE_MAC = "The Mac"
NO_MAC = (
    "No Mac is set up. Nothing was queued. Choose This PC, or open Mac pilot in Engine Settings."
)
QUEUED = "Queued for the Mac. The next job is for this PC again."


class WorkerChoiceBar(ttk.Frame):
    """It captures the choice only. The Mac picture desk checks, freezes and queues the job."""

    def __init__(
        self,
        master: tk.Misc,
        panel: Any,
        *,
        runner: BackgroundWorkRunner | None = None,
        ask: Callable[[str, str], bool] | None = None,
    ) -> None:
        super().__init__(master, style=SURFACE_FRAME_STYLE)
        self._panel = panel  # the Preview panel: its controller and the jobs it shows
        self._sent: list[str] = []
        self._runner = runner
        self._ask = ask or (lambda title, text: messagebox.askyesno(title, text, parent=self))
        self.working = False
        self.choice = tk.StringVar(self, THIS_PC)
        self.status = tk.StringVar(self)
        ttk.Label(self, text="Run this job on", style=STATUS_LABEL_STYLE).grid(
            row=0, column=0, sticky="w"
        )
        self.box = ttk.Combobox(
            self, textvariable=self.choice, values=(THIS_PC, THE_MAC), state="readonly", width=12
        )
        self.box.grid(row=0, column=1, sticky="w", padx=(6, 0))
        self.box.bind("<<ComboboxSelected>>", lambda _event: self.status.set(""))
        ttk.Label(self, textvariable=self.status, wraplength=440, style=STATUS_LABEL_STYLE).grid(
            row=1, column=0, columnspan=2, sticky="w"
        )

    def take(self) -> bool:
        """Add to Queue was pressed. ``True``: the choice was not this PC, so this PC must not queue the job."""
        if self.working:
            return True
        if self.choice.get() == THIS_PC:
            self.status.set("")
            return False
        # The app makes the desk at startup, after this panel.
        pilot = getattr(self._panel.controller, "mac_pilot_desk", None)
        desk = getattr(pilot, "picture", None)
        if desk is None:
            self.status.set(NO_MAC)
            return True
        self.working = True
        self._sent = self._shown_ids()
        self.box.configure(state=tk.DISABLED)
        self.status.set("Checking the job for the Mac…")
        if self._runner is None:
            self._runner = BackgroundWorkRunner(
                spawn=pooled_spawn("Worker choice"), dispatch=tk_dispatcher_for(self).invoke
            )
        queue_mac_picture(
            desk,
            self._runner,
            confirm_queue=lambda summary: self._ask("Send one picture to the Mac", summary),
            done=self._done,
        )
        return True

    def _shown_ids(self) -> list[str]:
        shown = getattr(self._panel.app_state, "preview_jobs", None) or []
        return [str(getattr(record, "job_id", "")) for record in shown]

    def _done(self, outcome: WorkOutcome) -> None:
        self.working = False
        if not self.winfo_exists():
            return
        self.box.configure(state="readonly")
        if outcome.error:
            # The choice stays on the Mac: a refusal never turns into a job for this PC.
            self.status.set(f"Not queued: {outcome.error}")
        elif outcome.value:
            self.choice.set(THIS_PC)
            self.status.set(QUEUED)
            # As Queue for this PC does. A second click must not queue the same job here as well.
            if self._shown_ids() == self._sent:
                self._panel._on_clear_draft()
        else:
            self.status.set("Nothing was queued.")


def queue_on_this_pc(controller: Any) -> None:
    """The ordinary Add to Queue. The controller shows its own refusals."""
    try:
        add_to_queue_v2 = getattr(controller, "on_add_job_to_queue_v2", None)
        if callable(add_to_queue_v2):
            add_to_queue_v2()
        else:
            controller.on_add_to_queue()
    except (AttributeError, LookupError, OSError, RuntimeError, TypeError, ValueError) as exc:
        logger.warning("Preview could not add the job to the queue: %s", exc)


__all__ = ["THE_MAC", "THIS_PC", "WorkerChoiceBar", "queue_on_this_pc"]
