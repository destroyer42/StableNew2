"""EYE-REPAIR-PASS: Review's "Repair eyes" dialog: the strength, the two texts, and Queue.

The job is made and admitted on the worker runner, by the same code as the phone's (``eye_repair_job``) and Review's
own admission. A picture that cannot be repaired says why, and nothing is queued.
"""

from __future__ import annotations

import tkinter as tk
from copy import deepcopy
from pathlib import Path
from tkinter import ttk
from typing import Any

from src.controller.eye_repair_job import prepare_eye_repair
from src.gui.help_tooltip import attach_help
from src.gui.theme_v2 import apply_toplevel_theme, style_text_widget
from src.gui.ui_dispatcher import tk_dispatcher_for
from src.gui.view_contracts.background_work import BackgroundWorkRunner, WorkOutcome, pooled_spawn
from src.pipeline import eye_repair

_INTRO = (
    "Redraws only the eyes of the picture shown, with its own checkpoint. SDXL pictures only, on ComfyUI. "
    "The original stays as it is; the result is a new picture. A strong repair can change the eye colour."
)


class EyeRepairDialog(tk.Toplevel):
    def __init__(
        self,
        master: tk.Misc,
        *,
        source_path: Path,
        controller: Any,
        runner: BackgroundWorkRunner | None = None,
    ) -> None:
        super().__init__(master)
        apply_toplevel_theme(self)
        self.title(eye_repair.SWITCH_LABEL)
        self.geometry("560x430")
        self.columnconfigure(1, weight=1)
        self.source_path = Path(source_path)
        self._controller = controller
        self._closed = False
        self._runner = runner or BackgroundWorkRunner(
            spawn=pooled_spawn("Review repair eyes"), dispatch=tk_dispatcher_for(self).invoke
        )
        self.strength_var = tk.DoubleVar(self, eye_repair.DEFAULT_STRENGTH)
        self.status = tk.StringVar(self, "")

        def label(row: int, text: str, **kw: Any) -> ttk.Label:
            made = ttk.Label(self, text=text, style="Dark.TLabel", wraplength=520, justify="left")
            made.grid(row=row, column=0, sticky="w", padx=12, pady=4, **kw)
            return made

        label(0, _INTRO, columnspan=2)
        strength = ttk.Spinbox(
            self,
            from_=eye_repair.MIN_STRENGTH,
            to=1.0,
            increment=0.05,
            textvariable=self.strength_var,
            width=8,
            style="Dark.TSpinbox",
        )
        strength.grid(row=1, column=1, sticky="w", padx=12)
        attach_help(label(1, "Strength"), "faces.eye_repair.strength")
        attach_help(strength, "faces.eye_repair.strength")
        self.words = tk.Text(self, height=3, wrap="word")
        attach_help(self.words, "faces.eye_repair.prompt")
        self._place_text(self.words, 2, "Eye words", eye_repair.DEFAULT_PROMPT)
        self.avoid = tk.Text(self, height=3, wrap="word")
        attach_help(self.avoid, "faces.eye_repair.negative")
        self._place_text(self.avoid, 4, "Eye words to avoid", eye_repair.DEFAULT_NEGATIVE)
        ttk.Label(
            self, textvariable=self.status, style="Dark.TLabel", wraplength=520, justify="left"
        ).grid(row=6, column=0, columnspan=2, sticky="ew", padx=12, pady=4)
        actions = ttk.Frame(self, style="Panel.TFrame")
        actions.grid(row=7, column=0, columnspan=2, sticky="w", padx=12, pady=8)
        self.queue_button = ttk.Button(
            actions, text="Queue", style="Dark.TButton", command=self.queue_job
        )
        self.queue_button.pack(side="left")
        ttk.Button(actions, text="Close", style="Dark.TButton", command=self.destroy).pack(
            side="left", padx=8
        )
        self.bind("<Destroy>", self._on_destroy)

    def _place_text(self, box: tk.Text, row: int, title: str, value: str) -> None:
        caption = ttk.Label(self, text=title, style="Dark.TLabel")
        caption.grid(row=row, column=0, columnspan=2, sticky="w", padx=12, pady=(8, 0))
        style_text_widget(box, elevated=True)
        box.insert("1.0", value)
        box.grid(row=row + 1, column=0, columnspan=2, sticky="ew", padx=12)

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self:
            self._closed = True

    def queue_job(self) -> None:
        try:
            strength = float(self.strength_var.get())
        except (tk.TclError, ValueError):
            strength = 0.0
        if not eye_repair.MIN_STRENGTH <= strength <= 1:
            self.status.set(f"Strength is a number from {eye_repair.MIN_STRENGTH} to 1.")
            return
        words, avoid = (box.get("1.0", "end-1c").strip() for box in (self.words, self.avoid))
        fallback = deepcopy(self._controller.build_reprocess_config(["adetailer"]))
        self.queue_button.state(["disabled"])
        self.status.set("Queuing…")

        def work() -> WorkOutcome:
            try:
                preview = prepare_eye_repair(
                    self._controller,
                    self.source_path,
                    fallback,
                    strength=strength,
                    prompt=words,
                    negative=avoid,
                )
                return WorkOutcome(self._controller.submit_review_reprocess_batch(preview))
            except (ValueError, RuntimeError, OSError) as error:
                return WorkOutcome(error=str(error))

        def done(outcome: WorkOutcome) -> None:
            if self._closed:
                return
            self.queue_button.state(["!disabled"])
            if outcome.error or not outcome.value:
                self.status.set(f"Not queued. {outcome.error or ''}".strip())
            else:
                self.status.set("Queued. The result shows up in Review when it is done.")

        self._runner.start("EyeRepairQueue", work, done)


__all__ = ["EyeRepairDialog"]
