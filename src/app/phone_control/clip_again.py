"""PHONE-REDO-ENGINE: another engine and other finishing passes for "Again with changes" on a single clip.

The phone names an engine by its key in the ``engines`` section and the finishing by the Make a clip keys; what it does
not name stays as the clip's job had it, so a request without these keys builds the job it always built. An engine that
cannot take what the clip was made with (an end picture, a driving video, a LoRA) is refused with the reason: nothing is
dropped or swapped silently. Nothing here admits or queues.

The page asks ``item_settings`` with ``again: true``, only when ``review_lists.body.again_engine`` says the PC answers it
(the PC says so only to a gateway with the health feature ``clip_again_engine``). ``result.item_settings.again`` lists the
engines, each that cannot take the clip with its ``why``, and the clip's own finishing; the page sends only what differs
from it. An engine change follows the desktop form (``workflow_tasks.reconcile``): the frame count is kept where the new
engine offers it, else its default; its controls start at their defaults; the words are kept. A batch changes only the
engine. A phone page with this needs a gateway redeploy, then the PC.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any, Final

from src.app.phone_control import clip_files
from src.app.phone_control.clip_sets import LABELS, finishing_entries
from src.app.phone_control.descriptors import choice_entry, entry
from src.app.phone_control.sections_engines import Engine, shown_engines
from src.video.comfy_finishing_passes import FILM_METHOD
from src.video.finishing_controls import (
    CHOICE_DEFAULTS,
    CHOICE_TABLES,
    KNOB_KEYS,
    UPSCALE_OFF,
    controls_form_fields,
    upscale_choice_of,
)
from src.video.frames_out import frames_output_fps
from src.video.ltx25_loras import accepts_ltx_loras
from src.video.motion_intent import LengthPolicy
from src.video.motion_rerun import IntentSnapshot
from src.video.wan_helper_loras import accepts_helper_loras
from src.video.workflow_controls import operator_controls

ENGINE_KEY: Final = "workflow_id"
FINISHING_KEYS: Final = (
    "smooth",
    "smooth_method",
    "smooth_factor",
    "upscale",
    "deflicker",
    *KNOB_KEYS,
)
KEYS: Final = frozenset({ENGINE_KEY, *FINISHING_KEYS})

END_PICTURE: Final = "{label} cannot end on a picture, and this clip has an end picture."
DRIVING_VIDEO: Final = "{label} cannot follow a driving video, and this clip was made with one."
HELPERS: Final = "{label} does not take this clip's helper LoRAs."
LTX_LORA: Final = "{label} does not take this clip's LoRA."
NEEDS_FILES: Final = "{label} needs video files of its own; use Make a clip."
NEEDS_FRAMES: Final = (
    "{label} does not save its frames, so upscale, deflicker and FILM smoothing cannot run on it."
)


def split(asked: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """``(the other settings, the engine and finishing choices)``."""

    return (
        {key: value for key, value in asked.items() if key not in KEYS},
        {key: value for key, value in asked.items() if key in KEYS},
    )


def entries(engines: Sequence[Engine]) -> list[dict[str, Any]]:
    """What the choices are checked against. No default: a key left out keeps the clip's own."""

    return [
        entry(
            ENGINE_KEY,
            LABELS[ENGINE_KEY],
            "choice",
            choices=[choice_entry(item.key, item.label) for item in shown_engines(engines)],
        ),
        entry("smooth", LABELS["smooth"], "toggle", default=True, group="advanced"),
        *finishing_entries(),
    ]


def is_own(parent: IntentSnapshot, engine: Engine) -> bool:
    return (engine.workflow_id, engine.spec.workflow_version) == (
        parent.workflow_id,
        parent.workflow_version,
    )


def why_not(
    parent: IntentSnapshot,
    parent_spec: Any,
    engine: Engine,
    helpers: Sequence[Mapping[str, Any]],
) -> str:
    """Why ``engine`` cannot make this clip again, or ``""``. ``helpers``: the slots the new clip would run."""

    if is_own(parent, engine):
        return ""
    label = engine.label
    held = {item["key"] for item in clip_files.file_controls(parent_spec)}
    if parent.driver is not None or held & set(parent.operator_controls):
        return DRIVING_VIDEO.format(label=label)
    if parent.end_image_path:
        return END_PICTURE.format(label=label)
    if clip_files.file_controls(engine.spec):
        return NEEDS_FILES.format(label=label)
    if helpers and not accepts_helper_loras(engine.spec):
        return HELPERS.format(label=label)
    if parent.ltx_loras and not accepts_ltx_loras(engine.spec):
        return LTX_LORA.format(label=label)
    return ""


