"""Renders the operator controls a video workflow declares (PR-VID-192).

The panel owns no execution policy: it shows exactly the controls the selected workflow spec
declared (``operator_controls`` projection), starts every number at the declared default so the
operator sees the real value, and reports raw operator text back.  Validation, the fallback for an
empty text control and freezing into the immutable job stay in ``VideoWorkflowController`` /
``src.video.workflow_controls``.  With no declared controls the panel is hidden, so nothing implies
a setting will be honoured when it will not.

VUX-8: each control shows its plain name and a one-line hint, a step fraction is shown as 0-100 and
reported as the engine's 0-1, and a control may be *bound* to a field elsewhere on the form (the
Motion words), so the same value is not shown twice.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Mapping
from functools import partial
from tkinter import ttk
from typing import Any

from src.gui.help_tooltip import attach_help
from src.gui.theme_v2 import style_text_widget
from src.gui.tooltip import attach_tooltip
from src.gui.view_contracts.video_control_copy import (
    control_hint,
    control_name,
    to_engine,
    to_shown,
)


def _format_default(value: Any) -> str:
    try:
        return f"{float(value):g}"
    except (TypeError, ValueError):
        return str(value)


class WorkflowControlsPanel(ttk.LabelFrame):
    """A dynamic form section for a workflow's declared numeric/text controls."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        on_change: Callable[[], None] | None = None,
        title: str = "Engine settings",
    ) -> None:
        super().__init__(master, text=title, padding=8)
        self._on_change = on_change
        #: V1-3: told the name of a control the operator edited (never for a value written by ``set_values``).
        self.on_edit: Callable[[str], None] | None = None
        #: VIDEO-10A-PHONE-2: ``name -> [(label, path)]`` of library clips a file control may take instead of a path.
        self.library_choices: Callable[[str], list[tuple[str, str]]] | None = None
        self._writing = 0
        self._controls: list[dict[str, Any]] = []
        self._vars: dict[str, tk.StringVar] = {}
        self._texts: dict[str, tk.Text] = {}
        #: Controls whose field lives elsewhere on the form (VUX-8: the Motion words).
        self._bound: dict[str, tk.StringVar] = {}
        self.columnconfigure(1, weight=1)

    # ------------------------------------------------------------------ structure

    def bind_control(self, name: str, variable: tk.StringVar) -> None:
        """Read and write ``name`` through ``variable`` instead of a row of this panel (call before ``apply``)."""

        self._bound[name] = variable

    @property
    def control_names(self) -> list[str]:
        return [control["name"] for control in self._controls]

    def apply(self, controls: list[dict[str, Any]] | None) -> None:
        """Show exactly ``controls`` (defaults selected), or hide the panel when there are none."""

        declared = [dict(control) for control in controls or []]
        if declared == self._controls and declared:
            return
        for child in self.winfo_children():
            child.destroy()
        self._controls = declared
        self._vars = {}
        self._texts = {}
        shown = [control for control in declared if control["name"] not in self._bound]
        for index, control in enumerate(shown):
            self._build_row(2 * index, control)
        if not shown:
            self.grid_remove()
            return
        self.grid()

    def _build_row(self, row: int, control: dict[str, Any]) -> None:
        name = control["name"]
        label = ttk.Label(self, text=control_name(control), style="Dark.TLabel")
        help_text = str(control.get("help") or "")
        widget: tk.Widget
        if control["kind"] == "text":
            label.grid(row=row, column=0, sticky="nw", padx=(0, 8))
            text_widget = tk.Text(self, height=3, wrap="word")
            style_text_widget(text_widget, elevated=True)
            text_widget.grid(
                row=row, column=1, columnspan=1 if control.get("file") else 2, sticky="nsew"
            )
            if control.get("file"):
                button = ttk.Button(
                    self,
                    text="From library...",
                    command=lambda: self._pick_from_library(name, button),
                )
                button.grid(row=row, column=2, sticky="ne", padx=(8, 0))
            text_widget.bind("<KeyRelease>", lambda _e: self._changed(name), add="+")
            self._texts[name] = text_widget
            widget = text_widget
        elif control["kind"] == "choice":
            label.grid(row=row, column=0, sticky="w", padx=(0, 8))
            variable = tk.StringVar(value=dict(control["choices"])[control["default"]])
            variable.trace_add("write", lambda *_a: self._changed(name))
            widget = ttk.Combobox(
                self,
                textvariable=variable,
                values=[text for _, text in control["choices"]],
                state="readonly",
                width=16,
                style="Dark.TCombobox",
            )
            widget.grid(row=row, column=1, sticky="w")
            attach_help(widget, "video.camera_move")  # the camera engine's is the only choice
            help_text = ""
            self._vars[name] = variable
        else:
            label.grid(row=row, column=0, sticky="w", padx=(0, 8))
            # A number whose default follows a choice starts empty: empty takes that choice's own.
            follows = bool(control.get("limits_by"))
            default = "" if follows else to_shown(name, _format_default(control["default"]))
            variable = tk.StringVar(value=default)
            variable.trace_add("write", lambda *_a: self._changed(name))
            widget = ttk.Entry(self, textvariable=variable, style="Dark.TEntry", width=12)
            widget.grid(row=row, column=1, sticky="w")
            self._vars[name] = variable
            ttk.Label(
                self,
                text=self._range_text(control, default),
                style="Muted.TLabel",
            ).grid(row=row, column=2, sticky="w", padx=(8, 0))
        hint = control_hint(control)
        if hint:
            ttk.Label(self, text=hint, style="Muted.TLabel", wraplength=420, justify="left").grid(
                row=row + 1, column=1, columnspan=2, sticky="w", pady=(0, 6)
            )
        if help_text:
            attach_tooltip(label, help_text)
            attach_tooltip(widget, help_text)

    def _range_text(self, control: dict[str, Any], default: str) -> str:
        name = control["name"]
        low = to_shown(name, _format_default(control["minimum"]))
        if not control.get("limits_by"):
            high = to_shown(name, _format_default(control["maximum"]))
            return f"default {default} (range {low} to {high})"
        other = next(c for c in self._controls if c["name"] == control["limits_by"])
        each = ", ".join(
            f"{text} {control['limits'][value]['maximum']:g}" for value, text in other["choices"]
        )
        return f"empty = usual. From {low}, most: {each}"

    def _take_path(self, name: str, path: str) -> None:
        self.set_values({name: path})
        self._changed(name)

    def _pick_from_library(self, name: str, anchor: tk.Widget) -> None:
        """Offer the tagged Motion Library clips for ``name``; the chosen clip's file path fills the field."""

        found = self.library_choices(name) if self.library_choices is not None else []
        menu = tk.Menu(self, tearoff=False)
        for label, path in found:
            menu.add_command(
                label=label,
                command=partial(self._take_path, name, path),
            )
        if not found:
            menu.add_command(
                label="No clip is tagged for this yet (tag one in the Motion Library)",
                state="disabled",
            )
        menu.tk_popup(anchor.winfo_rootx(), anchor.winfo_rooty() + anchor.winfo_height())

    # ------------------------------------------------------------------ state

    def get_values(self) -> dict[str, str]:
        """The engine value of every declared control (empty text/number means 'use the default')."""

        values: dict[str, str] = {}
        for control in self._controls:
            name = control["name"]
            if name in self._bound:
                values[name] = self._bound[name].get().strip()
            elif control["kind"] == "text":
                values[name] = self._texts[name].get("1.0", "end").strip()
            elif control["kind"] == "choice":
                shown = self._vars[name].get()
                values[name] = next((v for v, text in control["choices"] if text == shown), "")
            else:
                values[name] = to_engine(name, self._vars[name].get())
        return values

    def set_values(self, values: Mapping[str, Any] | None) -> None:
        """Restore saved engine values for the declared controls; unknown/missing names are ignored."""

        if not isinstance(values, Mapping):
            return
        self._writing += 1
        try:
            for control in self._controls:
                name = control["name"]
                if name not in values or values[name] is None:
                    continue
                if name in self._bound:
                    self._bound[name].set(str(values[name]))
                elif control["kind"] == "text":
                    widget = self._texts[name]
                    widget.delete("1.0", "end")
                    widget.insert("1.0", str(values[name]))
                elif control["kind"] == "choice":
                    shown = dict(control["choices"]).get(str(values[name]))
                    if shown:
                        self._vars[name].set(shown)
                else:
                    self._vars[name].set(to_shown(name, values[name]))
        finally:
            self._writing -= 1

    def summary_parts(self) -> list[str]:
        """Effective-settings fragments; a number that differs from its default is marked."""

        values = self.get_values()
        parts: list[str] = []
        for control in self._controls:
            name = control["name"]
            if control["kind"] == "text":
                parts.append(f"{name}={'custom' if values[name] else 'same as prompt'}")
                continue
            if control["kind"] == "choice":
                changed = "" if values[name] == control["default"] else " [changed]"
                parts.append(f"{name}={values[name]}{changed}")
                continue
            if control.get("limits_by") and not values[name]:
                parts.append(f"{name}=usual")
                continue
            shown = values[name] or _format_default(control["default"])
            is_default = False
            try:
                is_default = float(shown) == float(control["default"])
            except ValueError:
                pass
            parts.append(f"{name}={shown}{'' if is_default else ' [changed]'}")
        return parts

    def _changed(self, name: str = "") -> None:
        if name and not self._writing and self.on_edit is not None:
            self.on_edit(name)
        if self._on_change is not None:
            self._on_change()


__all__ = ["WorkflowControlsPanel"]
