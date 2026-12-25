"""Analytics > Next tests: the first next test of every model, as one table; a click opens the model.

The list is ``next_test_all``'s, which is the Model evidence window's own for each model. The Learning tab is read on
the UI thread, the rest on a worker. Read only: opening a model starts nothing.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk
from typing import Any

from src.gui.controllers.model_evidence_next_test import capture_inputs
from src.gui.help_tooltip import attach_help
from src.gui.ui_dispatcher import tk_dispatcher_for
from src.gui.view_contracts.background_work import BackgroundWorkRunner, WorkOutcome, pooled_spawn
from src.gui_v2.next_test_view import build_view
from src.learning.next_test_all import derive_all, library_models, open_registry

HINT = "Click a model to open it in Model evidence. Nothing starts from this page."
UNAVAILABLE = "The next tests need the Learning tab. Open Learning once, then press Refresh."
READING = "Reading saved evidence for every model. No generation, network or AI is used."
_COLUMNS = (
    ("model", "Model", 260),
    ("test", "Next test", 260),
    ("state", "Ready?", 120),
    ("more", "Other tests", 90),
)

#: (model file name, first test, readiness, other tests, the lines said under the table)
Row = tuple[str, str, str, str, str]


def read_rows(inputs: tuple[Any, ...], cancelled: Callable[[], bool] = lambda: False) -> list[Row]:
    """Worker thread: one row for each checkpoint of the library."""

    baseline, resources, services = inputs
    registry = open_registry()
    rows: list[Row] = []
    for model, report in derive_all(
        library_models(registry),
        baseline,
        resources,
        services,
        registry=registry,
        cancelled=cancelled,
    ):
        view = build_view(report)
        first = view.primary
        if first is None:
            rows.append((model.name, view.status, "", "", view.status))
            continue
        why = next(iter((*first.blockers, *first.reasons)), "")
        said = [f"{first.title}: {first.purpose}" if first.purpose else first.title]
        if not first.ready and why:
            said.append(why)
        said += [f"Also: {card.title} ({card.readiness})" for card in view.alternatives]
        rows.append(
            (
                model.name,
                first.title,
                first.readiness,
                str(len(view.alternatives)),
                "\n".join(said),
            )
        )
    return rows


class NextTestsPane(ttk.Frame):
    def __init__(
        self,
        parent: tk.Misc,
        *,
        owner: Callable[[], Any],
        opener: Callable[[Any, str], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self._owner = owner
        self._open = opener or _open_model
        self._rows: list[Row] = []
        self._closed = False
        self._asked = False
        self._runner = BackgroundWorkRunner(
            spawn=pooled_spawn("Read every model's next tests without blocking Tk"),
            dispatch=lambda fn: self._dispatch(fn),
        )
        head = ttk.Frame(self)
        head.pack(fill="x", padx=8, pady=(6, 0))
        self.status_var = tk.StringVar(value=HINT)
        ttk.Label(head, textvariable=self.status_var, wraplength=760, justify="left").pack(
            side="left", fill="x", expand=True
        )
        self.refresh_button = ttk.Button(head, text="Refresh", command=self.load)
        self.refresh_button.pack(side="right")
        holder = ttk.Frame(self)
        holder.pack(fill="both", expand=True, padx=8, pady=4)
        self.tree = ttk.Treeview(
            holder, columns=[c[0] for c in _COLUMNS], show="headings", height=14
        )
        for key, title, width in _COLUMNS:
            self.tree.heading(key, text=title)
            self.tree.column(key, width=width, anchor="w")
        scroll = ttk.Scrollbar(holder, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self._select)
        self.tree.bind("<ButtonRelease-1>", self._click)
        self.tree.bind("<Return>", lambda _e: self.open_selected())
        attach_help(self.tree, "learning.next_tests")
        self.detail_var = tk.StringVar()
        ttk.Label(
            self,
            textvariable=self.detail_var,
            wraplength=900,
            justify="left",
            relief="groove",
            padding=6,
        ).pack(fill="x", padx=8, pady=4)

    def _dispatch(self, fn: Callable[[], None]) -> None:
        def deliver() -> None:
            if not self._closed:
                fn()

        tk_dispatcher_for(self).invoke(deliver)

    def destroy(self) -> None:
        self._closed = True
        super().destroy()

    def shown(self) -> None:
        """The section came on screen: read once; Refresh reads again."""

        if not self._asked:
            self.load()

    def load(self) -> None:
        try:
            inputs = capture_inputs(self._owner())
        except (AttributeError, ValueError, KeyError, TypeError, RuntimeError):
            self.status_var.set(UNAVAILABLE)
            return
        self._asked = True
        self.status_var.set(READING)
        self.refresh_button.configure(state="disabled")
        self._runner.start(
            "analytics-next-tests",
            lambda: WorkOutcome(value=read_rows(inputs, lambda: self._closed)),
            self._loaded,
        )

    def _loaded(self, outcome: WorkOutcome) -> None:
        self.refresh_button.configure(state="normal")
        if not isinstance(outcome.value, list):
            self.status_var.set("The next tests could not be read. Press Refresh to try again.")
            return
        self.set_rows(outcome.value)

    def set_rows(self, rows: list[Row]) -> None:
        self._rows = list(rows)
        self.tree.delete(*self.tree.get_children())
        for place, row in enumerate(self._rows):
            self.tree.insert("", "end", iid=str(place), values=row[:4])
        self.detail_var.set("")
        self.status_var.set(f"{len(self._rows)} models. {HINT}")

    def _picked(self) -> Row | None:
        chosen = self.tree.selection()
        return self._rows[int(chosen[0])] if chosen else None

    def _select(self, _event: object = None) -> None:
        row = self._picked()
        self.detail_var.set(row[4] if row else "")

    def _click(self, event: tk.Event) -> None:
        if self.tree.identify_region(event.x, event.y) == "cell":
            self.open_selected()

    def open_selected(self) -> None:
        row = self._picked()
        if row is None:
            return
        try:
            self._open(self._owner(), row[0])
        except (AttributeError, RuntimeError, tk.TclError):
            self.status_var.set("That model could not be opened here.")


def _open_model(owner: Any, name: str) -> None:
    from src.gui.views.model_evidence_window import open_model_evidence

    open_model_evidence(owner).request_next_test(name)


__all__ = ["HINT", "UNAVAILABLE", "NextTestsPane", "Row", "read_rows"]
