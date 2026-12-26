"""UXM-05: settings a job carries that its picture engine never reads. The one table of them.

Owner's rule (2026-12-24): such a setting stays where it is and is marked "not used"; making it work or removing it is
decided per setting. Two tables: ``UNREAD`` is read from the finished job, ``NOT_CARRIED`` from the settings the pack
planner compiles, which leave no trace in the job (it notes their names under ``NOT_CARRIED_KEY``).
``tests/pipeline/test_unread_settings.py`` sends the web UI entries through the engine's real request code with the
setting on and off: when an engine starts to read one, that test fails and the entry goes.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from src.image_backends.comfy_klein_profile import klein_comfy_selected
from src.image_backends.image_backend_types import (
    A1111_IMAGE_BACKEND_ID,
    COMFY_IMAGE_BACKEND_ID,
    FORGE_IMAGE_BACKEND_ID,
    resolve_image_backend_id,
)

_WEBUI = (FORGE_IMAGE_BACKEND_ID, A1111_IMAGE_BACKEND_ID)
_COMFY = (COMFY_IMAGE_BACKEND_ID,)
_MODEL = "this model"
_APP = "StableNew"
#: Job metadata: the names from ``NOT_CARRIED`` this job's settings held. Absent when there are none.
NOT_CARRIED_KEY = "settings_not_carried"


@dataclass(frozen=True, slots=True)
class UnreadSetting:
    name: str
    label: str
    engines: tuple[str, ...]
    #: The stage whose request leaves it out.
    stage: str
    #: Whether the job's configuration sets it (an untouched default is not worth a line).
    is_set: Callable[[Mapping[str, Any]], bool]
    #: Who leaves it out, as the notice says it.
    by: str = "this picture engine"


def _section(config: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    section = config.get(name)
    return section if isinstance(section, Mapping) else {}


def _aesthetic(config: Mapping[str, Any]) -> bool:
    return bool(_section(config, "aesthetic").get("enabled"))


def _subject_anchor_boost(config: Mapping[str, Any]) -> bool:
    section = _section(config, "prompt_optimizer")
    return bool(section.get("enabled") and section.get("allow_subject_anchor_boost"))


def _lora_order_off(config: Mapping[str, Any]) -> bool:
    section = _section(config, "prompt_optimizer")
    return bool(section.get("enabled")) and section.get("preserve_lora_relative_order") is False


def _style_left_out(config: Mapping[str, Any]) -> bool:
    return _section(config, "style_lora").get("applied") is False


def _on_klein(is_set: Callable[[Mapping[str, Any]], bool]) -> Callable[[Mapping[str, Any]], bool]:
    return lambda config: is_set(config) and klein_comfy_selected(config) is not None


def _clip_skip(config: Mapping[str, Any]) -> bool:
    # 2 is the program's own default, 1 and 0 say "no skip", which is what this model does.
    return config.get("clip_skip") not in (None, "", 0, 1, 2)


def _global_positive(config: Mapping[str, Any]) -> bool:
    on = _section(config, "pipeline").get("apply_global_positive_txt2img")
    return bool(on and str(config.get("global_positive_prompt") or "").strip())


UNREAD: tuple[UnreadSetting, ...] = (
    UnreadSetting("aesthetic", "Aesthetic settings", _WEBUI, "txt2img", _aesthetic),
    UnreadSetting(
        "aesthetic_img2img",
        "Aesthetic settings for picture to picture",
        _WEBUI,
        "img2img",
        _aesthetic,
    ),
    # The prompt optimizer takes both settings of the boost and changes nothing with them.
    UnreadSetting(
        "subject_anchor_boost",
        "Subject anchor boost",
        (*_WEBUI, COMFY_IMAGE_BACKEND_ID),
        "txt2img",
        _subject_anchor_boost,
    ),
    # ComfyUI loads LoRAs beside the prompt, so their place in it means nothing.
    UnreadSetting(
        "lora_order", "LoRA tags order (prompt optimizer)", _COMFY, "txt2img", _lora_order_off
    ),
    # Left out by the compiler (``_resolve_style_lora``), which logs which of the two it was.
    UnreadSetting(
        "style_lora",
        "Style LoRA (made for another model, or not found)",
        (*_WEBUI, *_COMFY),
        "txt2img",
        _style_left_out,
        "this job",
    ),
    # FLUX.2 Klein on ComfyUI: its fixed graph has no place for these.
    UnreadSetting("aesthetic", "Aesthetic settings", _COMFY, "txt2img", _on_klein(_aesthetic)),
    UnreadSetting("clip_skip", "CLIP skip", _COMFY, "txt2img", _on_klein(_clip_skip), _MODEL),
    UnreadSetting(
        "restore_faces",
        "Restore faces",
        _COMFY,
        "txt2img",
        _on_klein(lambda config: bool(config.get("restore_faces"))),
        _MODEL,
    ),
    UnreadSetting(
        "tiling",
        "Tiling",
        _COMFY,
        "txt2img",
        _on_klein(lambda config: bool(config.get("tiling"))),
        _MODEL,
    ),
    UnreadSetting(
        "refiner",
        "Refiner",
        _COMFY,
        "txt2img",
        _on_klein(lambda config: bool(config.get("use_refiner"))),
        _MODEL,
    ),
    UnreadSetting(
        "global_positive",
        "Global positive words",
        _COMFY,
        "txt2img",
        _on_klein(_global_positive),
        _MODEL,
    ),
)


def _randomization(config: Mapping[str, Any]) -> bool:
    section = _section(config, "randomization")

    def filled(part: str, *keys: str) -> bool:
        holder = _section(section, part)
        return bool(holder.get("enabled")) and any(holder.get(key) for key in keys)

    return bool(section.get("enabled")) and (
        filled("matrix", "slots", "raw_text")
        or filled("wildcards", "tokens", "raw_text")
        or filled("prompt_sr", "rules", "raw_text")
    )


def _prompt_variants(config: Mapping[str, Any]) -> bool:
    count = config.get("max_variants")
    return bool(config.get("randomization_enabled")) and isinstance(count, int) and count > 1


def _lora_list(config: Mapping[str, Any]) -> bool:
    items = config.get("lora_strengths")
    return isinstance(items, (list, tuple)) and any(
        not isinstance(item, Mapping) or item.get("enabled", True) for item in items
    )


def _hypernetwork(config: Mapping[str, Any]) -> bool:
    name = str(_section(config, "txt2img").get("hypernetwork") or "").strip().lower()
    return name not in ("", "none")


def _own_optimizer(config: Mapping[str, Any]) -> bool:
    """The text-to-picture section has optimizer settings of its own that say something else than the general ones."""

    general = _section(config, "prompt_optimizer")
    own = _section(_section(config, "txt2img"), "prompt_optimizer")
    return any(value != general.get(key) for key, value in own.items())


def _old_refiner(config: Mapping[str, Any]) -> bool:
    """A refiner asked for by the older names, where the ones the planner reads do not say the same."""

    stage = _section(config, "txt2img")
    if bool(_section(config, "refiner").get("enabled")):
        return True
    if not stage.get("use_refiner"):
        return bool(stage.get("refiner_enabled"))
    name = stage.get("refiner_model_name")
    return bool(stage.get("refiner_switch_steps")) or bool(
        name and name != stage.get("refiner_checkpoint")
    )


#: Name -> (label, whether the compiled settings hold it). No engine is ever told about these.
NOT_CARRIED: Mapping[str, tuple[str, Callable[[Mapping[str, Any]], bool]]] = {
    "randomization": ("Randomization in the saved settings", _randomization),
    "prompt_variants": ("Prompt variants", _prompt_variants),
    "loop_type": (
        "Loop type",
        lambda config: _section(config, "pipeline").get("loop_type") not in (None, "", "pipeline"),
    ),
    "variant_mode": (
        "Variant mode",
        lambda config: (
            _section(config, "pipeline").get("variant_mode") not in (None, "", "standard", "fanout")
        ),
    ),
    "lora_strengths": ("LoRA strengths outside the pack", _lora_list),
    "hypernetwork": ("Hypernetwork", _hypernetwork),
    "styles": ("Styles", lambda config: bool(_section(config, "txt2img").get("styles"))),
    "own_optimizer": ("Prompt optimizer settings of text to picture", _own_optimizer),
    "old_refiner": ("Refiner in older settings", _old_refiner),
    "refiner_compare_mode": (
        "Refiner compare mode",
        lambda config: bool(_section(config, "pipeline").get("refiner_compare_mode")),
    ),
}
_MATRIX = ("randomization", "prompt_variants")
LABELS: Mapping[str, str] = {
    **{item.name: item.label for item in UNREAD},
    **{name: label for name, (label, _is_set) in NOT_CARRIED.items()},
}
#: Name -> who leaves the setting out.
BY: Mapping[str, str] = {
    **{item.name: item.by for item in UNREAD},
    **dict.fromkeys(NOT_CARRIED, _APP),
}


def note_not_carried(
    config: Mapping[str, Any], metadata: dict[str, Any], *, from_matrix: bool = False
) -> None:
    """Note in the job's ``metadata`` which of the planner's settings are set and go nowhere.

    A job made from a prompt matrix does have variants, and these settings can limit how many: nothing is said then."""

    names = [
        name
        for name, (_label, is_set) in NOT_CARRIED.items()
        if is_set(config) and not (from_matrix and name in _MATRIX)
    ]
    metadata.pop(NOT_CARRIED_KEY, None)
    if names:
        metadata[NOT_CARRIED_KEY] = names


def unread_settings(record: Any) -> tuple[str, ...]:
    """The tables' names that ``record`` sets and nothing will read."""

    engine = resolve_image_backend_id(record.backend_options)
    stages = {stage.stage_type for stage in record.stages if stage.enabled}
    config = record.config
    names = [
        item.name
        for item in UNREAD
        if engine in item.engines and item.stage in stages and item.is_set(config)
    ]
    noted = (getattr(record, "extra_metadata", None) or {}).get(NOT_CARRIED_KEY) or ()
    return tuple(dict.fromkeys([*names, *(name for name in noted if name in NOT_CARRIED)]))


__all__ = [
    "BY",
    "LABELS",
    "NOT_CARRIED",
    "NOT_CARRIED_KEY",
    "UNREAD",
    "UnreadSetting",
    "note_not_carried",
    "unread_settings",
]
