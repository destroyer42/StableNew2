"""The character dialog's lists are in the pickers' order; what a form starts on does not follow it."""

from __future__ import annotations

from tkinter import ttk

from src.gui import character_dialog


def _boxes(widget):
    for child in widget.winfo_children():
        if isinstance(child, ttk.Combobox):
            yield child
        yield from _boxes(child)


def test_the_lists_are_sorted_and_the_start_values_stay(tk_root, monkeypatch) -> None:
    monkeypatch.setattr(character_dialog, "CLASS_WORDS", ("zed", "Mira 10", "mira 2", "anna"))
    dialog = character_dialog.CharacterDialog(tk_root, None, on_save=lambda values, new: None)
    try:
        words = next(box for box in _boxes(dialog) if "anna" in box.cget("values"))

        assert list(words.cget("values")) == ["anna", "mira 2", "Mira 10", "zed"]
        assert dialog.class_word_var.get() == ""
        assert dialog.content_var.get() == character_dialog.CONTENT_RATINGS[0]
    finally:
        dialog.destroy()
