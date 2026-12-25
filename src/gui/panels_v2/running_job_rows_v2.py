"""FARM-2A-3: the running jobs behind the first one, a line each, with the computer's name and its own Cancel.

``RunningJobPanelV2`` shows the first running job. While only one runs this frame is empty and takes no room.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Sequence
from datetime import datetime
from tkinter import ttk
from typing import Any

from src.gui.theme_v2 import (
    SECONDARY_BUTTON_STYLE,
    STATUS_LABEL_STYLE,
    STATUS_STRONG_LABEL_STYLE,
    SURFACE_FRAME_STYLE,
)
from src.gui.view_contracts.job_summary_contract import (
    elapsed_since,
    estimate_job,
    format_job_line,
    format_running_eta,
)
from src.gui.view_contracts.running_jobs import computer_of


def _set_text(widget: Any, value: str) -> None:
    if str(widget.cget("text")) != value:
        widget.configure(text=value)


class _Row(ttk.Frame):
    """One running job. It keeps its widgets and only changes their text."""

    def __init__(
        self,
        master: tk.Misc,
        cancel: Callable[[str], None],
        format_elapsed: Callable[[datetime | None], str],
    ) -> None:
        super().__init__(master, style=SURFACE_FRAME_STYLE)
        self._job: Any = None
        self._estimate: Any = None
        self._format_elapsed = format_elapsed
        self.columnconfigure(0, weight=1)
        self.info_label = ttk.Label(self, style=STATUS_STRONG_LABEL_STYLE, wraplength=400)
        self.info_label.grid(row=0, column=0, sticky="ew")
        self.state_label = ttk.Label(self, style=STATUS_LABEL_STYLE, wraplength=400)
        self.state_label.grid(row=1, column=0, sticky="ew")
        self.cancel_button = ttk.Button(
            self,
            text="Cancel Job",
            style=SECONDARY_BUTTON_STYLE,
            command=lambda: cancel(str(self._job.job_id)),
            width=10,
        )
        self.cancel_button.grid(row=0, column=1, rowspan=2, padx=(8, 0))

    def show(self, job: Any, stats: Any, can_cancel: bool) -> None:
        self._job = job
        self._estimate = estimate_job(stats, job)
        _set_text(self.info_label, f"{computer_of(job)}: {format_job_line(job, self._estimate)}")
        self.cancel_button.state(["!disabled"] if can_cancel else ["disabled"])
        self.tick()

    def tick(self) -> None:
        status = getattr(self._job.status, "value", self._job.status)
        started = getattr(self._job, "started_at", None)
        parts = [f"Status: {str(status).title()}"]
        if started is not None:
            parts.append(self._format_elapsed(started))
        parts.append(format_running_eta(self._estimate, elapsed_since(started)))
        _set_text(self.state_label, " · ".join(part for part in parts if part))


class OtherRunningRows(ttk.Frame):
    def __init__(
        self,
        master: tk.Misc,
        *,
        cancel: Callable[[str], None],
        can_cancel: Callable[[Any], bool],
        format_elapsed: Callable[[datetime | None], str],
    ) -> None:
        super().__init__(master, style=SURFACE_FRAME_STYLE)
        self._cancel = cancel
        self._can_cancel = can_cancel
        self._format_elapsed = format_elapsed
        self._made: list[_Row] = []
        self.rows: list[_Row] = []

    def show(self, jobs: Sequence[Any], stats: Any) -> None:
        """Show exactly ``jobs``; rows are made once, then reused."""
        while len(self._made) < len(jobs):
            self._made.append(_Row(self, self._cancel, self._format_elapsed))
        for row, job in zip(self._made, jobs, strict=False):
            row.show(job, stats, self._can_cancel(job))
        for row in self._made[len(self.rows) : len(jobs)]:
            row.pack(fill="x", pady=(8, 0))
        for row in self._made[len(jobs) : len(self.rows)]:
            row.pack_forget()
        self.rows = self._made[: len(jobs)]
        if self.rows and not self.winfo_manager():
            self.pack(fill="x")
        elif not self.rows and self.winfo_manager():
            self.pack_forget()

    def tick(self) -> None:
        for row in self.rows:
            row.tick()


__all__ = ["OtherRunningRows"]
