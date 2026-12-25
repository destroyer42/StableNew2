"""Tests for AdvancedTxt2ImgStageCardV2."""

from __future__ import annotations

import tkinter as tk

import pytest

from src.gui.stage_cards_v2.advanced_txt2img_stage_card_v2 import AdvancedTxt2ImgStageCardV2
from src.gui.stage_cards_v2.txt2img_second_pass import show_hires_rows


@pytest.mark.gui
def test_advanced_txt2img_stage_card_creation(tk_root: tk.Tk) -> None:
    """Test that creating the card does not crash."""
    card = AdvancedTxt2ImgStageCardV2(tk_root, controller=None)
    assert card is not None
    assert card.winfo_exists()


@pytest.mark.gui
def test_advanced_txt2img_stage_card_refiner_slider_has_value_label(tk_root: tk.Tk) -> None:
    """Test that the refiner strength slider has an associated numeric label."""
    card = AdvancedTxt2ImgStageCardV2(tk_root, controller=None)

    # Check that _refiner_slider exists and is a LabeledSlider
    assert hasattr(card, "_refiner_slider")
    slider = card._refiner_slider

    # LabeledSlider should have a _value_label
    assert hasattr(slider, "_value_label")
    value_label = slider._value_label
    assert value_label.winfo_exists()

    # The label should show a percentage
    label_text = value_label.cget("text")
    assert "%" in label_text


@pytest.mark.gui
def test_advanced_txt2img_stage_card_refiner_slider_value_updates(tk_root: tk.Tk) -> None:
    """Test that updating the refiner slider variable causes the numeric label to change."""
    card = AdvancedTxt2ImgStageCardV2(tk_root, controller=None)

    slider = card._refiner_slider
    value_label = slider._value_label

    # Set initial value
    card.refiner_switch_var.set(50)
    tk_root.update_idletasks()

    label_text = value_label.cget("text")
    assert "50%" in label_text

    # Change value
    card.refiner_switch_var.set(75)
    tk_root.update_idletasks()

    label_text = value_label.cget("text")
    assert "75%" in label_text


@pytest.mark.gui
def test_advanced_txt2img_stage_card_hires_denoise_slider_has_value_label(tk_root: tk.Tk) -> None:
    """Test that the hires denoise slider has an associated numeric label."""
    card = AdvancedTxt2ImgStageCardV2(tk_root, controller=None)

    # Check that _hires_denoise_slider exists and is a LabeledSlider
    assert hasattr(card, "_hires_denoise_slider")
    slider = card._hires_denoise_slider

    # LabeledSlider should have a _value_label
    assert hasattr(slider, "_value_label")
    value_label = slider._value_label
    assert value_label.winfo_exists()


@pytest.mark.gui
def test_advanced_txt2img_stage_card_hires_denoise_slider_value_updates(tk_root: tk.Tk) -> None:
    """Test that updating the hires denoise slider variable causes the numeric label to change."""
    card = AdvancedTxt2ImgStageCardV2(tk_root, controller=None)

    slider = card._hires_denoise_slider
    value_label = slider._value_label

    # Set initial value
    card.hires_denoise_var.set(0.35)
    tk_root.update_idletasks()

    label_text = value_label.cget("text")
    assert "0.35" in label_text

    # Change value
    card.hires_denoise_var.set(0.70)
    tk_root.update_idletasks()

    label_text = value_label.cget("text")
    assert "0.70" in label_text


@pytest.mark.gui
def test_a_loaded_step_count_above_the_maximum_is_kept(tk_root: tk.Tk) -> None:
    """A saved preset from an earlier maximum is shown as it is, not clamped behind the operator's back."""
    card = AdvancedTxt2ImgStageCardV2(tk_root, controller=None)

    card.load_from_config({"txt2img": {"steps": 180}})
    tk_root.update_idletasks()

    assert card.to_config_dict()["txt2img"]["steps"] == 180


@pytest.mark.gui
def test_hidden_hires_rows_keep_the_stored_switch_and_reach_no_job(tk_root: tk.Tk) -> None:
    card = AdvancedTxt2ImgStageCardV2(tk_root, controller=None)
    card.hires_enabled_var.set(True)
    show_hires_rows(card, False)
    assert card._hires_frame.winfo_manager() == ""
    assert card.to_stage_local_config_dict()["txt2img"]["enable_hr"] is False
    assert card.to_config_dict()["txt2img"]["enable_hr"] is False
    assert card.hires_enabled_var.get() is True
    show_hires_rows(card, True)
    assert card._hires_frame.winfo_manager() == "grid"
    assert card.to_stage_local_config_dict()["txt2img"]["enable_hr"] is True
