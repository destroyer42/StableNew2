"""INSTANTID-USE: the link between the Prompt tab's ControlNet editor and the CFG in Base Generation."""

from __future__ import annotations

import tkinter as tk
from typing import Any


def wire_run_cfg(base_panel: Any, picker: Any) -> None:
    """Show the ControlNet editor the Base Generation CFG; only its button may set that field."""

    cfg_var = getattr(base_panel, "cfg_var", None)
    if cfg_var is None or picker is None:
        return

    def use(value: float) -> bool:
        if str(base_panel._cfg_spin.cget("state")) == "disabled":
            return False  # the model sets its own CFG
        cfg_var.set(value)
        return True

    def push(*_args: object) -> None:
        try:
            picker.set_run_cfg(float(cfg_var.get()), use)
        except (TypeError, ValueError, tk.TclError):
            picker.set_run_cfg(None, use)

    cfg_var.trace_add("write", push)
    push()


__all__ = ["wire_run_cfg"]
