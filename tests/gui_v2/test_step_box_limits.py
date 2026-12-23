"""HIRES-STEPS-LIMIT: every step box offers the shared step limit, and a saved value above it is kept."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import ttk

import pytest

from src.gui.stage_cards_v2.advanced_txt2img_stage_card_v2 import AdvancedTxt2ImgStageCardV2
from src.gui.views.photo_optimize_tab_frame_v2 import PhotoOptimizeTabFrameV2
from src.photo_optimize.store import PhotoOptimizeStore
from src.utils import shared_ranges as ranges


def _spinbox_for(widget: tk.Misc, variable: tk.Variable) -> ttk.Spinbox:
    stack = [widget]
    while stack:
        found = stack.pop()
        if isinstance(found, ttk.Spinbox) and str(found.cget("textvariable")) == str(variable):
            return found
        stack.extend(found.winfo_children())
    raise AssertionError(f"no spin box for {variable}")


@pytest.mark.gui
def test_the_hires_step_box_offers_the_shared_step_limit(tk_root: tk.Tk) -> None:
    card = AdvancedTxt2ImgStageCardV2(tk_root, controller=None)

    assert float(card.hires_steps_spin.cget("to")) == ranges.MAX_STEPS


@pytest.mark.gui
def test_a_saved_hires_step_count_above_the_limit_is_not_changed(tk_root: tk.Tk) -> None:
    card = AdvancedTxt2ImgStageCardV2(tk_root, controller=None)

    card.load_from_config({"txt2img": {"enable_hr": True, "hr_second_pass_steps": 180}})
    tk_root.update_idletasks()

    assert card.hires_steps_var.get() == 180
    assert card.to_config_dict()["txt2img"]["hr_second_pass_steps"] == 180


@pytest.mark.gui
def test_the_photo_step_boxes_offer_the_shared_step_limit(tk_root: tk.Tk, tmp_path: Path) -> None:
    tab = PhotoOptimizeTabFrameV2(tk_root, store=PhotoOptimizeStore(tmp_path / "photo_optimize"))
    try:
        for variable in (tab.img2img_steps_var, tab.adetailer_steps_var, tab.upscale_steps_var):
            assert float(_spinbox_for(tab, variable).cget("to")) == ranges.MAX_STEPS
    finally:
        tab.destroy()
