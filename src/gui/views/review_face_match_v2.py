"""The Review tab's face match line and its switch (REFPACK-FACE-SCREEN). Information only: nothing reads it back.

The work is ``src/app/face_match/service.py``'s own thread; this asks it for a line of text and never waits.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import ttk
from typing import Any

from src.gui.tooltip import attach_tooltip

POLL_MS = 1000
SWITCH_TEXT = "Show face match"
TIP = (
    "How alike the face is to the picture this was made from, measured on this PC. "
    "The number is a hint: it never keeps, deletes, sorts or hides anything."
)


class FaceMatchLine(ttk.Frame):
    """One row: the line for the shown file, and the switch. Empty where the app has no face match."""

    def __init__(self, master: tk.Misc, service: Callable[[], Any], **grid: Any) -> None:
        super().__init__(master, style="Panel.TFrame")
        self._service = service
        self._path: Path | None = None
        self._after: str | None = None
        self.columnconfigure(0, weight=1)
        self.text = ttk.Label(self, style="Dark.TLabel", anchor="w")
        self.text.grid(row=0, column=0, sticky="ew")
        self._on = tk.BooleanVar(self, value=False)
        self.switch = ttk.Checkbutton(
            self,
            text=SWITCH_TEXT,
            variable=self._on,
            command=self._toggle,
            style="Dark.TCheckbutton",
        )
        self.switch.grid(row=0, column=1, sticky="e", padx=(8, 0))
        attach_tooltip(self.text, TIP)
        attach_tooltip(self.switch, TIP)
        self.grid(**grid)
        self.grid_remove()
        self.bind("<Destroy>", self._destroyed, add="+")

    def show(self, path: Path | None) -> None:
        """The Review tab shows ``path`` now; the same file again changes nothing."""

        service = self._service()
        if service is None:
            return
        if path != self._path:
            self._path = path
            service.show(path)
        if path is None:
            self._cancel()
            self.grid_remove()
            return
        self.grid()
        self._refresh()

    def _refresh(self) -> None:
        self._cancel()
        service = self._service()
        if service is None or self._path is None:
            return
        if self._on.get() != service.enabled:
            self._on.set(service.enabled)
        text = service.line_for(self._path)
        if self.text.cget("text") != text:
            self.text.configure(text=text)
        # A job, a sitting or the check itself may change the line while the file stays on screen.
        if service.enabled:
            self._after = self.after(POLL_MS, self._refresh)

    def _toggle(self) -> None:
        service = self._service()
        if service is None:
            return
        problem = service.set_enabled(bool(self._on.get()))
        service.show(self._path)
        self._refresh()
        if problem:
            self.text.configure(text=problem)

    def _cancel(self) -> None:
        if self._after is not None:
            self.after_cancel(self._after)
            self._after = None

    def _destroyed(self, event: Any) -> None:
        if event.widget is self:
            self._cancel()


__all__ = ["FaceMatchLine"]
