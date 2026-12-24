"""The PC cards' upscale mode, hires model and mask mode: what the operator sees and what is saved."""

from __future__ import annotations

import io
from types import SimpleNamespace

import pytest
from PIL import Image

import src.gui.mask_editor_dialog as mask_module
from src.controller.app_controller import AppController
from src.gui.mask_editor_dialog import MaskEditorDialog
from src.gui.stage_cards_v2.advanced_txt2img_stage_card_v2 import AdvancedTxt2ImgStageCardV2
from src.gui.stage_cards_v2.advanced_upscale_stage_card_v2 import AdvancedUpscaleStageCardV2
from src.gui.view_contracts.video_experiment_contract import BackgroundWorkRunner
from src.pipeline.card_settings import hires_request_settings, upscale_request_settings
from tests.gui_v2.test_mask_editor_300 import dialog, paint  # noqa: F401 - fixture

pytestmark = pytest.mark.gui


def _state(widget) -> str:
    return str(widget.cget("state"))


@pytest.mark.parametrize("mode", ["single", "batch", "img2img"])
def test_the_upscale_card_switches_off_what_the_mode_does_not_use_and_says_why(tk_root, mode):
    card = AdvancedUpscaleStageCardV2(tk_root, controller=None)
    card.load_from_config({"upscale": {"upscale_mode": mode, "steps": 33}})
    redraw_only = (card.steps_spin, card.denoise_spin, card.sampler_combo, card.scheduler_combo)
    disabled = {_state(widget) == "disabled" for widget in redraw_only}
    assert disabled == {mode != "img2img"}
    assert ("Steps, Denoise, Sampler" in card.mode_note_label.cget("text")) is (mode != "img2img")
    assert card.to_config_dict()["upscale"]["steps"] == 33  # switched off, not lost


def test_the_upscale_card_says_when_forge_ignores_face_restore(tk_root):
    card = AdvancedUpscaleStageCardV2(tk_root, controller=None)
    assert _state(card.face_restore_method_combo) == "disabled"
    card.face_restore_var.set(True)
    assert _state(card.face_restore_method_combo) == "readonly"
    assert "Forge repairs faces only" in card.mode_note_label.cget("text")
    card.mode_var.set("img2img")
    assert "Forge repairs faces only" not in card.mode_note_label.cget("text")


def test_the_upscale_settings_survive_save_and_load(tk_root):
    chosen = {
        "upscale_mode": "img2img",
        "upscaler": "R-ESRGAN 4x+",
        "tile_size": 384,
        "face_restore": True,
        "face_restore_method": "GFPGAN",
    }
    card = AdvancedUpscaleStageCardV2(tk_root, controller=None)
    assert upscale_request_settings(card.to_config_dict()["upscale"]) == {}  # an untouched card
    card.load_from_config({"upscale": chosen})
    saved = card.to_config_dict()["upscale"]
    assert {key: saved[key] for key in chosen} == chosen
    assert upscale_request_settings(saved) == {
        "upscaler_tile_size": 384,
        "upscale_face_restorer": "GFPGAN",
        "upscale_redraw_upscaler": "R-ESRGAN 4x+",
    }


def _hires(card) -> dict:
    return card.to_config_dict()["txt2img"]


def test_the_hires_model_is_saved_by_its_real_name_and_shown_by_its_label(tk_root):
    card = AdvancedTxt2ImgStageCardV2(tk_root, controller=None)
    card._model_name_map = {"Other (SDXL)": "other.safetensors"}
    base = {"model": "base.safetensors", "enable_hr": True}
    other = {**base, "hires_use_base_model": False, "hr_checkpoint_name": "other.safetensors"}
    card.load_from_config({"txt2img": other})
    assert card.hires_model_var.get() == "Other (SDXL)"
    assert _state(card._hires_model_combo) == "readonly"
    assert _hires(card)["hr_checkpoint_name"] == "other.safetensors"
    assert hires_request_settings({**other, **_hires(card)}) == {
        "hr_second_pass_model": "other.safetensors"
    }

    # The next pack names no hires model: the one before must not be sent for it.
    card.load_from_config({"txt2img": {**base, "hires_use_base_model": False}})
    assert hires_request_settings({**base, **_hires(card)}) == {}

    card.load_from_config({"txt2img": {**base, "hires_use_base_model": True}})
    assert _state(card._hires_model_combo) == "disabled"


@pytest.mark.parametrize(
    ("mode", "keeps"), [("none", False), ("auto", False), ("discard", False), ("keep", True)]
)
def test_the_mask_editor_opens_with_the_img2img_cards_mask_mode(dialog, tk_root, mode, keeps):  # noqa: F811
    first, controller = dialog
    cards = SimpleNamespace(_collect_current_stage_configs=lambda: {"img2img": {"mask_mode": mode}})
    controller.masked_edit_keeps_painted_part = (
        lambda: AppController.masked_edit_keeps_painted_part(cards)
    )
    runner = BackgroundWorkRunner(spawn=lambda _, target: target(), dispatch=lambda call: call())
    for proposed, expected in ((None, keeps), (b"proposed", False)):
        editor = MaskEditorDialog(
            tk_root,
            source_path=first.source_path,
            controller=controller,
            runner=runner,
            suggested_mask=proposed,
        )
        assert editor.keep_painted.get() is expected  # a proposed mask marks what to change
        editor._closed = True
        editor.destroy()


def test_keeping_the_painted_part_sends_the_inverted_mask(dialog, monkeypatch):  # noqa: F811
    editor, _ = dialog
    sent = []
    real = mask_module.prepare_mask_edit

    def prepare(**kwargs):
        sent.append(Image.open(io.BytesIO(kwargs["mask_data"])).convert("L"))
        return real(**kwargs)

    monkeypatch.setattr(mask_module, "prepare_mask_edit", prepare)
    editor.keep_painted.set(True)
    editor.preview_button.invoke()
    assert "Paint the part to keep first" in editor.status.get() and not sent

    paint(editor)
    editor.preview_button.invoke()
    assert editor._preview is not None, editor.status.get()
    kept_job = editor._preview.job
    assert "painted part is kept" in editor.details.get("1.0", "end")

    editor.keep_painted.set(False)
    assert editor._preview is None  # changing the choice needs a new preview
    editor.preview_button.invoke()
    assert "white changes" in editor.details.get("1.0", "end")
    kept, changed = sent
    assert (kept.getpixel((40, 40)), kept.getpixel((5, 5))) == (0, 255)
    assert (changed.getpixel((40, 40)), changed.getpixel((5, 5))) == (255, 0)
    assert kept_job.config["img2img"] != editor._preview.job.config["img2img"]
