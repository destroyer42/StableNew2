"""Motion words, Movement chips, one Reset and the length of the Video Workflow tab (V1-1, VUX-8).

Presentation only: the rows hold Tk variables and report the operator's choices through callbacks; the tab resolves
them with the pure ``src.video.motion_intent`` / ``src.video.motion_presets`` functions, writes the result into its
existing form fields and pins what the operator edited.  Nothing here reads a workflow record or builds a job.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Sequence
from tkinter import ttk
from typing import Any

from src.gui.tooltip import attach_tooltip
from src.gui.views.video_workflow_motion_ideas_v2 import IDEAS_HELP, STAR_HELP
from src.gui.views.video_workflow_task_panel_v2 import MAKE_BAR_STYLE, configure_make_bar_style
from src.gui.widgets.responsive_wrap_v2 import bind_wraplength
from src.video.motion_intent import compose_prompt
from src.video.motion_presets import NO_PRESET_LABEL, preset_labels
from src.video.scene_prompt_clean import typed_video_words

PHRASE_HELP = (
    "Words that describe the movement. A Movement chip fills this in; you can edit it, and the text that is sent "
    "is shown below."
)
PRESET_HELP = (
    "A starting point for the movement: it sets the length and the motion words. These are untested "
    "wording; values beyond the engine's defaults were observed once, not qualified."
)
RESET_HELP = "Forget your edits to the settings and take the suggested ones again."
SUGGEST_HELP = (
    "Ask AI Assist for a motion phrase from the source image and prompt. A reduced copy of the image and the prompt "
    "are sent to your AI worker over its SSH tunnel. Undo restores the previous text."
)
DURATION_HELP = (
    "How long the clip runs. Pick one or type seconds; it is rounded to the nearest length the engine can make, "
    "and the frame count shown is exactly what is queued."
)


class MotionIntentPanel(ttk.Frame):
    """Motion words (with Suggest and Undo), the Movement chips, the one Reset and the length row.

    The length row is built into ``duration_master`` (the Length and size card) when one is given."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        on_preset: Callable[[str], None],
        on_reset: Callable[[], None],
        on_duration: Callable[[str], None],
        on_suggest: Callable[[], None],
        on_undo_suggestion: Callable[[], None],
        on_ideas: Callable[[], None] = lambda: None,
        on_star: Callable[[], None] = lambda: None,
        duration_master: tk.Misc | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(master, style="Panel.TFrame", **kwargs)
        self._on_preset = on_preset
        self._on_duration = on_duration
        self.columnconfigure(1, weight=1)
        self.phrase_var = tk.StringVar(master=self, value="")
        self.preset_var = tk.StringVar(master=self, value=NO_PRESET_LABEL)
        self.preset_status_var = tk.StringVar(master=self, value="")
        self.phrase_hint_var = tk.StringVar(master=self, value="")
        self.composed_var = tk.StringVar(master=self, value="")
        self.duration_var = tk.StringVar(master=self, value="")
        self.duration_line_var = tk.StringVar(master=self, value="")
        self.duration_advisory_var = tk.StringVar(master=self, value="")
        self.duration_times_var = tk.StringVar(master=self, value="")  # CLIP-LENGTH-COST

        self.phrase_label = ttk.Label(self, text="Motion words", style="Dark.TLabel")
        self.phrase_label.grid(row=0, column=0, sticky="w", padx=(0, 8), pady=(0, 4))
        self.phrase_entry = ttk.Entry(self, textvariable=self.phrase_var, style="Dark.TEntry")
        self.phrase_entry.grid(row=0, column=1, columnspan=2, sticky="ew", pady=(0, 4))
        self.suggest_row = ttk.Frame(self, style="Panel.TFrame")
        self.suggest_row.grid(row=0, column=3, sticky="e", padx=(8, 0), pady=(0, 4))
        self.suggest_button = ttk.Button(
            self.suggest_row, text="Suggest", style="Dark.TButton", command=on_suggest
        )
        self.suggest_button.grid(row=0, column=0)
        attach_tooltip(self.suggest_button, SUGGEST_HELP)
        self.undo_button = ttk.Button(
            self.suggest_row, text="Undo", style="Dark.TButton", command=on_undo_suggestion
        )
        self.undo_button.grid(row=0, column=1, padx=(4, 0))
        self.undo_button.grid_remove()
        # MOTION-PROMPTS: pick motion words from the shared list, or save the field's words.
        self.ideas_button = ttk.Button(
            self.suggest_row, text="Motion ideas ▾", style="Dark.TButton", command=on_ideas
        )
        self.ideas_button.grid(row=0, column=2, padx=(4, 0))
        attach_tooltip(self.ideas_button, IDEAS_HELP)
        self.star_button = ttk.Button(
            self.suggest_row, text="☆", style="Dark.TButton", width=3, command=on_star
        )
        self.star_button.grid(row=0, column=3, padx=(4, 0))
        attach_tooltip(self.star_button, STAR_HELP)
        attach_tooltip(self.phrase_entry, PHRASE_HELP)
        attach_tooltip(self.phrase_label, PHRASE_HELP)
        self.phrase_hint_label = ttk.Label(
            self, textvariable=self.phrase_hint_var, style="Muted.TLabel", justify="left"
        )
        self.phrase_hint_label.grid(row=1, column=1, columnspan=3, sticky="ew", pady=(0, 4))
        bind_wraplength(self.phrase_hint_label)
        self.phrase_hint_label.grid_remove()
        self.composed_label = ttk.Label(
            self, textvariable=self.composed_var, style="Muted.TLabel", justify="left"
        )
        self.composed_label.grid(row=2, column=1, columnspan=3, sticky="ew", pady=(0, 4))
        bind_wraplength(self.composed_label)

        self.preset_label = ttk.Label(self, text="Movement", style="Dark.TLabel")
        self.preset_label.grid(row=3, column=0, sticky="w", padx=(0, 8), pady=(0, 4))
        preset_row = ttk.Frame(self, style="Panel.TFrame")
        preset_row.grid(row=3, column=1, columnspan=3, sticky="ew", pady=(0, 4))
        self.preset_row = preset_row
        configure_make_bar_style(ttk.Style(self))
        self.preset_chips: dict[str, ttk.Radiobutton] = {}
        for column, label in enumerate(preset_labels()):
            chip = ttk.Radiobutton(
                preset_row,
                text=label,
                value=label,
                variable=self.preset_var,
                style=MAKE_BAR_STYLE,
                command=self._preset_chosen,
            )
            chip.grid(row=0, column=column, sticky="w", padx=(0, 4))
            attach_tooltip(chip, PRESET_HELP)
            self.preset_chips[label] = chip

        # The one Reset (design 4.7): beside what the chosen movement is, in every mode that has something to reset.
        status_row = ttk.Frame(self, style="Panel.TFrame")
        status_row.grid(row=4, column=1, columnspan=3, sticky="ew")
        status_row.columnconfigure(0, weight=1)
        self.preset_status_label = ttk.Label(
            status_row, textvariable=self.preset_status_var, style="Muted.TLabel", justify="left"
        )
        self.preset_status_label.grid(row=0, column=0, sticky="ew")
        bind_wraplength(self.preset_status_label)
        self.reset_button = ttk.Button(
            status_row, text="Reset", style="Dark.TButton", command=on_reset
        )
        self.reset_button.grid(row=0, column=1, sticky="e", padx=(8, 0), pady=(0, 4))
        attach_tooltip(self.reset_button, RESET_HELP)
        self.reset_button.grid_remove()

        length_master: tk.Misc = self if duration_master is None else duration_master
        length_row = 5 if duration_master is None else 0
        self.duration_label = ttk.Label(length_master, text="Length", style="Dark.TLabel")
        self.duration_label.grid(row=length_row, column=0, sticky="w", padx=(0, 8), pady=(0, 4))
        duration_row = ttk.Frame(length_master, style="Panel.TFrame")
        duration_row.grid(row=length_row, column=1, columnspan=3, sticky="ew", pady=(0, 4))
        duration_row.columnconfigure(1, weight=1)
        self.duration_row = duration_row
        self.duration_combo = ttk.Combobox(
            duration_row,
            textvariable=self.duration_var,
            values=[],
            style="Dark.TCombobox",
            width=16,
        )
        self.duration_combo.grid(row=0, column=0, sticky="w")
        for sequence in ("<<ComboboxSelected>>", "<Return>", "<FocusOut>"):
            self.duration_combo.bind(sequence, self._duration_entered, add="+")
        attach_tooltip(self.duration_combo, DURATION_HELP)
        attach_tooltip(self.duration_label, DURATION_HELP)
        ttk.Label(duration_row, textvariable=self.duration_line_var, style="Muted.TLabel").grid(
            row=0, column=1, sticky="w", padx=(8, 0)
        )
        self.duration_advisory_label = ttk.Label(
            duration_row,
            textvariable=self.duration_advisory_var,
            style="Dark.TLabel",
            justify="left",
        )
        self.duration_advisory_label.grid(row=1, column=0, columnspan=2, sticky="ew")
        bind_wraplength(self.duration_advisory_label)
        self.duration_times_label = ttk.Label(
            duration_row,
            textvariable=self.duration_times_var,
            style="Muted.TLabel",
            justify="left",
        )
        self.duration_times_label.grid(row=2, column=0, columnspan=2, sticky="ew")
        bind_wraplength(self.duration_times_label)

    # ------------------------------------------------------------------ operator events

    def _preset_chosen(self, _event: Any = None) -> None:
        self._on_preset(self.preset_var.get())

    def _duration_entered(self, _event: Any = None) -> None:
        self._on_duration(self.duration_var.get())

    def enter_duration(self, text: str) -> None:
        """Type ``text`` into Duration and commit it, as the operator would."""

        self.duration_var.set(text)
        self._duration_entered()

    def choose_preset(self, label: str) -> None:
        """Pick ``label`` among the Movement chips, as the operator would."""

        self.preset_var.set(label)
        self._preset_chosen()

    # ------------------------------------------------------------------ what the tab shows

    def show_mode(self, *, phrase: bool, preset: bool, sends: bool = False, hint: str = "") -> None:
        """Show the Motion words (with ``hint`` under them) and the Movement chips.  The "Sends:" line shows with
        the chips, or alone (``sends``).  The Reset row is always there: :meth:`show_reset` decides."""

        self.phrase_hint_var.set(hint)
        rows: Sequence[tuple[bool, Sequence[tk.Widget]]] = (
            (phrase, (self.phrase_label, self.phrase_entry, self.suggest_row)),
            (phrase and bool(hint), (self.phrase_hint_label,)),
            (preset or sends, (self.composed_label,)),
            (preset, (self.preset_label, self.preset_row, self.preset_status_label)),
        )
        for shown, widgets in rows:
            for widget in widgets:
                if shown:
                    widget.grid()
                else:
                    widget.grid_remove()

    def set_suggest_busy(self, busy: bool) -> None:
        self.suggest_button.state(["disabled"] if busy else ["!disabled"])

    def show_undo(self, shown: bool) -> None:
        if shown:
            self.undo_button.grid()
        else:
            self.undo_button.grid_remove()

    def show_duration(self, shown: bool) -> None:
        for widget in (self.duration_label, self.duration_row):
            if shown:
                widget.grid()
            else:
                widget.grid_remove()

    def set_duration(self, text: str, line: str, advisory: str, options: Sequence[str]) -> None:
        self.duration_combo["values"] = list(options)
        self.duration_var.set(text)
        self.duration_line_var.set(line)
        self.duration_advisory_var.set(advisory)

    def set_times(self, line: str) -> None:
        """CLIP-LENGTH-COST: about how long each length takes on this PC."""
        self.duration_times_var.set(line)

    def set_preset(self, label: str, status: str) -> None:
        self.preset_var.set(label)
        self.preset_status_var.set(status)

    def show_reset(self, shown: bool) -> None:
        if shown:
            self.reset_button.grid()
        else:
            self.reset_button.grid_remove()

    def set_composed(self, text: str) -> None:
        self.composed_var.set(f"Sends: {text}" if text else "")

    def show_sent(self, typed: str, phrase: str, default: str | None) -> None:
        """Show the sent prompt when it differs from the box: a default, a motion phrase or removed SDXL syntax."""

        box, words = typed.strip(), typed_video_words(typed)
        if default and not words:
            self.set_composed(default)
        elif phrase and not default:
            self.set_composed(compose_prompt(words, phrase))
        else:
            self.set_composed(words if words != box else "")


__all__ = ["MotionIntentPanel"]
