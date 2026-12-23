"""VID-FINISH: the per-clip finishing options in the Video Workflow tab's Finish fold.

Presentation only: it holds the operator's choice and hands it to the form as plain values. Everything is off by
default and is not saved with the form, so a new session never loops, trims or upscales a clip by itself.

VIDEO-13-CONTROLS: it also holds the upscale method (SeedVR2 or RelayVSR), Deflicker and the smoothing method and
factor (RIFE or FILM, x2 or x4). The form fields come from ``src.video.finishing_controls``, the same functions the
phone's Make clip sheet uses, so both screens build the same job fields.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Mapping
from tkinter import ttk
from typing import Any

from src.gui.help_tooltip import attach_help
from src.video.clip_finishing import LOOP_OFF, LOOP_PING_PONG
from src.video.finishing_controls import (
    DEFAULT_SMOOTH_FACTOR,
    DEFAULT_SMOOTH_METHOD,
    DIRECTION_AUTO,
    DIRECTION_CHOICES,
    FACTOR_AUTO,
    NUMBER_KNOBS,
    RIFE_METHOD,
    SMOOTH_FACTOR_CHOICES,
    SMOOTH_METHOD_CHOICES,
    UPSCALE_CHOICES,
    UPSCALE_OFF,
    finishing_block,
    interpolation_block,
    upscale_choice_of,
)
from src.video.make_modes import FINISH_LOOP_CHOICES

_LOOP_LABELS = dict(FINISH_LOOP_CHOICES)
# The checkbox says whether to upscale; this says which. SeedVR2 stays the default.
_UPSCALE_METHODS = {key: label for key, label in UPSCALE_CHOICES if key != UPSCALE_OFF}
_SMOOTH_METHODS = dict(SMOOTH_METHOD_CHOICES)
_SMOOTH_FACTORS = dict(SMOOTH_FACTOR_CHOICES)
_DIRECTIONS = dict(DIRECTION_CHOICES)
_NOTE = (
    "Off by default. Trim and loop happen after smoothing, and the clip before them is kept. The upscale happens "
    "before smoothing and needs model files StableNew does not download: Queue says what is missing. "
    "RelayVSR, Deflicker and FILM are experimental and each needs its ComfyUI node and model file."
)


def _key_of(table: Mapping[str, str], label: str, default: str) -> str:
    return next((key for key, text in table.items() if text == label), default)


class FinishOptionsPanel(ttk.Frame):
    def __init__(self, parent: Any, *, on_change: Callable[[], None]) -> None:
        super().__init__(parent, style="Panel.TFrame")
        self._on_change = on_change
        self.loop_var = tk.StringVar(master=self, value=_LOOP_LABELS[LOOP_OFF])
        self.trim_start_var = tk.StringVar(master=self, value="")
        self.trim_end_var = tk.StringVar(master=self, value="")
        self.upscale_var = tk.BooleanVar(master=self, value=False)
        self.upscale_method_var = tk.StringVar(master=self, value=_UPSCALE_METHODS["seedvr2"])
        self.deflicker_var = tk.BooleanVar(master=self, value=False)
        # VIDEO-13-JOB-INPUTS: blank = the pass's own value; the job refuses one outside the node's range.
        self.knob_vars = {row[0]: tk.StringVar(master=self, value="") for row in NUMBER_KNOBS}
        self.direction_var = tk.StringVar(master=self, value=_DIRECTIONS[DIRECTION_AUTO])
        self.smooth_method_var = tk.StringVar(
            master=self, value=_SMOOTH_METHODS[DEFAULT_SMOOTH_METHOD]
        )
        self.smooth_factor_var = tk.StringVar(
            master=self, value=_SMOOTH_FACTORS[DEFAULT_SMOOTH_FACTOR]
        )

        row = ttk.Frame(self, style="Panel.TFrame")
        row.grid(row=0, column=0, sticky="w")
        ttk.Label(row, text="Loop", style="Dark.TLabel").pack(side="left", padx=(0, 8))
        self.loop_combo = ttk.Combobox(
            row,
            textvariable=self.loop_var,
            values=list(_LOOP_LABELS.values()),
            state="readonly",
            style="Dark.TCombobox",
            width=16,
        )
        self.loop_combo.pack(side="left")
        ttk.Label(row, text="Trim start (s)", style="Dark.TLabel").pack(side="left", padx=(12, 6))
        self.trim_start_entry = ttk.Entry(
            row, textvariable=self.trim_start_var, style="Dark.TEntry", width=6
        )
        self.trim_start_entry.pack(side="left")
        ttk.Label(row, text="Trim end (s)", style="Dark.TLabel").pack(side="left", padx=6)
        self.trim_end_entry = ttk.Entry(
            row, textvariable=self.trim_end_var, style="Dark.TEntry", width=6
        )
        self.trim_end_entry.pack(side="left")

        upscale_row = ttk.Frame(self, style="Panel.TFrame")
        upscale_row.grid(row=1, column=0, sticky="w", pady=(4, 0))
        self.upscale_check = ttk.Checkbutton(
            upscale_row,
            text="Upscale ×2 (experimental)",
            variable=self.upscale_var,
            style="Dark.TCheckbutton",
        )
        self.upscale_check.pack(side="left")
        self.upscale_method_combo = ttk.Combobox(
            upscale_row,
            textvariable=self.upscale_method_var,
            values=list(_UPSCALE_METHODS.values()),
            state="readonly",
            style="Dark.TCombobox",
            width=26,
        )
        self.upscale_method_combo.pack(side="left", padx=(8, 0))
        self.deflicker_check = ttk.Checkbutton(
            self,
            text="Deflicker (experimental)",
            variable=self.deflicker_var,
            style="Dark.TCheckbutton",
        )
        self.deflicker_check.grid(row=2, column=0, sticky="w", pady=(4, 0))
        knob_row = ttk.Frame(self, style="Panel.TFrame")
        knob_row.grid(row=5, column=0, sticky="w", pady=(4, 0))
        self.knob_entries: dict[str, ttk.Entry] = {}
        for key, label, low, high, _step, default in NUMBER_KNOBS:
            ttk.Label(
                knob_row,
                text=f"{label} ({low:g}–{high:g}, blank = {default:g})",
                style="Dark.TLabel",
            ).pack(side="left", padx=(0, 4))
            entry = ttk.Entry(
                knob_row, textvariable=self.knob_vars[key], style="Dark.TEntry", width=6
            )
            entry.pack(side="left", padx=(0, 10))
            self.knob_entries[key] = entry
        ttk.Label(knob_row, text="Deflicker direction", style="Dark.TLabel").pack(
            side="left", padx=(0, 4)
        )
        self.direction_combo = ttk.Combobox(
            knob_row,
            textvariable=self.direction_var,
            values=list(_DIRECTIONS.values()),
            state="readonly",
            style="Dark.TCombobox",
            width=22,
        )
        self.direction_combo.pack(side="left")
        smooth_row = ttk.Frame(self, style="Panel.TFrame")
        smooth_row.grid(row=3, column=0, sticky="w", pady=(4, 0))
        ttk.Label(smooth_row, text="Smoothing method", style="Dark.TLabel").pack(
            side="left", padx=(0, 6)
        )
        self.smooth_method_combo = ttk.Combobox(
            smooth_row,
            textvariable=self.smooth_method_var,
            values=list(_SMOOTH_METHODS.values()),
            state="readonly",
            style="Dark.TCombobox",
            width=20,
        )
        self.smooth_method_combo.pack(side="left")
        ttk.Label(smooth_row, text="Factor", style="Dark.TLabel").pack(side="left", padx=(12, 6))
        self.smooth_factor_combo = ttk.Combobox(
            smooth_row,
            textvariable=self.smooth_factor_var,
            values=list(_SMOOTH_FACTORS.values()),
            state="readonly",
            style="Dark.TCombobox",
            width=10,
        )
        self.smooth_factor_combo.pack(side="left")
        ttk.Label(self, text=_NOTE, style="Muted.TLabel", wraplength=520, justify="left").grid(
            row=4, column=0, sticky="w", pady=(2, 0)
        )
        for widget, help_id in (
            (self.loop_combo, "video.finishing.loop"),
            (self.trim_start_entry, "video.finishing.trim_start"),
            (self.trim_end_entry, "video.finishing.trim_end"),
            (self.upscale_check, "video.clip_upscale"),
            (self.upscale_method_combo, "video.clip_upscale.method"),
            (self.knob_entries["upscale_detail"], "video.clip_upscale.detail"),
            (self.deflicker_check, "video.deflicker"),
            (self.knob_entries["deflicker_strength"], "video.deflicker.strength"),
            (self.knob_entries["deflicker_threshold"], "video.deflicker.threshold"),
            (self.direction_combo, "video.deflicker.direction"),
            (self.smooth_method_combo, "video.smoothing.method"),
            (self.smooth_factor_combo, "video.smoothing.factor"),
        ):
            attach_help(widget, help_id)
        for variable in (
            self.loop_var,
            self.trim_start_var,
            self.trim_end_var,
            self.upscale_var,
            self.upscale_method_var,
            self.deflicker_var,
            self.smooth_method_var,
            self.smooth_factor_var,
            self.direction_var,
            *self.knob_vars.values(),
        ):
            variable.trace_add("write", lambda *_args: self._on_change())

    def _loop_mode(self) -> str:
        chosen = self.loop_var.get()
        return next((mode for mode, label in _LOOP_LABELS.items() if label == chosen), LOOP_OFF)

    def upscale_selected(self) -> bool:
        return bool(self.upscale_var.get())

    def upscale_choice(self) -> str:
        """``off``, ``seedvr2`` or ``relayvsr``."""

        if not self.upscale_selected():
            return UPSCALE_OFF
        return _key_of(_UPSCALE_METHODS, self.upscale_method_var.get(), "seedvr2")

    def smooth_method(self) -> str:
        return _key_of(_SMOOTH_METHODS, self.smooth_method_var.get(), DEFAULT_SMOOTH_METHOD)

    def smooth_factor(self) -> str:
        return _key_of(_SMOOTH_FACTORS, self.smooth_factor_var.get(), DEFAULT_SMOOTH_FACTOR)

    def deflicker_selected(self) -> bool:
        return bool(self.deflicker_var.get())

    def finishing_knobs(self) -> dict[str, str]:
        """RECIPE-FINISHING-KEYS: the typed knob texts (blank left out) and the Deflicker direction's key."""

        found = {key: text for key, var in self.knob_vars.items() if (text := var.get().strip())}
        found["deflicker_direction"] = _key_of(
            _DIRECTIONS, self.direction_var.get(), DIRECTION_AUTO
        )
        return found

    def choose_upscale(self, choice: str) -> None:
        """Set the upscale box and method as ``upscale_choice`` reads them (``off``, ``seedvr2``, ``relayvsr``)."""

        self.upscale_var.set(choice != UPSCALE_OFF)
        if choice != UPSCALE_OFF:
            self.upscale_method_var.set(_UPSCALE_METHODS[choice])

    def choose_direction(self, choice: str) -> None:
        self.direction_var.set(_DIRECTIONS[choice])

    def value(self) -> dict[str, Any] | None:
        """The form's ``finishing`` block, or ``None`` when nothing is chosen. Text is validated by the builder."""

        base: dict[str, Any] = {}
        if self._loop_mode() != LOOP_OFF:
            base["loop_mode"] = self._loop_mode()
        for key, variable in (
            ("trim_start_seconds", self.trim_start_var),
            ("trim_end_seconds", self.trim_end_var),
        ):
            text = variable.get().strip()
            if text:
                base[key] = text
        knobs: dict[str, Any] = {
            key: text
            for key, variable in self.knob_vars.items()
            if (text := variable.get().strip())
        }
        knobs["deflicker_direction"] = _key_of(
            _DIRECTIONS, self.direction_var.get(), DIRECTION_AUTO
        )
        try:
            return finishing_block(
                self.upscale_choice(), bool(self.deflicker_var.get()), base, knobs
            )
        except ValueError:
            # Typed text out of range or not a number: send it as typed so the job's own check refuses it by name.
            block = (
                finishing_block(self.upscale_choice(), bool(self.deflicker_var.get()), base) or {}
            )
            raw = {k: v for k, v in knobs.items() if k != "deflicker_direction"}
            if self.upscale_choice() != "relayvsr":
                raw.pop("upscale_detail", None)
            if not self.deflicker_var.get():
                raw = {k: v for k, v in raw.items() if not k.startswith("deflicker_")}
            return {**block, **raw}

    def interpolation_value(self, smooth: bool) -> dict[str, Any] | None:
        """The form's ``interpolation`` block for the Smoothing checkbox's state, or ``None`` when it is off."""

        return interpolation_block(smooth, self.smooth_method(), self.smooth_factor())

    def restore(self, value: Any, interpolation: Any = None) -> None:
        data = value if isinstance(value, Mapping) else {}
        mode = str(data.get("loop_mode") or LOOP_OFF)
        self.loop_var.set(_LOOP_LABELS.get(mode, _LOOP_LABELS[LOOP_OFF]))
        for key, variable in (
            ("trim_start_seconds", self.trim_start_var),
            ("trim_end_seconds", self.trim_end_var),
        ):
            number = data.get(key)
            variable.set("" if number in (None, "") else str(number))
        choice = upscale_choice_of(data)
        self.upscale_var.set(choice != UPSCALE_OFF)
        self.upscale_method_var.set(_UPSCALE_METHODS.get(choice, _UPSCALE_METHODS["seedvr2"]))
        self.deflicker_var.set(bool(data.get("deflicker")))
        for key, variable in self.knob_vars.items():
            number = data.get(key)
            variable.set("" if number in (None, "") else str(number))
        self.direction_var.set(
            _DIRECTIONS.get(str(data.get("deflicker_direction") or ""), _DIRECTIONS[DIRECTION_AUTO])
        )
        smoothing = interpolation if isinstance(interpolation, Mapping) else {}
        method = str(smoothing.get("method") or RIFE_METHOD).strip().lower()
        self.smooth_method_var.set(
            _SMOOTH_METHODS.get(method, _SMOOTH_METHODS[DEFAULT_SMOOTH_METHOD])
        )
        factor = str(smoothing.get("multiplier") or FACTOR_AUTO)
        self.smooth_factor_var.set(
            _SMOOTH_FACTORS.get(factor, _SMOOTH_FACTORS[DEFAULT_SMOOTH_FACTOR])
        )

    def summary(self) -> list[str]:
        parts: list[str] = []
        if self.trim_start_var.get().strip() or self.trim_end_var.get().strip():
            parts.append("trimmed")
        if self._loop_mode() != LOOP_OFF:
            parts.append(
                "back-and-forth loop" if self._loop_mode() == LOOP_PING_PONG else "crossfade loop"
            )
        if self.upscale_selected():
            relay = self.upscale_choice() != "seedvr2"
            parts.append(
                "RelayVSR upscaled ×2 (experimental)" if relay else "upscaled ×2 (experimental)"
            )
        if self.deflicker_var.get():
            parts.append("deflickered (experimental)")
        return parts


__all__ = ["FinishOptionsPanel"]
