"""Apply shared Tk grid rules and reversible compact layout adjustments to workspace widgets."""

from __future__ import annotations

import tkinter as tk
import weakref
from collections.abc import Callable, Mapping, Sequence
from tkinter import ttk
from typing import cast

from src.gui.zone_map_v2 import get_root_columns, get_root_rows


def configure_root_grid(root: tk.Tk) -> None:
    """Configure the main grid using the declarative zone map."""
    for row in get_root_rows():
        root.rowconfigure(row["index"], weight=row.get("weight", 0), minsize=row.get("minsize", 0))
    for column in get_root_columns():
        root.columnconfigure(
            column["index"], weight=column.get("weight", 0), minsize=column.get("minsize", 0)
        )


def configure_grid_columns(widget: tk.Misc, column_specs: Sequence[Mapping[str, int]]) -> None:
    """Apply shared grid column sizing rules to a widget."""
    for spec in column_specs:
        widget.columnconfigure(
            int(spec["index"]),
            weight=int(spec.get("weight", 0)),
            minsize=int(spec.get("minsize", 0)),
        )


# Normal minsizes of the grid columns lowered by apply_compact_column_minsizes, per widget, so they can be restored.
_COMPACT_ORIGINAL_MINSIZES: weakref.WeakKeyDictionary[tk.Misc, dict[int, int]] = (
    weakref.WeakKeyDictionary()
)


def apply_compact_column_minsizes(
    root_widget: tk.Misc,
    compact: bool,
    compact_minsize: Callable[[int], int],
) -> int:
    """Reversibly lower (or restore) the grid-column minimums in ``root_widget``'s subtree.

    Responsive reflow without moving, recreating or re-parenting any widget: every grid column that declares a minimum
    is shrunk to ``compact_minsize(original)`` while ``compact`` and restored to its recorded original otherwise, so
    toggling in both directions is lossless and idempotent. Returns the number of columns changed.
    """
    changed = 0
    stack: list[tk.Misc] = [root_widget]
    while stack:
        widget = stack.pop()
        stack.extend(widget.winfo_children())
        try:
            column_count = int(widget.grid_size()[0])
        except (tk.TclError, ValueError):
            continue
        originals = _COMPACT_ORIGINAL_MINSIZES.setdefault(widget, {})
        for index in range(column_count):
            try:
                current = int(widget.columnconfigure(index)["minsize"])
            except (tk.TclError, ValueError, TypeError):
                continue
            if compact:
                original = originals.get(index, current)
                target = int(compact_minsize(original))
                if target == original:
                    continue
                originals[index] = original
                if current != target:
                    widget.columnconfigure(index, minsize=target)
                    changed += 1
            elif index in originals:
                original = originals.pop(index)
                if current != original:
                    widget.columnconfigure(index, minsize=original)
                    changed += 1
    return changed


# Normal wraplengths of the labels capped by apply_compact_label_wraps, per widget, so they can be restored.
_COMPACT_ORIGINAL_WRAPS: weakref.WeakKeyDictionary[tk.Misc, int] = weakref.WeakKeyDictionary()


_MIN_COMPACT_WRAPLENGTH = 60


def apply_compact_label_wraps(root_widget: tk.Misc, compact: bool, wraplength_cap: int) -> int:
    """Reversibly cap (or restore) the wraplength of every label in ``root_widget``'s subtree.

    Only labels whose wrap exceeds ``wraplength_cap`` are touched; their normal wrap is recorded and restored when
    ``compact`` is false. Labels the cap still leaves cut off by a narrower slot are wrapped to that slot instead.
    Returns the number of labels changed.
    """
    changed = 0
    capped: list[tuple[ttk.Label, int]] = []  # (label, its wrap before this call)
    stack: list[tk.Misc] = [root_widget]
    while stack:
        widget = stack.pop()
        stack.extend(widget.winfo_children())
        if widget.winfo_class() not in ("TLabel", "Label"):
            continue
        try:
            current = int(str(widget.cget("wraplength")))
        except (tk.TclError, ValueError):
            continue
        if compact:
            original = _COMPACT_ORIGINAL_WRAPS.get(widget, current)
            if original <= wraplength_cap:
                continue
            _COMPACT_ORIGINAL_WRAPS[widget] = original
            capped.append((cast(ttk.Label, widget), current))
            if current != wraplength_cap:
                widget.configure(wraplength=wraplength_cap)
        elif widget in _COMPACT_ORIGINAL_WRAPS:
            original = _COMPACT_ORIGINAL_WRAPS.pop(widget)
            if current != original:
                widget.configure(wraplength=original)
                changed += 1
    if capped:
        root_widget.update_idletasks()  # the slots are measured with every label at the cap
    for label, before in capped:
        # A label narrower than its own text asks for is cut off. A blank or short one is only as wide as its text,
        # which says nothing about its slot.
        slot = label.winfo_width()
        target = wraplength_cap
        if 1 < slot < min(label.winfo_reqwidth(), wraplength_cap):
            target = max(slot, _MIN_COMPACT_WRAPLENGTH)
            label.configure(wraplength=target)
        if before != target:
            changed += 1
    return changed


_ACTIONABLE_CLASSES = (
    ttk.Button,
    ttk.Combobox,
    ttk.Entry,
    ttk.Spinbox,
    ttk.Checkbutton,
    ttk.Radiobutton,
)


def measure_horizontal_extent(content: tk.Misc, viewport_width: int) -> tuple[int, int]:
    """(required_width, available_width) of ``content`` inside a viewport that never scrolls horizontally.

    ``required_width`` is the rightmost edge of any mapped actionable control, measured from the content's left edge, so
    a control wider than its viewport shows up as ``required_width > available_width``. A control that sits inside an
    intermediate container narrower than the control (a grid cell or a fixed pane clips it) is reported by the width it
    overruns that container by, added to its own right edge, so a clipped control is never counted as fitting.
    Callers should ``update_idletasks`` first so the geometry is realized.
    """
    origin = content.winfo_rootx()
    required = 0
    stack: list[tuple[tk.Misc, int]] = [(content, 10**9)]
    while stack:
        widget, clip_right = stack.pop()
        child_clip = clip_right if widget is content else min(clip_right, widget.winfo_rootx() + widget.winfo_width())
        stack.extend((child, child_clip) for child in widget.winfo_children())
        if isinstance(widget, _ACTIONABLE_CLASSES) and widget.winfo_ismapped() and widget.winfo_width() > 1:
            right = widget.winfo_rootx() + widget.winfo_width()
            required = max(required, right - origin + max(0, right - clip_right))
    return required, int(viewport_width)


def apply_compact_layout_hooks(root_widget: tk.Misc, compact: bool) -> int:
    """Call ``set_compact_layout(compact)`` on every widget in the subtree that offers it (a presentation-only hook)."""
    called = 0
    stack: list[tk.Misc] = [root_widget]
    while stack:
        widget = stack.pop()
        stack.extend(widget.winfo_children())
        hook = getattr(widget, "set_compact_layout", None)
        if callable(hook):
            hook(compact)
            called += 1
    return called
