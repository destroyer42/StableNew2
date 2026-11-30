"""The GUI shows Z-Image Turbo's locked fields read-only with the reason, and gives the operator's values back."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from types import SimpleNamespace

import pytest

from src.gui.model_policy_panel_projection import ModelPolicyPanelProjection
from src.gui.sampling_lock_stage_projection import SamplingLockStageProjection
from tests.gui_v2.test_zimage_policy_projection import Var, Widget

TURBO = "zImageTurbo_finetune.safetensors"  # a Turbo checkpoint without an exact profile


def _panel():
    panel = SimpleNamespace(
        **{
            name: Var(value)
            for name, value in {
                "model_var": "sdxl",
                "sampler_var": "DPM++ 2M",
                "scheduler_var": "Karras",
                "steps_var": 30,
                "cfg_var": 7.0,
                "vae_var": "",
                "width_var": "1024",
                "height_var": "1024",
                "resolution_preset_var": "",
            }.items()
        }
    )
    for name in (
        "_sampler_combo",
        "_scheduler_combo",
        "_steps_spin",
        "_cfg_spin",
        "_vae_combo",
        "_width_combo",
        "_height_combo",
    ):
        setattr(panel, name, Widget(state="normal"))
    panel._preset_combo = Widget(values=())
    panel._helper_label = Widget(text="")
    panel._preset_map, panel._preset_reverse_map = {}, {}
    return panel


def test_base_generation_shows_the_locked_values_read_only_with_the_reason():
    panel = _panel()
    projection = ModelPolicyPanelProjection(
        panel, backend_id_provider=lambda: "forge_webui", family_lookup=lambda _: None
    )
    panel.model_var.set(TURBO)
    projection.refresh()
    assert (
        panel.sampler_var.get(),
        panel.scheduler_var.get(),
        panel.steps_var.get(),
        panel.cfg_var.get(),
    ) == (
        "Euler",
        "Beta",
        9,
        1.0,
    )
    for widget in ("_sampler_combo", "_scheduler_combo", "_steps_spin", "_cfg_spin"):
        assert getattr(panel, widget)["state"] == "disabled"
    assert panel._vae_combo["state"] == "normal"  # size and VAE are not locked
    assert "Locked by the Z-Image Turbo profile" in panel._helper_label["text"]
    panel.model_var.set("sdxl")
    projection.refresh()
    assert (panel.steps_var.get(), panel.cfg_var.get(), panel._cfg_spin["state"]) == (
        30,
        7.0,
        "normal",
    )


@pytest.fixture
def root():
    try:
        window = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    window.withdraw()
    yield window
    window.destroy()


def _card(root, controls):
    card = SimpleNamespace(body_frame=ttk.Frame(root))
    for row, (name, variable) in enumerate(controls):
        widget = ttk.Combobox(card.body_frame, textvariable=variable, values=("a", "b"))
        widget.grid(row=row, column=1, sticky="ew")
        setattr(card, name, widget)
    card.after_idle = card.body_frame.after_idle
    return card


def _texts(frame):
    return [
        str(child.cget("text")) for child in frame.winfo_children() if isinstance(child, ttk.Label)
    ]


def test_img2img_controls_become_read_only_and_keep_the_operators_values(root):
    sampler, steps, cfg = (
        tk.StringVar(root, "DPM++ 2M"),
        tk.StringVar(root, "30"),
        tk.StringVar(root, "7"),
    )
    card = _card(root, [("sampler_combo", sampler), ("steps_combo", steps), ("cfg_slider", cfg)])
    projection = SamplingLockStageProjection(
        SimpleNamespace(stage_cards_panel=SimpleNamespace(img2img_card=card))
    )

    projection.apply(SimpleNamespace(model_name=TURBO))

    assert not card.sampler_combo.winfo_manager()  # replaced by the read-only value
    texts = _texts(card.body_frame)
    assert {"Euler (locked)", "9 (locked)", "1 (locked)"} <= set(texts)
    assert any(
        "Z-Image Turbo profile: sampler, scheduler, steps and CFG are locked" in text
        for text in texts
    )
    assert (sampler.get(), steps.get(), cfg.get()) == ("DPM++ 2M", "30", "7")

    projection.apply(SimpleNamespace(model_name="sdxl"))

    assert card.sampler_combo.winfo_manager() == "grid"
    assert not _texts(card.body_frame)


def test_adetailer_follows_its_own_checkpoint_choice(root):
    variables = {
        name: tk.StringVar(root, "x") for name in ("face_sampler", "face_steps", "face_cfg")
    }
    card = SimpleNamespace(
        body_frame=ttk.Frame(root), stage_model_override_var=tk.StringVar(root, "")
    )
    card._face_widgets, card._hand_widgets = [], []
    for row, (name, variable) in enumerate(variables.items()):
        setattr(card, f"{name}_var", variable)
        widget = ttk.Combobox(card.body_frame, textvariable=variable)
        widget.grid(row=row, column=1)
        card._face_widgets.append(widget)
    card.after_idle = card.body_frame.after_idle
    card._normalize_stage_model_override = lambda value: "" if value == "Inherit" else value
    projection = SamplingLockStageProjection(
        SimpleNamespace(stage_cards_panel=SimpleNamespace(adetailer_card=card))
    )

    projection.apply(SimpleNamespace(model_name="sdxl"))
    assert card._face_widgets[0].winfo_manager() == "grid"

    card.stage_model_override_var.set(TURBO)
    root.update()
    assert not card._face_widgets[0].winfo_manager()
    assert "9 (locked)" in _texts(card.body_frame)

    card.stage_model_override_var.set("Inherit")
    root.update()
    assert card._face_widgets[0].winfo_manager() == "grid"


def test_a_tweaked_rerun_shows_steps_and_cfg_as_fixed(monkeypatch):
    from src.pipeline.history_variation_compiler import (
        HistoryVariationDraft,
        inherited_settings_summary,
        variation_lock,
    )
    from src.pipeline.job_builder_v2 import JobBuilderV2

    monkeypatch.setattr(
        "src.image_backends.image_backend_types.configured_image_backend_id", lambda: "forge_webui"
    )
    record = JobBuilderV2().build_jobs(
        base_config={"model": TURBO, "prompt": "a teapot", "seed": 1, "txt2img": {"model": TURBO}}
    )[0]
    draft = HistoryVariationDraft.from_source(record)
    assert variation_lock(record) is not None and not draft.negative_editable
    assert dict(inherited_settings_summary(record))["Sampler / scheduler"] == (
        "Euler / Beta (locked by the Z-Image Turbo profile)"
    )
