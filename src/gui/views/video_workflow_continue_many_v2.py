"""Continue several clips at once (PC-CATCH-UP-1): the choices for all of them, one plan, then Queue.

A recipe fills the boxes, as on the phone; each clip's engine is checked when the plan is made.

Presentation only. ``src.controller.continue_clips`` reads the clips and queues them on a worker owned by the
``ThreadRegistry``; results return to the Tk thread and are dropped when a newer check replaced them or the window is
gone. Queue is offered only for the plan on screen: changing a choice asks for a new check.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Mapping, Sequence
from tkinter import ttk
from types import SimpleNamespace
from typing import Any

from src.app.clip_recipe_library import library_of
from src.controller.continue_clips import (
    ContinuationPlan,
    ManyChoices,
    ManyResult,
    NotContinued,
    plan_continuations,
    queue_continuations,
)
from src.gui import theme_v2 as theme_mod
from src.gui.help_tooltip import attach_help
from src.gui.ui_dispatcher import tk_dispatcher_for
from src.gui.view_contracts.background_work import pooled_spawn
from src.gui.view_contracts.video_experiment_contract import BackgroundWorkRunner, WorkOutcome
from src.gui.views.video_workflow_helper_loras_v2 import HelperLorasPanel
from src.video.clip_recipe_apply import ApplyContext, FormFacts
from src.video.clip_recipe_apply import plan as plan_recipe
from src.video.handoff_frame import PICK_LAST, PICK_SHARPEST
from src.video.motion_intent import MOTION_PHRASE_MAX
from src.video.wan_helper_loras import helper_lora_projection
from src.video.workflow_tasks import TASK_CONTINUE

OWN = "Each clip's own"
LENGTHS = {OWN: None, "2 s": 2.0, "3 s": 3.0, "5 s": 5.0}
STARTS = {"Sharpest near end": PICK_SHARPEST, "Last frame": PICK_LAST}
_WORDS_MAX = 2000
NO_RECIPE = "No recipe"
NO_HELPER_LORAS = "None"
CHOSEN_HELPERS = "These, for all of them:"


def _jobs(count: int) -> str:
    return f"{count} job" if count == 1 else f"{count} jobs"


def _refused_lines(refused: Sequence[NotContinued]) -> list[str]:
    return [f"  {item.job_id[:8]}: {item.reason}" for item in refused]


def plan_text(plan: ContinuationPlan) -> str:
    lines = [f"Queues {_jobs(len(plan.ready))}, each with a new seed."]
    lines += [f"  {item.clip.job_id[:8]}: {item.line}" for item in plan.ready]
    if plan.refused:
        lines += ["", f"Cannot be continued ({len(plan.refused)}):", *_refused_lines(plan.refused)]
    return "\n".join(lines)


class ContinueManyDialog(tk.Toplevel):
    """``service`` gives the Storyboard service; ``on_queued`` hears what was queued."""

    def __init__(
        self,
        master: tk.Misc,
        job_ids: Sequence[str],
        *,
        service: Callable[[], Any],
        on_queued: Callable[[ManyResult], None],
        runner: BackgroundWorkRunner | None = None,
        recipes: Sequence[Any] = (),
        records: Mapping[str, Mapping[str, Any]] | None = None,
        submit: Callable[[str, dict[str, Any]], str] | None = None,
    ) -> None:
        super().__init__(master)
        self._recipes = {str(recipe.name): recipe for recipe in recipes}
        self._records = dict(records or {})
        self._submit = submit
        #: An installed engine that takes helper LoRAs, to offer them with ("" when none does).
        self._helper_engine = next(
            (
                key
                for key, record in self._records.items()
                if helper_lora_projection(SimpleNamespace(**record))
            ),
            "",
        )
        self._lengths = dict(LENGTHS)
        self._job_ids = tuple(job_ids)
        self._service = service
        self._on_queued = on_queued
        self._runner = runner
        self._token = 0
        self._queueing = False
        self.plan: ContinuationPlan | None = None
        self.title(f"Continue {len(self._job_ids)} clips")
        self.transient(master.winfo_toplevel())
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        body = ttk.Frame(self, style=theme_mod.SURFACE_FRAME_STYLE, padding=theme_mod.PADDING_MD)
        body.grid(row=0, column=0, sticky="nsew")
        body.columnconfigure(1, weight=1)

        self.motion_var = tk.StringVar(self)
        self.prompt_var = tk.StringVar(self)
        self.negative_var = tk.StringVar(self)
        self.start_var = tk.StringVar(self, value=next(iter(STARTS)))
        self.length_var = tk.StringVar(self, value=OWN)
        ttk.Label(
            body,
            text="An empty box keeps each clip's own words. What you type is used for all of them.",
            style=theme_mod.MUTED_LABEL_STYLE,
        ).grid(row=0, column=0, columnspan=2, sticky="w")
        rows: tuple[tuple[str, tk.StringVar, tuple[str, ...]], ...] = (
            ("What happens next", self.motion_var, ()),
            ("Scene prompt", self.prompt_var, ()),
            ("Negative prompt", self.negative_var, ()),
            ("Start from", self.start_var, tuple(STARTS)),
            ("Length to add", self.length_var, tuple(LENGTHS)),
        )
        self.inputs: list[ttk.Entry] = []
        for row, (label, variable, values) in enumerate(rows, 1):
            ttk.Label(body, text=label, style=theme_mod.MUTED_LABEL_STYLE).grid(
                row=row, column=0, sticky="w", padx=(0, 8), pady=2
            )
            box: ttk.Entry = (
                ttk.Combobox(body, textvariable=variable, values=values, state="readonly")
                if values
                else ttk.Entry(body, textvariable=variable, width=60)
            )
            box.grid(row=row, column=1, sticky="ew", pady=2)
            if variable is self.start_var:
                attach_help(box, "video.continue.start_from")
            self.inputs.append(box)
            variable.trace_add("write", self._on_changed)

        self.recipe_var = tk.StringVar(self, value=NO_RECIPE)
        self.helpers_var = tk.StringVar(self, value=OWN)
        self.recipe_note_var = tk.StringVar(self, value="")
        self.helper_panel: HelperLorasPanel | None = None
        extra = ttk.Frame(body, style=theme_mod.SURFACE_FRAME_STYLE)
        extra.grid(row=6, column=0, columnspan=2, sticky="ew")
        extra.columnconfigure(1, weight=1)
        if self._recipes:
            ttk.Label(extra, text="Recipe", style=theme_mod.MUTED_LABEL_STYLE).grid(
                row=0, column=0, sticky="w", padx=(0, 8), pady=2
            )
            self.recipe_box = ttk.Combobox(
                extra,
                textvariable=self.recipe_var,
                values=(NO_RECIPE, *self._recipes),
                state="readonly",
            )
            self.recipe_box.grid(row=0, column=1, sticky="ew", pady=2)
            self.recipe_box.bind("<<ComboboxSelected>>", lambda _e: self.choose_recipe())
            ttk.Label(
                extra,
                textvariable=self.recipe_note_var,
                style=theme_mod.MUTED_LABEL_STYLE,
                wraplength=560,
                justify="left",
            ).grid(row=1, column=0, columnspan=2, sticky="w")
        if self._helper_engine:
            ttk.Label(extra, text="Helper LoRAs", style=theme_mod.MUTED_LABEL_STYLE).grid(
                row=2, column=0, sticky="w", padx=(0, 8), pady=2
            )
            ttk.Combobox(
                extra,
                textvariable=self.helpers_var,
                values=(OWN, NO_HELPER_LORAS, CHOSEN_HELPERS),
                state="readonly",
            ).grid(row=2, column=1, sticky="ew", pady=2)
            self.helper_panel = HelperLorasPanel(extra, on_change=self._on_changed)
            self.helper_panel.apply(self._records[self._helper_engine])
            self.helper_panel.grid(row=3, column=0, columnspan=2, sticky="w")
            self.helper_panel.grid_remove()
            self.helpers_var.trace_add("write", self._on_helpers)

        self.plan_view = tk.Text(body, height=12, width=80, wrap="word", state="disabled")
        theme_mod.style_text_widget(self.plan_view)
        self.plan_view.grid(row=7, column=0, columnspan=2, sticky="nsew", pady=8)
        body.rowconfigure(7, weight=1)
        buttons = ttk.Frame(body, style=theme_mod.SURFACE_FRAME_STYLE)
        buttons.grid(row=8, column=0, columnspan=2, sticky="e")
        self.check_button = ttk.Button(buttons, text="Check", command=self.check)
        self.queue_button = ttk.Button(buttons, text="Queue", command=self.queue, state="disabled")
        self.close_button = ttk.Button(buttons, text="Close", command=self.destroy)
        for button in (self.check_button, self.queue_button, self.close_button):
            button.pack(side="left", padx=(6, 0))
            button.bind("<Return>", self._on_button_return)
        self.bind("<Return>", lambda _e: self.check())
        self.bind("<Escape>", lambda _e: self.destroy())
        self.inputs[0].focus_set()
        self.check()

    @staticmethod
    def _on_button_return(event: tk.Event[Any]) -> str:
        event.widget.invoke()
        return "break"  # the window's own Return is Check

    def _work_runner(self) -> BackgroundWorkRunner:
        if self._runner is None:
            dispatcher = tk_dispatcher_for(self)
            self._runner = BackgroundWorkRunner(
                spawn=pooled_spawn("Read or queue clip continuations without blocking Tk"),
                dispatch=dispatcher.invoke,
            )
        return self._runner

    def _alive(self) -> bool:
        try:
            return bool(self.winfo_exists())
        except tk.TclError:
            return False  # the application is going away

    def _show(self, text: str) -> None:
        self.plan_view.configure(state="normal")
        self.plan_view.delete("1.0", "end")
        self.plan_view.insert("1.0", text)
        self.plan_view.configure(state="disabled")

    def _on_changed(self, *_args: Any) -> None:
        if self._queueing:
            return
        self._token += 1  # a check still running is about other choices
        self.plan = None
        self.queue_button.configure(state="disabled")
        self._show("Choose Check to see what would be queued.")

    def _on_helpers(self, *_args: Any) -> None:
        assert self.helper_panel is not None
        if self.helpers_var.get() == CHOSEN_HELPERS:
            self.helper_panel.grid()
        else:
            self.helper_panel.grid_remove()
        self._on_changed()

    def _chosen_helpers(self) -> tuple[Mapping[str, Any], ...] | None:
        choice = self.helpers_var.get()
        if choice == NO_HELPER_LORAS:
            return ()
        if choice != CHOSEN_HELPERS or self.helper_panel is None:
            return None
        return tuple(self.helper_panel.value() or ())

    def choose_recipe(self) -> None:
        """Put every box back to its start, then fill in what the chosen recipe holds; say what is not used."""

        self.motion_var.set("")
        self.prompt_var.set("")
        self.negative_var.set("")
        self.start_var.set(next(iter(STARTS)))
        self.length_var.set(OWN)
        self.helpers_var.set(OWN)
        self.recipe_note_var.set("")
        recipe = self._recipes.get(self.recipe_var.get())
        if recipe is None:
            return
        applying = plan_recipe(
            recipe,
            FormFacts(mode=TASK_CONTINUE, engine_id=self._helper_engine),
            ApplyContext(records=self._records),
        )
        unused = [f"{item.label.lower()} ({item.reason})" for item in applying.skipped]
        words = {
            "motion": self.motion_var,
            "prompt": self.prompt_var,
            "negative": self.negative_var,
        }
        for write in applying.sets:
            if write.key in words:
                words[write.key].set(str(write.value))
            elif write.key == "frame":
                for label, pick in STARTS.items():
                    if pick == write.value:
                        self.start_var.set(label)
            elif write.key == "length":
                seconds = float(write.detail["seconds"])
                label = f"{seconds:g} s"
                self._lengths[label] = seconds
                self.inputs[-1]["values"] = tuple(self._lengths)
                self.length_var.set(label)
            elif write.key == "helpers" and self.helper_panel is not None:
                self.helpers_var.set(CHOSEN_HELPERS)
                self.helper_panel.restore(list(write.value))
            else:  # as on the phone's Continue sheet
                unused.append(f"{write.label.lower()} (not used here)")
        if unused:
            self.recipe_note_var.set("Not used from this recipe: " + "; ".join(unused) + ".")

    def _problem(self) -> str:
        for name, variable, limit in (
            ("What happens next", self.motion_var, MOTION_PHRASE_MAX),
            ("Scene prompt", self.prompt_var, _WORDS_MAX),
            ("Negative prompt", self.negative_var, _WORDS_MAX),
        ):
            size = len(" ".join(variable.get().split()))
            if size > limit:
                return f"{name} is {size} characters; the limit is {limit}. Shorten it."
        return ""

    def check(self) -> None:
        """Read the clips and show the plan; nothing is queued."""

        if self._queueing:
            return
        self._token += 1
        token = self._token
        self.plan = None
        self.queue_button.configure(state="disabled")
        if problem := self._problem():
            self._show(problem)
            return
        choices = ManyChoices(
            motion=self.motion_var.get(),
            prompt=self.prompt_var.get(),
            negative=self.negative_var.get(),
            pick=STARTS[self.start_var.get()],
            seconds=self._lengths[self.length_var.get()],
            helpers=self._chosen_helpers(),
        )
        self._show(f"Reading {len(self._job_ids)} clips...")

        def finish(outcome: WorkOutcome) -> None:
            if token != self._token or not self._alive():
                return
            if outcome.error or not isinstance(outcome.value, ContinuationPlan):
                self._show(f"The clips could not be read: {outcome.error or 'no answer'}")
                return
            self.plan = outcome.value
            self._show(plan_text(outcome.value))
            self.queue_button.configure(state="normal" if outcome.value.ready else "disabled")

        self._work_runner().start(
            "video-continue-many-plan",
            lambda: WorkOutcome(value=plan_continuations(self._service(), self._job_ids, choices)),
            finish,
        )

    def queue(self) -> None:
        """Queue the plan on screen, once."""

        plan = self.plan
        if plan is None or not plan.ready or self._queueing:
            return
        self._queueing = True
        self.queue_button.configure(state="disabled")
        self.check_button.configure(state="disabled")
        self._show(f"Queueing {_jobs(len(plan.ready))}...")

        def finish(outcome: WorkOutcome) -> None:
            result = outcome.value if isinstance(outcome.value, ManyResult) else None
            if result is not None:
                self._on_queued(result)  # also when the window was closed meanwhile
            if not self._alive():
                return
            if result is None:
                self._show(f"Not queued: {outcome.error or 'nothing was queued'}")
            elif not result.refused:
                self.destroy()
            else:
                lines = [f"Queued {_jobs(len(result.job_ids))}.", "", "Not queued:"]
                self._show("\n".join([*lines, *_refused_lines(result.refused)]))

        self._work_runner().start(
            "video-continue-many-queue",
            lambda: WorkOutcome(value=queue_continuations(self._service(), plan, self._submit)),
            finish,
        )


def open_continue_many(tab: Any, job_ids: Sequence[str]) -> ContinueManyDialog:
    """The window over the Video Workflow tab's own Storyboard service; what was queued goes to its status line."""

    def queued(result: ManyResult) -> None:
        left = f" {len(result.refused)} not queued." if result.refused else ""
        tab.status_var.set(f"Continued clips: {_jobs(len(result.job_ids))} queued.{left}")

    def submit(source: str, form: dict[str, Any]) -> str:
        controller = tab.app_controller.get_video_workflow_controller()
        return str(controller.submit_video_workflow_job(source_image_path=source, form_data=form))

    library = library_of(tab.app_controller)
    host = getattr(tab, "recipe_host", None)
    recipes = (
        []
        if library is None or host is None
        else [item for item in library.list_latest() if host.is_visible(item)]
    )
    return ContinueManyDialog(
        tab,
        job_ids,
        recipes=recipes,
        records=getattr(tab, "_workflow_map", {}),
        submit=submit,
        service=lambda: tab.app_controller.get_video_workflow_controller().storyboards,
        on_queued=queued,
    )


__all__ = ["ContinueManyDialog", "open_continue_many", "plan_text"]
