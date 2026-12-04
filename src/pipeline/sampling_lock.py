"""Applies a model family's sampling lock to the parts of one fresh job (owner rule, 2026-11-29).

The lock itself (checkpoint match rule, locked values, reason, sources) is data in the model profile
(``forge_zimage_profile.ZIMAGE_TURBO_LOCK``). Here it is applied to what a record will freeze: every enabled stage
that samples with a locked checkpoint (txt2img, img2img/rework, an ADetailer pass on that checkpoint, an img2img
upscale and the hires refine pass) gets the locked sampler, scheduler, steps and CFG, and sends no negative prompt.
Conflicting settings are replaced and recorded, never refused. ``njr_compiler`` is the only caller that builds a record
from the result, so stored jobs replay exactly as recorded.

Pure: mappings in, new mappings out; no I/O. Evidence carries setting names and values, never prompt text.
"""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from src.image_backends.forge_zimage_profile import SamplingLock, turbo_lock_for
from src.pipeline.adetailer_checkpoint import resolve_adetailer_checkpoint

#: ``provenance.metadata`` key; the executor copies it into each stage manifest.
LOCK_METADATA_KEY = "sampling_lock"
LOCK_CONTRACT = "sampling_lock/1"
#: The ADetailer stage setting that carries a lock's shift (Forge's ``distilled_cfg_scale``) to the request.
SHIFT_KEY = "distilled_cfg_scale"

_SETTINGS = ("sampler_name", "scheduler", "steps", "cfg_scale")
#: The spellings of each setting in an ADetailer section: face pass, then hand pass.
_ADETAILER_FACE: dict[str, tuple[str, ...]] = {
    "sampler_name": ("adetailer_sampler", "ad_sampler", "adetailer_sampler_name"),
    "scheduler": ("adetailer_scheduler", "ad_scheduler"),
    "steps": ("adetailer_steps", "ad_steps"),
    "cfg_scale": ("adetailer_cfg", "adetailer_cfg_scale", "ad_cfg_scale"),
}
_ADETAILER_HANDS: dict[str, tuple[str, ...]] = {
    "sampler_name": ("adetailer_hands_sampler",),
    "scheduler": ("adetailer_hands_scheduler",),
    "steps": ("adetailer_hands_steps",),
    "cfg_scale": ("adetailer_hands_cfg",),
}
_ADETAILER_NEGATIVES = (
    "adetailer_negative_prompt",
    "ad_negative_prompt",
    "adetailer_hands_negative_prompt",
)
#: Values that name "no choice of my own", so replacing them is not an override.
_UNSET_TEXT = {"", "inherit", "use same scheduler", "use sampler default"}


@dataclass(frozen=True, slots=True)
class LockedParts:
    config: dict[str, Any]
    stages: list[dict[str, Any]]
    negative_prompt: str
    evidence: dict[str, Any]


