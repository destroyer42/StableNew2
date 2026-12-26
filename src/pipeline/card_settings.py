"""Stage-card settings that earlier jobs carried without effect, compiled to the keys the stages act on.

Tile size, face restore, batch mode, the upscaler of a redraw and the hires model were on the cards and in saved
configs, but no request read them. Old jobs and recorded pictures may therefore hold such values under the card's own
names (a re-work always froze ``tile_size: 512``). The stages act only on the keys below, which only a newly compiled job
gets, and only when the setting is not neutral: an old job, a Replay and an unchanged card send what they always sent.
"""

from __future__ import annotations

from collections.abc import Mapping, MutableMapping
from typing import Any

from src.pipeline import eye_repair

UPSCALER_TILE_KEY = "upscaler_tile_size"
FACE_RESTORER_KEY = "upscale_face_restorer"
BATCH_REQUEST_KEY = "upscale_batch_request"
#: Added per picture by the upscale handler, never frozen: the inputs that may share this picture's request.
BATCH_UPCOMING_KEY = "upscale_batch_upcoming"
#: Likewise: one dict for the whole stage run, holding pictures that came back with an earlier one, by input path.
BATCH_RESULTS_KEY = "upscale_batch_results"
REDRAW_UPSCALER_KEY = "upscale_redraw_upscaler"
HIRES_MODEL_KEY = "hr_second_pass_model"

_EYE_CHOICES = (
    eye_repair.KEY,
    eye_repair.STRENGTH_KEY,
    eye_repair.PROMPT_KEY,
    eye_repair.NEGATIVE_KEY,
)

FACE_RESTORERS = ("CodeFormer", "GFPGAN")
#: What the hires model list shows for "no other model"; saved configs may hold it as if it were a name.
USE_BASE_MODEL_LABEL = "Use base model"


def _text(value: Any) -> str:
    return str(value or "").strip()


def apply_card_choices(config: MutableMapping[str, Any], choices: Mapping[str, Any]) -> None:
    """Lay one run's choices on a pack config, under the names the PC's stage cards save.

    ``choices`` go by ``upscale_mode``, ``upscaler``, ``UPSCALER_TILE_KEY``, ``FACE_RESTORER_KEY`` ("" switches it off)
    and ``HIRES_MODEL_KEY`` ("" is the base model), and the eye repair's by its own section keys. What is not named stays as the config has it.
    """

    if not choices:
        return
    upscale = {**(config.get("upscale") or {})}
    for key in ("upscale_mode", "upscaler"):
        if key in choices:
            upscale[key] = choices[key]
    if UPSCALER_TILE_KEY in choices:
        upscale["tile_size"] = choices[UPSCALER_TILE_KEY]
    if FACE_RESTORER_KEY in choices:
        method = choices[FACE_RESTORER_KEY]
        upscale["face_restore"] = bool(method)
        if method:
            upscale["face_restore_method"] = method
    if upscale:
        config["upscale"] = upscale
    eyes = {key: choices[key] for key in _EYE_CHOICES if key in choices}
    if eyes:
        config["adetailer"] = {**(config.get("adetailer") or {}), **eyes}
    if HIRES_MODEL_KEY in choices:
        model = choices[HIRES_MODEL_KEY]
        txt2img = {**(config.get("txt2img") or {}), "hires_use_base_model": not model}
        if model:
            txt2img["hr_checkpoint_name"] = model
        config["txt2img"] = txt2img


def upscale_request_settings(section: Mapping[str, Any] | None) -> dict[str, Any]:
    """The acting keys for one ``upscale`` section; empty when every such setting is neutral."""

    section = section or {}
    mode = _text(section.get("upscale_mode")).lower() or "single"
    result: dict[str, Any] = {}
    try:
        tile = int(section.get("tile_size") or 0)
    except (TypeError, ValueError):
        tile = 0
    if tile > 0:
        result[UPSCALER_TILE_KEY] = tile
    if section.get("face_restore"):
        method = _text(section.get("face_restore_method"))
        result[FACE_RESTORER_KEY] = method if method in FACE_RESTORERS else FACE_RESTORERS[0]
    if mode == "batch":
        result[BATCH_REQUEST_KEY] = True
    elif mode == "img2img" and _text(section.get("upscaler")):
        result[REDRAW_UPSCALER_KEY] = _text(section.get("upscaler"))
    return result


def upscale_stage_extra(section: Mapping[str, Any]) -> dict[str, Any]:
    """What a pack job freezes for its ``upscale`` stage."""

    keys = (
        "upscaler",
        "upscale_mode",
        "upscaling_resize",
        "gfpgan_visibility",
        "codeformer_visibility",
        "codeformer_weight",
    )
    return {**{key: section.get(key) for key in keys}, **upscale_request_settings(section)}


def hires_request_settings(section: Mapping[str, Any] | None) -> dict[str, Any]:
    """The second-pass model, when hires fix is on and the card names another model than the base."""

    section = section or {}
    if not section.get("enable_hr") or section.get("hires_use_base_model", True):
        return {}
    model = _text(section.get("hr_checkpoint_name"))
    if model in ("", USE_BASE_MODEL_LABEL, _text(section.get("model"))):
        return {}
    return {HIRES_MODEL_KEY: model}


def card_setting_lines(
    txt2img: Mapping[str, Any] | None, upscale: Mapping[str, Any] | None
) -> list[str]:
    """What the settings of a frozen job do, in plain words, for the job summary."""

    txt2img, upscale = txt2img or {}, upscale or {}
    lines: list[str] = []
    if txt2img.get(HIRES_MODEL_KEY):
        lines.append(f"Hires model ({txt2img[HIRES_MODEL_KEY]})")
    if _text(upscale.get("upscale_mode")) == "img2img":
        lines.append("Upscale redraws the picture (img2img)")
    if upscale.get(BATCH_REQUEST_KEY):
        lines.append("Upscale in batches")
    if upscale.get(UPSCALER_TILE_KEY):
        lines.append(f"Upscale tile {upscale[UPSCALER_TILE_KEY]}px")
    if upscale.get(FACE_RESTORER_KEY):
        lines.append(f"Face restore ({upscale[FACE_RESTORER_KEY]})")
    return lines
