"""The header's Stop button says which job it stops while both computers work (FARM-2C-1)."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any

from src.controller.app_controller_services.cancel_target import STOP_PC_ONLY
from src.gui.tooltip import attach_tooltip
from src.gui.view_contracts.running_jobs import running_jobs_of

STOP = "Stop"
STOP_PC = "Stop PC job"


def follow_running_jobs(button: ttk.Button, app_state: Any) -> None:
    # The window wires its toolbar again when a controller is connected: still one tooltip. An empty one never opens.
    tooltip = getattr(button, "tooltip", None) or attach_tooltip(button, "")

    def show(*_: Any) -> None:
        both = len(running_jobs_of(app_state)) > 1
        try:
            button.configure(text=STOP_PC if both else STOP)
        except tk.TclError:
            return  # the window is closing
        tooltip.text = STOP_PC_ONLY if both else ""

    app_state.subscribe("running_jobs", show)
    show()


__all__ = ["STOP", "STOP_PC", "follow_running_jobs"]
