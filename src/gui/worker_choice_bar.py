"""The worker for the job in Preview: this PC (always the default) or the approved Mac. One job at a time."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import messagebox, ttk
from typing import Any

from src.gui.ui_dispatcher import tk_dispatcher_for
from src.gui.view_contracts.background_work import (
    BackgroundWorkRunner,
    WorkOutcome,
    pooled_spawn,
)
from src.gui.view_contracts.serial_pilot import queue_mac_picture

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
        desk: Callable[[], Any],
        *,
        queued: Callable[[], None] = lambda: None,
        runner: BackgroundWorkRunner | None = None,
        ask: Callable[[str, str], bool] | None = None,
        label_style: str = "",
    ) -> None:
        super().__init__(master)
        self._desk = desk
        self._queued = queued
        self._runner = runner
        self._ask = ask or (lambda title, text: messagebox.askyesno(title, text, parent=self))
        self.working = False
        self.choice = tk.StringVar(self, THIS_PC)
        self.status = tk.StringVar(self)
        ttk.Label(self, text="Run this job on", style=label_style).grid(row=0, column=0, sticky="w")
        self.box = ttk.Combobox(
            self, textvariable=self.choice, values=(THIS_PC, THE_MAC), state="readonly", width=12
        )
        self.box.grid(row=0, column=1, sticky="w", padx=(6, 0))
        self.box.bind("<<ComboboxSelected>>", lambda _event: self.status.set(""))
        ttk.Label(self, textvariable=self.status, wraplength=440, style=label_style).grid(
            row=1, column=0, columnspan=2, sticky="w"
        )

    def take(self) -> bool:
        """Add to Queue was pressed. ``True``: the choice was not this PC, so this PC must not queue the job."""
        if self.working:
            return True
        if self.choice.get() == THIS_PC:
            self.status.set("")
            return False
        desk = self._desk()
        if desk is None:
            self.status.set(NO_MAC)
            return True
        self.working = True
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
            self._queued()
        else:
            self.status.set("Nothing was queued.")


__all__ = ["THE_MAC", "THIS_PC", "WorkerChoiceBar"]
