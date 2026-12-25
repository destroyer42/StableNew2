"""TO-RATE-HISTORY: the "Rating History" window - every set ever sent to the phone and what came of it, read-only.

The phone's History page shows the same rows. The files are read on a worker; the window only shows results.
"""

from __future__ import annotations

import logging
import queue
import tkinter as tk
from collections.abc import Callable
from datetime import datetime
from tkinter import ttk
from typing import Any

from src.app.rating_history import Row, outcome_text, rows, search
from src.gui.theme_v2 import apply_toplevel_theme
from src.utils.thread_registry import get_thread_registry

log = logging.getLogger(__name__)

PAGE = 50
_COLUMNS = (
    ("title", "Set", 260),
    ("sent_at", "Sent", 90),
    ("answered_at", "Answered", 90),
    ("items", "Items", 50),
    ("outcome", "What Came of It", 420),
)


def _day(value: str) -> str:
    return datetime.fromisoformat(value).astimezone().strftime("%Y-%m-%d") if value else ""


class RatingHistoryWindow(tk.Toplevel):
    """``read`` gives every row, newest first; it runs on a worker."""

    def __init__(self, master: tk.Misc, read: Callable[[], list[Row]]) -> None:
        super().__init__(master)
        self.title("Rating History")
        self.geometry(f"960x{min(620, self.winfo_screenheight() - 96)}")
        apply_toplevel_theme(self)
        self._read = read
        self._results: queue.Queue[list[Row] | None] = queue.Queue()
        self._poll_id: str | None = None
        self._rows: list[Row] = []
        self._page = 0

        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")
        ttk.Label(top, text="Find:").pack(side="left")
        self.search_var = tk.StringVar(self)
        ttk.Entry(top, textvariable=self.search_var, width=40).pack(side="left", padx=4)
        self.search_var.trace_add("write", lambda *_: self._show(0))
        self.status_var = tk.StringVar(self, value="Reading...")
        ttk.Label(top, textvariable=self.status_var).pack(side="left", padx=8)

        bottom = ttk.Frame(self, padding=8)
        bottom.pack(side="bottom", fill="x")
        self.newer_button = ttk.Button(
            bottom, text="Newer", command=lambda: self._show(self._page - 1), state="disabled"
        )
        self.newer_button.pack(side="left")
        self.older_button = ttk.Button(
            bottom, text="Older", command=lambda: self._show(self._page + 1), state="disabled"
        )
        self.older_button.pack(side="left", padx=4)
        # A long title or outcome is cut off in its column: the chosen row's stands here in full.
        self.detail_var = tk.StringVar(self)
        ttk.Label(bottom, textvariable=self.detail_var, wraplength=760).pack(side="left", padx=8)

        table = ttk.Frame(self, padding=(8, 0))
        table.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(
            table, columns=[name for name, _text, _width in _COLUMNS], show="headings"
        )
        for name, text, width in _COLUMNS:
            self.tree.heading(name, text=text)
            self.tree.column(name, width=width, stretch=name in ("title", "outcome"))
        bar = ttk.Scrollbar(table, command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._chosen)
        self.bind("<Destroy>", self._on_destroy, add="+")
        self.reload()

    def reload(self) -> None:
        if self._poll_id is not None:
            return
        read, results = self._read, self._results

        def work() -> None:
            found: list[Row] | None = None
            try:
                found = read()
            except (OSError, ValueError):
                log.warning("The rating history could not be read", exc_info=True)
            finally:
                results.put(
                    found
                )  # whatever happens, so the window never waits for an ended worker

        get_thread_registry().spawn(target=work, name="rating-history", purpose="rating history")
        self._poll_id = self.after(50, self._poll)

    def _poll(self) -> None:
        self._poll_id = None
        try:
            found = self._results.get_nowait()
        except queue.Empty:
            self._poll_id = self.after(50, self._poll)
            return
        if found is None:
            self.status_var.set("The history could not be read. Open this window again.")
            return
        self._rows = found
        self._show(0)

    def _show(self, page: int) -> None:
        found = search(self._rows, self.search_var.get())
        last = max(0, (len(found) - 1) // PAGE)
        self._page = min(max(page, 0), last)
        start = self._page * PAGE
        part = found[start : start + PAGE]
        self.tree.delete(*self.tree.get_children())
        for row in part:
            values = (
                row["title"],
                _day(row["sent_at"]),
                _day(row["answered_at"]),
                row["items"],
                outcome_text(row),
            )
            self.tree.insert("", "end", iid=row["task_id"], values=values)
        self.detail_var.set("")
        if part:
            self.status_var.set(f"{start + 1} to {start + len(part)} of {len(found)} sets")
        else:
            self.status_var.set("No set matches." if self._rows else "No set was sent yet.")
        self.newer_button.configure(state="normal" if self._page else "disabled")
        self.older_button.configure(state="normal" if self._page < last else "disabled")

    def _chosen(self, _event: Any = None) -> None:
        chosen = set(self.tree.selection())
        row = next((one for one in self._rows if one["task_id"] in chosen), None)
        self.detail_var.set(f"{row['title']}: {outcome_text(row)}" if row else "")

    def _on_destroy(self, event: Any) -> None:
        if event.widget is self and self._poll_id is not None:
            self.after_cancel(self._poll_id)
            self._poll_id = None


def open_rating_history(owner: Any) -> RatingHistoryWindow:
    """Open (or raise) the window for the Learning tab ``owner``."""

    from src.app.review_gateway_ratings import default_rating_folder

    existing: RatingHistoryWindow | None = getattr(owner, "_rating_history_window", None)
    if existing is not None and existing.winfo_exists():
        existing.lift()
        existing.reload()
        return existing
    window = RatingHistoryWindow(owner, lambda: rows(default_rating_folder()))
    owner._rating_history_window = window
    return window


__all__ = ["PAGE", "RatingHistoryWindow", "open_rating_history"]
