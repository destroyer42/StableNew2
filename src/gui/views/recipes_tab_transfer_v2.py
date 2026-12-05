"""The Recipes tab's file pickers and import report (RECIPES-3 RC-5).

Small, replaceable pieces so a test injects its own: the tab takes ``ask_export_path``, ``ask_import_path`` and
``show_report`` callables, and these are the defaults. The file format and every rule live in
``src.app.clip_recipe_transfer``; nothing here reads or writes a recipe.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, ttk

_TYPES = [("Clip recipes", "*.json"), ("All files", "*.*")]


def ask_export_path(parent: tk.Misc) -> str | None:
    chosen = filedialog.asksaveasfilename(
        parent=parent,
        title="Export clip recipes",
        defaultextension=".json",
        initialfile="clip_recipes.json",
        filetypes=_TYPES,
    )
    return str(chosen) if chosen else None


def ask_import_path(parent: tk.Misc) -> str | None:
    chosen = filedialog.askopenfilename(
        parent=parent, title="Import clip recipes", filetypes=_TYPES
    )
    return str(chosen) if chosen else None


class ReportDialog(tk.Toplevel):
    """A read-only list of what an import (or a refused file) did, one line per entry."""

    def __init__(self, parent: tk.Misc, title: str, text: str) -> None:
        super().__init__(parent)
        self.title(title)
        self.transient(parent.winfo_toplevel())
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        box = tk.Text(self, width=80, height=min(24, max(4, text.count("\n") + 2)), wrap="word")
        box.insert("1.0", text)
        box.configure(state="disabled")
        box.grid(row=0, column=0, sticky="nsew", padx=8, pady=(8, 4))
        scroll = ttk.Scrollbar(self, orient="vertical", command=box.yview)
        scroll.grid(row=0, column=1, sticky="ns", pady=(8, 4))
        box.configure(yscrollcommand=scroll.set)
        ttk.Button(self, text="Close", command=self.destroy).grid(
            row=1, column=0, columnspan=2, pady=(0, 8)
        )
        self.report_text = text


def show_report(parent: tk.Misc, title: str, text: str) -> ReportDialog:
    return ReportDialog(parent, title, text)


__all__ = ["ReportDialog", "ask_export_path", "ask_import_path", "show_report"]
