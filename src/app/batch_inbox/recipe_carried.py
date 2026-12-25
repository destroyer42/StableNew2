"""What a batch's ``image_recipe`` asked for is in the built record, or the batch is refused naming the setting.

The product's builders fill in or replace values for some models, and a recipe holds more than a txt2img or img2img
job can take.  Nothing is dropped or replaced without a word.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from src.app.batch_inbox.schema import ImageRecipeIntent
from src.generation_profiles.contract import RECIPE_FLOW_SHIFT, SETTING_KEYS
from src.pipeline.job_models_v2 import NormalizedJobRecord

_NO_VAE = ("", "none", "automatic")
#: The one image backend whose request takes a recipe's flow shift.
_SHIFT_BACKEND = "forge_webui"
_WORDS = {"sampler_name": "sampler", "cfg_scale": "CFG (cfg_scale)", "vae": "VAE"}
#: The stage's typed fields are what the runner dispatches; the other settings are in its ``extra``.
_STAGE_FIELDS = ("sampler_name", "scheduler", "steps", "cfg_scale")
#: A phone recipe's own value and the stage key that holds it.
_PHONE_STAGE_KEYS = {"denoise": "denoising_strength"}


#: A phone recipe's own face-pass switch.
FACE_PASS_KEY = "adetailer"
#: What the face pass a batch asks for runs: the face only. The stage's own defaults supply the rest.
FACE_PASS_SECTION: Mapping[str, Any] = {
    "adetailer_enabled": True,
    "enable_face_pass": True,
    "enable_hands_pass": False,
}


def asks_face_pass(recipe: Any, intent: ImageRecipeIntent) -> bool:
    """Whether this job was asked to run the face pass: the intent says so, or a new-picture recipe does."""

    saved = dict(getattr(recipe, "phone_values", None) or {}).get(FACE_PASS_KEY) is True
    return intent.face_pass or (saved and not intent.source)


def same_setting(key: str, asked: Any, got: Any) -> bool:
    if key == "vae":
        asked, got = ("" if str(v or "").strip().lower() in _NO_VAE else v for v in (asked, got))
    if isinstance(asked, str) or isinstance(got, str):
        return str(asked).strip().lower() == str(got).strip().lower()
    return bool(asked == got)


def check_carried(recipe: Any, intent: ImageRecipeIntent, record: NormalizedJobRecord) -> None:
    """Raise ``ValueError`` for the first setting of the recipe, or of the intent, that ``record`` does not hold.

    A mask or outpaint job takes its size from the source picture, so the recipe's own size (the size of its new
    pictures) does not apply to one; a size the intent names does.
    """

    stage = record.stage_chain[0]
    extra: Mapping[str, Any] = stage.extra or {}

    def refuse(what: str, why: str = "") -> None:
        raise ValueError(f"{intent.recipe}: this job cannot carry the {what}{why}")

    if getattr(recipe, "extras", None):
        refuse("recipe's added prompt text or LoRAs")

    asked = {key: recipe.settings[key] for key in SETTING_KEYS if key in recipe.settings}
    if intent.mask is not None or intent.outpaint is not None:
        asked.pop("width", None)
        asked.pop("height", None)
    for key in ("width", "height"):
        if (value := getattr(intent, key)) is not None:
            asked[key] = value
    for key, value in asked.items():
        got = getattr(stage, key) if key in _STAGE_FIELDS else extra.get(key)
        if not same_setting(key, value, got):
            refuse(f"setting {_WORDS.get(key, key)} = {value!r}", f"; it would run {got!r}")

    if asks_face_pass(recipe, intent) and not any(
        item.stage_type == "adetailer" for item in record.stage_chain
    ):
        refuse("face pass")

    for key, value in dict(getattr(recipe, "phone_values", None) or {}).items():
        if value is None or value is False or value == "":
            continue  # switched off: there is nothing to lose
        if key == FACE_PASS_KEY and value is True and asks_face_pass(recipe, intent):
            continue  # checked above; over a source it is not asked, so it is refused below
        held = _PHONE_STAGE_KEYS.get(key)
        if held is None or not same_setting(key, value, extra.get(held)):
            refuse(f"recipe's setting {key} = {value!r}")

    if (shift := getattr(recipe, "flow_shift", None)) is not None:
        image = dict((record.backend_options or {}).get("image") or {})
        sent = (
            stage.stage_type == "txt2img"
            and extra.get(RECIPE_FLOW_SHIFT) == shift
            and image.get("backend_id") == _SHIFT_BACKEND
            and not image.get("model_profile")
        )
        if not sent:
            refuse(f"recipe's flow shift ({shift:g})")

    negative = intent.negative_prompt.strip()
    if negative and negative not in str(record.negative_prompt or ""):
        refuse("negative prompt")


__all__ = [
    "FACE_PASS_KEY",
    "FACE_PASS_SECTION",
    "asks_face_pass",
    "check_carried",
    "same_setting",
]
