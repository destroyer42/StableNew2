"""The Steps box as two plain choices, for a model that offers them (Qwen-Image 20B: fast or best)."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any


class StepsChoice:
    """A read-only list in the Steps box's place. It only reads and writes the panel's ``steps_var``; a step count
    that is neither choice (a recipe's own) is listed as it is and kept."""

    def __init__(self, spin: ttk.Spinbox, steps_var: tk.IntVar) -> None:
        self._spin = spin
        self._steps = steps_var
        self._choices: tuple[tuple[int, str], ...] = ()
        self._text = tk.StringVar(master=spin)
        self.combo = ttk.Combobox(
            spin.master, textvariable=self._text, state="readonly", style="Dark.TCombobox"
        )
        place: dict[str, Any] = dict(spin.grid_info())
        place.pop("in", None)
        place["columnspan"] = 3  # the CFG box beside it is hidden: these models fix CFG
        self.combo.grid(**place)
        self.combo.grid_remove()
        self.combo.bind("<<ComboboxSelected>>", self._chosen)
        steps_var.trace_add("write", lambda *_: self._sync())

    def show(self, choices: tuple[tuple[int, str], ...]) -> None:
        self._choices = choices
        if not choices:
            self.combo.grid_remove()  # the panel's own settings fit decides whether the box shows
            return
        self._spin.grid_remove()
        self.combo.grid()
        self._sync()

    def _options(self) -> list[tuple[int, str]]:
        options = list(self._choices)
        try:
            current = int(self._steps.get())
        except (tk.TclError, ValueError):
            return options
        if options and current not in dict(options):
            options.append((current, f"{current} steps"))
        return options

    def _sync(self) -> None:
        if not self._choices:
            return
        options = self._options()
        self.combo.configure(values=tuple(label for _, label in options))
        try:
            self._text.set(dict(options).get(int(self._steps.get()), ""))
        except (tk.TclError, ValueError):
            self._text.set("")

    def _chosen(self, _event: object = None) -> None:
        for value, label in self._options():
            if label == self._text.get():
                self._steps.set(value)
                return


__all__ = ["StepsChoice"]
