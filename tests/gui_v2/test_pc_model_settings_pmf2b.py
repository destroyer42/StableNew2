"""PMF-2B: the PC shows only the settings and stages the chosen model uses, by the same reading as the phone."""

from __future__ import annotations

import tkinter as tk
from types import SimpleNamespace

import pytest

from src.app.phone_control import pack_settings, run_pack
from src.gui.base_generation_panel_v2 import BaseGenerationPanelV2
from src.gui.views.stage_cards_panel_v2 import StageCardsPanel
from src.gui.zimage_optional_control_projection import ZImageOptionalControlProjection
from src.image_backends.comfy_klein_profile import LATEST_KLEIN_COMFY_PROFILE
from src.image_backends.comfy_qwen_image_profile import QWEN_IMAGE_21_PROFILE_V3
from src.image_backends.diffusers_ideogram4_profile import IDEOGRAM4_PROFILE_LATEST
from src.image_backends.forge_flux1_profile import FLUX1_DEV_PROFILE_V3
from src.image_backends.forge_klein_profile import KLEIN_PROFILE_V2
from src.image_backends.forge_zimage_profile import ZIMAGE_PROFILE_V8
from src.image_backends.model_policy import (
    policy_for_profile,
    sdxl_policy_with_evidence,
    unclassified_policy,
)
from src.pipeline.resolution_layer import PackPromptIntent, adapt_pack_intent, render_pack_intent
from src.prompting.pack_model_settings import (
    EYE_KEYS,
    STAGES,
    fixed_text,
    panel_keys,
    unused_stages_text,
    uses_global_negative,
)

POLICIES = {
    "sdxl": sdxl_policy_with_evidence("registry_evidence"),
    "zimage": policy_for_profile(ZIMAGE_PROFILE_V8),
    "flux1": policy_for_profile(FLUX1_DEV_PROFILE_V3),
    "klein": policy_for_profile(KLEIN_PROFILE_V2),
    "qwen": policy_for_profile(QWEN_IMAGE_21_PROFILE_V3),
    "ideogram": policy_for_profile(IDEOGRAM4_PROFILE_LATEST),
    "mystery": unclassified_policy(),
    "comfy_klein": policy_for_profile(LATEST_KLEIN_COMFY_PROFILE),
}
#: On the PC these two are the sidebar's global negative rows, which ``global_negative_rows`` hides.
NEGATIVE = {"global_negative_prompt", "apply_global_negative_txt2img"}
#: These sit on the PC's upscale card, so the PC hides them with that card.
UPSCALE_CARD = {"upscale_mode", "upscaler", "upscaler_tile_size", "upscale_face_restorer"}
#: The PC still shows its hires rows for every model (it locks them for Z-Image); only the phone hides this one.
HIRES_MODEL = "hr_second_pass_model"
#: model -> (global negative shown, img2img card shown)
PC_ONLY = {
    "sdxl": (True, True),
    "zimage": (False, False),
    "flux1": (False, False),
    "klein": (False, True),  # Forge Klein: single-reference edit
    "comfy_klein": (True, False),  # takes a pack negative (NAG) and the global one
    "qwen": (False, False),
    "ideogram": (False, False),
    "mystery": (True, True),
}


@pytest.fixture
def pc(tk_root: tk.Tk):
    base = BaseGenerationPanelV2(
        tk_root, models=list(POLICIES), samplers=["Euler"], include_vae=True
    )
    projection = base._model_policy_projection
    projection._policy_resolver = lambda name: POLICIES.get(name or "", POLICIES["mystery"])
    cards = StageCardsPanel(tk_root, base_generation_panel=base)
    for card in cards._stage_cards.values():
        card.grid()
    negative: list[bool] = []  # what the sidebar was last told
    optional = ZImageOptionalControlProjection(
        SimpleNamespace(stage_cards_panel=cards),
        SimpleNamespace(),
        SimpleNamespace(
            global_negative_rows=SimpleNamespace(show=negative.append), winfo_children=lambda: []
        ),
    )
    projection.add_listener(optional.apply)

    def choose(name: str) -> None:
        base.model_var.set(name)
        projection.refresh()

    choose("sdxl")
    yield SimpleNamespace(base=base, cards=cards, choose=choose, negative=negative)
    cards.destroy()
    base.destroy()


def shown(widget) -> bool:
    return bool(widget.winfo_manager())


