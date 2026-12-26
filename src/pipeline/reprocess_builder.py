# Subsystem: Pipeline
# Role: Build reprocessing jobs from existing images

"""ReprocessJobBuilder: Create jobs to reprocess existing images through specific stages.

This module enables recovery/fix-up workflows where existing images (e.g., from txt2img)
are sent through later pipeline stages (e.g., adetailer, upscale) without regenerating.

Typical use cases:
- Fix faces on images that skipped adetailer due to a bug
- Upscale a batch of existing images
- Apply adetailer + upscale to txt2img outputs
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal

from src.image_backends.forge_zimage_profile import (
    normalize_zimage_rework,
    turbo_lock_for,
    zimage_rework_adetailer_defaults,
    zimage_rework_notice_lines,
    zimage_stage_is_masked,
)
from src.image_backends.image_backend_types import normalize_image_backend_options
from src.image_backends.model_policy_warnings import zimage_img2img_warning
from src.pipeline.animatediff_retirement import ANIMATEDIFF_STAGE, AnimateDiffRetiredError
from src.pipeline.artifact_contract import extract_artifact_paths
from src.pipeline.ideogram46_edit_reprocess import (
    is_ideogram46_edit_item,
    prepare_ideogram46_edit_item,
)
from src.pipeline.image_engine_choice import names_image_engine
from src.pipeline.job_models_v2 import (
    ImageWorkloadSpec,
    LearningJobContext,
    NJRProvenance,
    NormalizedJobRecord,
    OutputPlan,
    SourceDescriptor,
    StageConfig,
    VideoWorkloadSpec,
    WorkloadKind,
)
from src.pipeline.klein_edit_reprocess import is_klein_edit_item, prepare_klein_edit_item
from src.pipeline.njr_compiler import NjrDraft, PolicyState, compile_njr, reprocess_source_kind
from src.pipeline.policy_warnings import with_pending_warnings
from src.pipeline.qwen_edit_reprocess import is_qwen_edit_item, prepare_qwen_edit_item
from src.pipeline.reprocess_config import REWORK_NOTICES_KEY
from src.pipeline.sampling_lock import locked_stages

REPROCESS_SCHEMA_VERSION = "stablenew.reprocess.v2.6"
IMAGE_EDIT_SCHEMA_VERSION = "stablenew.image_edit.v2.6"


@dataclass(slots=True)
class ImageEditSpec:
    mask_image_path: str
    operation: str = "masked_inpaint"
    mask_blur: int = 4
    inpaint_full_res: bool = True
    inpaint_full_res_padding: int = 32
    inpainting_fill: int = 1
    inpainting_mask_invert: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": IMAGE_EDIT_SCHEMA_VERSION,
            "operation": self.operation,
            "mask_image_path": self.mask_image_path,
            "mask_blur": self.mask_blur,
            "inpaint_full_res": self.inpaint_full_res,
            "inpaint_full_res_padding": self.inpaint_full_res_padding,
            "inpainting_fill": self.inpainting_fill,
            "inpainting_mask_invert": self.inpainting_mask_invert,
            "metadata": deepcopy(self.metadata or {}),
        }


@dataclass(slots=True)
class ReprocessSourceItem:
    input_image_path: str
    prompt: str = ""
    negative_prompt: str = ""
    model: str | None = None
    vae: str | None = None
    config: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)
    output_dir: str | None = None
    image_edit: ImageEditSpec | None = None
    #: The operator chose the engine in ``config`` for the new job; otherwise it is only what the picture recorded.
    engine_named: bool = False


@dataclass(slots=True)
class ReprocessJobPlan:
    jobs: list[NormalizedJobRecord] = field(default_factory=list)
    group_count: int = 0


@dataclass(slots=True, frozen=True)
class ReprocessStageSettingsPreview:
    stage: str
    sampler: str | None
    scheduler: str | None
    steps: int | None
    cfg_scale: float | None
    denoise: float | None
    sampler_source: str | None = None
    scheduler_source: str | None = None
    steps_source: str | None = None
    cfg_scale_source: str | None = None
    denoise_source: str | None = None


@dataclass(slots=True, frozen=True)
class ReprocessEffectiveSettingsPreview:
    source_stage: str
    source_model: str | None
    source_vae: str | None
    target_stages: list[str]
    positive_prompt_behavior: str
    negative_prompt_behavior: str
    stage_settings: list[ReprocessStageSettingsPreview]
    source_baseline_label: str = "source artifact baseline"
    metadata_source_label: str = "source artifact metadata"
    fallback_source_label: str = "stage baseline"
    default_source_label: str = "built-in defaults"
    #: The checkpoint the job would actually carry: the artifact's own recorded model, else the merged baseline's (the
    #: same precedence submission uses). It is never a replacement inferred by this preview.
    effective_model: str | None = None
    #: The merged baseline's own engine options (``backend_options``), which submission carries too.
    backend_options: Mapping[str, Any] | None = None


class ReprocessJobBuilder:
    """Build NormalizedJobRecords for reprocessing existing images.

    Creates jobs that skip txt2img and start from provided input images,
    running only the specified stages (e.g., adetailer, upscale).
    """

    # Valid stages for reprocessing (stages that can accept input images)
    VALID_REPROCESS_STAGES = {
        "img2img",
        "adetailer",
        "upscale",
        "svd_native",
        "video_workflow",
        "movie_assembly",
    }
    DEFAULT_STAGE_VALUES: dict[str, dict[str, Any]] = {
        "img2img": {
            "steps": 15,
            "cfg_scale": 7.0,
            "denoising_strength": 0.3,
            "sampler_name": "Euler a",
        },
        "adetailer": {
            "steps": 12,
            "cfg_scale": 5.7,
            "denoising_strength": 0.25,
            "sampler_name": "DPM++ 2M Karras",
        },
        "upscale": {
            "steps": 20,
            "cfg_scale": 7.0,
            "denoising_strength": 0.35,
            "sampler_name": "Euler a",
        },
        "svd_native": {
            "steps": 1,
            "cfg_scale": 1.0,
            "denoising_strength": 0.0,
            "sampler_name": "native",
        },
        "video_workflow": {
            "steps": 1,
            "cfg_scale": 1.0,
            "denoising_strength": 0.0,
            "sampler_name": "workflow",
        },
        "movie_assembly": {
            "steps": 1,
            "cfg_scale": 1.0,
            "denoising_strength": 0.0,
            "sampler_name": "ffmpeg",
        },
    }

    def __init__(
        self,
        time_fn=None,
        id_fn=None,
    ):
        """Initialize the builder.

        Args:
            time_fn: Function returning current timestamp. Defaults to time.time.
            id_fn: Function returning unique job ID. Defaults to uuid4().hex.
        """
        self._time_fn = time_fn or time.time
        self._id_fn = id_fn or (lambda: uuid.uuid4().hex)

    def build_reprocess_job(
        self,
        input_image_paths: list[str | Path],
        stages: list[
            Literal[
                "img2img", "adetailer", "upscale", "svd_native", "video_workflow", "movie_assembly"
            ]
        ],
        config: dict[str, Any] | None = None,
        output_dir: str = "output",
        prompt: str = "",
        negative_prompt: str = "",
        model: str | None = None,
        pack_name: str = "Reprocess",
        source: str = "reprocess",
        extra_metadata: dict[str, Any] | None = None,
        learning_context: LearningJobContext | None = None,
        source_descriptor: SourceDescriptor | None = None,
        engine_inherited: bool = False,
    ) -> NormalizedJobRecord:
        """Build a single reprocessing job for a batch of images.

        Args:
            input_image_paths: List of paths to input images to reprocess.
            stages: List of stages to run, in order. Must be from VALID_REPROCESS_STAGES.
            config: Optional config dict with stage-specific settings (adetailer, upscale, etc.).
            output_dir: Output directory for processed images.
            prompt: Prompt to use for stages that need it (adetailer).
            negative_prompt: Negative prompt for stages that need it.
            model: Model name for reference (not used for upscale-only).
            pack_name: Pack name for folder organization.
            learning_context: Optional experiment identity recorded in the immutable
                provenance (``None`` leaves provenance unchanged for every other caller).
            source_descriptor: Optional explicit source (V1-2: a Video Workflow re-run's ``HISTORY_REPLAY``
                lineage); ``None`` derives the source from ``source`` exactly as before.
            engine_inherited: The engine in ``config`` was copied from the source picture, not chosen for this job.

        Returns:
            NormalizedJobRecord configured for reprocessing.

        Raises:
            ValueError: If no valid stages specified or no input images provided.
        """
        # Validate inputs
        if not input_image_paths:
            raise ValueError("At least one input image path is required")

        # Convert to strings and validate paths exist
        path_strs = []
        for p in input_image_paths:
            path = Path(p)
            if not path.exists():
                raise ValueError(f"Input image not found: {p}")
            path_strs.append(str(path))

        # Retired AnimateDiff execution is refused with its own clear error, not as an "invalid stage".
        # Every requested reprocess stage is enabled, so requesting it is requesting execution.
        if ANIMATEDIFF_STAGE in stages:
            raise AnimateDiffRetiredError()

        # Validate stages
        invalid_stages = set(stages) - self.VALID_REPROCESS_STAGES
        if invalid_stages:
            raise ValueError(
                f"Invalid reprocess stages: {invalid_stages}. Valid: {self.VALID_REPROCESS_STAGES}"
            )
        if not stages:
            raise ValueError("At least one stage must be specified")

        # Build stage chain with only the requested stages
        stage_chain = []
        config = config or {}
        rework_notes: list[str] = []
        if "img2img" in stages and zimage_img2img_warning(model or config.get("model")) is not None:
            # A Z-Image re-work: the picture's size, CLIP skip, VAE and variation seed are swapped for the profile's own
            # (LIM-IMAGE item 3) and said in Preview, never refused; the caller's config is left as it was.
            config = deepcopy(config)
            changes: list[dict[str, Any]] = []
            normalize_zimage_rework(config, str(model or config.get("model") or ""), changes)
            rework_notes = zimage_rework_notice_lines(changes)

        for stage_name in stages:
            stage_extra = config.get(stage_name, {})
            if not isinstance(stage_extra, dict):
                stage_extra = {}
            defaults = self.DEFAULT_STAGE_VALUES.get(stage_name, {})
            stage_config = StageConfig(
                stage_type=stage_name,
                enabled=True,
                steps=self._resolve_stage_steps(stage_name, config, stage_extra, defaults),
                cfg_scale=self._resolve_stage_cfg_scale(stage_name, config, stage_extra, defaults),
                denoising_strength=self._resolve_stage_denoise(
                    stage_name, config, stage_extra, defaults
                ),
                sampler_name=self._resolve_stage_sampler(stage_name, config, stage_extra, defaults),
                scheduler=self._resolve_stage_scheduler(stage_name, config, stage_extra),
                model=model,
                extra=stage_extra,
            )
            stage_chain.append(stage_config)

        # Determine start_stage (first stage in our chain)
        start_stage = stages[0]

        base_metadata = {
            "submission_source": str(source or "reprocess"),
            "reprocess_mode": True,
            "original_image_count": len(path_strs),
            "reprocess_stages": list(stages),
            "reprocess": {
                "schema": REPROCESS_SCHEMA_VERSION,
                "source": str(source or "reprocess"),
                "input_count": len(path_strs),
                "input_image_paths": list(path_strs),
                "requested_stages": list(stages),
            },
        }

        metadata = self._merge_nested_dicts(base_metadata, extra_metadata or {})
        if rework_notes:
            metadata[REWORK_NOTICES_KEY] = [
                *(metadata.get(REWORK_NOTICES_KEY) or ()),
                *rework_notes,
            ]
        video_stage_names = {"svd_native", "video_workflow", "movie_assembly"}
        is_video = bool(set(stages) & video_stage_names)
        workload_type = WorkloadKind.VIDEO if is_video else WorkloadKind.IMAGE
        workload_common = {
            "positive_prompt": prompt,
            "negative_prompt": negative_prompt,
            "config": config,
            "input_image_paths": tuple(path_strs),
            "start_stage": start_stage,
            "images_per_prompt": len(path_strs),
            "metadata": metadata,
        }
        workload = (
            VideoWorkloadSpec(
                **workload_common,
                sequence_intent=metadata.get("sequence_intent"),
                continuity_link=metadata.get("continuity_link"),
            )
            if is_video
            else ImageWorkloadSpec(
                **workload_common,
                # The resolved model decides the model profile (central authority): a Klein transformer restored
                # from an artifact keeps its versioned profile, so the profile envelope cannot be bypassed.
                backend_options=normalize_image_backend_options(
                    config.get("backend_options"),
                    model_name=str(model or config.get("model") or "") or None,
                ),
            )
        )
        # No construction-time checks: admission is the caller's (reprocess_admission, the edit services), as before.
        record = compile_njr(
            NjrDraft(
                job_id=self._id_fn(),
                workload_kind=workload_type,
                source=source_descriptor
                or SourceDescriptor(
                    kind=reprocess_source_kind(source, is_video=is_video),
                    display_name=pack_name,
                    parent_job_id=metadata.get("parent_job_id"),
                    parent_artifact_id=metadata.get("parent_artifact_id"),
                ),
                workload=workload,
                stages=tuple(stage_chain),
                output_plan=OutputPlan(base_output_dir=output_dir),
                provenance=NJRProvenance(metadata=metadata, learning_context=learning_context),
                policy_state=PolicyState.EFFECTIVE,
                checks=(),
                engine_unnamed=not names_image_engine(config.get("backend_options")),
                engine_inherited=engine_inherited,
            )
        )
        if (
            "img2img" in stages
        ):  # N1: Z-Image img2img runs under its locked recipe but is not rated yet
            stage_values = config.get("img2img")
            warning = zimage_img2img_warning(
                record.base_model,
                masked=isinstance(stage_values, dict) and zimage_stage_is_masked(stage_values),
            )
            record = with_pending_warnings(record, [warning] if warning else [])
        return record

    @staticmethod
    def _first_present(*values: Any, default: Any = None) -> Any:
        for value in values:
            if value is None:
                continue
            if isinstance(value, str) and not value.strip():
                continue
            return value
        return default

    @staticmethod
    def _first_present_with_source(
        candidates: list[tuple[Any, str]],
        *,
        default: Any = None,
        default_source: str,
    ) -> tuple[Any, str]:
        for value, source in candidates:
            if value is None:
                continue
            if isinstance(value, str) and not value.strip():
                continue
            return value, source
        return default, default_source

    @staticmethod
    def _source_candidates_for_key(
        *,
        metadata_container: dict[str, Any] | None,
        fallback_container: dict[str, Any] | None,
        key: str,
        metadata_source_label: str,
        fallback_source_label: str,
    ) -> list[tuple[Any, str]]:
        return [
            ((metadata_container or {}).get(key), metadata_source_label),
            ((fallback_container or {}).get(key), fallback_source_label),
        ]

    @staticmethod
    def _merge_nested_dicts(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
        merged = deepcopy(base)
        for key, value in (override or {}).items():
            if isinstance(value, dict) and isinstance(merged.get(key), dict):
                merged[key] = ReprocessJobBuilder._merge_nested_dicts(
                    dict(merged.get(key) or {}),
                    dict(value),
                )
            else:
                merged[key] = deepcopy(value)
        return merged

    @staticmethod
    def apply_model_vae_to_config(
        config: dict[str, Any],
        *,
        model: str | None,
        vae: str | None,
    ) -> None:
        if model:
            config["model"] = model
            txt2img_cfg = config.setdefault("txt2img", {})
            if isinstance(txt2img_cfg, dict):
                txt2img_cfg["model"] = model
            img2img_cfg = config.setdefault("img2img", {})
            if isinstance(img2img_cfg, dict):
                img2img_cfg["model"] = model
        if vae is not None:
            config["vae"] = vae
            txt2img_cfg = config.setdefault("txt2img", {})
            if isinstance(txt2img_cfg, dict):
                txt2img_cfg["vae"] = vae
            img2img_cfg = config.setdefault("img2img", {})
            if isinstance(img2img_cfg, dict):
                img2img_cfg["vae"] = vae

    @staticmethod
    def apply_prompt_overrides(
        config: dict[str, Any],
        *,
        stages: list[str],
        prompt: str,
        negative_prompt: str,
    ) -> None:
        if "adetailer" not in stages:
            return
        adetailer_cfg = config.setdefault("adetailer", {})
        # REWORK-LORA-WORDS: Z-Image's own face words may carry no LoRA tag, so a picture whose words do gives the pass
        # none; it then runs on the job's prompt with its LoRAs, as the pass of a new picture does.
        inherit = "<lora:" in prompt.lower() and turbo_lock_for(config.get("model")) is not None
        for section in (adetailer_cfg, config):
            if not isinstance(section, dict):
                continue
            if inherit:
                section.pop("adetailer_prompt", None)
                section.pop("ad_prompt", None)
            else:
                section["adetailer_prompt"] = prompt
            section["adetailer_negative_prompt"] = negative_prompt

    @staticmethod
    def apply_image_edit_overrides(
        config: dict[str, Any],
        *,
        stages: list[str],
        image_edit: ImageEditSpec | None,
    ) -> None:
        if image_edit is None or "img2img" not in stages:
            return
        img2img_cfg = config.setdefault("img2img", {})
        if not isinstance(img2img_cfg, dict):
            img2img_cfg = {}
            config["img2img"] = img2img_cfg
        img2img_cfg.update(
            {
                "mask_image_path": image_edit.mask_image_path,
                "mask_blur": int(image_edit.mask_blur),
                "inpaint_full_res": bool(image_edit.inpaint_full_res),
                "inpaint_full_res_padding": int(image_edit.inpaint_full_res_padding),
                "inpainting_fill": int(image_edit.inpainting_fill),
                "inpainting_mask_invert": bool(image_edit.inpainting_mask_invert),
            }
        )

    @staticmethod
    def describe_prompt_behavior(mode: str, delta: str) -> str:
        normalized_mode = str(mode or "append").strip().lower()
        if not str(delta or "").strip():
            return "inherited"
        if normalized_mode in {"append", "replace", "modify"}:
            return normalized_mode
        return "inherited"

    def build_effective_settings_preview(
        self,
        *,
        source_stage: str,
        source_model: str | None,
        source_vae: str | None,
        stages: list[str],
        fallback_config: dict[str, Any] | None,
        metadata_config: dict[str, Any] | None,
        prompt: str,
        negative_prompt: str,
        prompt_mode: str,
        negative_prompt_mode: str,
        prompt_delta: str,
        negative_prompt_delta: str,
        image_edit: ImageEditSpec | None = None,
        source_baseline_label: str = "source artifact baseline",
        metadata_source_label: str = "source artifact metadata",
        fallback_source_label: str = "stage baseline",
        default_source_label: str = "built-in defaults",
    ) -> ReprocessEffectiveSettingsPreview:
        fallback_config_dict = dict(fallback_config or {})
        metadata_config_dict = dict(metadata_config or {})
        if "adetailer" in stages:  # show what ``prepare_review_batch`` will use for this model
            fallback_config_dict = self._merge_nested_dicts(
                fallback_config_dict, zimage_rework_adetailer_defaults(source_model)
            )
        merged_config = self._merge_nested_dicts(fallback_config_dict, metadata_config_dict)
        self.apply_model_vae_to_config(
            merged_config,
            model=source_model,
            vae=source_vae,
        )
        self.apply_prompt_overrides(
            merged_config,
            stages=list(stages),
            prompt=str(prompt or ""),
            negative_prompt=str(negative_prompt or ""),
        )
        self.apply_image_edit_overrides(
            merged_config,
            stages=list(stages),
            image_edit=image_edit,
        )

        stage_settings: list[ReprocessStageSettingsPreview] = []
        for stage_name in stages:
            metadata_stage = metadata_config_dict.get(stage_name, {})
            if not isinstance(metadata_stage, dict):
                metadata_stage = {}
            fallback_stage = fallback_config_dict.get(stage_name, {})
            if not isinstance(fallback_stage, dict):
                fallback_stage = {}
            defaults = self.DEFAULT_STAGE_VALUES.get(stage_name, {})
            sampler, sampler_source = self._resolve_stage_sampler_with_source(
                stage_name,
                metadata_config_dict,
                fallback_config_dict,
                metadata_stage,
                fallback_stage,
                defaults,
                metadata_source_label=metadata_source_label,
                fallback_source_label=fallback_source_label,
                default_source_label=default_source_label,
            )
            scheduler, scheduler_source = self._resolve_stage_scheduler_with_source(
                stage_name,
                metadata_config_dict,
                fallback_config_dict,
                metadata_stage,
                fallback_stage,
                metadata_source_label=metadata_source_label,
                fallback_source_label=fallback_source_label,
            )
            steps, steps_source = self._resolve_stage_steps_with_source(
                stage_name,
                metadata_config_dict,
                fallback_config_dict,
                metadata_stage,
                fallback_stage,
                defaults,
                metadata_source_label=metadata_source_label,
                fallback_source_label=fallback_source_label,
                default_source_label=default_source_label,
            )
            cfg_scale, cfg_scale_source = self._resolve_stage_cfg_scale_with_source(
                stage_name,
                metadata_config_dict,
                fallback_config_dict,
                metadata_stage,
                fallback_stage,
                defaults,
                metadata_source_label=metadata_source_label,
                fallback_source_label=fallback_source_label,
                default_source_label=default_source_label,
            )
            denoise, denoise_source = self._resolve_stage_denoise_with_source(
                stage_name,
                metadata_config_dict,
                fallback_config_dict,
                metadata_stage,
                fallback_stage,
                defaults,
                metadata_source_label=metadata_source_label,
                fallback_source_label=fallback_source_label,
                default_source_label=default_source_label,
            )
            stage_settings.append(
                ReprocessStageSettingsPreview(
                    stage=stage_name,
                    sampler=sampler,
                    scheduler=scheduler,
                    steps=steps,
                    cfg_scale=cfg_scale,
                    denoise=denoise,
                    sampler_source=sampler_source,
                    scheduler_source=scheduler_source,
                    steps_source=steps_source,
                    cfg_scale_source=cfg_scale_source,
                    denoise_source=denoise_source,
                )
            )

        effective_model = str(
            source_model or merged_config.get("model") or merged_config.get("model_name") or ""
        ).strip()
        negative_behavior = self.describe_prompt_behavior(
            negative_prompt_mode, negative_prompt_delta
        )
        locks = locked_stages(
            merged_config,
            [
                {
                    "stage_type": item.stage,
                    "enabled": True,
                    "model": effective_model,
                    "extra": merged_config.get(item.stage)
                    if isinstance(merged_config.get(item.stage), dict)
                    else {},
                }
                for item in stage_settings
            ],
        )  # a sampling lock (Z-Image Turbo): show what the compile will use, and say why
        for index, item in enumerate(stage_settings):
            if (lock := locks.get(item.stage)) is not None:
                stage_settings[index] = replace(
                    item,
                    sampler=lock.sampler,
                    scheduler=lock.scheduler,
                    steps=lock.steps,
                    cfg_scale=lock.cfg_scale,
                    sampler_source=lock.label,
                    scheduler_source=lock.label,
                    steps_source=lock.label,
                    cfg_scale_source=lock.label,
                )
        if base := next((locks[name] for name in ("img2img", "upscale") if name in locks), None):
            negative_behavior = f"not sent ({base.note})"
        return ReprocessEffectiveSettingsPreview(
            effective_model=effective_model or None,
            backend_options=merged_config.get("backend_options"),
            source_stage=str(source_stage or "unknown"),
            source_model=str(source_model).strip() if source_model else None,
            source_vae=str(source_vae).strip() if source_vae else None,
            target_stages=[str(stage) for stage in stages],
            positive_prompt_behavior=self.describe_prompt_behavior(prompt_mode, prompt_delta),
            negative_prompt_behavior=negative_behavior,
            stage_settings=stage_settings,
            source_baseline_label=source_baseline_label,
            metadata_source_label=metadata_source_label,
            fallback_source_label=fallback_source_label,
            default_source_label=default_source_label,
        )

    def _resolve_stage_steps_with_source(
        self,
        stage_name: str,
        metadata_config: dict[str, Any],
        fallback_config: dict[str, Any],
        metadata_stage: dict[str, Any],
        fallback_stage: dict[str, Any],
        defaults: dict[str, Any],
        *,
        metadata_source_label: str,
        fallback_source_label: str,
        default_source_label: str,
    ) -> tuple[int, str]:
        candidates: list[tuple[Any, str]] = []
        if stage_name == "adetailer":
            candidate_specs = [
                (metadata_config, fallback_config, "adetailer_steps"),
                (metadata_stage, fallback_stage, "adetailer_steps"),
                (metadata_stage, fallback_stage, "ad_steps"),
                (metadata_config, fallback_config, "steps"),
                (metadata_stage, fallback_stage, "steps"),
            ]
        else:
            candidate_specs = [
                (metadata_config, fallback_config, f"{stage_name}_steps"),
                (metadata_stage, fallback_stage, "steps"),
                (metadata_config, fallback_config, "steps"),
            ]
        for metadata_container, fallback_container, key in candidate_specs:
            candidates.extend(
                self._source_candidates_for_key(
                    metadata_container=metadata_container,
                    fallback_container=fallback_container,
                    key=key,
                    metadata_source_label=metadata_source_label,
                    fallback_source_label=fallback_source_label,
                )
            )
        value, source = self._first_present_with_source(
            candidates,
            default=defaults.get("steps", 1),
            default_source=default_source_label,
        )
        return int(value), source

    def _resolve_stage_cfg_scale_with_source(
        self,
        stage_name: str,
        metadata_config: dict[str, Any],
        fallback_config: dict[str, Any],
        metadata_stage: dict[str, Any],
        fallback_stage: dict[str, Any],
        defaults: dict[str, Any],
        *,
        metadata_source_label: str,
        fallback_source_label: str,
        default_source_label: str,
    ) -> tuple[float, str]:
        candidates: list[tuple[Any, str]] = []
        if stage_name == "adetailer":
            candidate_specs = [
                (metadata_config, fallback_config, "adetailer_cfg_scale"),
                (metadata_stage, fallback_stage, "adetailer_cfg"),
                (metadata_stage, fallback_stage, "ad_cfg_scale"),
                (metadata_stage, fallback_stage, "cfg_scale"),
                (metadata_config, fallback_config, "cfg_scale"),
            ]
        else:
            candidate_specs = [
                (metadata_config, fallback_config, f"{stage_name}_cfg_scale"),
                (metadata_stage, fallback_stage, "cfg_scale"),
                (metadata_config, fallback_config, "cfg_scale"),
            ]
        for metadata_container, fallback_container, key in candidate_specs:
            candidates.extend(
                self._source_candidates_for_key(
                    metadata_container=metadata_container,
                    fallback_container=fallback_container,
                    key=key,
                    metadata_source_label=metadata_source_label,
                    fallback_source_label=fallback_source_label,
                )
            )
        value, source = self._first_present_with_source(
            candidates,
            default=defaults.get("cfg_scale", 7.0),
            default_source=default_source_label,
        )
        return float(value), source

    def _resolve_stage_denoise_with_source(
        self,
        stage_name: str,
        metadata_config: dict[str, Any],
        fallback_config: dict[str, Any],
        metadata_stage: dict[str, Any],
        fallback_stage: dict[str, Any],
        defaults: dict[str, Any],
        *,
        metadata_source_label: str,
        fallback_source_label: str,
        default_source_label: str,
    ) -> tuple[float, str]:
        candidates: list[tuple[Any, str]] = []
        if stage_name == "adetailer":
            candidate_specs = [
                (metadata_config, fallback_config, "adetailer_denoising_strength"),
                (metadata_stage, fallback_stage, "adetailer_denoise"),
                (metadata_stage, fallback_stage, "ad_denoising_strength"),
                (metadata_stage, fallback_stage, "denoising_strength"),
                (metadata_config, fallback_config, "denoising_strength"),
            ]
        else:
            candidate_specs = [
                (metadata_config, fallback_config, f"{stage_name}_denoising_strength"),
                (metadata_stage, fallback_stage, "denoising_strength"),
                (metadata_config, fallback_config, "denoising_strength"),
            ]
        for metadata_container, fallback_container, key in candidate_specs:
            candidates.extend(
                self._source_candidates_for_key(
                    metadata_container=metadata_container,
                    fallback_container=fallback_container,
                    key=key,
                    metadata_source_label=metadata_source_label,
                    fallback_source_label=fallback_source_label,
                )
            )
        value, source = self._first_present_with_source(
            candidates,
            default=defaults.get("denoising_strength", 0.3),
            default_source=default_source_label,
        )
        return float(value), source

    def _resolve_stage_sampler_with_source(
        self,
        stage_name: str,
        metadata_config: dict[str, Any],
        fallback_config: dict[str, Any],
        metadata_stage: dict[str, Any],
        fallback_stage: dict[str, Any],
        defaults: dict[str, Any],
        *,
        metadata_source_label: str,
        fallback_source_label: str,
        default_source_label: str,
    ) -> tuple[str, str]:
        candidates: list[tuple[Any, str]] = []
        if stage_name == "adetailer":
            candidate_specs = [
                (metadata_config, fallback_config, "adetailer_sampler_name"),
                (metadata_stage, fallback_stage, "adetailer_sampler"),
                (metadata_stage, fallback_stage, "ad_sampler"),
                (metadata_stage, fallback_stage, "sampler_name"),
                (metadata_config, fallback_config, "sampler_name"),
            ]
        else:
            candidate_specs = [
                (metadata_config, fallback_config, f"{stage_name}_sampler_name"),
                (metadata_stage, fallback_stage, "sampler_name"),
                (metadata_config, fallback_config, "sampler_name"),
            ]
        for metadata_container, fallback_container, key in candidate_specs:
            candidates.extend(
                self._source_candidates_for_key(
                    metadata_container=metadata_container,
                    fallback_container=fallback_container,
                    key=key,
                    metadata_source_label=metadata_source_label,
                    fallback_source_label=fallback_source_label,
                )
            )
        value, source = self._first_present_with_source(
            candidates,
            default=defaults.get("sampler_name", "Euler a"),
            default_source=default_source_label,
        )
        return str(value), source

    def _resolve_stage_scheduler_with_source(
        self,
        stage_name: str,
        metadata_config: dict[str, Any],
        fallback_config: dict[str, Any],
        metadata_stage: dict[str, Any],
        fallback_stage: dict[str, Any],
        *,
        metadata_source_label: str,
        fallback_source_label: str,
    ) -> tuple[str | None, str | None]:
        candidates: list[tuple[Any, str]] = []
        if stage_name == "adetailer":
            candidate_specs = [
                (metadata_stage, fallback_stage, "scheduler"),
                (metadata_stage, fallback_stage, "ad_scheduler"),
                (metadata_config, fallback_config, "scheduler"),
            ]
        else:
            candidate_specs = [
                (metadata_stage, fallback_stage, "scheduler"),
                (metadata_config, fallback_config, "scheduler"),
            ]
        for metadata_container, fallback_container, key in candidate_specs:
            candidates.extend(
                self._source_candidates_for_key(
                    metadata_container=metadata_container,
                    fallback_container=fallback_container,
                    key=key,
                    metadata_source_label=metadata_source_label,
                    fallback_source_label=fallback_source_label,
                )
            )
        value, source = self._first_present_with_source(
            candidates,
            default=None,
            default_source=fallback_source_label,
        )
        return (str(value) if value is not None else None), (source if value is not None else None)

    def _resolve_stage_steps(
        self,
        stage_name: str,
        config: dict[str, Any],
        stage_extra: dict[str, Any],
        defaults: dict[str, Any],
    ) -> int:
        if stage_name == "adetailer":
            value = self._first_present(
                config.get("adetailer_steps"),
                stage_extra.get("adetailer_steps"),
                stage_extra.get("ad_steps"),
                config.get("steps"),
                stage_extra.get("steps"),
                default=defaults.get("steps", 1),
            )
        else:
            value = self._first_present(
                config.get(f"{stage_name}_steps"),
                stage_extra.get("steps"),
                config.get("steps"),
                default=defaults.get("steps", 1),
            )
        return int(value)

    def _resolve_stage_cfg_scale(
        self,
        stage_name: str,
        config: dict[str, Any],
        stage_extra: dict[str, Any],
        defaults: dict[str, Any],
    ) -> float:
        if stage_name == "adetailer":
            value = self._first_present(
                config.get("adetailer_cfg_scale"),
                stage_extra.get("adetailer_cfg"),
                stage_extra.get("ad_cfg_scale"),
                stage_extra.get("cfg_scale"),
                config.get("cfg_scale"),
                default=defaults.get("cfg_scale", 7.0),
            )
        else:
            value = self._first_present(
                config.get(f"{stage_name}_cfg_scale"),
                stage_extra.get("cfg_scale"),
                config.get("cfg_scale"),
                default=defaults.get("cfg_scale", 7.0),
            )
        return float(value)

    def _resolve_stage_denoise(
        self,
        stage_name: str,
        config: dict[str, Any],
        stage_extra: dict[str, Any],
        defaults: dict[str, Any],
    ) -> float:
        if stage_name == "adetailer":
            value = self._first_present(
                config.get("adetailer_denoising_strength"),
                stage_extra.get("adetailer_denoise"),
                stage_extra.get("ad_denoising_strength"),
                stage_extra.get("denoising_strength"),
                config.get("denoising_strength"),
                default=defaults.get("denoising_strength", 0.25),
            )
        else:
            value = self._first_present(
                config.get(f"{stage_name}_denoising_strength"),
                stage_extra.get("denoising_strength"),
                config.get("denoising_strength"),
                default=defaults.get("denoising_strength", 0.3),
            )
        return float(value)

    def _resolve_stage_sampler(
        self,
        stage_name: str,
        config: dict[str, Any],
        stage_extra: dict[str, Any],
        defaults: dict[str, Any],
    ) -> str:
        if stage_name == "adetailer":
            value = self._first_present(
                config.get("adetailer_sampler_name"),
                stage_extra.get("adetailer_sampler"),
                stage_extra.get("ad_sampler"),
                stage_extra.get("sampler_name"),
                config.get("sampler_name"),
                default=defaults.get("sampler_name", "Euler a"),
            )
        else:
            value = self._first_present(
                config.get(f"{stage_name}_sampler_name"),
                stage_extra.get("sampler_name"),
                config.get("sampler_name"),
                default=defaults.get("sampler_name", "Euler a"),
            )
        return str(value)

    def _resolve_stage_scheduler(
        self,
        stage_name: str,
        config: dict[str, Any],
        stage_extra: dict[str, Any],
    ) -> str | None:
        if stage_name == "adetailer":
            value = self._first_present(
                stage_extra.get("scheduler"),
                stage_extra.get("ad_scheduler"),
                config.get("scheduler"),
            )
        else:
            value = self._first_present(
                stage_extra.get("scheduler"),
                config.get("scheduler"),
            )
        return str(value) if value is not None else None

    def build_grouped_reprocess_jobs(
        self,
        *,
        items: list[ReprocessSourceItem],
        stages: list[
            Literal[
                "img2img", "adetailer", "upscale", "svd_native", "video_workflow", "movie_assembly"
            ]
        ],
        fallback_config: dict[str, Any] | None = None,
        batch_size: int = 1,
        pack_name: str = "Reprocess",
        source: str = "reprocess",
        output_dir: str = "output",
        output_dir_factory=None,
        extra_metadata_builder=None,
    ) -> ReprocessJobPlan:
        if not items:
            return ReprocessJobPlan()
        if batch_size <= 0:
            raise ValueError("batch_size must be >= 1")

        grouped: dict[tuple[str, str, str, str, str], dict[str, Any]] = {}
        base_config = fallback_config or {}
        edit_group_keys: set[tuple[str, str, str, str, str]] = set()
        for item in items:
            is_ideogram46 = is_ideogram46_edit_item(item)
            is_qwen_edit = is_qwen_edit_item(item)
            is_klein = not is_ideogram46 and not is_qwen_edit and is_klein_edit_item(item)
            if is_qwen_edit:
                item, merged_config = prepare_qwen_edit_item(item, list(stages))
            elif is_ideogram46:
                item, merged_config = prepare_ideogram46_edit_item(item, list(stages))
            elif is_klein:
                item, klein_config = prepare_klein_edit_item(item, list(stages))
                merged_config = klein_config
            else:
                merged_config = self._merge_nested_dicts(base_config, dict(item.config or {}))
            self.apply_model_vae_to_config(
                merged_config,
                model=item.model,
                vae=item.vae,
            )
            self.apply_prompt_overrides(
                merged_config,
                stages=list(stages),
                prompt=str(item.prompt or ""),
                negative_prompt=str(item.negative_prompt or ""),
            )
            self.apply_image_edit_overrides(
                merged_config,
                stages=list(stages),
                image_edit=item.image_edit,
            )
            resolved_output_dir = str(item.output_dir or output_dir)
            engine_inherited = not item.engine_named and names_image_engine(
                (item.config or {}).get("backend_options")
            )
            config_signature = json.dumps(
                [merged_config, engine_inherited], sort_keys=True, default=str
            )
            group_key = (
                str(item.prompt or ""),
                str(item.negative_prompt or ""),
                str(item.model or ""),
                config_signature,
                resolved_output_dir,
            )
            if is_klein or is_ideogram46 or is_qwen_edit:
                edit_group_keys.add(group_key)
            group = grouped.get(group_key)
            if group is None:
                group = {
                    "items": [],
                    "config": merged_config,
                    "prompt": str(item.prompt or ""),
                    "negative_prompt": str(item.negative_prompt or ""),
                    "model": item.model,
                    "output_dir": resolved_output_dir,
                    "engine_inherited": engine_inherited,
                }
                grouped[group_key] = group
            group["items"].append(item)

        jobs: list[NormalizedJobRecord] = []
        for group_key, group in grouped.items():
            group_items = list(group["items"])
            # An edit job (Klein, Ideogram 4.6 or Qwen) carries exactly one source image (no multi-reference).
            group_batch_size = 1 if group_key in edit_group_keys else batch_size
            for idx in range(0, len(group_items), group_batch_size):
                chunk = group_items[idx : idx + group_batch_size]
                job_output_dir = (
                    str(output_dir_factory(chunk))
                    if callable(output_dir_factory)
                    else str(group["output_dir"])
                )
                chunk_metadata = {
                    "reprocess": {
                        "source_items": [
                            {
                                "input_image_path": str(item.input_image_path),
                                "prompt": str(item.prompt or ""),
                                "negative_prompt": str(item.negative_prompt or ""),
                                "model": str(item.model or ""),
                                "vae": item.vae,
                                "metadata": deepcopy(item.metadata or {}),
                                "image_edit": item.image_edit.to_dict()
                                if item.image_edit
                                else None,
                            }
                            for item in chunk
                        ]
                    }
                }
                if callable(extra_metadata_builder):
                    chunk_metadata = self._merge_nested_dicts(
                        chunk_metadata,
                        extra_metadata_builder(chunk, job_output_dir) or {},
                    )
                jobs.append(
                    self.build_reprocess_job(
                        input_image_paths=[item.input_image_path for item in chunk],
                        stages=stages,
                        config=group["config"],
                        output_dir=job_output_dir,
                        prompt=group["prompt"],
                        negative_prompt=group["negative_prompt"],
                        model=group["model"],
                        pack_name=pack_name,
                        source=source,
                        extra_metadata=chunk_metadata,
                        engine_inherited=group["engine_inherited"],
                    )
                )
        return ReprocessJobPlan(jobs=jobs, group_count=len(grouped))


def extract_reprocess_output_paths(record: Any, result: Any) -> list[str]:
    existing = list(getattr(record, "output_paths", []) or [])
    if existing:
        return [str(item) for item in existing if item]
    payload = result if isinstance(result, dict) else {}
    direct = payload.get("output_paths")
    if isinstance(direct, list) and direct:
        return [str(item) for item in direct if item]
    variants = payload.get("variants")
    if isinstance(variants, list) and variants:
        paths: list[str] = []
        for variant in variants:
            if not isinstance(variant, dict):
                continue
            for path in extract_artifact_paths(variant):
                if path and path not in paths:
                    paths.append(str(path))
        input_count = len(getattr(record, "input_image_paths", []) or [])
        if input_count > 0 and len(paths) > input_count:
            paths = paths[-input_count:]
        return paths
    return []
