"""Tk rendering of the Video Workflow "Try variants" card (PR-VID-194; moved to Create by VIDEO-UX VUX-8).

Presentation only: the state machine lives in ``VideoExperimentSession``.  Previewing and queueing
variants hash files, prepare the source image and build NJRs, so they run on a worker owned by the
existing ``ThreadRegistry``; every widget read happens before the worker starts and every widget
update is marshalled back to the Tk thread through ``TkUiDispatcher``.  "Vary" lists Nothing and the
selected workflow's declared operator controls by their plain names; a number control gets an entry and a text control a
small text box, both rendered from the declaration.  This module builds no payload, calls no
backend and branches on no workflow or model.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from functools import partial
from tkinter import ttk
from typing import Any

from src.gui.help_tooltip import attach_help
from src.gui.theme_v2 import style_text_widget
from src.gui.ui_dispatcher import tk_dispatcher_for
from src.gui.view_contracts.background_work import pooled_spawn
from src.gui.view_contracts.video_control_copy import control_name, to_engine, to_shown
from src.gui.view_contracts.video_experiment_contract import (
    BackgroundWorkRunner,
    PreviewWork,
    QueueWork,
    VideoExperimentSession,
    WorkOutcome,
    helper_controls,
)
from src.gui.views.video_workflow_helper_values_v2 import build_helper_value
from src.video import experiment_helper_variants as helper_variants

VARY_NOTHING = "Nothing"
NO_CONTROLS_TEXT = (
    "This engine has no setting that can be varied. Variants of the seed, engine, length or movement are not "
    "available yet."
)


class WorkflowExperimentPanel(ttk.Frame):
    """Vary one declared control.  On the Create form the one Queue and Preview plan act (``show_actions=False``)."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        session: VideoExperimentSession,
        read_form: Callable[[], tuple[str, dict[str, Any]]],
        on_queued: Callable[[list[str]], None] | None = None,
        on_review: Callable[[str], None] | None = None,
        on_change: Callable[[], None] | None = None,
        runner: BackgroundWorkRunner | None = None,
        show_actions: bool = True,
        read_helpers: Callable[[], Any] | None = None,
    ) -> None:
        super().__init__(master, style="Panel.TFrame")
        self._runner = runner
        self._closed = False
        self.bind("<Destroy>", self._on_destroy, add="+")
        self._session = session
        self._form_reader = read_form
        self._read_helpers: Callable[[], Any] = read_helpers or (lambda: None)
        self._on_queued = on_queued
        self._on_review = on_review
        self._on_change = on_change
        self._review_job_id = ""
        self._candidate_widgets: list[Any] = []
        self._label_to_name: dict[str, str] = {}
        self.enabled_var = tk.BooleanVar(value=False)
        self.variable_var = tk.StringVar(value=VARY_NOTHING)
        self.baseline_var = tk.StringVar(value="")
        self.message_var = tk.StringVar(value="")
        self.note_var = tk.StringVar(value="")
        self._unused = ""
        self.columnconfigure(1, weight=1)

        ttk.Label(self, text="Vary", style="Dark.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 8)
        )
        self.variable_combo = ttk.Combobox(
            self,
            textvariable=self.variable_var,
            values=[VARY_NOTHING],
            state="readonly",
            style="Dark.TCombobox",
            width=26,
        )
        self.variable_combo.grid(row=0, column=1, sticky="w")
        attach_help(self.variable_combo, "video.vary")
        self.variable_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_variable())
        self.note_label = ttk.Label(
            self, textvariable=self.note_var, style="Muted.TLabel", wraplength=520, justify="left"
        )
        self.note_label.grid(row=1, column=0, columnspan=3, sticky="w", pady=(4, 0))
        self.note_label.grid_remove()

        self.detail = ttk.Frame(self, style="Panel.TFrame")
        self.detail.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(6, 0))
        self.detail.columnconfigure(1, weight=1)
        self.baseline_label = ttk.Label(self.detail, text="Baseline (A)", style="Dark.TLabel")
        self.baseline_label.grid(row=0, column=0, sticky="w", padx=(0, 8))
        ttk.Label(
            self.detail, textvariable=self.baseline_var, style="Muted.TLabel", wraplength=520
        ).grid(row=0, column=1, sticky="w")

        self.candidates_frame = ttk.Frame(self.detail, style="Panel.TFrame")
        self.candidates_frame.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        self.candidates_frame.columnconfigure(1, weight=1)
        self.add_button = ttk.Button(
            self.detail, text="Add value", style="Dark.TButton", command=self._on_add
        )
        self.add_button.grid(row=2, column=1, sticky="w", pady=(4, 0))
        self.limit_var = tk.StringVar(value="")
        ttk.Label(self.detail, textvariable=self.limit_var, style="Muted.TLabel").grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(4, 0)
        )

        actions = ttk.Frame(self.detail, style="Panel.TFrame")
        if show_actions:
            actions.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        self.preview_button = ttk.Button(
            actions, text="Preview plan", style="Dark.TButton", command=self.preview
        )
        self.preview_button.pack(side="left")
        self.queue_button = ttk.Button(
            actions, text="Queue", style="Primary.TButton", command=self.queue
        )
        self.queue_button.pack(side="left", padx=(8, 0))
        self.cancel_button = ttk.Button(
            actions, text="Cancel preview", style="Dark.TButton", command=self._on_cancel
        )
        self.cancel_button.pack(side="left", padx=(8, 0))

        self.preview_text = tk.Text(self.detail, height=10, wrap="word", state="disabled")
        style_text_widget(self.preview_text, elevated=True)
        self.preview_text.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        ttk.Label(
            self.detail, textvariable=self.message_var, style="Muted.TLabel", wraplength=520
        ).grid(row=6, column=0, columnspan=2, sticky="w", pady=(4, 0))
        self.review_button = ttk.Button(
            self, text="Compare results…", style="Dark.TButton", command=self._on_review_clicked
        )
        self.review_button.grid(row=3, column=0, columnspan=3, sticky="w", pady=(6, 0))
        self.refresh()

    def _read_form(self) -> tuple[str, dict[str, Any]]:
        """The form; for a helper variable also which row each helper is in (VARY-HELPERS)."""

        source, form = self._form_reader()
        helpers = self._read_helpers()
        if self._session.helper_variable and helpers is not None:
            form = {**form, helper_variants.HELPER_ROWS_KEY: helpers.rows()}
        return source, form

    # ------------------------------------------------------------------ session binding

    def apply_controls(self, controls: list[dict[str, Any]] | None) -> None:
        """Offer exactly the workflow's declared controls; say so when there are none."""

        helpers = self._read_helpers()
        offered = helper_controls(helpers.projection if helpers is not None else None)
        self._session.apply_controls([*(controls or []), *offered] or None)
        self._label_to_name = {label: name for name, label in self._session.variable_choices}
        self.variable_combo["values"] = [VARY_NOTHING, *self._label_to_name]
        self._sync_choice()
        self._rebuild_candidates()
        self.refresh()

    def refresh(self) -> None:
        """Re-render status, preview and button states (does not touch candidate entries)."""

        session = self._session
        show = session.enabled and session.available
        self.enabled_var.set(session.enabled)
        self._render_note()
        self.variable_combo.configure(state="readonly" if session.available else "disabled")
        if show:
            self.detail.grid()
        else:
            self.detail.grid_remove()
        busy = session.busy is not None
        self.message_var.set(session.status_text)
        self.baseline_var.set(self._baseline_text() if show else "")
        self.add_button.configure(
            state="normal" if len(session.candidates) < session.value_limits[1] else "disabled"
        )
        self.baseline_label.configure(
            text="On the form" if session.helper_variable else "Baseline (A)"
        )
        self.limit_var.set(
            "2 to 4 values, one clip each, all with one seed, queued together."
            if session.helper_variable
            else "Up to 3 values beside the baseline, all with one seed, queued together."
        )
        self.preview_button.configure(state="disabled" if busy else "normal")
        actionable = session.preview_valid and not busy
        self.queue_button.configure(state="normal" if actionable else "disabled")
        self.cancel_button.configure(state="normal" if actionable else "disabled")
        self._render_preview()
        if self._on_change is not None:
            self._on_change()

    def set_unused(self, reason: str) -> None:
        """Why the one Queue ignores Vary right now (Several images); empty when it applies."""

        if reason != self._unused:
            self._unused = reason
            self._render_note()

    def _render_note(self) -> None:
        note = self._unused or ("" if self._session.available else NO_CONTROLS_TEXT)
        self.note_var.set(note)
        if note:
            self.note_label.grid()
        else:
            self.note_label.grid_remove()

    def _sync_choice(self) -> None:
        control = self._session.variable_control
        self.variable_var.set(
            control_name(control) if control and self._session.enabled else VARY_NOTHING
        )

    @property
    def varying(self) -> str:
        """The plain name of the control being varied, or an empty string."""

        control = self._session.variable_control
        return control_name(control) if control and self._session.enabled else ""

    def variant_count(self) -> int:
        """How many clips Queue would make: the baseline (not for helpers) and each value typed."""

        baseline = 0 if self._session.helper_variable else 1
        return baseline + sum(1 for value in self._session.candidates if value.strip())

    def invalidate_if_changed(self) -> None:
        if not (self._session.preview_valid or self.enabled_var.get()):
            return  # nothing previewed and comparing is off: no form read needed
        source, form = self._read_form()
        if self._helper_rows() != self._built_rows:
            self._rebuild_candidates()  # a strength value names the form's helper and its halves
        if self._session.invalidate_if_changed(source, form):
            self.refresh()
        elif self.enabled_var.get() and self._session.available:
            self.baseline_var.set(self._baseline_text())

    # ------------------------------------------------------------------ rendering

    def _baseline_text(self) -> str:
        _source, form = self._read_form()
        control = self._session.variable_control
        text = self._session.baseline_text(form)
        return to_shown(control["name"], text) if control and not text.startswith("(") else text

    def _render_preview(self) -> None:
        view = self._session.preview
        lines: list[str] = []
        if view is not None:
            lines.append(f"Experiment {view.experiment_id}   common seed {view.common_seed}")
            lines.append(view.statement)
            lines.append("")
            lines.extend(f"{label}:  {value}" for label, value in view.arms)
            lines.append("")
            if view.differences:
                lines.append("What changes:")
                lines.extend(f"  {text}" for text in view.differences)
                lines.append("Warnings (Queue accepts them for these jobs):")
                lines.extend(f"  {text}" for text in view.warnings)
                lines.append("")
            lines.append("Fixed across every job:")
            lines.extend(f"  {label}: {value}" for label, value in view.fixed)
        self.preview_text.configure(state="normal")
        self.preview_text.delete("1.0", "end")
        self.preview_text.insert("1.0", "\n".join(lines))
        self.preview_text.configure(state="disabled")

    def _helper_rows(self) -> list[Any] | None:
        """The helpers a strength value is about, or ``None`` when no strength is varied."""

        helpers = self._read_helpers()
        name = self._session.variable_name
        if helpers is None or not (
            self._session.helper_variable and helper_variants.is_strength(name)
        ):
            return None
        return [row and row["helper"] for row in helpers.rows()]

    def _rebuild_candidates(self) -> None:
        for child in self.candidates_frame.winfo_children():
            child.destroy()
        self._candidate_widgets = []
        self._built_rows = self._helper_rows()
        control = self._session.variable_control
        if control is None:
            return
        for index, value in enumerate(self._session.candidates):
            text = to_shown(control["name"], value)
            first = "A" if self._session.helper_variable else "B"
            ttk.Label(
                self.candidates_frame, text=f"Value {chr(ord(first) + index)}", style="Dark.TLabel"
            ).grid(row=index, column=0, sticky="nw", padx=(0, 8), pady=(0, 4))
            widget: Any
            if self._session.helper_variable:
                helpers = self._read_helpers()
                widget = build_helper_value(
                    self.candidates_frame,
                    control,
                    text,
                    projection=helpers.projection,
                    rows=helpers.rows(),
                    on_change=partial(self._on_candidate, index),
                )
            elif control["kind"] == "text":
                widget = tk.Text(self.candidates_frame, height=2, wrap="word")
                style_text_widget(widget, elevated=True)
                widget.insert("1.0", text)
                widget.bind(
                    "<KeyRelease>",
                    lambda _e, i=index, w=widget: self._on_candidate(i, w.get("1.0", "end")),
                    add="+",
                )
            elif control["kind"] == "choice":
                widget = ttk.Combobox(
                    self.candidates_frame,
                    values=list(control["choices"]),
                    state="readonly",
                    style="Dark.TCombobox",
                    width=14,
                )
                widget.set(text)
                widget.bind(
                    "<<ComboboxSelected>>",
                    lambda _e, i=index, w=widget: self._on_candidate(i, w.get()),
                )
            else:
                variable = tk.StringVar(value=text)
                variable.trace_add(
                    "write", lambda *_a, i=index, v=variable: self._on_candidate(i, v.get())
                )
                widget = ttk.Entry(
                    self.candidates_frame, textvariable=variable, style="Dark.TEntry", width=14
                )
                widget._experiment_var = variable  # keep the variable alive with the widget
            widget.grid(row=index, column=1, sticky="ew", pady=(0, 4))
            ttk.Button(
                self.candidates_frame,
                text="Remove",
                style="Dark.TButton",
                command=lambda i=index: self._on_remove(i),
            ).grid(row=index, column=2, padx=(6, 0), pady=(0, 4))
            self._candidate_widgets.append(widget)

    # ------------------------------------------------------------------ handlers

    def _on_variable(self) -> None:
        name = self._label_to_name.get(self.variable_var.get(), "")
        self._session.set_enabled(bool(name))
        self._session.select_variable(name)
        self._sync_choice()
        self._rebuild_candidates()
        self.refresh()

    def choose(self, label: str) -> None:
        """Pick ``label`` in Vary ("Nothing" or a control's plain name), as the operator would."""

        self.variable_var.set(label)
        self._on_variable()

    def _on_add(self) -> None:
        if self._session.add_candidate():
            self._rebuild_candidates()
        self.refresh()

    def _on_remove(self, index: int) -> None:
        if self._session.remove_candidate(index):
            self._rebuild_candidates()
        self.refresh()

    def _on_candidate(self, index: int, text: str) -> None:
        control = self._session.variable_control
        if control is not None:
            self._session.set_candidate(index, to_engine(control["name"], text))
        self.refresh()

    # ------------------------------------------------------------------ off-thread work

    def _work_runner(self) -> BackgroundWorkRunner:
        if self._runner is None:
            dispatcher = tk_dispatcher_for(self)
            self._runner = BackgroundWorkRunner(
                spawn=pooled_spawn(
                    "Hash, prepare and build a Video Workflow experiment without blocking Tk"
                ),
                dispatch=dispatcher.invoke,
            )
        return self._runner

    def _deliver(self, finish: Callable[[], None]) -> None:
        """Run ``finish`` on the Tk thread unless the panel was torn down meanwhile."""

        if self._closed:
            return
        try:
            if not self.winfo_exists():
                return
            finish()
        except tk.TclError:
            pass  # the widget tree is going away; there is nothing left to update

    def _on_destroy(self, event: Any = None) -> None:
        if event is None or event.widget is self:
            self._closed = True

    def _current_form(self) -> tuple[str, dict[str, Any]]:
        try:
            return self._read_form()
        except Exception:
            return "", {}  # cannot match the snapshot, so the result is treated as stale

    def preview(self) -> None:
        source, form = self._read_form()  # Tk reads happen here, before the worker starts
        work = self._session.begin_preview(source, form)
        self.refresh()
        if work is None:
            return
        self._work_runner().start(
            f"VideoExperiment-Preview-{id(self)}",
            lambda: self._session.run_preview(work),
            lambda outcome: self._deliver(lambda: self._finish_preview(work, outcome)),
        )

    def _finish_preview(self, work: PreviewWork, outcome: WorkOutcome) -> None:
        source, form = self._current_form()
        self._session.finish_preview(work, outcome, source, form)
        self.refresh()

    def _on_cancel(self) -> None:
        self._session.cancel_preview()
        self.refresh()

    def queue(self) -> None:
        source, form = self._read_form()
        work = self._session.begin_queue(source, form)
        self.refresh()
        if work is None:
            return
        self._work_runner().start(
            f"VideoExperiment-Queue-{id(self)}",
            lambda: self._session.run_queue(work),
            lambda outcome: self._deliver(lambda: self._finish_queue(work, outcome)),
        )

    def _finish_queue(self, work: QueueWork, outcome: WorkOutcome) -> None:
        job_ids = self._session.finish_queue(work, outcome)
        self.refresh()
        if job_ids:
            self._review_job_id = job_ids[0]  # any admitted arm reopens the whole experiment
        if job_ids and self._on_queued is not None:
            self._on_queued(job_ids)

    # ------------------------------------------------------------------ review

    @property
    def review_job_id(self) -> str:
        return self._review_job_id

    def _on_review_clicked(self) -> None:
        """Open the review window for the last queued experiment (or empty, to enter a job id)."""

        if self._on_review is not None:
            self._on_review(self._review_job_id)


__all__ = ["NO_CONTROLS_TEXT", "VARY_NOTHING", "WorkflowExperimentPanel"]
