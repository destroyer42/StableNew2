"""WAN-LORA: the Helper LoRAs rows in the Video Workflow tab's Advanced fold.

Presentation only: it lists the built-in and imported helpers the selected workflow takes (``helper_lora_projection``) and hands
the operator's slots to the form as plain values.  Validation and freezing stay in ``src.video.wan_helper_loras``.
Hidden for a workflow without helpers; nothing is submitted then.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Mapping
from tkinter import ttk
from types import SimpleNamespace
from typing import Any

from src.gui.help_tooltip import attach_help
from src.gui.views.video_workflow_lora_library_v2 import LoraLibraryWindow
from src.utils.picker_order import in_picker_order
from src.video.wan_helper_loras import helper_lora_projection

_NONE = "None"
_HALVES = ("high", "low")


class HelperLorasPanel(ttk.Frame):
    def __init__(self, parent: Any, *, on_change: Callable[[], None]) -> None:
        super().__init__(parent, style="Panel.TFrame")
        self._on_change = on_change
        self._projection: dict[str, Any] = {}
        self._writing = False
        #: True until the operator, a recipe, a saved form or a re-run says what the rows hold: until then they show
        #: the selected workflow's default helpers (VIDEO-DEFAULT-81-HELPERS).
        self._new_clip = True
        self._workflow: Mapping[str, Any] | None = None
        self._library: LoraLibraryWindow | None = None
        ttk.Label(self, text="Helper LoRAs", style="Dark.TLabel").grid(row=0, column=0, sticky="w")
        self.library_button = ttk.Button(self, text="My LoRAs…", command=self.open_library)
        self.library_button.grid(row=0, column=1, columnspan=4, sticky="e", padx=(10, 0))
        self.note_var = tk.StringVar(master=self, value="")
        ttk.Label(
            self, textvariable=self.note_var, style="Muted.TLabel", wraplength=520, justify="left"
        ).grid(row=3, column=0, columnspan=6, sticky="w", pady=(2, 0))
        self.helper_vars: list[tk.StringVar] = []
        self.strength_vars: list[dict[str, tk.StringVar]] = []
        self.helper_combos: list[ttk.Combobox] = []
        self.strength_entries: list[dict[str, ttk.Entry]] = []
        for index in range(2):
            self._build_slot(index)

    def _build_slot(self, index: int) -> None:
        row = index + 1
        helper = tk.StringVar(master=self, value=_NONE)
        combo = ttk.Combobox(
            self, textvariable=helper, state="readonly", style="Dark.TCombobox", width=30
        )
        combo.grid(row=row, column=0, sticky="w", pady=(2, 0))
        combo.bind("<<ComboboxSelected>>", lambda _event: self._fill_defaults(index), add="+")
        attach_help(combo, "video.helpers")
        strengths: dict[str, tk.StringVar] = {}
        entries: dict[str, ttk.Entry] = {}
        for position, half in enumerate(_HALVES):
            ttk.Label(self, text=f"{half} noise", style="Muted.TLabel").grid(
                row=row, column=1 + 2 * position, sticky="e", padx=(10, 4), pady=(2, 0)
            )
            variable = tk.StringVar(master=self, value="")
            entry = ttk.Entry(self, textvariable=variable, style="Dark.TEntry", width=5)
            entry.grid(row=row, column=2 + 2 * position, sticky="w", pady=(2, 0))
            variable.trace_add("write", lambda *_args: self._changed())
            strengths[half] = variable
            entries[half] = entry
        helper.trace_add("write", lambda *_args: self._changed())
        self.helper_vars.append(helper)
        self.strength_vars.append(strengths)
        self.helper_combos.append(combo)
        self.strength_entries.append(entries)

    # ------------------------------------------------------------------ structure

    def apply(self, workflow: Mapping[str, Any] | None) -> None:
        """Offer the helpers the selected workflow record takes, or hide the rows.  A choice is kept while hidden."""

        self._workflow = workflow
        self._projection = helper_lora_projection(SimpleNamespace(**(workflow or {}))) or {}
        if not self._projection:
            self.grid_remove()
            return
        helpers = in_picker_order(item["label"] for item in self._projection["helpers"])
        labels = [_NONE, *helpers]
        for combo in self.helper_combos:
            combo.configure(values=labels)
        missing = self._projection["missing_defaults"]
        absent = (
            f"The usual pair is not filled in: {', '.join(missing)} not found in ComfyUI's loras folders. "
            if missing
            else ""
        )
        self.note_var.set(
            f"{absent}Added after the lightx2v speed LoRAs, which stay at 1.0. Strength "
            f"{self._projection['minimum']:g} to {self._projection['maximum']:g} (0 skips that half); "
            f"each half's two strengths add to at most {self._projection['combined_maximum']:g}. "
            "Single clips, Continue a clip and sequences whose every segment's engine takes them."
        )
        self.grid()
        if self._new_clip:
            self._write(self._projection["default_slots"])

    def new_clip(self) -> None:
        """Start again at the selected workflow's default helpers."""

        self._new_clip = True
        self._write(self._projection.get("default_slots") or ())
        self._on_change()

    def open_library(self) -> LoraLibraryWindow:
        """V64-LORA-LIBRARY: the operator's own LoRAs; one window, brought forward when it is already open."""

        if self._library is None or not self._library.winfo_exists():
            self._library = LoraLibraryWindow(self, on_change=self.library_changed)
        self._library.lift()
        return self._library

    def library_changed(self) -> None:
        """List the helpers again; a choice keeps its LoRA under a new name and is cleared when it was removed."""

        slots = [row or {} for row in self.rows()]
        new_clip = self._new_clip
        self.apply(self._workflow)
        self.restore(slots)
        self._new_clip = new_clip

    def _helper(self, label: str) -> dict[str, Any] | None:
        helpers = self._projection.get("helpers") or ()
        return next((item for item in helpers if item["label"] == label), None)

    def _fill_defaults(self, index: int) -> None:
        item = self._helper(self.helper_vars[index].get())
        # A helper is used once: picking one the other row holds moves it here.
        for other, helper in enumerate(self.helper_vars):
            if item is not None and other != index and helper.get() == item["label"]:
                helper.set(_NONE)
                for variable in self.strength_vars[other].values():
                    variable.set("")
        for half in _HALVES:
            if item is None:
                text = ""
            else:
                text = f"{item['default']:g}" if half in item["halves"] else "0"
            self.strength_vars[index][half].set(text)

    # ------------------------------------------------------------------ state

    @property
    def projection(self) -> dict[str, Any]:
        """The selected workflow's helpers and limits; empty for one that takes none."""

        return self._projection

    def rows(self) -> list[dict[str, str] | None]:
        """Each row's choice in its own place (``None``: that row is empty)."""

        rows: list[dict[str, str] | None] = []
        for helper, strengths in zip(self.helper_vars, self.strength_vars, strict=True):
            item = self._helper(helper.get())
            rows.append(
                None
                if item is None
                else {"helper": item["id"], **{h: strengths[h].get().strip() for h in _HALVES}}
            )
        return rows

    def value(self) -> list[dict[str, str]] | None:
        """The chosen slots, or ``None``: nothing chosen, or a workflow without helpers is selected."""

        return [row for row in self.rows() if row] or None

    def restore(self, value: Any) -> None:
        """Show a saved or re-run choice; anything not listed here is left out (the job is rebuilt from the form)."""

        self._new_clip = False
        self._write(value)
        self._on_change()

    def restore_saved(self, state: Mapping[str, Any]) -> None:
        """A saved form keeps its choice, "none" included. One saved on an engine without helpers said nothing."""

        if "helper_loras" in state or self._projection:
            self.restore(state.get("helper_loras"))

    def _write(self, value: Any) -> None:
        slots = [item for item in value or () if isinstance(item, Mapping)]
        helpers = {item["id"]: item for item in self._projection.get("helpers") or ()}
        self._writing = True
        try:
            for index, (helper, strengths) in enumerate(
                zip(self.helper_vars, self.strength_vars, strict=True)
            ):
                slot = slots[index] if index < len(slots) else {}
                item = helpers.get(slot.get("helper"))
                helper.set(item["label"] if item else _NONE)
                for half in _HALVES:
                    number = slot.get(half) if item else None
                    strengths[half].set("" if number in (None, "") else f"{float(number):g}")
        finally:
            self._writing = False

    def may_leave_out(self, engine: str, ask: Callable[[str, str], bool]) -> bool:
        """Before Queue: the hidden rows of an engine without helpers may still hold a choice, which would be left out
        of the job without a word. ``True`` when nothing is lost or the operator says to queue without them."""

        if self._projection or self._new_clip:
            return True  # the rows are sent, or hold only the last engine's untouched defaults
        names = [var.get() for var in self.helper_vars if var.get() != _NONE]
        return not names or ask(
            "Helper LoRAs",
            f"{engine} does not take helper LoRAs, so {' and '.join(names)} will not be used. "
            "Queue without them?",
        )

    def summary(self) -> list[str]:
        parts = []
        for slot in self.value() or ():
            item = next(i for i in self._projection["helpers"] if i["id"] == slot["helper"])
            strengths = "/".join(slot[half] or "default" for half in _HALVES)
            parts.append(f"helper {item['label']} {strengths}")
        return parts

    def _changed(self) -> None:
        if not self._writing:
            self._new_clip = False
            self._on_change()


__all__ = ["HelperLorasPanel"]
