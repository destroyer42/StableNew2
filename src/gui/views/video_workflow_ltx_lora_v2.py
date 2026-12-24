"""VIDEO-LORA-LTX25: the LTX-2 LoRA row in the Video Workflow tab's Advanced fold.

Presentation only: it lists the local LoRAs that say they were made for LTX-2 / LTX-2.5 (``available_ltx_loras``, the
same list the phone is given) and hands the choice to the form as plain values.  Validation and freezing stay in
``src.video.ltx25_loras``.  Hidden for a workflow version without the slot; nothing is submitted then.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Mapping
from tkinter import ttk
from types import SimpleNamespace
from typing import Any

from src.gui.help_tooltip import attach_help
from src.utils.picker_order import in_picker_order
from src.video.ltx25_loras import available_ltx_loras, ltx_lora_projection

_NONE = "None"


class LtxLoraPanel(ttk.Frame):
    def __init__(
        self,
        parent: Any,
        *,
        on_change: Callable[[], None],
        loader: Callable[[], list[dict[str, Any]]] = available_ltx_loras,
    ) -> None:
        super().__init__(parent, style="Panel.TFrame")
        self._on_change = on_change
        self._loader = loader
        self._projection: dict[str, Any] = {}
        self._writing = False
        #: The hash a restored choice ran with; picking in the list (the same name too) lets it go.
        self._sha256 = ""
        ttk.Label(self, text="LTX LoRA", style="Dark.TLabel").grid(row=0, column=0, sticky="w")
        self.name_var = tk.StringVar(master=self, value=_NONE)
        self.combo = ttk.Combobox(
            self, textvariable=self.name_var, state="readonly", style="Dark.TCombobox", width=40
        )
        self.combo.grid(row=1, column=0, sticky="w", pady=(2, 0))
        attach_help(self.combo, "video.ltx_lora")
        ttk.Label(self, text="strength", style="Muted.TLabel").grid(
            row=1, column=1, sticky="e", padx=(10, 4), pady=(2, 0)
        )
        self.strength_var = tk.StringVar(master=self, value="")
        self.strength_entry = ttk.Entry(
            self, textvariable=self.strength_var, style="Dark.TEntry", width=5
        )
        self.strength_entry.grid(row=1, column=2, sticky="w", pady=(2, 0))
        self.note_var = tk.StringVar(master=self, value="")
        ttk.Label(
            self, textvariable=self.note_var, style="Muted.TLabel", wraplength=520, justify="left"
        ).grid(row=2, column=0, columnspan=4, sticky="w", pady=(2, 0))
        self.name_var.trace_add("write", lambda *_a: self._picked())
        self.strength_var.trace_add("write", lambda *_a: self._changed())

    def apply(self, workflow: Mapping[str, Any] | None) -> None:
        """Offer the LoRAs the selected workflow version takes, or hide the row.  A choice is kept while hidden."""

        self._projection = ltx_lora_projection(SimpleNamespace(**(workflow or {}))) or {}
        if not self._projection:
            self.grid_remove()
            return
        try:
            found = self._loader()
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            RuntimeError,
        ):  # a registry that cannot be read leaves the list empty, never the form
            found = []
        fitting = [row["name"] for row in found if row["fits"]]
        hidden = len(found) - len(fitting)
        self.combo.configure(values=[_NONE, *in_picker_order(fitting)])
        extra = (
            f" {hidden} other LoRA(s) are not listed: their files do not say LTX-2."
            if hidden
            else ""
        )
        empty = "" if fitting else " No LoRA made for LTX-2 was found."
        self.note_var.set(
            f"One LoRA, strength {self._projection['minimum']:g} to {self._projection['maximum']:g}."
            f"{empty}{extra} {self._projection['licence_note']}"
        )
        self.grid()

    def _picked(self) -> None:
        if not self._writing:
            self._sha256 = ""
            self.strength_var.set(
                "" if self.name_var.get() == _NONE else f"{self._projection.get('default', 1.0):g}"
            )
        self._changed()

    @property
    def projection(self) -> dict[str, Any]:
        return self._projection

    def value(self) -> list[dict[str, str]] | None:
        """The chosen slot, or ``None``: nothing chosen, or a workflow without the slot is selected."""

        name = self.name_var.get()
        if not self._projection or name == _NONE:
            return None
        slot = {"name": name, "strength": self.strength_var.get().strip()}
        return [{**slot, "sha256": self._sha256} if self._sha256 else slot]

    def restore(self, value: Any) -> None:
        slots = [item for item in value or () if isinstance(item, Mapping)]
        self._writing = True
        self._sha256 = str(slots[0].get("sha256") or "") if slots else ""
        try:
            if slots:
                values = list(self.combo.cget("values") or ())
                chosen = str(slots[0].get("name"))
                if chosen not in values:
                    self.combo.configure(values=in_picker_order([*values, chosen], top=(_NONE,)))
                self.name_var.set(chosen)
                number = slots[0].get("strength")
                self.strength_var.set("" if number in (None, "") else f"{float(number):g}")
            else:
                self.name_var.set(_NONE)
                self.strength_var.set("")
        finally:
            self._writing = False
        self._changed()

    def summary(self) -> list[str]:
        if not self._projection and self.name_var.get() != _NONE:
            return [f"LoRA {self.name_var.get()} not used: this engine takes none"]
        slots = self.value() or []
        return [f"LoRA {slots[0]['name']} {slots[0]['strength'] or 'default'}"] if slots else []

    def _changed(self) -> None:
        if not self._writing:
            self._on_change()


__all__ = ["LtxLoraPanel"]
