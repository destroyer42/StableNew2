"""PHONE-PACK-STAGES: every stage a pack run's jobs will run, in words, from the jobs as compiled.

The compile reads the PC's settings when the run is asked for and again when it is queued, so a stage or a hires fix or
refiner switched on at the PC is named here even though the phone never set it.

PHONE-CARD-SETTINGS: also the run's settings from the PC's upscale card and its hires model: what the form offers, what
a choice means to ``card_settings.apply_card_choices``, and what a compiled job runs with.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from operator import itemgetter
from typing import Any

from src.app.phone_control import fix_eyes
from src.app.phone_control.descriptors import MAX_CHOICES, choice_entry, entry
from src.pipeline import eye_repair
from src.pipeline.card_settings import (
    FACE_RESTORER_KEY,
    FACE_RESTORERS,
    HIRES_MODEL_KEY,
    UPSCALER_TILE_KEY,
    USE_BASE_MODEL_LABEL,
)
from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.prompting.pack_model_settings import (
    EYE_NEGATIVE,
    EYE_PROMPT,
    EYE_REPAIR,
    EYE_STRENGTH,
)
from src.utils.picker_order import in_picker_order

_NAMES = {
    "txt2img": "Picture",
    "img2img": "Rework",
    "adetailer": "ADetailer",
    "upscale": "Upscale",
}


MODE = "upscale_mode"
UPSCALER = "upscaler"
#: Phone key -> label, in the form's order.
CARD_LABELS = {
    MODE: "Upscale mode",
    UPSCALER: "Upscaler",
    UPSCALER_TILE_KEY: "Upscale tile size",
    FACE_RESTORER_KEY: "Upscale face restore",
    HIRES_MODEL_KEY: "Hires model",
    **fix_eyes.LABELS,
}
#: EYE-REPAIR-PASS: phone key -> the face pass section's own.
_EYES = {
    EYE_REPAIR: eye_repair.KEY,
    EYE_STRENGTH: eye_repair.STRENGTH_KEY,
    EYE_PROMPT: eye_repair.PROMPT_KEY,
    EYE_NEGATIVE: eye_repair.NEGATIVE_KEY,
}
_MODES = {"batch": "In batches", "single": "One at a time", "img2img": "Redraw (img2img)"}
_OFF = "off"
BASE = "base"
#: The PC card's own bounds.
_TILE_MAX, _TILE_STEP = 4096, 16


def upscaler_names(resources: Mapping[str, Any]) -> tuple[str, ...]:
    """The upscalers the backend lists, without names that look like a path."""

    listed = resources.get("upscalers")
    names = (
        [str(getattr(item, "name", item) or "") for item in listed]
        if isinstance(listed, list | tuple)
        else []
    )
    return tuple(
        name for name in dict.fromkeys(names) if 0 < len(name) <= 80 and not {"/", "\\"} & {*name}
    )


def card_entries(
    resources: Mapping[str, Any], models: Sequence[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The form's entries. None has a default: left alone, the pack's or the PC's own value stays.

    ``models`` are the Checkpoint choices, for the hires model.
    """

    upscalers = [choice_entry(name) for name in upscaler_names(resources)[:MAX_CHOICES]]

    def made(key: str, kind: str, help_text: str, **more: Any) -> dict[str, Any]:
        return entry(key, CARD_LABELS[key], kind, help=help_text, group="advanced", **more)

    return [
        *fix_eyes.pack_entries(),
        made(
            MODE,
            "choice",
            "Redraw uses the model again at the new size. The other two only enlarge.",
            choices=[choice_entry(key, label) for key, label in _MODES.items()],
        ),
        made(
            UPSCALER,
            "choice",
            "What enlarges the picture.",
            choices=in_picker_order(upscalers, key=itemgetter("label")),
        ),
        made(
            UPSCALER_TILE_KEY,
            "integer",
            "0: the engine's own. Smaller needs less graphics memory.",
            minimum=0,
            maximum=_TILE_MAX,
            step=_TILE_STEP,
            unit="px",
        ),
        made(
            FACE_RESTORER_KEY,
            "choice",
            "Repairs faces, only when the upscale redraws the picture.",
            choices=[
                choice_entry(_OFF, "Off"),
                *(choice_entry(name) for name in FACE_RESTORERS),
            ],
        ),
        made(
            HIRES_MODEL_KEY,
            "choice",
            "The model of the second pass, when hires fix is on for this pack.",
            choices=[choice_entry(BASE, USE_BASE_MODEL_LABEL), *models[: MAX_CHOICES - 1]],
        ),
    ]


