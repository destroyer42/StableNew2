"""The check box for one job on each computer at the same time (FARM-2B-3). It acts at once and needs no Save."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any

from src.controller.job_service_two_slots import switch_two_slots
from src.gui.help_tooltip import attach_help
from src.queue.two_slots import TwoSlotsRefused

LABEL = "Use both computers at the same time"


class TwoSlotsRow(ttk.Frame):
    """Shows whether it is on, and beside it why it cannot be turned on."""

    def __init__(self, master: tk.Misc, service: Any) -> None:
        super().__init__(master, padding=(10, 10, 10, 0))
        self._service = service
        self.value = tk.BooleanVar(self)
        self.reason = tk.StringVar(self)
        self.check = ttk.Checkbutton(self, text=LABEL, variable=self.value, command=self._switch)
        self.check.pack(anchor="w")
        attach_help(self.check, "queue.two_slots")
        ttk.Label(self, textvariable=self.reason, wraplength=720).pack(anchor="w")
        self.refresh()

    def refresh(self) -> None:
        state = self._service.job_queue.two_slots_state()
        self.value.set(state["on"])
        self.reason.set(state["reason"])
        self.check.state(["!disabled"] if state["available"] or state["on"] else ["disabled"])

    def _switch(self) -> None:
        try:
            switch_two_slots(self._service, bool(self.value.get()))
        except TwoSlotsRefused:
            pass  # the reason stands beside the box
        self.refresh()


__all__ = ["LABEL", "TwoSlotsRow"]
