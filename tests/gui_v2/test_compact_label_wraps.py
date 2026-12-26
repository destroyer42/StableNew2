"""The compact Pipeline layout caps label wraps without squeezing blank or short labels (PIPE-QUEUE-WRAP)."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

import pytest

from src.gui.layout_v2 import apply_compact_label_wraps
from tests.helpers.hidden_test_windows import keep_hit_testable

LONG_TEXT = "Sampler DPM++ 2M: from the Pipeline page (the pack says automatic) " * 3


@pytest.mark.gui
@pytest.mark.parametrize("first_text", ["", "Off"])
def test_blank_or_short_label_keeps_the_compact_cap_when_its_text_arrives(
    tk_root: tk.Tk, first_text: str
) -> None:
    keep_hit_testable(tk_root)
    tk_root.deiconify()
    tk_root.geometry("500x400")
    label = ttk.Label(tk_root, text=first_text, wraplength=440)
    label.pack(anchor=tk.W)
    tk_root.update()

    apply_compact_label_wraps(tk_root, True, 240)
    apply_compact_label_wraps(tk_root, True, 240)  # a resize fits again
    label.configure(text=LONG_TEXT)
    tk_root.update()

    assert int(str(label.cget("wraplength"))) == 240
    assert label.winfo_width() > 180

    apply_compact_label_wraps(tk_root, False, 240)
    assert int(str(label.cget("wraplength"))) == 440


@pytest.mark.gui
def test_label_in_a_narrow_slot_still_wraps_to_the_slot_on_every_fit(tk_root: tk.Tk) -> None:
    keep_hit_testable(tk_root)
    tk_root.deiconify()
    tk_root.geometry("500x400")
    slot = ttk.Frame(tk_root, width=150, height=300)
    slot.pack(anchor=tk.W)
    slot.pack_propagate(False)
    label = ttk.Label(slot, text=LONG_TEXT, wraplength=440)
    label.pack(anchor=tk.W)
    tk_root.update()

    for _ in range(2):
        apply_compact_label_wraps(tk_root, True, 240)
        tk_root.update()
        assert int(str(label.cget("wraplength"))) == label.winfo_width() == 150
