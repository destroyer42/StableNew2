"""EYE-REPAIR-PASS: the "Eyes" tab of the ADetailer card: the switch, its strength and its two texts."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Mapping
from tkinter import ttk
from typing import Any

from src.gui.theme_v2 import BODY_LABEL_STYLE, DARK_CHECKBUTTON_STYLE, DARK_SPINBOX_STYLE
from src.pipeline import eye_repair

_INTRO = (
    "Redraws only the eyes, after the Face Pass if that is on. SDXL checkpoints on ComfyUI only. "
    "A face from the side or under 40 pixels wide is left alone. A strong repair can change the eye colour."
)
_TEXTS = (
    ("Eye words", "faces.eye_repair.prompt", eye_repair.PROMPT_KEY, eye_repair.DEFAULT_PROMPT),
    (
        "Eye words to avoid",
        "faces.eye_repair.negative",
        eye_repair.NEGATIVE_KEY,
        eye_repair.DEFAULT_NEGATIVE,
    ),
)


class EyeRepairTab:
    """The tab's variables, widgets and config section."""

    def __init__(self, master: tk.Misc) -> None:
        self.enabled_var = tk.BooleanVar(master, False)  # off unless chosen
        self.strength_var = tk.DoubleVar(master, eye_repair.DEFAULT_STRENGTH)
        self.text_vars = {key: tk.StringVar(master, text) for _label, _help, key, text in _TEXTS}
        self._notebook: ttk.Notebook | None = None

    def variables(self) -> list[tk.Variable]:
        return [self.enabled_var, self.strength_var, *self.text_vars.values()]

    def build(self, card: Any, notebook: ttk.Notebook, frame_style: str) -> None:
        """Add the tab. ``card`` is the ADetailer card: its editors, its help and its summary are used."""

        self._notebook = notebook
        self.frame = frame = ttk.Frame(notebook, style=frame_style)
        frame.columnconfigure(1, weight=1)
        notebook.add(frame, text="Eyes")
        ttk.Label(frame, text=_INTRO, style=BODY_LABEL_STYLE, wraplength=400, justify="left").grid(
            row=0, column=0, columnspan=2, sticky="ew", pady=(4, 2)
        )
        switch = ttk.Checkbutton(
            frame,
            text=eye_repair.SWITCH_LABEL,
            variable=self.enabled_var,
            style=DARK_CHECKBUTTON_STYLE,
            command=card._refresh_effective_summary,
        )
        switch.grid(row=1, column=0, columnspan=2, sticky="w", pady=2)
        card._attach_setting_help(eye_repair.KEY, "faces.eye_repair", switch)
        label = ttk.Label(frame, text="Strength", style=BODY_LABEL_STYLE)
        label.grid(row=2, column=0, sticky="w", pady=2)
        strength = ttk.Spinbox(
            frame,
            from_=eye_repair.MIN_STRENGTH,
            to=1.0,
            increment=0.05,
            textvariable=self.strength_var,
            width=10,
            style=DARK_SPINBOX_STYLE,
        )
        strength.grid(row=2, column=1, sticky="ew", pady=2, padx=(8, 0))
        card._attach_setting_help(
            eye_repair.STRENGTH_KEY, "faces.eye_repair.strength", label, strength
        )
        for index, (title, help_id, key, _text) in enumerate(_TEXTS):
            box = ttk.LabelFrame(frame, text=title, style="Dark.TLabelframe")
            box.grid(row=3 + index, column=0, columnspan=2, sticky="ew", pady=(4, 4))
            box.columnconfigure(0, weight=1)
            editor = card._build_prompt_editor(box, 0, self.text_vars[key])
            card._attach_setting_help(key, help_id, box, editor)
        self.enabled_var.trace_add("write", lambda *_: card._refresh_effective_summary())

    def show(self, fits: bool) -> None:
        """Hide the tab for a model that cannot use it, unless the repair is on: it must stay possible to switch off."""

        if self._notebook is not None:
            if fits or self.enabled_var.get():
                self._notebook.add(self.frame)
            else:
                self._notebook.hide(self.frame)

    def load(self, config: Mapping[str, Any]) -> None:
        self.enabled_var.set(eye_repair.eye_repair_on(config))
        args = eye_repair.eye_arguments(config)
        self.strength_var.set(float(args["ad_denoising_strength"]))
        for key, name in (
            (eye_repair.PROMPT_KEY, "ad_prompt"),
            (eye_repair.NEGATIVE_KEY, "ad_negative_prompt"),
        ):
            self.text_vars[key].set(args[name])

    def section(self) -> dict[str, Any]:
        """The keys to save: the switch only when on, the rest only when changed, so an unused tab adds nothing."""

        found: dict[str, Any] = {eye_repair.KEY: True} if self.enabled_var.get() else {}
        strength = self.strength_var.get()
        if strength != eye_repair.DEFAULT_STRENGTH:
            found[eye_repair.STRENGTH_KEY] = strength
        for _label, _help, key, default in _TEXTS:
            text = self.text_vars[key].get().strip()
            if text and text != default:
                found[key] = text
        return found

    def summary(self) -> str:
        return (
            "Eye repair: on, SDXL on ComfyUI only" if self.enabled_var.get() else "Eye repair: off"
        )


__all__ = ["EyeRepairTab"]
