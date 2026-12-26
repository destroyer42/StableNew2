"""Column widths of a ttk table that the user sets by dragging: remembered, lockable, with a sideways scroll bar.

A ttk Treeview resizes on its own terms: a stretching column gives or takes the room of a drag, so the columns always
fill the table and there is never anything to scroll to. Here no column stretches and the drag is handled in place of
Tk's own, so a border moves its own column and nothing else.

The widths live in the UI state file under ``table_columns``, per table. Every open copy of the same table shares one
saved set and follows a change made in another copy.
"""

from __future__ import annotations

import math
import tkinter as tk
from collections.abc import Mapping
from tkinter import ttk
from typing import Any
from weakref import WeakSet

from src.gui.help_tooltip import attach_help
from src.gui.theme_v2 import SURFACE_FRAME_STYLE
from src.services.ui_state_store import UIStateStore, get_ui_state_store

STATE_KEY = "table_columns"
MIN_WIDTH = 20  # a sliver that can still be grabbed again
MAX_WIDTH = 2000

_open_tables: WeakSet[TableColumnWidths] = WeakSet()


def valid_widths(saved: Any, defaults: Mapping[str, int]) -> dict[str, int]:
    """A width for every known column: the saved one where it is usable, else that column's default."""

    given = saved if isinstance(saved, Mapping) else {}
    widths = dict(defaults)
    for column in defaults:
        value = given.get(column)
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
        ):
            continue
        if MIN_WIDTH <= value <= MAX_WIDTH:
            widths[column] = int(value)
    return widths


class TableColumnWidths:
    """Owns the column widths of one table; ``bar`` and ``controls`` are gridded under it in the table's own frame."""

    def __init__(
        self,
        tree: ttk.Treeview,
        table: str,
        defaults: Mapping[str, int],
        *,
        scroll_row: int,
        controls_row: int,
        store: UIStateStore | None = None,
    ) -> None:
        self.tree = tree
        self.table = table
        self.defaults = dict(defaults)
        self._store = store or get_ui_state_store()
        self._drag: tuple[str, int, int] | None = (
            None  # column, pointer x and width when the drag began
        )

        frame = tree.master
        self.bar = ttk.Scrollbar(frame, orient="horizontal", command=tree.xview)
        self.bar.grid(row=scroll_row, column=0, sticky="ew")
        self.bar.grid_remove()
        tree.configure(xscrollcommand=self._on_view)

        self.controls = ttk.Frame(frame, style=SURFACE_FRAME_STYLE)
        self.controls.grid(row=controls_row, column=0, sticky="w")
        self.lock_var = tk.BooleanVar(master=tree, value=False)
        self.lock_check = ttk.Checkbutton(
            self.controls,
            text="Lock widths",
            style="Dark.TCheckbutton",
            variable=self.lock_var,
            command=self._on_lock,
        )
        self.lock_check.pack(side=tk.LEFT)
        attach_help(self.lock_check, "queue.column_widths")
        self.reset_button = ttk.Button(self.controls, text="Reset widths", command=self.reset)
        self.reset_button.pack(side=tk.LEFT, padx=(8, 0))

        # An unmapped Treeview asks its parents for the sum of its widths. It is given the defaults now and the saved
        # widths only once it is on screen, so a wide table scrolls instead of pushing the panes beside it away.
        for column, width in self.defaults.items():
            tree.column(column, width=width, minwidth=MIN_WIDTH, stretch=False)
        saved = self._saved_tables().get(table)
        entry = saved if isinstance(saved, Mapping) else {}
        self.widths = valid_widths(entry.get("widths"), self.defaults)
        self._show_lock(entry.get("locked") is True)

        tree.bind("<Map>", lambda _event: self._apply(), add="+")
        tree.bind("<Button-1>", self._on_press, add="+")
        tree.bind("<B1-Motion>", self._on_drag, add="+")
        tree.bind("<ButtonRelease-1>", self._on_release, add="+")
        tree.bind("<Motion>", self._on_motion, add="+")
        _open_tables.add(self)

    @property
    def locked(self) -> bool:
        return bool(self.lock_var.get())

    def reset(self) -> None:
        """Back to the default widths, unless they are locked."""

        if not self.locked:
            self.widths = dict(self.defaults)
            self._apply()
            self._save()

    # -- saved state -----------------------------------------------------------------------------------------------

    def _saved_tables(self) -> dict[str, Any]:
        tables = (self._store.load_state() or {}).get(STATE_KEY)
        return dict(tables) if isinstance(tables, Mapping) else {}

    def _save(self) -> None:
        entry = {"widths": dict(self.widths), "locked": self.locked}
        self._store.update_state({STATE_KEY: {**self._saved_tables(), self.table: entry}})
        for other in list(_open_tables):
            if other is not self and other.table == self.table and other._store is self._store:
                other._follow(self)

    def _follow(self, source: TableColumnWidths) -> None:
        try:
            if self.tree.winfo_exists():
                self.widths = valid_widths(source.widths, self.defaults)
                self._show_lock(source.locked)
                self._apply()
        except tk.TclError:
            pass  # its window is gone

    # -- the table -------------------------------------------------------------------------------------------------

    def _apply(self) -> None:
        if self.tree.winfo_ismapped():  # otherwise <Map> does it
            for column, width in self.widths.items():
                if self.tree.column(column, "width") != width:
                    self.tree.column(column, width=width)

    def _on_view(self, first: float, last: float) -> None:
        self.bar.set(first, last)
        if float(first) <= 0.0 and float(last) >= 1.0:  # Tk hands them over as text
            self.bar.grid_remove()
        else:
            self.bar.grid()

    def _show_lock(self, locked: bool) -> None:
        self.lock_var.set(locked)
        self.reset_button.configure(state=tk.DISABLED if locked else tk.NORMAL)

    def _on_lock(self) -> None:
        self._drag = None
        self._show_lock(self.locked)
        self._save()

    def _on_border(self, event: tk.Event) -> bool:
        return str(self.tree.identify_region(event.x, event.y)) == "separator"

    def _on_press(self, event: tk.Event) -> str | None:
        self._drag = None
        if not self._on_border(event):
            return None
        if not self.locked:
            column = str(self.tree.column(self.tree.identify_column(event.x), "id"))
            self._drag = (column, event.x_root, self.widths[column])
        return "break"  # Tk's own drag would resize the neighbours too

    def _on_drag(self, event: tk.Event) -> str | None:
        if self._drag is None:
            return None
        column, start_x, start_width = self._drag
        width = start_width + event.x_root - start_x
        self.widths[column] = max(MIN_WIDTH, min(MAX_WIDTH, width))
        self._apply()
        return "break"

    def _on_release(self, _event: tk.Event) -> str | None:
        if self._drag is None:
            return None
        column, _start_x, start_width = self._drag
        self._drag = None
        if self.widths[column] != start_width:
            self._save()
        return "break"

    def _on_motion(self, event: tk.Event) -> str | None:
        """No resize pointer on a locked border."""

        return "break" if self.locked and self._on_border(event) else None


__all__ = ["MAX_WIDTH", "MIN_WIDTH", "STATE_KEY", "TableColumnWidths", "valid_widths"]
