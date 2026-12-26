# Subsystem: Pipeline
# Role: Canonical config merger for PromptPack + stage overrides → merged PipelineConfig.

"""ConfigMergerV2: Merge PromptPack-derived base configs with stage card overrides.

This module provides the canonical merging logic for combining:
- A base PipelineConfig (from PromptPack + defaults)
- Per-stage overrides (from Pipeline tab stage cards)
- Override flags (the "config override" checkbox semantics)

The merger is pure and pipeline-local: no Tk, no AppState, no queue types.
It always returns new instances (deep copies) and never mutates inputs.

Merging Rules:
- Override flag OFF: ignore stage overrides, use base config
- Override flag ON:
  - Scalar fields: override wins if not None, else fallback to base
  - Nested configs (Refiner/Hires/ADetailer):
    - If override.enabled=False → stage disabled
    - If override.enabled=True → merge nested fields with same precedence
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from src.pipeline import adetailer_character_lora, eye_repair, klein_face_pass
from src.pipeline.adetailer_checkpoint import (
    CHECKPOINT_SELECTION_KEY,
    ADetailerCheckpointSelection,
)

# ---------------------------------------------------------------------------
# Protocols for type safety without importing concrete types
# ---------------------------------------------------------------------------


@runtime_checkable
class StageConfigLike(Protocol):
    """Protocol for stage config objects that have an enabled flag."""

    enabled: bool


@runtime_checkable
class HasRefinerConfig(Protocol):
    """Protocol for configs that have refiner sub-config."""

    refiner_enabled: bool
    refiner_model_name: str | None
    refiner_switch_at: float


@runtime_checkable
class HasHiresConfig(Protocol):
    """Protocol for configs that have hires fix sub-config."""

    hires_fix: dict[str, Any]


# ---------------------------------------------------------------------------
# Data classes for override structures
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StageOverrideFlags:
    """Flags indicating which stage overrides should be applied.

    When a flag is True, the corresponding stage card settings will override
    the PromptPack/base config. When False, base config is used unchanged.
    """

    txt2img_override_enabled: bool = False
    img2img_override_enabled: bool = False
    upscale_override_enabled: bool = False
    refiner_override_enabled: bool = False
    hires_override_enabled: bool = False
    adetailer_override_enabled: bool = False


@dataclass
class RefinerOverrides:
    """Refiner-specific override settings."""

    enabled: bool | None = None
    model_name: str | None = None
    switch_at: float | None = None


@dataclass
class HiresOverrides:
    """Hires fix override settings."""

    enabled: bool | None = None
    upscaler_name: str | None = None
    denoise_strength: float | None = None
    scale_factor: float | None = None
    steps: int | None = None


#: What the ADetailer card saves only when it is switched on or changed: a missing key means off, or the standard value.
_SAVED_WHEN_SET = (
    adetailer_character_lora.KEY,
    klein_face_pass.KEY,
    eye_repair.KEY,
    eye_repair.STRENGTH_KEY,
    eye_repair.PROMPT_KEY,
    eye_repair.NEGATIVE_KEY,
)


@dataclass
class ADetailerOverrides:
    """ADetailer override settings."""

    enabled: bool | None = None
    checkpoint_model: str | None = None
    model: str | None = None
    confidence: float | None = None
    max_detections: int | None = None
    mask_blur: int | None = None
    denoise_strength: float | None = None
    # Additional override fields for full ADetailer support
    sampler: str | None = None
    scheduler: str | None = None
    steps: int | None = None
    cfg_scale: float | None = None
    prompt: str | None = None
    negative_prompt: str | None = None
    # Mask processing
    mask_feather: int | None = None
    dilate_erode: int | None = None
    inpaint_padding: int | None = None
    inpaint_only_masked: bool | None = None
    use_inpaint_width_height: bool | None = None
    inpaint_width: int | None = None
    inpaint_height: int | None = None
    mask_merge_invert: str | None = None
    enable_face_pass: bool | None = None
    # Mask filtering
    mask_filter_method: str | None = None
    mask_k_largest: int | None = None
    mask_min_ratio: float | None = None
    mask_max_ratio: float | None = None
    hands_model: str | None = None
    enable_hands_pass: bool | None = None
    hands_confidence: float | None = None
    hands_steps: int | None = None
    hands_cfg_scale: float | None = None
    hands_denoise_strength: float | None = None
    hands_sampler: str | None = None
    hands_scheduler: str | None = None
    hands_prompt: str | None = None
    hands_negative_prompt: str | None = None
    hands_inpaint_only_masked: bool | None = None
    hands_padding: int | None = None
    hands_use_inpaint_width_height: bool | None = None
    hands_inpaint_width: int | None = None
    hands_inpaint_height: int | None = None
    hands_mask_filter_method: str | None = None
    hands_mask_k_largest: int | None = None
    hands_mask_min_ratio: float | None = None
    hands_mask_max_ratio: float | None = None
    hands_dilate_erode: int | None = None
    hands_mask_blur: int | None = None
    hands_mask_feather: int | None = None
    hands_mask_merge_invert: str | None = None

    face_mode: str | None = None
    face_mode_profiles: dict[str, Any] | None = None
    replace_face_mode: bool = False
    checkpoint_selection: ADetailerCheckpointSelection | None = None
    #: The ``_SAVED_WHEN_SET`` keys the card has; ``None`` when the overrides do not come from a card.
    saved_when_set: dict[str, Any] | None = None

    @classmethod
    def from_stage_config(cls, adetailer_config: dict[str, Any]) -> ADetailerOverrides | None:
        if not adetailer_config:
            return None

        def _first_defined(*values: Any) -> Any:
            for value in values:
                if value is not None:
                    return value
            return None

        return cls(
            face_mode=adetailer_config.get("face_mode"),
            face_mode_profiles=adetailer_config.get("face_mode_profiles"),
            replace_face_mode=True,
            saved_when_set={
                key: adetailer_config[key]
                for key in _SAVED_WHEN_SET
                if adetailer_config.get(key) is not None
            },
            checkpoint_selection=ADetailerCheckpointSelection.from_config(adetailer_config),
            enabled=_first_defined(
                adetailer_config.get("adetailer_enabled"),
                adetailer_config.get("enabled"),
                False,
            ),
            checkpoint_model=_first_defined(
                adetailer_config.get("adetailer_checkpoint_model"),
                adetailer_config.get("sd_model_checkpoint"),
            ),
            model=_first_defined(
                adetailer_config.get("model"),
                adetailer_config.get("adetailer_model"),
            ),
            confidence=_first_defined(
                adetailer_config.get("confidence"),
                adetailer_config.get("ad_confidence"),
                adetailer_config.get("adetailer_confidence"),
            ),
            max_detections=adetailer_config.get("max_detections"),
            denoise_strength=_first_defined(
                adetailer_config.get("denoising_strength"),
                adetailer_config.get("ad_denoising_strength"),
                adetailer_config.get("adetailer_denoise"),
            ),
            # Additional settings from GUI
            sampler=_first_defined(
                adetailer_config.get("sampler_name"),
                adetailer_config.get("ad_sampler"),
                adetailer_config.get("adetailer_sampler"),
            ),
            scheduler=_first_defined(
                adetailer_config.get("scheduler"),
                adetailer_config.get("ad_scheduler"),
                adetailer_config.get("adetailer_scheduler"),
            ),
            steps=_first_defined(
                adetailer_config.get("steps"),
                adetailer_config.get("ad_steps"),
                adetailer_config.get("adetailer_steps"),
            ),
            cfg_scale=_first_defined(
                adetailer_config.get("cfg_scale"),
                adetailer_config.get("ad_cfg_scale"),
                adetailer_config.get("adetailer_cfg"),
            ),
            prompt=adetailer_config.get("adetailer_prompt"),
            negative_prompt=adetailer_config.get("adetailer_negative_prompt"),
            # Mask processing
            mask_blur=_first_defined(
                adetailer_config.get("mask_blur"),
                adetailer_config.get("ad_mask_blur"),
            ),
            mask_feather=_first_defined(
                adetailer_config.get("mask_feather"),
                adetailer_config.get("ad_mask_feather"),
                adetailer_config.get("adetailer_mask_feather"),
            ),
            dilate_erode=_first_defined(
                adetailer_config.get("mask_dilate_erode"),
                adetailer_config.get("ad_dilate_erode"),
            ),
            inpaint_padding=_first_defined(
                adetailer_config.get("ad_inpaint_only_masked_padding"),
                adetailer_config.get("adetailer_padding"),
                adetailer_config.get("inpaint_padding"),
            ),
            inpaint_only_masked=adetailer_config.get("ad_inpaint_only_masked"),
            use_inpaint_width_height=adetailer_config.get("ad_use_inpaint_width_height"),
            inpaint_width=adetailer_config.get("ad_inpaint_width"),
            inpaint_height=adetailer_config.get("ad_inpaint_height"),
            mask_merge_invert=_first_defined(
                adetailer_config.get("ad_mask_merge_invert"),
                adetailer_config.get("mask_merge_mode"),
            ),
            enable_face_pass=adetailer_config.get("enable_face_pass"),
            # Mask filtering
            mask_filter_method=_first_defined(
                adetailer_config.get("mask_filter_method"),
                adetailer_config.get("ad_mask_filter_method"),
            ),
            mask_k_largest=_first_defined(
                adetailer_config.get("mask_k_largest"),
                adetailer_config.get("ad_mask_k_largest"),
            ),
            mask_min_ratio=_first_defined(
                adetailer_config.get("mask_min_ratio"),
                adetailer_config.get("ad_mask_min_ratio"),
            ),
            mask_max_ratio=_first_defined(
                adetailer_config.get("mask_max_ratio"),
                adetailer_config.get("ad_mask_max_ratio"),
            ),
            hands_model=_first_defined(
                adetailer_config.get("adetailer_hands_model"),
                adetailer_config.get("hands_model"),
            ),
            enable_hands_pass=_first_defined(
                adetailer_config.get("enable_hands_pass"),
                adetailer_config.get("ad_hands_enabled"),
            ),
            hands_confidence=adetailer_config.get("adetailer_hands_confidence"),
            hands_steps=adetailer_config.get("adetailer_hands_steps"),
            hands_cfg_scale=adetailer_config.get("adetailer_hands_cfg"),
            hands_denoise_strength=adetailer_config.get("adetailer_hands_denoise"),
            hands_sampler=adetailer_config.get("adetailer_hands_sampler"),
            hands_scheduler=adetailer_config.get("adetailer_hands_scheduler"),
            hands_prompt=adetailer_config.get("adetailer_hands_prompt"),
            hands_negative_prompt=adetailer_config.get("adetailer_hands_negative_prompt"),
            hands_inpaint_only_masked=adetailer_config.get("ad_hands_inpaint_only_masked"),
            hands_padding=_first_defined(
                adetailer_config.get("ad_hands_padding"),
                adetailer_config.get("hands_padding"),
            ),
            hands_use_inpaint_width_height=adetailer_config.get(
                "ad_hands_use_inpaint_width_height"
            ),
            hands_inpaint_width=adetailer_config.get("ad_hands_inpaint_width"),
            hands_inpaint_height=adetailer_config.get("ad_hands_inpaint_height"),
            hands_mask_filter_method=adetailer_config.get("ad_hands_mask_filter_method"),
            hands_mask_k_largest=adetailer_config.get("ad_hands_mask_k"),
            hands_mask_min_ratio=adetailer_config.get("ad_hands_mask_min_ratio"),
            hands_mask_max_ratio=adetailer_config.get("ad_hands_mask_max_ratio"),
            hands_dilate_erode=adetailer_config.get("ad_hands_dilate_erode"),
            hands_mask_blur=adetailer_config.get("ad_hands_mask_blur"),
            hands_mask_feather=adetailer_config.get("ad_hands_mask_feather"),
            hands_mask_merge_invert=adetailer_config.get("ad_hands_mask_merge_invert"),
        )


@dataclass
class Txt2ImgOverrides:
    """Override settings for txt2img stage."""

    enabled: bool | None = None
    model: str | None = None
    vae: str | None = None
    sampler: str | None = None
    scheduler: str | None = None
    steps: int | None = None
    cfg_scale: float | None = None
    width: int | None = None
    height: int | None = None
    prompt: str | None = None
    negative_prompt: str | None = None
    seed: int | None = None
    # Nested sub-configs
    refiner: RefinerOverrides | None = None
    hires: HiresOverrides | None = None
    subseed: int | None = None
    subseed_strength: float | None = None


@dataclass
class Img2ImgOverrides:
    """Override settings for img2img stage."""

    enabled: bool | None = None
    model: str | None = None
    vae: str | None = None
    sampler: str | None = None
    scheduler: str | None = None
    steps: int | None = None
    cfg_scale: float | None = None
    denoise_strength: float | None = None
    width: int | None = None
    height: int | None = None
    prompt: str | None = None
    negative_prompt: str | None = None
    seed: int | None = None


@dataclass
class UpscaleOverrides:
    """Override settings for upscale stage."""

    enabled: bool | None = None
    upscaler_name: str | None = None
    scale_factor: float | None = None
    denoise_strength: float | None = None
    tile_size: int | None = None


@dataclass
class StageOverridesBundle:
    """Container for all stage-specific overrides.

    This bundle is passed to ConfigMergerV2.merge_pipeline along with
    StageOverrideFlags to indicate which overrides should be applied.
    """

    txt2img: Txt2ImgOverrides | None = None
    img2img: Img2ImgOverrides | None = None
    upscale: UpscaleOverrides | None = None
    refiner: RefinerOverrides | None = None
    hires: HiresOverrides | None = None
    adetailer: ADetailerOverrides | None = None


# ---------------------------------------------------------------------------
# ConfigMergerV2 implementation
# ---------------------------------------------------------------------------


class ConfigMergerV2:
    """Canonical merger for PromptPack + stage overrides into a PipelineConfig.

    This class provides pure static methods that:
    - Accept base pipeline config (from PromptPack + defaults)
    - Accept stage-specific overrides (or None when not present)
    - Accept override-enabled flags per stage
    - Compute a new pipeline config respecting precedence rules

    Key guarantees:
    - All methods are pure: no side effects, no mutations
    - Always returns new instances (deep copies)
    - No GUI imports, no controller imports, no randomizer/executor imports
    """

    @staticmethod
    def merge_pipeline(
        base_config: dict[str, Any],
        stage_overrides: StageOverridesBundle | None,
        override_flags: StageOverrideFlags,
    ) -> dict[str, Any]:
        """Merge base pipeline config with stage overrides.

        Args:
            base_config: PromptPack-derived base configuration dict.
            stage_overrides: Container with per-stage override configs.
            override_flags: Flags indicating which overrides to apply.

        Returns:
            A NEW merged config dict; base_config is not mutated.
        """
        # Start with a deep copy of base config
        merged = deepcopy(base_config)

        if stage_overrides is None:
            return merged

        # Merge txt2img stage
        if override_flags.txt2img_override_enabled and stage_overrides.txt2img is not None:
            merged = ConfigMergerV2._merge_txt2img_into_config(
                merged, stage_overrides.txt2img, override_flags
            )

        # Merge img2img stage
        if override_flags.img2img_override_enabled and stage_overrides.img2img is not None:
            merged = ConfigMergerV2._merge_img2img_into_config(merged, stage_overrides.img2img)

        # Merge upscale stage
        if override_flags.upscale_override_enabled and stage_overrides.upscale is not None:
            merged = ConfigMergerV2._merge_upscale_into_config(merged, stage_overrides.upscale)

        # Merge refiner settings (can be overridden independently)
        if override_flags.refiner_override_enabled and stage_overrides.refiner is not None:
            merged = ConfigMergerV2._merge_refiner_into_config(merged, stage_overrides.refiner)

        # Merge hires settings (can be overridden independently)
        if override_flags.hires_override_enabled and stage_overrides.hires is not None:
            merged = ConfigMergerV2._merge_hires_into_config(merged, stage_overrides.hires)

        # Merge adetailer settings
        if override_flags.adetailer_override_enabled and stage_overrides.adetailer is not None:
            merged = ConfigMergerV2._merge_adetailer_into_config(merged, stage_overrides.adetailer)

        return merged

    @staticmethod
    def merge_stage(
        base_stage_config: dict[str, Any],
        override_stage_config: dict[str, Any] | None,
        override_enabled: bool,
    ) -> dict[str, Any]:
        """Merge a single stage config with field-level precedence rules.

        Args:
            base_stage_config: Base stage configuration dict.
            override_stage_config: Override values (or None).
            override_enabled: Whether overrides should be applied.

        Returns:
            A NEW merged stage config dict.
        """
        # If override disabled or no overrides, return deep copy of base
        if not override_enabled or override_stage_config is None:
            return deepcopy(base_stage_config)

        # Start with deep copy of base
        merged = deepcopy(base_stage_config)

        # Apply overrides: override field wins if not None
        for key, value in override_stage_config.items():
            if value is not None:
                # Handle nested dicts (like hires_fix, refiner settings)
                if isinstance(value, dict) and isinstance(merged.get(key), dict):
                    merged[key] = ConfigMergerV2._merge_nested_dict(merged[key], value)
                else:
                    merged[key] = value

        return merged

    @staticmethod
    def merge_refiner_config(
        base_refiner: dict[str, Any],
        override_refiner: RefinerOverrides | None,
        override_enabled: bool,
    ) -> dict[str, Any]:
        """Merge refiner sub-config with precedence rules.

        If override.enabled is False, the entire refiner stage is disabled.
        If override.enabled is True, individual fields are merged.
        """
        if not override_enabled or override_refiner is None:
            return deepcopy(base_refiner)

        merged = deepcopy(base_refiner)

        # Check enable flag first - if override explicitly disables, disable entirely
        if override_refiner.enabled is not None:
            merged["enabled"] = override_refiner.enabled
            if not override_refiner.enabled:
                # Disabled - return with enabled=False
                return merged

        # Merge individual fields (override wins if not None)
        if override_refiner.model_name is not None:
            merged["model_name"] = override_refiner.model_name
        if override_refiner.switch_at is not None:
            merged["switch_at"] = override_refiner.switch_at

        return merged

    @staticmethod
    def merge_hires_config(
        base_hires: dict[str, Any],
        override_hires: HiresOverrides | None,
        override_enabled: bool,
    ) -> dict[str, Any]:
        """Merge hires fix sub-config with precedence rules.

        If override.enabled is False, the entire hires stage is disabled.
        If override.enabled is True, individual fields are merged.
        """
        if not override_enabled or override_hires is None:
            return deepcopy(base_hires)

        merged = deepcopy(base_hires)

        # Check enable flag first
        if override_hires.enabled is not None:
            merged["enabled"] = override_hires.enabled
            if not override_hires.enabled:
                return merged

        # Merge individual fields
        if override_hires.upscaler_name is not None:
            merged["upscaler_name"] = override_hires.upscaler_name
        if override_hires.denoise_strength is not None:
            merged["denoise_strength"] = override_hires.denoise_strength
        if override_hires.scale_factor is not None:
            merged["scale_factor"] = override_hires.scale_factor
        if override_hires.steps is not None:
            merged["steps"] = override_hires.steps

        return merged

    @staticmethod
    def merge_adetailer_config(
        base_adetailer: dict[str, Any],
        override_adetailer: ADetailerOverrides | None,
        override_enabled: bool,
    ) -> dict[str, Any]:
        """Merge ADetailer sub-config with precedence rules."""
        if not override_enabled or override_adetailer is None:
            merged = deepcopy(base_adetailer)
            legacy_detector_model = merged.pop("model", None)
            if legacy_detector_model is not None and "adetailer_model" not in merged:
                merged["adetailer_model"] = legacy_detector_model
            return merged

        merged = deepcopy(base_adetailer)
        legacy_detector_model = merged.pop("model", None)
        if legacy_detector_model is not None and "adetailer_model" not in merged:
            merged["adetailer_model"] = legacy_detector_model

        if override_adetailer.enabled is not None:
            merged["enabled"] = override_adetailer.enabled
            merged["adetailer_enabled"] = override_adetailer.enabled
            if not override_adetailer.enabled:
                return merged

        # Core detection settings
        if override_adetailer.replace_face_mode:
            merged.pop("face_mode", None)
            merged.pop("face_mode_profiles", None)
        if override_adetailer.face_mode is not None:
            merged["face_mode"] = override_adetailer.face_mode
        if override_adetailer.face_mode_profiles is not None:
            merged["face_mode_profiles"] = deepcopy(override_adetailer.face_mode_profiles)

        if override_adetailer.saved_when_set is not None:
            for key in _SAVED_WHEN_SET:
                merged.pop(key, None)
            merged.update(override_adetailer.saved_when_set)

        if override_adetailer.checkpoint_selection is not None:
            merged[CHECKPOINT_SELECTION_KEY] = override_adetailer.checkpoint_selection.to_dict()
        elif override_adetailer.checkpoint_model is not None:
            merged.pop(CHECKPOINT_SELECTION_KEY, None)
        if override_adetailer.checkpoint_model is not None:
            merged["adetailer_checkpoint_model"] = override_adetailer.checkpoint_model
            merged["sd_model_checkpoint"] = override_adetailer.checkpoint_model
        if override_adetailer.model is not None:
            merged["adetailer_model"] = override_adetailer.model
        if override_adetailer.confidence is not None:
            merged["confidence"] = override_adetailer.confidence
            merged["adetailer_confidence"] = override_adetailer.confidence  # Dual key
            merged["ad_confidence"] = override_adetailer.confidence
        if override_adetailer.max_detections is not None:
            merged["max_detections"] = override_adetailer.max_detections

        # Generation settings
        if override_adetailer.sampler is not None:
            merged["sampler_name"] = override_adetailer.sampler
            merged["adetailer_sampler"] = override_adetailer.sampler  # Dual key
            merged["ad_sampler"] = override_adetailer.sampler
        if override_adetailer.scheduler is not None:
            merged["scheduler"] = override_adetailer.scheduler
            merged["adetailer_scheduler"] = override_adetailer.scheduler  # Dual key
        if override_adetailer.steps is not None:
            merged["steps"] = override_adetailer.steps
            merged["adetailer_steps"] = override_adetailer.steps  # Dual key
            merged["ad_steps"] = override_adetailer.steps
        if override_adetailer.cfg_scale is not None:
            merged["cfg_scale"] = override_adetailer.cfg_scale
            merged["adetailer_cfg"] = override_adetailer.cfg_scale  # Dual key
            merged["ad_cfg_scale"] = override_adetailer.cfg_scale
        if override_adetailer.denoise_strength is not None:
            merged["denoise_strength"] = override_adetailer.denoise_strength
            merged["adetailer_denoise"] = override_adetailer.denoise_strength  # Dual key
            merged["ad_denoising_strength"] = override_adetailer.denoise_strength

        # Prompt settings
        if override_adetailer.prompt is not None:
            merged["adetailer_prompt"] = override_adetailer.prompt
            merged["ad_prompt"] = override_adetailer.prompt
        if override_adetailer.negative_prompt is not None:
            merged["adetailer_negative_prompt"] = override_adetailer.negative_prompt
            merged["ad_negative_prompt"] = override_adetailer.negative_prompt

        # Mask processing settings
        if override_adetailer.mask_blur is not None:
            merged["mask_blur"] = override_adetailer.mask_blur
            merged["ad_mask_blur"] = override_adetailer.mask_blur  # Dual key
        if override_adetailer.mask_feather is not None:
            merged["mask_feather"] = override_adetailer.mask_feather
            merged["adetailer_mask_feather"] = override_adetailer.mask_feather  # Dual key
            merged["ad_mask_feather"] = override_adetailer.mask_feather  # Dual key
        if override_adetailer.dilate_erode is not None:
            merged["mask_dilate_erode"] = override_adetailer.dilate_erode
            merged["ad_dilate_erode"] = override_adetailer.dilate_erode  # Dual key
        if override_adetailer.inpaint_padding is not None:
            merged["inpaint_padding"] = override_adetailer.inpaint_padding
            merged["adetailer_padding"] = override_adetailer.inpaint_padding  # Dual key
            merged["ad_inpaint_only_masked_padding"] = (
                override_adetailer.inpaint_padding
            )  # Dual key
        if override_adetailer.inpaint_only_masked is not None:
            merged["ad_inpaint_only_masked"] = override_adetailer.inpaint_only_masked
        if override_adetailer.use_inpaint_width_height is not None:
            merged["ad_use_inpaint_width_height"] = override_adetailer.use_inpaint_width_height
        if override_adetailer.inpaint_width is not None:
            merged["ad_inpaint_width"] = override_adetailer.inpaint_width
        if override_adetailer.inpaint_height is not None:
            merged["ad_inpaint_height"] = override_adetailer.inpaint_height
        if override_adetailer.mask_merge_invert is not None:
            merged["mask_merge_mode"] = override_adetailer.mask_merge_invert
            merged["ad_mask_merge_invert"] = override_adetailer.mask_merge_invert
        if override_adetailer.enable_face_pass is not None:
            merged["enable_face_pass"] = override_adetailer.enable_face_pass

        # Mask filtering settings
        if override_adetailer.mask_filter_method is not None:
            merged["mask_filter_method"] = override_adetailer.mask_filter_method
            merged["ad_mask_filter_method"] = override_adetailer.mask_filter_method  # Dual key
        if override_adetailer.mask_k_largest is not None:
            merged["mask_k_largest"] = override_adetailer.mask_k_largest
            merged["ad_mask_k_largest"] = override_adetailer.mask_k_largest  # Dual key
        if override_adetailer.mask_min_ratio is not None:
            merged["mask_min_ratio"] = override_adetailer.mask_min_ratio
            merged["ad_mask_min_ratio"] = override_adetailer.mask_min_ratio  # Dual key
        if override_adetailer.mask_max_ratio is not None:
            merged["mask_max_ratio"] = override_adetailer.mask_max_ratio
            merged["ad_mask_max_ratio"] = override_adetailer.mask_max_ratio  # Dual key

        # Hands pass settings
        if override_adetailer.hands_model is not None:
            merged["adetailer_hands_model"] = override_adetailer.hands_model
            merged["hands_model"] = override_adetailer.hands_model
        if override_adetailer.enable_hands_pass is not None:
            merged["enable_hands_pass"] = override_adetailer.enable_hands_pass
            merged["ad_hands_enabled"] = override_adetailer.enable_hands_pass
        if override_adetailer.hands_confidence is not None:
            merged["adetailer_hands_confidence"] = override_adetailer.hands_confidence
        if override_adetailer.hands_steps is not None:
            merged["adetailer_hands_steps"] = override_adetailer.hands_steps
        if override_adetailer.hands_cfg_scale is not None:
            merged["adetailer_hands_cfg"] = override_adetailer.hands_cfg_scale
        if override_adetailer.hands_denoise_strength is not None:
            merged["adetailer_hands_denoise"] = override_adetailer.hands_denoise_strength
        if override_adetailer.hands_sampler is not None:
            merged["adetailer_hands_sampler"] = override_adetailer.hands_sampler
        if override_adetailer.hands_scheduler is not None:
            merged["adetailer_hands_scheduler"] = override_adetailer.hands_scheduler
        if override_adetailer.hands_prompt is not None:
            merged["adetailer_hands_prompt"] = override_adetailer.hands_prompt
        if override_adetailer.hands_negative_prompt is not None:
            merged["adetailer_hands_negative_prompt"] = override_adetailer.hands_negative_prompt
        if override_adetailer.hands_inpaint_only_masked is not None:
            merged["ad_hands_inpaint_only_masked"] = override_adetailer.hands_inpaint_only_masked
        if override_adetailer.hands_padding is not None:
            merged["ad_hands_padding"] = override_adetailer.hands_padding
        if override_adetailer.hands_use_inpaint_width_height is not None:
            merged["ad_hands_use_inpaint_width_height"] = (
                override_adetailer.hands_use_inpaint_width_height
            )
        if override_adetailer.hands_inpaint_width is not None:
            merged["ad_hands_inpaint_width"] = override_adetailer.hands_inpaint_width
        if override_adetailer.hands_inpaint_height is not None:
            merged["ad_hands_inpaint_height"] = override_adetailer.hands_inpaint_height
        if override_adetailer.hands_mask_filter_method is not None:
            merged["ad_hands_mask_filter_method"] = override_adetailer.hands_mask_filter_method
        if override_adetailer.hands_mask_k_largest is not None:
            merged["ad_hands_mask_k"] = override_adetailer.hands_mask_k_largest
        if override_adetailer.hands_mask_min_ratio is not None:
            merged["ad_hands_mask_min_ratio"] = override_adetailer.hands_mask_min_ratio
        if override_adetailer.hands_mask_max_ratio is not None:
            merged["ad_hands_mask_max_ratio"] = override_adetailer.hands_mask_max_ratio
        if override_adetailer.hands_dilate_erode is not None:
            merged["ad_hands_dilate_erode"] = override_adetailer.hands_dilate_erode
        if override_adetailer.hands_mask_blur is not None:
            merged["ad_hands_mask_blur"] = override_adetailer.hands_mask_blur
        if override_adetailer.hands_mask_feather is not None:
            merged["ad_hands_mask_feather"] = override_adetailer.hands_mask_feather
        if override_adetailer.hands_mask_merge_invert is not None:
            merged["ad_hands_mask_merge_invert"] = override_adetailer.hands_mask_merge_invert

        return merged

    # ---------------------------------------------------------------------------
    # Internal helper methods
    # ---------------------------------------------------------------------------

    @staticmethod
    def _merge_nested_dict(
        base: dict[str, Any],
        override: dict[str, Any],
    ) -> dict[str, Any]:
        """Recursively merge nested dicts (override wins for non-None values)."""
        merged = deepcopy(base)
        for key, value in override.items():
            if value is not None:
                if isinstance(value, dict) and isinstance(merged.get(key), dict):
                    merged[key] = ConfigMergerV2._merge_nested_dict(merged[key], value)
                else:
                    merged[key] = value
        return merged

    @staticmethod
    def _merge_txt2img_into_config(
        config: dict[str, Any],
        overrides: Txt2ImgOverrides,
        flags: StageOverrideFlags,
    ) -> dict[str, Any]:
        """Apply txt2img overrides to the merged config."""
        txt2img = config.get("txt2img", {}) or {}

        # Apply top-level txt2img fields
        if overrides.model is not None:
            config["model"] = overrides.model
            txt2img["model"] = overrides.model
            txt2img["model_name"] = overrides.model
        if overrides.vae is not None:
            config["vae"] = overrides.vae
            txt2img["vae"] = overrides.vae
        if overrides.sampler is not None:
            config["sampler"] = overrides.sampler
            txt2img["sampler_name"] = overrides.sampler
        if overrides.scheduler is not None:
            config["scheduler"] = overrides.scheduler
            txt2img["scheduler"] = overrides.scheduler
        if overrides.steps is not None:
            config["steps"] = overrides.steps
            txt2img["steps"] = overrides.steps
        if overrides.cfg_scale is not None:
            config["cfg_scale"] = overrides.cfg_scale
            txt2img["cfg_scale"] = overrides.cfg_scale
        if overrides.width is not None:
            config["width"] = overrides.width
            txt2img["width"] = overrides.width
        if overrides.height is not None:
            config["height"] = overrides.height
            txt2img["height"] = overrides.height
        if overrides.prompt is not None:
            config["prompt"] = overrides.prompt
            txt2img["prompt"] = overrides.prompt
        if overrides.negative_prompt is not None:
            config["negative_prompt"] = overrides.negative_prompt
            txt2img["negative_prompt"] = overrides.negative_prompt
        if overrides.seed is not None:
            config["seed"] = overrides.seed
            txt2img["seed"] = overrides.seed
        if overrides.subseed is not None:
            txt2img["subseed"] = overrides.subseed
        if overrides.subseed_strength is not None:
            txt2img["subseed_strength"] = overrides.subseed_strength

        # Handle nested refiner config within txt2img overrides
        if overrides.refiner is not None:
            base_refiner = config.get("refiner", {}) or {}
            merged_refiner = ConfigMergerV2.merge_refiner_config(
                base_refiner, overrides.refiner, True
            )
            config["refiner"] = merged_refiner
            # Also set top-level refiner_enabled flag
            if overrides.refiner.enabled is not None:
                config["refiner_enabled"] = overrides.refiner.enabled

        # Handle nested hires config within txt2img overrides
        if overrides.hires is not None:
            base_hires = config.get("hires_fix", {}) or {}
            merged_hires = ConfigMergerV2.merge_hires_config(base_hires, overrides.hires, True)
            config["hires_fix"] = merged_hires

        if txt2img:
            config["txt2img"] = txt2img

        return config

    @staticmethod
    def _merge_img2img_into_config(
        config: dict[str, Any],
        overrides: Img2ImgOverrides,
    ) -> dict[str, Any]:
        """Apply img2img overrides to the merged config."""
        img2img = config.get("img2img", {}) or {}

        if overrides.enabled is not None:
            img2img["enabled"] = overrides.enabled
        if overrides.model is not None:
            img2img["model"] = overrides.model
        if overrides.vae is not None:
            img2img["vae"] = overrides.vae
        if overrides.sampler is not None:
            img2img["sampler"] = overrides.sampler
        if overrides.scheduler is not None:
            img2img["scheduler"] = overrides.scheduler
        if overrides.steps is not None:
            img2img["steps"] = overrides.steps
        if overrides.cfg_scale is not None:
            img2img["cfg_scale"] = overrides.cfg_scale
        if overrides.denoise_strength is not None:
            img2img["denoise_strength"] = overrides.denoise_strength
        if overrides.width is not None:
            img2img["width"] = overrides.width
        if overrides.height is not None:
            img2img["height"] = overrides.height
        if overrides.prompt is not None:
            img2img["prompt"] = overrides.prompt
        if overrides.negative_prompt is not None:
            img2img["negative_prompt"] = overrides.negative_prompt
        if overrides.seed is not None:
            img2img["seed"] = overrides.seed

        config["img2img"] = img2img
        return config

    @staticmethod
    def _merge_upscale_into_config(
        config: dict[str, Any],
        overrides: UpscaleOverrides,
    ) -> dict[str, Any]:
        """Apply upscale overrides to the merged config."""
        upscale = config.get("upscale", {}) or {}

        if overrides.enabled is not None:
            upscale["enabled"] = overrides.enabled
        if overrides.upscaler_name is not None:
            upscale["upscaler_name"] = overrides.upscaler_name
        if overrides.scale_factor is not None:
            upscale["scale_factor"] = overrides.scale_factor
        if overrides.denoise_strength is not None:
            upscale["denoise_strength"] = overrides.denoise_strength
        if overrides.tile_size is not None:
            upscale["tile_size"] = overrides.tile_size

        config["upscale"] = upscale
        return config

    @staticmethod
    def _merge_refiner_into_config(
        config: dict[str, Any],
        overrides: RefinerOverrides,
    ) -> dict[str, Any]:
        """Apply refiner overrides at the top level of config."""
        base_refiner = config.get("refiner", {}) or {}
        merged = ConfigMergerV2.merge_refiner_config(base_refiner, overrides, True)
        config["refiner"] = merged

        # Also update top-level refiner_enabled flag
        if overrides.enabled is not None:
            config["refiner_enabled"] = overrides.enabled

        return config

    @staticmethod
    def _merge_hires_into_config(
        config: dict[str, Any],
        overrides: HiresOverrides,
    ) -> dict[str, Any]:
        """Apply hires fix overrides at the top level of config."""
        base_hires = config.get("hires_fix", {}) or {}
        merged = ConfigMergerV2.merge_hires_config(base_hires, overrides, True)
        config["hires_fix"] = merged
        return config

    @staticmethod
    def _merge_adetailer_into_config(
        config: dict[str, Any],
        overrides: ADetailerOverrides,
    ) -> dict[str, Any]:
        """Apply ADetailer overrides to the merged config."""
        base_ad = config.get("adetailer", {}) or {}
        merged = ConfigMergerV2.merge_adetailer_config(base_ad, overrides, True)
        config["adetailer"] = merged
        return config


# ---------------------------------------------------------------------------
# Module exports
# ---------------------------------------------------------------------------

__all__ = [
    "StageOverrideFlags",
    "StageOverridesBundle",
    "Txt2ImgOverrides",
    "Img2ImgOverrides",
    "UpscaleOverrides",
    "RefinerOverrides",
    "HiresOverrides",
    "ADetailerOverrides",
    "ConfigMergerV2",
]