def _section(config: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    value = config.get(name)
    return value if isinstance(value, Mapping) else {}


def _text(value: Any) -> str:
    return str(value or "").strip()


def _first_model(*sources: Mapping[str, Any]) -> str:
    for source in sources:
        for key in ("model", "model_name", "base_model", "sd_model_checkpoint"):
            if name := _text(source.get(key)):
                return name
    return ""


def _base_model(config: Mapping[str, Any], stages: list[dict[str, Any]]) -> str:
    """The base generation checkpoint, by the runner's own order (``_base_generation_checkpoint``)."""

    for stage in stages:
        if stage.get("enabled") and stage.get("stage_type") in {"txt2img", "img2img"}:
            if name := _text(stage.get("model")):
                return name
            break
    return _first_model(config, _section(config, "txt2img"), _section(config, "img2img"))


def _stage_model(stage: dict[str, Any], base: str) -> str:
    name = stage.get("stage_type")
    if name == "adetailer":
        try:
            chosen = resolve_adetailer_checkpoint(stage, base)
        except ValueError:
            return ""  # a conflicting legacy selection: the runner refuses it, so nothing here chooses for it
        # An ADetailer-only record may name its checkpoint on the stage alone ("inherit" with no base to read).
        return chosen or _text(stage.get("model"))
    return base or _text(stage.get("model"))


def _samples(stage: dict[str, Any], config: Mapping[str, Any]) -> bool:
    name = stage.get("stage_type")
    if name in {"txt2img", "img2img", "adetailer"}:
        return True
    if name == "upscale":  # only the img2img upscale mode runs the checkpoint
        mode = _section(stage, "extra").get("upscale_mode") or _section(config, "upscale").get(
            "upscale_mode"
        )
        return _text(mode) == "img2img"
    return False


def locked_stages(
    config: Mapping[str, Any], stages: list[dict[str, Any]]
) -> dict[str, SamplingLock]:
    """``{stage type: lock}`` for every enabled stage that samples with a locked checkpoint."""

    base = _base_model(config, stages)
    found: dict[str, SamplingLock] = {}
    for stage in stages:
        if not stage.get("enabled") or not _samples(stage, config):
            continue
        lock = turbo_lock_for(_stage_model(stage, base))
        if lock is not None:
            found[str(stage["stage_type"])] = lock
    return found


def _same(key: str, requested: Any, locked: Any) -> bool:
    if key in {"steps", "cfg_scale"}:
        try:
            return float(requested) == float(locked)
        except (TypeError, ValueError):
            return False
    return _text(requested).casefold() == _text(locked).casefold()


def _stated(value: Any) -> bool:
    return value is not None and not (
        isinstance(value, str) and value.strip().casefold() in _UNSET_TEXT
    )


def _setting_sources(
    stage_type: str, config: Mapping[str, Any], stage: Mapping[str, Any]
) -> list[tuple[str, tuple[str, ...], Mapping[str, Any]]]:
    """``(prefix, setting names, mapping)``: where one stage's settings can be stated in one configuration."""

    extra = _section(stage, "extra")
    plain: dict[str, tuple[str, ...]] = {key: (key,) for key in _SETTINGS}
    plain["sampler_name"] = ("sampler_name", "sampler")
    flat: dict[str, tuple[str, ...]] = {key: (f"img2img_{key}",) for key in _SETTINGS}
    rows: list[tuple[str, dict[str, tuple[str, ...]], Mapping[str, Any]]] = []
    if stage_type == "adetailer":
        for source in (_section(config, "adetailer"), extra):
            rows += [("", _ADETAILER_FACE, source), ("hands_", _ADETAILER_HANDS, source)]
    else:
        rows += [("", plain, _section(config, stage_type)), ("", plain, extra), ("", plain, stage)]
        if stage_type == "txt2img":
            rows.append(("", plain, config))
        elif stage_type == "img2img":
            rows.append(("", flat, config))
    return [
        (prefix + key, names[key], source) for prefix, names, source in rows for key in _SETTINGS
    ]


def _overrides(
    locks: Mapping[str, SamplingLock],
    configs: tuple[Mapping[str, Any], ...],
    stages: tuple[list[dict[str, Any]], ...],
) -> list[dict[str, Any]]:
    """One record per stated value a lock replaces; the first source that states a differing value is the one shown."""

    found: dict[tuple[str, str], dict[str, Any]] = {}
    for stage_type, lock in locks.items():
        for config, chain in zip(configs, stages, strict=True):
            stage = next((item for item in chain if item.get("stage_type") == stage_type), {})
            for setting, names, source in _setting_sources(stage_type, config, stage):
                locked = lock.values[setting.removeprefix("hands_")]
                for name in names:
                    value = source.get(name)
                    if _stated(value) and not _same(setting.removeprefix("hands_"), value, locked):
                        found.setdefault(
                            (stage_type, setting),
                            {"stage": stage_type, "setting": setting, "from": value, "to": locked},
                        )
    return list(found.values())


def _put(target: dict[str, Any], values: Mapping[str, Any], *, every: bool) -> None:
    for key, value in values.items():
        if every or key in target:
            target[key] = value


def _lock_plain_stage(config: dict[str, Any], stage: dict[str, Any], lock: SamplingLock) -> None:
    """txt2img, img2img and an img2img upscale: the same four settings, under their plain names."""

    name = str(stage["stage_type"])
    values = {**lock.values, "sampler": lock.sampler}
    stage.update(lock.values)
    extra = stage.setdefault("extra", {})
    _put(extra, {**values, "negative_prompt": "", "negative_adjust": ""}, every=False)
    # The executor reads the later stages' settings from ``extra``, over the stage's own fields.
    if name != "txt2img":
        _put(extra, {**lock.values, "negative_prompt": ""}, every=True)
    if name == "img2img" and lock.shift is not None:
        # The re-work request carries the family's shift too (the executor sends it); Forge's own default is 3.5.
        extra[SHIFT_KEY] = lock.shift
    section = config.get(name)
    if isinstance(section, dict):
        _put(section, lock.values, every=True)
        _put(
            section,
            {"sampler": lock.sampler, "negative_prompt": "", "negative_adjust": ""},
            every=False,
        )
    if name == "txt2img":
        _put(config, values, every=not isinstance(section, dict))
        # The hires refine pass samples with the same checkpoint.
        refine = {
            "hr_second_pass_steps": lock.steps,
            "hr_sampler_name": lock.sampler,
            "hr_scheduler": lock.scheduler,
            "hr_cfg": lock.cfg_scale,
        }
        for target in (config, section, extra):
            if isinstance(target, dict):
                target.update({key: value for key, value in refine.items() if target.get(key)})
    elif name == "img2img":
        _put(config, {f"img2img_{key}": value for key, value in lock.values.items()}, every=False)


def _lock_adetailer(
    config: dict[str, Any], stage: dict[str, Any], lock: SamplingLock, *, inherits: bool
) -> None:
    """Both passes, in every spelling. ``inherits``: the base negative is already empty, so "" sends none."""

    values: dict[str, Any] = {**lock.values, "sampler": lock.sampler}
    for names_by_setting in (_ADETAILER_FACE, _ADETAILER_HANDS):
        for setting, names in names_by_setting.items():
            values.update(dict.fromkeys(names, lock.values[setting]))
    # The executor falls back to the base prompt's negative when the pass names none; a blank space sends nothing.
    values.update(dict.fromkeys((*_ADETAILER_NEGATIVES, "negative_prompt"), ""))
    if not inherits:
        values["adetailer_negative_prompt"] = " "
    stage.update(lock.values)
    extra = stage.setdefault("extra", {})
    extra.update(values)
    if lock.shift is not None:
        # Forge runs a masked inpaint at its own default shift unless the request names one; the executor sends this.
        extra[SHIFT_KEY] = lock.shift
    section = config.get("adetailer")
    if isinstance(section, dict):
        _put(section, values, every=True)
    _put(
        config,
        {key: value for key, value in values.items() if key.startswith(("adetailer_", "ad_"))},
        every=False,
    )


def _negative_present(
    stage_type: str, config: Mapping[str, Any], stage: Mapping[str, Any], negative_prompt: str
) -> bool:
    pipeline = _section(config, "pipeline")
    if stage_type != "adetailer":  # ADetailer never has global terms applied
        flag = f"apply_global_negative_{stage_type}"
        if _text(config.get("global_negative_prompt")) and pipeline.get(flag, True):
            return True
    sources = (
        config if stage_type == "txt2img" else {},
        _section(config, stage_type),
        _section(stage, "extra"),
    )
    names = _ADETAILER_NEGATIVES if stage_type == "adetailer" else ("negative_prompt",)
    return bool(negative_prompt.strip()) or any(
        _text(source.get(name)) for source in sources for name in names
    )


def apply_sampling_lock(
    config: Mapping[str, Any],
    stages: list[dict[str, Any]],
    negative_prompt: str,
    *,
    requested: Mapping[str, Any] | None = None,
) -> LockedParts | None:
    """The locked parts of one job, or ``None`` when no enabled stage samples with a locked checkpoint.

    ``stages`` are ``StageConfig.to_dict`` mappings. ``requested`` is the configuration as the operator's settings
    stated it, when a planner normalized it before this step: it only decides what is reported as overridden.
    """

    locks = locked_stages(config, stages)
    if not locks:
        return None
    result = deepcopy(dict(config))
    chain = deepcopy(stages)
    asked: Mapping[str, Any] = requested if requested is not None else {}
    overridden = _overrides(locks, (asked, config), (chain, chain))
    by_type = {str(stage["stage_type"]): stage for stage in chain if stage.get("enabled")}
    lock = next(iter(locks.values()))
    base_locked = bool(set(locks) & {"txt2img", "img2img"})
    # Every locked stage would have sent the base negative (an ADetailer pass borrows it when it names none).
    dropped = any(
        _negative_present(name, source, by_type[name], negative_prompt)
        for name in locks
        for source in (config, asked)
    )

    for stage_type, stage_lock in locks.items():
        stage = by_type[stage_type]
        if stage_type == "adetailer":
            _lock_adetailer(
                result, stage, stage_lock, inherits=base_locked or not negative_prompt.strip()
            )
        else:
            _lock_plain_stage(result, stage, stage_lock)
            pipeline = result.get("pipeline")
            pipeline = dict(pipeline) if isinstance(pipeline, Mapping) else {}
            pipeline[f"apply_global_negative_{stage_type}"] = False
            result["pipeline"] = pipeline

    final_negative = negative_prompt
    if base_locked:
        # A pass on another checkpoint that borrowed the base negative keeps it as its own.
        other = by_type.get("adetailer")
        if other is not None and "adetailer" not in locks and negative_prompt.strip():
            extra = other.setdefault("extra", {})
            if not _text(extra.get("adetailer_negative_prompt")):
                extra["adetailer_negative_prompt"] = negative_prompt
        final_negative = ""
        _put(result, {"negative_prompt": ""}, every=False)
        section = result.get("txt2img")
        if isinstance(section, dict):
            _put(section, {"negative_prompt": ""}, every=False)

    evidence = {
        "contract": LOCK_CONTRACT,
        "lock": lock.reference(),
        "note": lock.note,
        "values": dict(lock.values),
        "stages": list(locks),
        "overridden": overridden,
        "negative_prompt_dropped": dropped,
    }
    return LockedParts(result, chain, final_negative, evidence)


def lock_stage_config(config: Mapping[str, Any], stage_type: str) -> dict[str, Any]:
    """``config`` as a job running only ``stage_type`` would be locked (unchanged for every other checkpoint).

    For a planner that shows a stage's values before compiling them (Learning's Preview); the compile applies the
    same lock again, so what was shown is what runs.
    """

    section = _section(config, stage_type)
    own = _first_model(section)
    stage = {
        "stage_type": stage_type,
        "enabled": True,
        "model": own or None,
        "extra": dict(section),
    }
    locked = apply_sampling_lock(config, [stage], _text(config.get("negative_prompt")))
    return dict(config) if locked is None else locked.config


def lock_manifest_block(metadata: Any) -> dict[str, Any]:
    """The job's lock record for its stage manifests, or ``{}``."""

    if not isinstance(metadata, Mapping) or not metadata.get(LOCK_METADATA_KEY):
        return {}
    return {LOCK_METADATA_KEY: deepcopy(metadata[LOCK_METADATA_KEY])}


def lock_summary(metadata: Any) -> str:
    """The recorded lock as one line ("Locked by the Z-Image Turbo profile: CFG 7 → 1, ..."), or ``""``."""

    block = lock_manifest_block(metadata).get(LOCK_METADATA_KEY)
    if not isinstance(block, Mapping):
        return ""
    labels = {
        "sampler_name": "sampler",
        "scheduler": "scheduler",
        "steps": "steps",
        "cfg_scale": "CFG",
    }
    changes = []
    for item in block.get("overridden") or ():
        setting = str(item.get("setting") or "")
        label = labels.get(setting.removeprefix("hands_"), setting)
        where = f"{item.get('stage')} {'hands ' if setting.startswith('hands_') else ''}"
        shown = tuple(
            f"{value:g}" if isinstance(value, float) else str(value)
            for value in (item.get("from"), item.get("to"))
        )
        changes.append(f"{where}{label} {shown[0]} → {shown[1]}")
    if block.get("negative_prompt_dropped"):
        changes.append("negative prompt not sent")
    note = str(block.get("note") or "")
    head = note[:1].upper() + note[1:]
    return f"{head}: {', '.join(changes)}" if changes else head


__all__ = [
    "LOCK_CONTRACT",
    "LOCK_METADATA_KEY",
    "LockedParts",
    "apply_sampling_lock",
    "lock_manifest_block",
    "lock_stage_config",
    "lock_summary",
    "locked_stages",
]
