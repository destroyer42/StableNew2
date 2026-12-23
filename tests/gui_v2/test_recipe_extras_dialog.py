"""MODEL-RECIPE-EXTRAS: the editor window hands back what was typed and shows a refusal."""

from __future__ import annotations

import tkinter as tk

import pytest

from src.generation_profiles.extras import RecipeExtras
from src.gui.views.recipe_extras_dialog import RecipeExtrasDialog
from src.gui_v2.recipe_extras_view import RecipeEdit


@pytest.mark.gui
def test_editor_round_trip_and_refusal(tk_root: tk.Tk):
    saved = []
    answers = [(False, "LoRA 'detail' was not found."), (True, "")]

    def save(name, extras):
        saved.append((name, extras))
        return answers.pop(0)

    extras = RecipeExtras("golden light", "", (("detail", 0.6),))
    edit = RecipeEdit("m", "Glow", True, extras, False, ("This model takes no negative prompt.",))
    dialog = RecipeExtrasDialog(tk_root, edit, save, start_scan=False)
    assert "no negative prompt" in str(dialog.message.cget("text"))
    assert str(dialog.negative_text.cget("state")) == "disabled"
    dialog.save()
    assert "not found" in str(dialog.message.cget("text"))
    dialog.save()
    assert saved == [("Glow", extras)] * 2 and not dialog.winfo_exists()
