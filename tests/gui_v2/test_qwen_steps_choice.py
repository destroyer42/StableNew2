"""QWEN20-STEPS-CHOICE on the PC: Qwen-Image 20B offers fast (8 steps), full (20) or best (40); no other model changes."""

from __future__ import annotations

import tkinter as tk

import pytest

from src.assets.compatibility import CompatibilityProfile, CompatibilityStatus, ModelFamily
from src.gui.base_generation_panel_v2 import BaseGenerationPanelV2
from src.image_backends.comfy_qwen_image_catalog import QWEN_IMAGE_LIGHTNING_8_STEP
from src.image_backends.comfy_qwen_image_profile import install_qwen_structure_lookup
from src.image_backends.qwen_step_choices import QWEN_IMAGE_20B_STEP_CHOICES

SDXL = "sdxl_a.safetensors"
QWEN = "qwen_image_fp8_e4m3fn.safetensors"
QWEN_21 = "qwen_image_2.1_int8_convrot.safetensors"
_QWEN_EVIDENCE = CompatibilityProfile(
    CompatibilityStatus.RESOLVED,
    ModelFamily.QWEN_IMAGE,
    (),
    checkpoint_architecture="qwen_image_20b_fp8",
)
FAST, FULL, BEST = (label for _, label in QWEN_IMAGE_20B_STEP_CHOICES)


@pytest.fixture(autouse=True)
def qwen_20b_known():
    """The installed app knows Qwen-Image 20B by the file's structure; here by its name."""

    previous = install_qwen_structure_lookup(lambda name: name == QWEN)
    yield
    install_qwen_structure_lookup(previous)


def _panel(root: tk.Tk) -> BaseGenerationPanelV2:
    panel = BaseGenerationPanelV2(root, models=[SDXL, QWEN, QWEN_21], samplers=["Euler"])
    projection = panel._model_policy_projection
    projection._backend_id_provider = lambda: "comfyui"
    projection._family_lookup = {QWEN: _QWEN_EVIDENCE}.get
    projection.refresh()
    panel.model_var.set(SDXL)
    panel.steps_var.set(30)
    return panel


def _shown(panel: BaseGenerationPanelV2) -> tuple[bool, bool]:
    return bool(panel._steps_choice.combo.grid_info()), bool(panel._steps_spin.grid_info())


def _pick(panel: BaseGenerationPanelV2, label: str) -> None:
    panel._steps_choice.combo.set(label)
    panel._steps_choice.combo.event_generate("<<ComboboxSelected>>")


def test_qwen_20b_starts_fast_takes_best_and_goes_back(tk_root: tk.Tk) -> None:
    panel = _panel(tk_root)
    try:
        assert _shown(panel) == (False, True)
        panel.model_var.set(QWEN)
        combo = panel._steps_choice.combo
        assert _shown(panel) == (True, False)
        assert (panel.steps_var.get(), combo.get(), tuple(combo["values"])) == (
            8,
            FAST,
            (FAST, FULL, BEST),
        )
        note = panel._steps_choice.note
        assert note.grid_info() and note.cget("text") == QWEN_IMAGE_LIGHTNING_8_STEP.negative_note
        _pick(panel, FULL)
        assert panel.steps_var.get() == 20 and not note.grid_info()
        _pick(panel, BEST)
        assert panel.steps_var.get() == 40 and not note.grid_info()
        _pick(panel, FAST)
        assert panel.steps_var.get() == 8 and note.grid_info()
        _pick(panel, BEST)
        panel.model_var.set(SDXL)
        assert panel.steps_var.get() == 30 and _shown(panel) == (False, True)
        panel.model_var.set(QWEN)
        assert panel.steps_var.get() == 40  # the choice made earlier in this session
    finally:
        panel.destroy()


def test_a_recipe_that_names_its_own_steps_keeps_them(tk_root: tk.Tk) -> None:
    panel = _panel(tk_root)
    try:
        panel.apply_profile_values({"model": QWEN, "steps": 32})
        assert panel.steps_var.get() == 32
        assert panel._steps_choice.combo.get() == "32 steps"
    finally:
        panel.destroy()


def test_qwen_image_21_has_no_choice(tk_root: tk.Tk) -> None:
    panel = _panel(tk_root)
    try:
        panel.model_var.set(QWEN_21)
        assert not panel._steps_choice.combo.grid_info()
    finally:
        panel.destroy()
