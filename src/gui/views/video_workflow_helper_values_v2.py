"""VARY-HELPERS: one value of "Which helper" or a helper strength in the Try variants card.

Presentation only: it offers the same helpers, halves and limits as the Helper LoRAs rows and hands back the plain
text the experiment takes (a helper id or ``none``; ``high/low``).  What is allowed is decided by the validator.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Mapping, Sequence
from tkinter import ttk
from typing import Any

from src.video import experiment_helper_variants as helper_variants

_HALVES = ("high", "low")


def build_helper_value(
    master: tk.Misc,
    control: Mapping[str, Any],
    raw: str,
    *,
    projection: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any] | None],
    on_change: Callable[[str], None],
) -> Any:
    helpers = projection["helpers"]
    if control["kind"] == "helper":
        ids = {helper_variants.NONE_WORDS: helper_variants.NO_HELPER}
        ids.update({item["label"]: item["id"] for item in helpers})
        shown = next((label for label, found in ids.items() if found == raw), "")
        variable = tk.StringVar(master=master, value=shown)
        combo = ttk.Combobox(
            master,
            textvariable=variable,
            values=list(ids),
            state="readonly",
            style="Dark.TCombobox",
            width=30,
        )
        combo.bind("<<ComboboxSelected>>", lambda _e: on_change(ids[variable.get()]), add="+")
        combo._experiment_var = variable  # keep the variable alive with the widget
        return combo

    row = rows[helper_variants.slot_index(control["name"])] or {}
    item = next((found for found in helpers if found["id"] == row.get("helper")), None)
    frame = ttk.Frame(master, style="Panel.TFrame")
    ttk.Label(
        frame, text=item["label"] if item else "Choose a helper first.", style="Muted.TLabel"
    ).grid(row=0, column=0, sticky="w")
    parts = dict(zip(_HALVES, raw.split("/"), strict=False)) if raw else {}
    variables: dict[str, tk.StringVar] = {}

    def changed(*_args: Any) -> None:
        texts = [variables[half].get().strip() for half in _HALVES]
        typed = any(text for half, text in zip(_HALVES, texts, strict=True) if _has(half))
        on_change("/".join(texts) if typed else "")

    def _has(half: str) -> bool:
        return item is None or half in item["halves"]

    for position, half in enumerate(_HALVES):
        ttk.Label(frame, text=f"{half} noise", style="Muted.TLabel").grid(
            row=0, column=1 + 2 * position, sticky="e", padx=(10, 4)
        )
        variable = tk.StringVar(master=frame, value=parts.get(half, "" if _has(half) else "0"))
        variables[half] = variable
        ttk.Entry(
            frame,
            textvariable=variable,
            style="Dark.TEntry",
            width=5,
            state="normal" if _has(half) else "disabled",
        ).grid(row=0, column=2 + 2 * position, sticky="w")
        variable.trace_add("write", changed)
    frame._experiment_vars = variables
    return frame


__all__ = ["build_helper_value"]
