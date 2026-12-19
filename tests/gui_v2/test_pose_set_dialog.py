"""REFPACK-POSE-SET: the "Make pose set" dialog chooses poses, angles and size and calls the one maker."""

from __future__ import annotations

import pytest

from src.conditioning import pose_draw
from src.conditioning.openpose_library import PoseSetResult
from src.gui.widgets.controlnet_units_panel import ControlNetUnitsPanel
from src.gui.widgets.pose_set_dialog import PoseSetDialog, result_text


def test_result_text_counts() -> None:
    text = result_text(PoseSetResult(("a",), ("b", "c"), ()))
    assert text.startswith("1 new, 2 already there, 0 redrawn")


@pytest.mark.gui
def test_dialog_passes_the_choice_to_the_maker(tk_root) -> None:
    calls: list[tuple] = []
    done: list[int] = []

    def maker(bodies, angles, size, registry_factory=None):
        calls.append((bodies, angles, size))
        return PoseSetResult(("x",), (), ())

    dialog = PoseSetDialog(tk_root, maker=maker, on_done=lambda: done.append(1))
    try:
        for key in list(dialog.body_vars)[2:]:
            dialog.body_vars[key].set(False)
        for angle in pose_draw.ANGLES:
            dialog.angle_vars[angle].set(angle in {(0, 0), (30, 0)})
        dialog.width_var.set("512")
        dialog.height_var.set("683")
        assert dialog.choice() == (["stand", "apose"], [(0, 0), (30, 0)], (512, 683))
        dialog.width_var.set("10")
        dialog.make()
        assert not calls and "pixels" in dialog.status_var.get()
    finally:
        dialog.destroy()


@pytest.mark.gui
def test_panel_has_a_make_pose_set_button(tk_root) -> None:
    panel = ControlNetUnitsPanel(tk_root, registry_factory=lambda: None, lazy=True)
    try:
        assert panel.pose_set_button.cget("text").startswith("Make pose set")
    finally:
        panel.destroy()