def pc_hidden(pc) -> set[str]:
    rows = pc.base._setting_widgets
    found = {key for key in panel_keys() if not any(shown(widget) for widget in rows[key])}
    found |= {stage for stage in STAGES if not shown(pc.cards._stage_cards[stage])}
    if not any(shown(widget) for widget in pc.cards.adetailer_card._keep_lora_widgets):
        found.add("face_lora")
    if "adetailer" in found or not shown(pc.cards.adetailer_card._klein_face_widgets[0]):
        found.add("klein_face_pass")
    eyes = pc.cards.adetailer_card.eyes.frame
    if "adetailer" in found or pc.cards.adetailer_card._notebook.tab(eyes, "state") == "hidden":
        found |= set(EYE_KEYS)
    if "upscale" in found:
        found |= UPSCALE_CARD
    return found


def stored(pc) -> dict:
    names = (
        "sampler",
        "scheduler",
        "steps",
        "cfg",
        "vae",
        "width",
        "height",
        "subseed",
        "subseed_strength",
    )
    return {
        "base": {name: getattr(pc.base, f"{name}_var").get() for name in names},
        "cards": pc.cards.to_overrides(),
    }


@pytest.mark.gui
def test_pc_and_phone_hide_the_same_settings(pc, monkeypatch) -> None:
    monkeypatch.setattr(pack_settings, "_family_of", lambda resources: {})
    form = run_pack.descriptor_set({}, {"negative_enabled": True})
    families = [(name, policy, name) for name, policy in POLICIES.items()]
    phone = pack_settings.settings_body(form, {}, families=families)["models"]
    assert UPSCALE_CARD | {HIRES_MODEL} <= {item["key"] for item in form["settings"]}
    for name, policy in POLICIES.items():
        pc.choose(name)
        hidden = set(phone[name]["hidden"])
        # img2img is a PC card only: the phone's pack runs have no such switch.
        assert pc_hidden(pc) - {"img2img"} == hidden - NEGATIVE - {HIRES_MODEL}, name
        second_pass = not policy.explicit_capabilities or policy.feature("hires").supported
        assert (HIRES_MODEL in hidden) is not second_pass, name


@pytest.mark.gui
@pytest.mark.parametrize("name", sorted(PC_ONLY))
def test_global_negative_and_img2img_follow_the_model(pc, name) -> None:
    negative, img2img = PC_ONLY[name]
    pc.choose(name)
    assert uses_global_negative(POLICIES[name]) is negative
    assert pc.negative[-1] is negative
    assert shown(pc.cards.img2img_card) is img2img
    pc.choose("sdxl")
    assert pc.negative[-1] is True and shown(pc.cards.img2img_card)


@pytest.mark.parametrize("name", sorted(PC_ONLY))
def test_a_hidden_global_negative_is_not_in_the_built_prompt(name) -> None:
    intent = PackPromptIntent(
        quality="", subject="a lighthouse", pack_negative="fog", global_negative="watermark"
    )
    built = render_pack_intent(adapt_pack_intent(intent, POLICIES[name]).intent).negative
    assert ("watermark" in built) is PC_ONLY[name][0]


@pytest.mark.gui
def test_unused_stages_are_one_line_that_opens_the_rest(pc) -> None:
    button = pc.cards._unused_button
    assert not shown(button)
    pc.choose("flux1")
    assert str(button.cget("text")).endswith("3 stages not used by this model")

    pc.choose("klein")
    assert str(button.cget("text")).endswith("2 stages not used by this model") and shown(button)
    assert not shown(pc.cards.adetailer_card) and not shown(pc.cards.upscale_card)
    assert shown(pc.cards.txt2img_card)
    button.invoke()
    assert shown(pc.cards.adetailer_card) and shown(pc.cards.upscale_card)
    button.invoke()
    assert not shown(pc.cards.adetailer_card)

    pc.cards.set_stage_enabled("upscale", False)  # the stage switch is remembered meanwhile
    pc.choose("sdxl")
    assert shown(pc.cards.adetailer_card) and not shown(pc.cards.upscale_card)
    assert not shown(button)


@pytest.mark.gui
def test_zimage_keeps_its_stages_and_hides_only_the_face_lora_switch(pc) -> None:
    pc.choose("zimage")
    assert shown(pc.cards.adetailer_card) and shown(pc.cards.upscale_card)
    assert not any(shown(widget) for widget in pc.cards.adetailer_card._keep_lora_widgets)