def card_choices(values: dict[str, Any], models: Mapping[str, str], model: str) -> dict[str, Any]:
    """The card settings among the validated ``values`` as the PC's cards mean them (``apply_card_choices``).

    ``models`` is ``{choice id: checkpoint}``. The run's own ``model`` for the second pass is "Use base model", there
    and in ``values``.
    """

    cards = {key: values[key] for key in CARD_LABELS if key in values}
    if cards.get(FACE_RESTORER_KEY) == _OFF:
        cards[FACE_RESTORER_KEY] = ""
    if HIRES_MODEL_KEY in cards:
        chosen = models.get(cards[HIRES_MODEL_KEY], "")
        cards[HIRES_MODEL_KEY] = "" if chosen == model else chosen
        if chosen == model:
            values[HIRES_MODEL_KEY] = BASE
    return {_EYES.get(key, key): value for key, value in cards.items()}


def drop_unused(
    values: dict[str, Any], cards: Mapping[str, Any], ran: Mapping[str, Any]
) -> list[str]:
    """The asked card settings whose stage or pass the job (``ran``) does not have, taken out of ``values``."""

    phone_keys = {own: key for key, own in _EYES.items()}
    unused = [key for key in (phone_keys.get(one, one) for one in cards) if ran[key] is None]
    for key in unused:
        values.pop(key, None)
    return unused


def card_values(record: NormalizedJobRecord) -> dict[str, Any]:
    """What a compiled job runs with, in the form's words; ``None`` where the job has no such stage or pass."""

    txt2img = _txt2img(record)
    found: dict[str, Any] = {**dict.fromkeys(CARD_LABELS), **fix_eyes.pack_values(record)}
    stage = next((one for one in record.stage_chain if one.stage_type == "upscale"), None)
    if stage is not None and stage.enabled:
        extra = stage.extra or {}
        mode = str(extra.get("upscale_mode") or "single").strip().lower()
        found[MODE] = _MODES.get(mode, mode)
        found[UPSCALER] = str(extra.get("upscaler") or "") or "not set"
        found[UPSCALER_TILE_KEY] = int(extra.get(UPSCALER_TILE_KEY) or 0)
        found[FACE_RESTORER_KEY] = extra.get(FACE_RESTORER_KEY) or "Off"
    if _hires(txt2img):
        model = str(txt2img.get(HIRES_MODEL_KEY) or "")
        found[HIRES_MODEL_KEY] = (
            model.replace("\\", "/").rsplit("/", 1)[-1][:80] or USE_BASE_MODEL_LABEL
        )
    return found


def face_pass_ran(record: NormalizedJobRecord) -> bool:
    """Whether the job has the face pass stage for more than the eye repair."""

    return "adetailer" in record.stage_chain_labels and not eye_repair.runs_alone(
        eye_repair.record_section(record)
    )


def unused_line(keys: Sequence[str]) -> str:
    """ "Not used: Upscaler (Upscale is off)." for card settings whose stage or pass the run does not have."""

    parts = []
    eyes = [CARD_LABELS[key] for key in keys if key in _EYES]
    if eyes:
        parts.append(f"{', '.join(eyes)} ({eye_repair.SWITCH_LABEL} is off)")
    upscale = [CARD_LABELS[key] for key in keys if key != HIRES_MODEL_KEY and key not in _EYES]
    if upscale:
        parts.append(f"{', '.join(upscale)} (Upscale is off)")
    if HIRES_MODEL_KEY in keys:
        parts.append(f"{CARD_LABELS[HIRES_MODEL_KEY]} (Hires fix is off)")
    return f"Not used: {'; '.join(parts)}."


def _txt2img(record: NormalizedJobRecord) -> dict[str, Any]:
    config = dict(record.config or {})
    nested = config.get("txt2img")
    return {**config, **(nested if isinstance(nested, Mapping) else {})}


def _hires(txt2img: Mapping[str, Any]) -> bool:
    return bool(txt2img.get("enable_hr") or txt2img.get("hires_enabled"))


def _job_stages(record: NormalizedJobRecord) -> list[str]:
    txt2img = _txt2img(record)
    refiner = str(txt2img.get("refiner_checkpoint") or "").strip()
    found: list[str] = []
    for stage in record.stage_chain_labels:
        eyes = eye_repair.record_section(record) if stage == "adetailer" else {}
        if not eye_repair.runs_alone(eyes):
            found.append(_NAMES.get(stage, stage.replace("_", " ")))
        if eye_repair.eye_repair_on(eyes):
            found.append(eye_repair.SWITCH_LABEL)
        if stage != "txt2img":
            continue
        # Both are passes inside txt2img, not stages of their own.
        if txt2img.get("use_refiner") and refiner not in ("", "None"):
            found.append("Refiner")
        if _hires(txt2img):
            found.append("Hires fix")
    return found


def stages_line(records: Sequence[NormalizedJobRecord]) -> str:
    """ "Stages: Picture → Hires fix → Upscale." Rows that differ are each listed once."""

    chains = dict.fromkeys(" → ".join(_job_stages(record)) for record in records)
    return f"Stages: {' / '.join(chains)}."


__all__ = [
    "BASE",
    "CARD_LABELS",
    "MODE",
    "card_choices",
    "card_entries",
    "card_values",
    "drop_unused",
    "face_pass_ran",
    "stages_line",
    "unused_line",
    "upscaler_names",
]
