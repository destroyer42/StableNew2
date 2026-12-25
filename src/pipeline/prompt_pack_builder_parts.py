"""The prepared prompt and small config helpers shared by the PromptPack job builder's modules."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from src.conditioning.controlnet import enabled as controlnet_units_enabled
from src.contracts import PackJobEntry
from src.image_backends.model_policy import ModelPolicyResult
from src.pipeline.controlnet_compile import CompiledUnits
from src.pipeline.job_models_v2 import StageConfig
from src.pipeline.openpose_compile import CompiledConditioning
from src.pipeline.prompt_pack_parser import PackRow
from src.pipeline.resolution_layer import PackPromptIntent
from src.prompting.pack_lora_selection import KleinLoraSelection

_TXT2IMG_INACTIVE_HIRES_KEYS = (
    "hr_scale",
    "hr_upscaler",
    "denoising_strength",
    "hr_second_pass_steps",
    "hires_steps",
    "hr_resize_x",
    "hr_resize_y",
)


_RECIPE_SETTINGS = ("steps", "cfg_scale", "sampler_name", "scheduler", "vae")


def note_recipe_values(
    asked: Mapping[str, Any],
    kept: Mapping[str, Any],
    changes: list[dict[str, Any]],
    *,
    composed: bool,
) -> None:
    """Note, for the Preview, every sampling value the model's fixed recipe replaced and the global positive words it left
    out (``composed``: they are already part of the prompt)."""

    before, after = asked.get("txt2img") or {}, kept.get("txt2img") or {}
    for key in _RECIPE_SETTINGS:
        value = before.get(key) or (before.get("sampler") if key == "sampler_name" else None)
        if value in (None, "") or (key == "vae" and str(value).lower() in ("automatic", "none")):
            continue
        if key in after and value != after[key]:
            changes.append({"setting": key, "from": value, "to": after[key]})
    words = "global_positive_prompt"
    switch = (asked.get("pipeline") or {}).get("apply_global_positive_txt2img")
    if not composed and switch and asked.get(words) and kept.get(words) == "":
        changes.append({"setting": words, "from": "set", "to": "", "cleared": True})


@dataclass
class _PreparedPrompt:
    entry: PackJobEntry
    matrix_index: int
    matrix_count: int
    source_config: dict[str, Any]
    config: dict[str, Any]
    stages: list[StageConfig]
    metadata: dict[str, Any]
    style: dict[str, Any] | None
    intent: PackPromptIntent
    #: The one model compile-policy evaluation of this prompt: ``config`` is its nested projection and every record's
    #: flat payload is a projection of it too (P4-2G).
    policy: ModelPolicyResult
    revision: Any = None
    selection: KleinLoraSelection | None = None
    #: Transient (never frozen as text): stored global positive terms and whether the source enabled them, for a target
    #: whose executor cannot apply them (exact Z-Image), and what the profile's own values replaced.
    global_positive: str = ""
    global_positive_enabled: bool = False
    normalizations: tuple[dict[str, Any], ...] = ()
    #: The slot's verified, frozen OpenPose conditioning (PR-IMG-CNET-210); ``None`` when the slot has none.
    conditioning: CompiledConditioning | CompiledUnits | None = None
    #: Content-free expansion evidence for this variant (``MatrixExpansionPlan.provenance``); ``None`` without a Matrix.
    matrix_expansion: dict[str, Any] | None = None


def _row_declares_conditioning(row: PackRow) -> bool:
    """Whether a pack row carries enabled ControlNet conditioning (legacy OpenPose or ordered units)."""

    legacy = row.conditioning
    if legacy is not None and not (isinstance(legacy, Mapping) and legacy.get("enabled") is False):
        return True
    return row.controlnet_units is not None and controlnet_units_enabled(row.controlnet_units)


def _mapping_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    return {}


def _txt2img_hires_enabled(config: dict[str, Any]) -> bool:
    return bool(config.get("enable_hr") or config.get("hires_enabled"))


def _effective_txt2img_stage_config(config: dict[str, Any]) -> dict[str, Any]:
    effective = dict(config or {})
    if not _txt2img_hires_enabled(effective):
        for key in _TXT2IMG_INACTIVE_HIRES_KEYS:
            effective.pop(key, None)
    return effective


def _align_adetailer_enablement(config: dict[str, Any], enabled: bool) -> None:
    """Make the three ADetailer enablement representations agree with the compiled stage membership.

    A new NJR freezes its config next to its stage chain; ``pipeline.adetailer_enabled``, ``adetailer.enabled`` and the
    legacy ``adetailer.adetailer_enabled`` must not contradict that chain (a stale parameter section otherwise reads as
    enabled downstream). Other ADetailer settings are inert while the stage is off and stay untouched; nothing is
    invented when no representation exists and the stage is off.
    """

    pipeline = config.get("pipeline")
    section = config.get("adetailer")
    present = (isinstance(pipeline, dict) and "adetailer_enabled" in pipeline) or (
        isinstance(section, dict) and ("enabled" in section or "adetailer_enabled" in section)
    )
    if not present and not enabled:
        return
    if not isinstance(pipeline, dict):
        pipeline = config["pipeline"] = {}
    if not isinstance(section, dict):
        section = config["adetailer"] = {}
    pipeline["adetailer_enabled"] = enabled
    section["enabled"] = enabled
    section["adetailer_enabled"] = enabled
