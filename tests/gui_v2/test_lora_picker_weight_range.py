"""LORA-PICKER-RANGE: the PC slider reaches what each family's admission rule allows."""

from __future__ import annotations

import pytest

from src.gui.enhanced_slider import EnhancedSlider
from src.gui.widgets.lora_picker_panel import LoRAPickerPanel
from src.image_backends.forge_klein_lora import extract_lora_tags
from src.image_backends.lora_weight_range import lora_weight_range, lora_weight_refusal


def _bounds(panel: LoRAPickerPanel, name: str) -> tuple[float, float]:
    scale = panel._entry_widgets[name]["strength_slider"].slider
    return float(scale.cget("from")), float(scale.cget("to"))


def test_ranges_come_from_the_family_rules() -> None:
    assert lora_weight_range("sdxl") == (-2.0, 2.0)
    assert lora_weight_range("flux2_klein") == (0.0, 2.0)
    assert lora_weight_range("z_image") == (0.4, 1.0)
    assert lora_weight_range(None) == (0.0, 2.0)


def test_a_negative_tag_is_read_back_whole() -> None:
    tags, malformed = extract_lora_tags("a cat <lora:detail:-1.5>")

    assert not malformed
    assert [(tag.name, tag.weight) for tag in tags] == [("detail", -1.5)]


@pytest.mark.gui
def test_sliders_follow_the_family_and_never_rewrite_a_weight(tk_root) -> None:
    panel = LoRAPickerPanel(tk_root, defer_initial_scan=True)
    try:
        panel.set_loras([("Alpha", 0.8)])
        assert _bounds(panel, "Alpha") == (0.0, 2.0)

        panel.set_lora_family("sdxl")
        assert _bounds(panel, "Alpha") == (-2.0, 2.0)
        panel.set_loras([("Alpha", -1.5)])
        assert _bounds(panel, "Alpha") == (-2.0, 2.0)

        panel.set_lora_family("z_image")
        assert _bounds(panel, "Alpha") == (
            -1.5,
            1.0,
        )  # an out-of-range stored weight stays reachable
        assert panel.get_loras() == [("Alpha", pytest.approx(-1.5))]
    finally:
        panel.destroy()


def test_the_refusal_names_the_range_of_the_family() -> None:
    assert lora_weight_refusal("sdxl", -2.0) is None
    assert lora_weight_refusal("z_image", 0.4) is None
    assert lora_weight_refusal(None, 2.0) is None
    assert lora_weight_refusal("z_image", 0.3) == "Weight must be from 0.4 to 1."
    assert lora_weight_refusal("flux2_klein", 0.0) == "Weight must be above 0 and at most 2."
    for value in (float("nan"), float("inf"), float("-inf")):
        assert lora_weight_refusal("sdxl", value) == "Weight must be from -2 to 2."


def _type(slider: EnhancedSlider, text: str) -> None:
    slider.value_entry.delete(0, "end")
    slider.value_entry.insert(0, text)


@pytest.mark.gui
@pytest.mark.parametrize("typed", ["15", "-1", "0", "nan", "inf", "-inf", "", "much"])
def test_a_refused_weight_brings_back_the_last_good_one(tk_root, typed) -> None:
    changes: list[int] = []
    panel = LoRAPickerPanel(
        tk_root, on_change_callback=lambda: changes.append(1), defer_initial_scan=True
    )
    try:
        panel.set_loras([("Alpha", 0.8)])
        widgets = panel._entry_widgets["Alpha"]
        slider = widgets["strength_slider"]
        _type(slider, typed)
        slider._on_entry_commit()

        assert panel.get_loras() == [("Alpha", pytest.approx(0.8))]
        assert slider.value_entry.get() == "0.8"
        assert widgets["refusal_label"].cget("text") == "Weight must be above 0 and at most 2."
        assert widgets["refusal_label"].winfo_manager() == "grid"
        assert changes == []

        slider._on_entry_commit()  # leaving the box afterwards keeps the message
        assert widgets["refusal_label"].winfo_manager() == "grid"

        _type(slider, "1.5")
        slider._on_entry_commit()
        assert panel.get_loras() == [("Alpha", pytest.approx(1.5))]
        assert widgets["refusal_label"].winfo_manager() == ""
    finally:
        panel.destroy()


@pytest.mark.gui
def test_a_refused_value_never_reaches_the_weight_while_typed(tk_root) -> None:
    panel = LoRAPickerPanel(tk_root, defer_initial_scan=True)
    try:
        panel.set_loras([("Alpha", 0.8)])
        slider = panel._entry_widgets["Alpha"]["strength_slider"]
        _type(slider, "1.5")
        assert panel.get_loras() == [("Alpha", pytest.approx(1.5))]  # usable without Enter
        slider.value_entry.insert("end", "e3")
        assert panel.get_loras() == [("Alpha", pytest.approx(0.8))]
    finally:
        panel.destroy()


@pytest.mark.gui
def test_a_saved_weight_outside_the_range_is_left_exactly_as_it_is(tk_root) -> None:
    panel = LoRAPickerPanel(tk_root, defer_initial_scan=True)
    try:
        panel.set_loras([("Alpha", -1.234)])
        slider = panel._entry_widgets["Alpha"]["strength_slider"]
        slider._on_entry_commit()
        panel.set_lora_family("z_image")
        slider._on_entry_commit()

        assert slider.variable.get() == -1.234
        assert slider.value_entry.get() == "-1.234"

        _type(slider, "-1.234")  # typed back as it was
        slider._on_entry_commit()
        assert slider.variable.get() == -1.234

        _type(slider, "0.7")
        slider._on_entry_commit()
        assert slider.variable.get() == 0.7
    finally:
        panel.destroy()


@pytest.mark.gui
def test_a_slider_without_a_check_takes_any_typed_number(tk_root) -> None:
    seen: list[float] = []
    slider = EnhancedSlider(tk_root, from_=0, to=10, command=seen.append)
    try:
        _type(slider, "500")
        slider._on_entry_commit()

        assert slider.get_value() == 500.0
        assert seen == [500.0]
    finally:
        slider.destroy()
