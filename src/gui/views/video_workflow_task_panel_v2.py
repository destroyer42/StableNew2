"""The Make bar and Suggested-settings line for the Video Workflow tab (PR-VID-UX-360, VUX-2).

Presentation only.  The selector asks its owner whether a task may be selected and stays where it was
when the owner refuses; the summary line shows what was filled in for the operator and offers to change
or reset it; the pin tracker records which fields the operator edited so suggestions never overwrite
them.  None of these widgets reads a workflow record, builds a job or talks to a controller.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from functools import partial
from tkinter import ttk
from typing import Any

from src.gui import theme_v2 as theme
from src.gui.tooltip import attach_tooltip
from src.gui.widgets.responsive_wrap_v2 import bind_wraplength
from src.video.make_modes import MAKE_MODES, mode_for_task
from src.video.workflow_tasks import TASK_BATCH

SUMMARY_SEPARATOR = " · "


MAKE_BAR_STYLE = "MakeBar.Toolbutton"


def configure_make_bar_style(style: ttk.Style) -> None:
    """The segmented look of the Make bar, from the shared theme constants (the task bar's recipe, no new tokens)."""

    style.configure(
        MAKE_BAR_STYLE,
        background=theme.BACKGROUND_ELEVATED,
        foreground=theme.TEXT_PRIMARY,
        padding=(10, 4),
        borderwidth=1,
        relief="flat",
        focusthickness=2,
    )
    style.map(
        MAKE_BAR_STYLE,
        background=[("selected", theme.ACCENT_GOLD), ("active", theme.ASWF_MED_GREY)],
        foreground=[("disabled", theme.TEXT_DISABLED), ("selected", theme.BACKGROUND_DARK)],
    )


class WorkflowTaskSelector(ttk.Frame):
    """The Make bar (VIDEO-UX, VUX-2): one segmented row of the five Make options, with the chosen one's description.

    The options and words come from ``src.video.make_modes`` (the table the phone reads too).  "Several images" is a
    switch on the Source card, not an option (D2): the saved ``batch`` task is shown as Prompt-only motion, and
    choosing the option already shown changes nothing."""

    def __init__(self, master: tk.Misc, *, on_select: Callable[[str], bool], **kwargs: Any) -> None:
        super().__init__(master, style="Panel.TFrame", **kwargs)
        self._on_select = on_select
        self._current = MAKE_MODES[0].task_id
        self._descriptions = {mode.task_id: mode.description for mode in MAKE_MODES}
        self.task_var = tk.StringVar(master=self, value=self._current)
        self.description_var = tk.StringVar(master=self, value=self._descriptions[self._current])
        self.buttons: dict[str, ttk.Radiobutton] = {}
        self._tooltips: dict[str, Any] = {}
        configure_make_bar_style(ttk.Style(self))
        row = ttk.Frame(self, style="Panel.TFrame")
        row.grid(row=0, column=0, sticky="w")
        ttk.Label(row, text="Make", style="Dark.TLabel").pack(side="left", padx=(0, 8))
        for mode in MAKE_MODES:
            button = ttk.Radiobutton(
                row,
                text=mode.label,
                value=mode.task_id,
                variable=self.task_var,
                style=MAKE_BAR_STYLE,
                command=partial(self._on_click, mode.task_id),
            )
            button.pack(side="left", padx=(0, 2))
            self.buttons[mode.task_id] = button
            self._tooltips[mode.task_id] = attach_tooltip(button, mode.description)
        self.description_label = ttk.Label(
            self, textvariable=self.description_var, style="Muted.TLabel", justify="left"
        )
        self.description_label.grid(row=1, column=0, sticky="w", pady=(4, 0))
        bind_wraplength(self.description_label)

    @property
    def current(self) -> str:
        """The task id the owner is in (``batch`` included), not only the option shown."""

        return self._current

    def _shown(self, task_id: str) -> str:
        return mode_for_task(task_id).task_id

    def _show(self) -> None:
        shown = self._shown(self._current)
        self.task_var.set(shown)
        self.description_var.set(self._descriptions[shown])

    def _on_click(self, task_id: str) -> None:
        if task_id == self._shown(self._current):
            self._show()
            return
        if self._on_select(task_id):
            self._current = task_id
        self._show()

    def set_task(self, task_id: str) -> None:
        """Show ``task_id`` as selected without asking the owner (``batch`` shows as Prompt-only motion)."""

        if task_id in self.buttons or task_id == TASK_BATCH:
            self._current = task_id
            self._show()

    def set_availability(self, reasons: Mapping[str, str]) -> None:
        """Disable each option that has a reason (shown as its tooltip); enable the rest."""

        for task_id, button in self.buttons.items():
            reason = str(reasons.get(task_id) or "")
            button.configure(state="disabled" if reason else "normal")
            tooltip = self._tooltips.get(task_id)
            text = reason or self._descriptions[task_id]
            if tooltip is not None and hasattr(tooltip, "text"):
                tooltip.text = text


class SuggestedSettingsLine(ttk.Frame):
    """One line saying what was set up for the operator, with Change and Reset to suggested."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        on_change: Callable[[], None],
        on_reset: Callable[[], None],
        title: str = "Settings",
        change_label: str = "Change",
        hide_label: str = "Hide",
        show_summary: bool = True,
        **kwargs: Any,
    ) -> None:
        super().__init__(master, style="Panel.TFrame", **kwargs)
        self._change_label = change_label
        self._hide_label = hide_label
        self.columnconfigure(1, weight=1)
        self.summary_var = tk.StringVar(master=self, value="")
        self.notes_var = tk.StringVar(master=self, value="")
        self.title_label = ttk.Label(self, text=title, style="Dark.TLabel")
        self.title_label.grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.summary_label = ttk.Label(
            self, textvariable=self.summary_var, style="Dark.TLabel", justify="left"
        )
        self.summary_label.grid(row=0, column=1, sticky="ew")
        bind_wraplength(self.summary_label)
        if not title:
            self.title_label.grid_remove()
        if not show_summary:
            self.summary_label.grid_remove()
        self.change_button = ttk.Button(
            self, text=change_label, style="Dark.TButton", command=on_change
        )
        self.change_button.grid(row=0, column=2, sticky="e", padx=(8, 0))
        self.reset_button = ttk.Button(
            self, text="Reset to suggested", style="Dark.TButton", command=on_reset
        )
        self.reset_button.grid(row=0, column=3, sticky="e", padx=(6, 0))
        self.notes_label = ttk.Label(
            self, textvariable=self.notes_var, style="Muted.TLabel", justify="left"
        )
        self.notes_label.grid(row=1, column=0, columnspan=4, sticky="ew", pady=(2, 0))
        bind_wraplength(self.notes_label)
        self.notes_label.grid_remove()

    def set_summary(self, parts: Sequence[str]) -> None:
        self.summary_var.set(SUMMARY_SEPARATOR.join(str(part) for part in parts if part))

    def set_notes(self, notes: Sequence[str]) -> None:
        text = "\n".join(str(note) for note in notes if note)
        self.notes_var.set(text)
        if text:
            self.notes_label.grid()
        else:
            self.notes_label.grid_remove()

    def set_editing(self, editing: bool) -> None:
        self.change_button.configure(text=self._hide_label if editing else self._change_label)


class PinTracker:
    """Which form fields the operator edited.  A write made inside ``applying()`` is the form's own."""

    def __init__(self) -> None:
        self.pinned: set[str] = set()
        self._applying = 0

    @property
    def is_applying(self) -> bool:
        return self._applying > 0

    def watch(self, field: str, variable: tk.Variable) -> None:
        variable.trace_add("write", lambda *_args: self.pin(field))

    def pin(self, field: str) -> None:
        if not self._applying:
            self.pinned.add(field)

    @contextmanager
    def applying(self) -> Iterator[None]:
        self._applying += 1
        try:
            yield
        finally:
            self._applying -= 1

    def pin_all(self, fields: Iterable[str]) -> None:
        self.pinned.update(fields)

    def clear(self) -> None:
        self.pinned.clear()


__all__ = [
    "MAKE_BAR_STYLE",
    "PinTracker",
    "SuggestedSettingsLine",
    "WorkflowTaskSelector",
    "configure_make_bar_style",
]
