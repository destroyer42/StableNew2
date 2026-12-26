"""NIGHTLY-RUN-PHONE: choose the models, LoRA and embedding the nightly check uses."""

from __future__ import annotations

import logging
import tkinter as tk
from functools import partial
from tkinter import ttk

from src.app.nightly_check.names import AUTOMATIC, NameBook, NameRow
from src.gui.help_tooltip import attach_help
from src.gui.theme_v2 import apply_toplevel_theme
from src.utils.thread_registry import get_thread_registry

logger = logging.getLogger(__name__)

HELP_ID = "queue.nightly_check"
POLL_MS = 100


class NightlyNamesDialog(tk.Toplevel):
    """One list per setting; a choice is saved at once. The installed lists are read off the GUI thread."""

    def __init__(self, master: tk.Misc, book: NameBook) -> None:
        super().__init__(master)
        self.book = book
        self.title("Nightly check: models")
        apply_toplevel_theme(self)
        self.body = ttk.Frame(self, padding=8)
        self.body.pack(fill="both", expand=True)
        self.body.columnconfigure(1, weight=1)
        self.message = ttk.Label(self.body, text="Reading what is installed…")
        self.message.grid(row=0, column=0, columnspan=2, sticky="w")
        self.boxes: dict[str, ttk.Combobox] = {}
        self._values: dict[str, list[str]] = {}
        self._rows: list[NameRow] | None = None
        self._failed = False
        try:
            get_thread_registry().spawn(
                target=self._read, name="nightly-names", purpose="List models for the nightly check"
            )
        except RuntimeError:  # the app is shutting down
            self._failed = True
        self._after_id: str | None = self.after(POLL_MS, self._poll)
        self.bind("<Destroy>", self._stop, add="+")

    def _read(self) -> None:
        try:
            self._rows = self.book.rows()
        except (AttributeError, ImportError, KeyError, OSError, RuntimeError, ValueError):
            logger.warning("The nightly check's lists could not be read", exc_info=True)
            self._failed = True

    def _poll(self) -> None:
        self._after_id = None
        if self._rows is not None:
            self._show(self._rows)
        elif self._failed:
            self.message.configure(text="The installed models could not be read.")
        else:
            self._after_id = self.after(POLL_MS, self._poll)

    def _show(self, rows: list[NameRow]) -> None:
        self.message.configure(text="Each choice is saved at once and used from the next check.")
        for number, row in enumerate(rows, start=1):
            values = ["", *(value for value, _ in row.choices)]
            shown = [AUTOMATIC, *(name for _, name in row.choices)]
            if row.missing:
                values.append(row.chosen)
                shown.append(f"{row.chosen} (not installed)")
            ttk.Label(self.body, text=row.label).grid(row=number, column=0, sticky="w", pady=2)
            box = ttk.Combobox(self.body, values=shown, state="readonly", width=48)
            box.current(values.index(row.chosen))
            box.grid(row=number, column=1, sticky="ew", padx=(8, 0), pady=2)
            box.bind("<<ComboboxSelected>>", partial(self._choose, row.key))
            attach_help(box, HELP_ID)
            self.boxes[row.key] = box
            self._values[row.key] = values

    def _choose(self, key: str, _event: object = None) -> None:
        value = self._values[key][self.boxes[key].current()]
        try:
            self.book.set(key, value)
        except (OSError, ValueError):
            logger.warning("The nightly check's %s was not saved", key, exc_info=True)
            self.message.configure(text="That choice could not be saved.")
            return
        self.message.configure(text="Saved.")

    def _stop(self, event: tk.Event[tk.Misc]) -> None:
        if event.widget is self and self._after_id is not None:
            self.after_cancel(self._after_id)
            self._after_id = None


__all__ = ["NightlyNamesDialog"]
