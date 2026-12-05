"""LEARN-PAIR P1c: the Clip pairs pane of the What You Keep window.

Read-only: it shows what the owner kept, by kind of picture and one recipe element at a time, with the CR-5 rules
(``clip_pair_tables``). It reads on a worker (``load`` is blocking), shows no thumbnail and no prompt text, and in SFW
mode also hides the labels that can name a LoRA or a user-made preset. It proposes nothing and writes nothing.
"""

from __future__ import annotations

import logging
import queue
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk
from typing import Any

from src.learning.clip_pair_tables import (
    ELEMENTS,
    PAIR_LIMITATION,
    ClipPairReport,
)
from src.utils.thread_registry import get_thread_registry

log = logging.getLogger(__name__)

_COLUMNS = (
    ("pictures", "Pictures tried", 100),
    ("kept", "Kept (your Keep)", 260),
    ("motion", "CR-2 Motion (rated apart)", 260),
)
_NOTE = (
    f"{PAIR_LIMITATION[0].upper()}{PAIR_LIMITATION[1:]}. Each cell counts pictures, not clips; a cell with too few "
    'rated reads "not enough yet" and shows no share. Keep and Motion are never added together.'
)


class ClipPairsPane(ttk.Frame):
    """``load`` is blocking and returns a :class:`ClipPairReport`; it runs on a worker.

    ``sfw`` is asked each time the pane is drawn, so a change of mode applies on the next refresh.
    """

    def __init__(
        self,
        master: tk.Misc,
        load: Callable[[], ClipPairReport],
        *,
        sfw: Callable[[], bool] | None = None,
    ) -> None:
        super().__init__(master)
        self._load = load
        self._sfw = sfw or (lambda: False)
        self._report: ClipPairReport | None = None
        self._results: queue.Queue[tuple[ClipPairReport | None, str]] = queue.Queue()
        self._poll_id: str | None = None
        self.loading = False
        self.loaded = False

        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")
        self.summary_var = tk.StringVar(value="Open this pane to read your clips.")
        ttk.Label(top, textvariable=self.summary_var, wraplength=1040, justify="left").pack(
            anchor="w", side="left", fill="x", expand=True
        )
        self.refresh_button = ttk.Button(top, text="Refresh", command=self.reload)
        self.refresh_button.pack(side="right")

        table = ttk.Frame(self, padding=8)
        table.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(table, columns=[key for key, _title, _width in _COLUMNS])
        self.tree.heading("#0", text="Kind of picture, then recipe")
        self.tree.column("#0", width=380, stretch=True)
        for key, title, width in _COLUMNS:
            self.tree.heading(key, text=title)
            self.tree.column(key, width=width, stretch=False)
        scroll = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        ttk.Label(self, text=_NOTE, wraplength=1040, justify="left", padding=(8, 0, 8, 8)).pack(
            anchor="w", fill="x"
        )
        self.bind("<Destroy>", self._on_destroy, add="+")

    # -- loading ------------------------------------------------------------------------------------------------

    def reload(self) -> None:
        if self.loading:
            return
        self.loading = True
        self.refresh_button.configure(state="disabled")
        self.summary_var.set("Reading your clips...")
        load, results = self._load, self._results

        def work() -> None:
            try:
                results.put((load(), ""))
            except Exception as exc:  # noqa: BLE001 - shown in the pane
                log.warning("The clip pairs could not be read", exc_info=True)
                results.put((None, type(exc).__name__))

        get_thread_registry().spawn(
            target=work, name="learning-clip-pairs", purpose="read clip pairs"
        )
        self._poll_id = self.after(75, self._poll)

    def _poll(self) -> None:
        self._poll_id = None
        try:
            report, error = self._results.get_nowait()
        except queue.Empty:
            self._poll_id = self.after(75, self._poll)
            return
        self.loading = False
        self.refresh_button.configure(state="normal")
        if report is None:
            self.summary_var.set(f"The clip pairs could not be read ({error}). See the log.")
            return
        self.loaded = True
        self.show(report)

    def _on_destroy(self, event: Any) -> None:
        if event.widget is self and self._poll_id is not None:
            self.after_cancel(self._poll_id)
            self._poll_id = None

    # -- showing ------------------------------------------------------------------------------------------------

    def show(self, report: ClipPairReport) -> None:
        self._report = report
        redacted = bool(self._sfw())
        self.summary_var.set("\n".join(report.summary_lines()))
        self.tree.delete(*self.tree.get_children())
        for block in report.kinds:
            kind = self.tree.insert(
                "",
                "end",
                text=f"{block.label}: {block.pictures} pictures, {block.clips} clips",
                values=(block.pictures, "", ""),
            )
            headings: dict[str, str] = {}
            for cell in block.cells:
                heading = headings.get(cell.element)
                if heading is None:
                    heading = self.tree.insert(kind, "end", text=ELEMENTS[cell.element], open=False)
                    headings[cell.element] = heading
                self.tree.insert(
                    heading,
                    "end",
                    text=cell.label(redacted=redacted),
                    values=(cell.tried, cell.keep_text, cell.motion_text),
                )
        if report.groups:
            groups = self.tree.insert(
                "", "end", text="Best of group (recipes that differed)", open=True
            )
            for pair in report.groups:
                self.tree.insert(groups, "end", text=pair.text(redacted=redacted))
        if not self.tree.get_children():
            self.tree.insert("", "end", text="No clips with a verified picture yet.")
