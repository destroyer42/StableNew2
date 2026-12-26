"""An ADetailer pass on a few-step checkpoint follows the base picture's steps, CFG and sampler (2026-12-22).

A per-model recipe sets only the base txt2img settings (sampler, scheduler, steps, CFG, size). The face and hands
pass kept the stage card's own values (20 steps at CFG 5.5 in the batch of 21 December), which burn a picture on a
distilled checkpoint: SDXL Turbo, a Lightning or LCM build, a Z-Image "Fast" file. Here, once the base picture is
recognisably few-step (at most ``FEW_STEP_MAX_STEPS`` steps at CFG ``FEW_STEP_MAX_CFG`` or lower), an ADetailer pass
that samples with the same checkpoint gets the base steps, CFG and sampler wherever it asked for more. Denoise,
prompts, scheduler and detector settings stay the operator's. A pass on another checkpoint is left alone, and so is
every job whose base is not few-step.

It reads settings, never a file name. A checkpoint with a sampling lock (``sampling_lock``) is already handled there;
``njr_compiler`` calls this only when no lock was recorded.

Pure: mappings in, new mappings out; no I/O. Evidence carries setting names and values, never prompt text.
"""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from src.pipeline.eye_repair import (
    CFG_KEY,
    DEFAULT_CFG,
    DEFAULT_STEPS,
    SAMPLER_KEY,
    STEPS_KEY,
    eye_repair_on,
)
from src.pipeline.sampling_lock import (
    _ADETAILER_FACE,
    _ADETAILER_HANDS,
    _base_model,
    _put,
    _section,
    _stage_model,
    _text,
)

#: ``provenance.metadata`` key of the record of what was changed.
FOLLOW_METADATA_KEY = "few_step_face_pass"
FOLLOW_CONTRACT = "few_step_face_pass/1"
#: A base picture at or under both limits is a distilled model's recipe; no ordinary checkpoint is run this way.
FEW_STEP_MAX_STEPS = 12
FEW_STEP_MAX_CFG = 2.5
#: What the request builder sends when a pass states nothing (``stages/adetailer_request.py``): face, then hands.
_REQUEST_DEFAULTS = {
    "": (14, 5.5),
    "hands_": (12, 5.0),
    "eyes_": (DEFAULT_STEPS, DEFAULT_CFG),  # EYE-REPAIR-PASS, only when it is on
}
_ADETAILER_EYES = {
    "sampler_name": (SAMPLER_KEY,),
    "steps": (STEPS_KEY,),
    "cfg_scale": (CFG_KEY,),
}
_FOLLOWED = ("steps", "cfg_scale", "sampler_name")


@dataclass(frozen=True, slots=True)
class FollowedParts:
    config: dict[str, Any]
    stages: list[dict[str, Any]]
    evidence: dict[str, Any]


def _number(value: Any) -> float | None:
    try:
        return None if value is None or isinstance(value, bool) else float(value)
    except (TypeError, ValueError):
        return None


def few_step_base(
    stages: list[dict[str, Any]], config: Mapping[str, Any] | None = None
) -> dict[str, Any] | None:
    """The base txt2img picture's steps, CFG and sampler when they are a few-step recipe, else ``None``.

    Read from the stage first, then from ``config`` (a planner may leave the sampler only there).
    """

    base = next((s for s in stages if s.get("enabled") and s.get("stage_type") == "txt2img"), None)
    if base is None:
        return None
    settings = config if config is not None else {}
    sources = (base, _section(base, "extra"), _section(settings, "txt2img"), settings)
    steps = _number(_stated(("steps",), sources))
    cfg = _number(_stated(("cfg_scale",), sources))
    sampler = _text(_stated(("sampler_name", "sampler"), sources))
    if steps is None or cfg is None or not sampler:
        return None
    if not (0 < steps <= FEW_STEP_MAX_STEPS and 0 <= cfg <= FEW_STEP_MAX_CFG):
        return None
    return {"steps": int(steps), "cfg_scale": cfg, "sampler_name": sampler}


def _stated(names: tuple[str, ...], sources: tuple[Mapping[str, Any], ...]) -> Any:
    for source in sources:
        for name in names:
            if source.get(name) is not None and _text(source.get(name)):
                return source[name]
    return None


def follow_few_step_base(
    config: Mapping[str, Any], stages: list[dict[str, Any]]
) -> FollowedParts | None:
    """The job with its ADetailer pass brought down to a few-step base, or ``None`` when nothing has to change."""

    base = few_step_base(stages, config)
    if base is None:
        return None
    chain = deepcopy(stages)
    stage = next(
        (s for s in chain if s.get("enabled") and s.get("stage_type") == "adetailer"), None
    )
    if stage is None:
        return None
    base_model = _base_model(config, chain)
    if not base_model or _stage_model(stage, base_model) != base_model:
        return None  # another checkpoint runs the pass: its settings are its own

    result = deepcopy(dict(config))
    extra = stage.setdefault("extra", {})
    section = result.get("adetailer")
    sources = (extra, _section(result, "adetailer"), result)
    overridden: list[dict[str, Any]] = []
    values: dict[str, Any] = {}
    passes: list[tuple[str, Mapping[str, tuple[str, ...]]]]
    passes = [("", _ADETAILER_FACE), ("hands_", _ADETAILER_HANDS)]
    if eye_repair_on(extra):
        passes.append(("eyes_", _ADETAILER_EYES))
    for prefix, names_by_setting in passes:
        default_steps, default_cfg = _REQUEST_DEFAULTS[prefix]
        steps = _number(_stated(names_by_setting["steps"], sources))
        cfg = _number(_stated(names_by_setting["cfg_scale"], sources))
        steps = default_steps if steps is None else steps
        cfg = default_cfg if cfg is None else cfg
        if steps <= base["steps"] and cfg <= base["cfg_scale"]:
            continue  # this pass already asks for no more than the base picture
        sampler = _stated(names_by_setting["sampler_name"], sources)
        for setting, was in (("steps", steps), ("cfg_scale", cfg), ("sampler_name", sampler)):
            values.update(dict.fromkeys(names_by_setting[setting], base[setting]))
            if was is None or _text(was).casefold() != _text(base[setting]).casefold():
                shown = int(was) if setting == "steps" and was is not None else was
                overridden.append(
                    {
                        "stage": "adetailer",
                        "setting": prefix + setting,
                        "from": shown,
                        "to": base[setting],
                    }
                )
    if not values:
        return None

    if "adetailer_steps" in values:  # the face pass is the stage's own sampling
        stage.update({key: base[key] for key in _FOLLOWED})
        values["sampler"] = base["sampler_name"]
    extra.update(values)
    if isinstance(section, dict):
        _put(section, values, every=True)
    _put(
        result,
        {key: value for key, value in values.items() if key.startswith(("adetailer_", "ad_"))},
        every=False,
    )
    evidence = {
        "contract": FOLLOW_CONTRACT,
        "note": "face and hands pass follows the few-step base picture",
        "limits": {"steps": FEW_STEP_MAX_STEPS, "cfg_scale": FEW_STEP_MAX_CFG},
        "values": dict(base),
        "overridden": overridden,
    }
    return FollowedParts(result, chain, evidence)


__all__ = [
    "FEW_STEP_MAX_CFG",
    "FEW_STEP_MAX_STEPS",
    "FOLLOW_CONTRACT",
    "FOLLOW_METADATA_KEY",
    "FollowedParts",
    "few_step_base",
    "follow_few_step_base",
]