@pytest.mark.gui
def test_the_klein_face_pass_is_offered_off_and_only_for_klein_on_comfyui(pc) -> None:
    card = pc.cards.adetailer_card
    pc.choose("comfy_klein")
    assert shown(card) and shown(card._klein_face_widgets[0])
    assert card.klein_face_pass_var.get() is False
    assert "adetailer_klein_face_pass" not in card.to_config_dict()
    card.klein_face_pass_var.set(True)
    assert card.to_config_dict()["adetailer_klein_face_pass"] is True
    pc.choose("sdxl")
    assert not shown(card._klein_face_widgets[0]) and card.klein_face_pass_var.get() is True


@pytest.mark.gui
def test_fixed_values_are_one_line(pc) -> None:
    pc.choose("zimage")
    assert pc.base._fixed_label.cget("text") == "Fixed: 9 steps, CFG 1, Euler / Beta."
    assert shown(pc.base._fixed_label) and shown(pc.base._width_combo)
    pc.choose("sdxl")
    assert not shown(pc.base._fixed_label)


@pytest.mark.gui
def test_switching_models_and_back_restores_every_stored_value(pc) -> None:
    pc.base.steps_var.set(33)
    pc.base.cfg_var.set(5.5)
    pc.base.width_var.set("896")
    pc.base.height_var.set("1152")
    pc.cards.adetailer_card.keep_character_lora_var.set(True)
    before = stored(pc)
    for name in ("zimage", "klein", "flux1", "qwen", "ideogram"):
        pc.choose(name)
        assert pc.cards.adetailer_card.keep_character_lora_var.get() is True
        assert (
            stored(pc)["cards"]["metadata"]["adetailer"] == before["cards"]["metadata"]["adetailer"]
        )
    pc.choose("sdxl")
    assert stored(pc) == before


@pytest.mark.gui
def test_an_unidentified_model_shows_everything(pc) -> None:
    pc.choose("klein")
    pc.choose("mystery")
    assert pc_hidden(pc) == {"klein_face_pass"}  # a switch that only Klein on ComfyUI has
    assert not shown(pc.cards._unused_button) and not shown(pc.base._fixed_label)


def test_the_lines_say_nothing_when_there_is_nothing_to_say() -> None:
    assert fixed_text(()) == "" and unused_stages_text(0) == ""
    assert unused_stages_text(1) == "1 stage not used by this model"
    assert fixed_text((("width", 768), ("height", 1024))) == "Fixed: 768 x 1024."


@pytest.mark.gui
def test_the_real_window_follows_the_chosen_checkpoint(gui_app_factory) -> None:
    app = gui_app_factory()
    base = app.sidebar_panel_v2.base_generation_panel
    cards = app.pipeline_tab.stage_cards_panel
    sidebar = app.sidebar_panel_v2
    sidebar.global_negative_text_var.set("watermark")
    negatives = sidebar.global_negative_rows.widgets
    base.model_var.set("mystery.safetensors")  # an unidentified model shows everything
    assert all(shown(widget) for widget in negatives)
    base.model_var.set(KLEIN_PROFILE_V2.transformer.filename)
    assert not any(shown(widget) for widget in negatives)
    assert sidebar.get_global_negative_config()["text"] == "watermark"  # kept
    assert not shown(cards.adetailer_card) and shown(cards._unused_button)
    assert not shown(base._steps_spin) and "4 steps" in base._fixed_label.cget("text")
    app.pipeline_tab._apply_stage_visibility()  # a sidebar change lays the cards out again
    assert not shown(cards.adetailer_card) and not shown(cards.upscale_card)
    app.sidebar_panel_v2.stage_states["upscale"].set(False)
    app.pipeline_tab._apply_stage_visibility()
    cards._unused_button.invoke()
    rows = [int(card.grid_info()["row"]) for card in cards._stage_cards.values() if shown(card)]
    assert shown(cards.upscale_card) and len(rows) == len(set(rows))  # no card on top of another
    base.model_var.set("mystery.safetensors")
    assert all(shown(widget) for widget in negatives)
    assert sidebar.global_negative_text_var.get() == "watermark"
    assert not shown(cards._unused_button) and shown(base._steps_spin)
    assert shown(cards.adetailer_card) and not shown(cards.upscale_card)  # as the switches say
