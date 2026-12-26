"""NIGHTLY-REAL-RUN: the nightly check's line and switch above the job list. Hidden when the check did not start."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk
from typing import Any

from src.app.nightly_check.compose import check_of, set_enabled
from src.gui.help_tooltip import attach_help
from src.gui.panels_v2.nightly_names_dialog import NightlyNamesDialog
from src.gui.theme_v2 import SECONDARY_BUTTON_STYLE, STATUS_LABEL_STYLE, SURFACE_FRAME_STYLE

REFRESH_MS = 30_000
HELP_ID = "queue.nightly_check"


class NightlyCheckRow(ttk.Frame):
    def __init__(
        self,
        master: tk.Misc,
        *,
        controller: Any | None,
        anchor: tk.Misc | None = None,
        on_message: Callable[[str, str], None] | None = None,
    ) -> None:
        super().__init__(master, style=SURFACE_FRAME_STYLE)
        self.controller = controller
        self._anchor = anchor
        self._on_message = on_message
        self.enabled_var = tk.BooleanVar(value=True)
        self.switch = ttk.Checkbutton(
            self,
            text="On",
            variable=self.enabled_var,
            command=self._toggle,
            style="Dark.TCheckbutton",
        )
        self.switch.pack(side="left")
        self.names_button = ttk.Button(
            self, text="Models…", command=self._choose_names, style=SECONDARY_BUTTON_STYLE
        )
        self.names_button.pack(side="right", padx=(4, 0))
        attach_help(self.names_button, HELP_ID)
        self.line = ttk.Label(self, style=STATUS_LABEL_STYLE, justify="left", wraplength=300)
        self.line.pack(side="left", fill="x", expand=True)
        attach_help(self.switch, HELP_ID)
        attach_help(self.line, HELP_ID)
        self._after_id: str | None = None
        self._dialog: NightlyNamesDialog | None = None
        self.bind("<Destroy>", self._stop, add="+")
        self._after_id = self.after(200, self._tick)

    def refresh(self) -> None:
        check = check_of(self.controller)
        if check is None:
            self.pack_forget()
            return
        line, failed = check.line()
        self.line.configure(text="\n".join([line, *failed]))
        self.enabled_var.set(check.enabled())
        if not self.winfo_manager():
            if self._anchor is not None:
                self.pack(fill="x", pady=(0, 4), before=self._anchor)
            else:
                self.pack(fill="x", pady=(0, 4))

    def _choose_names(self) -> None:
        check = check_of(self.controller)
        if check is None or check.names is None:
            return
        if self._dialog is not None and self._dialog.winfo_exists():
            self._dialog.lift()
            return
        self._dialog = NightlyNamesDialog(self, check.names)

    def _toggle(self) -> None:
        if not set_enabled(self.controller, self.enabled_var.get()) and self._on_message:
            self._on_message("The nightly check setting could not be saved.", "warning")
        self.refresh()

    def _tick(self) -> None:
        self.refresh()
        self._after_id = self.after(REFRESH_MS, self._tick)

    def _stop(self, event: Any) -> None:
        if event.widget is self and self._after_id is not None:
            self.after_cancel(self._after_id)
            self._after_id = None


__all__ = ["HELP_ID", "NightlyCheckRow"]