def on_engine(parent: IntentSnapshot, parent_spec: Any, engine: Engine) -> IntentSnapshot:
    """The clip's intent on ``engine``, as the PC's Re-run form has it after the same engine change.

    The frame count stays when the engine offers it, else it is the engine's default (``workflow_tasks.reconcile``); the
    engine's own controls stay only when both engines declare the same ones, else they start at their defaults. The
    words, the negative prompt included, stay."""

    policy: LengthPolicy = engine.policy
    same = operator_controls(engine.spec) == operator_controls(parent_spec)
    return replace(
        parent,
        workflow_id=engine.workflow_id,
        workflow_version=engine.spec.workflow_version,
        frame_count=parent.frame_count if parent.frame_count in policy.legal() else policy.default,
        fps=policy.fps,
        operator_controls=dict(parent.operator_controls) if same else {},
    )


def finishing_of(snapshot: IntentSnapshot) -> dict[str, Any]:
    """The clip's own finishing under the phone's keys."""

    factor = str(snapshot.smoothing_multiplier or "")
    offered = {key for key, _label in CHOICE_TABLES["smooth_factor"]}
    found: dict[str, Any] = {
        "smooth": snapshot.smoothing,
        "smooth_method": snapshot.smoothing_method or CHOICE_DEFAULTS["smooth_method"],
        "smooth_factor": factor if factor in offered else CHOICE_DEFAULTS["smooth_factor"],
        "upscale": upscale_choice_of(snapshot.finishing),
        "deflicker": bool(snapshot.finishing.get("deflicker")),
    }
    found.update(
        {
            key: snapshot.finishing[key]
            for key in KNOB_KEYS
            if snapshot.finishing.get(key) is not None
        }
    )
    return found


def with_finishing(snapshot: IntentSnapshot, chosen: Mapping[str, Any]) -> IntentSnapshot:
    """``snapshot`` with the finishing ``chosen``; its loop and trim stay. ``ValueError`` outside a node's range."""

    wanted = {**finishing_of(snapshot), **chosen}
    kept = {
        key: value
        for key, value in snapshot.finishing.items()
        if not key.startswith(("upscale", "deflicker"))
    }
    fields = controls_form_fields(
        smooth=bool(wanted["smooth"]),
        smooth_method=wanted["smooth_method"],
        smooth_factor=wanted["smooth_factor"],
        upscale=wanted["upscale"],
        deflicker=bool(wanted["deflicker"]),
        finishing_base=kept,
        knobs={key: wanted[key] for key in KNOB_KEYS if key in wanted},
    )
    smoothing = fields.get("interpolation") or {}
    return replace(
        snapshot,
        smoothing=bool(smoothing),
        smoothing_method=str(smoothing.get("method") or ""),
        smoothing_multiplier=smoothing.get("multiplier"),
        finishing=fields.get("finishing") or {},
    )


def frames_problem(snapshot: IntentSnapshot, spec: Any, label: str) -> str:
    """Why the finishing cannot follow this engine, or ``""``: every pass but RIFE reads saved frames."""

    asked = (
        upscale_choice_of(snapshot.finishing) != UPSCALE_OFF
        or snapshot.finishing.get("deflicker")
        or (snapshot.smoothing and snapshot.smoothing_method == FILM_METHOD)
    )
    return NEEDS_FRAMES.format(label=label) if asked and frames_output_fps(spec) is None else ""


def choices(parent: IntentSnapshot, parent_spec: Any, engines: Sequence[Engine]) -> dict[str, Any]:
    """``item_settings``' ``again``: what the sheet shows before anything is asked (the schema's member of that name)."""

    rows: list[dict[str, Any]] = []
    own = next((item.key for item in engines if is_own(parent, item)), "")
    for engine in shown_engines(engines):
        row: dict[str, Any] = {
            "id": engine.key,
            "label": engine.label,
            "frames": frames_output_fps(engine.spec) is not None,
        }
        if why := why_not(parent, parent_spec, engine, parent.helper_loras):
            row["why"] = why
        elif engine.key != own:
            frames = on_engine(parent, parent_spec, engine).frame_count
            if frames is not None:
                row["seconds"] = round(engine.policy.seconds(frames), 1)
        rows.append(row)
    return {
        **({"engine": own} if own else {}),
        "frames": frames_output_fps(parent_spec) is not None,
        "engines": rows,
        "finishing": finishing_of(parent),
    }


def said(key: str, value: Any) -> str:
    """A finishing value as the summary shows it."""

    if isinstance(value, bool):
        return "on" if value else "off"
    return dict(CHOICE_TABLES.get(key, ())).get(value, "" if value is None else str(value))


__all__ = [
    "ENGINE_KEY",
    "FINISHING_KEYS",
    "KEYS",
    "choices",
    "entries",
    "finishing_of",
    "frames_problem",
    "is_own",
    "on_engine",
    "said",
    "split",
    "why_not",
    "with_finishing",
]
