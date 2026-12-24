"""The sidebar's global negative rows, which a model that does not use them hides (PMF-2B-LEFT)."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk


class GlobalNegativeRows:
    """Label, switch, text and save button, gridded into ``master`` from ``row``."""

    def __init__(
        self,
        master: tk.Misc,
        row: int,
        enabled_var: tk.BooleanVar,
        text_var: tk.StringVar,
        on_save: Callable[[], None],
    ) -> None:
        label = ttk.Label(master, text="🛡️ Negative:", style="Dark.TLabel")
        label.grid(row=row, column=0, sticky="w")
        switch = ttk.Checkbutton(
            master, text="Enable", variable=enabled_var, style="Dark.TCheckbutton"
        )
        switch.grid(row=row, column=1, sticky="w", padx=(4, 0))
        entry = ttk.Entry(master, textvariable=text_var, width=30, style="Dark.TEntry")
        entry.grid(row=row + 1, column=0, columnspan=2, sticky="ew", pady=(2, 0))
        save = ttk.Button(
            master, text="Save Global Negative", command=on_save, width=20, style="Dark.TButton"
        )
        save.grid(row=row + 2, column=0, columnspan=2, sticky="ew", pady=(2, 0))
        self.widgets = (label, switch, entry, save)

    def show(self, shown: bool) -> None:
        """Presentation only: the text and the switch are kept, and compile leaves them out of that model's jobs."""

        for widget in self.widgets:
            if shown:
                widget.grid()  # ``grid_remove`` kept its options
            else:
                widget.grid_remove()
