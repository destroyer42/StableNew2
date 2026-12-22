"""LORA-PICKER-RANGE: the PC slider reaches what each family's admission rule allows."""

from __future__ import annotations

import pytest

from src.gui.widgets.lora_picker_panel import LoRAPickerPanel
from src.image_backends.forge_klein_lora import extract_lora_tags
from src.image_backends.lora_weight_range import lora_weight_range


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
