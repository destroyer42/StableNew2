"""Stage flags and the stage chain of the PromptPack job builder."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from src.generation_profiles.contract import RECIPE_FLOW_SHIFT
from src.pipeline.adetailer_profiles import FACE_PROMPT_FIELDS
from src.pipeline.animatediff_retirement import refuse_enabled_animatediff
from src.pipeline.card_settings import upscale_stage_extra
from src.pipeline.job_models_v2 import StageConfig
from src.pipeline.prompt_pack_builder_parts import _effective_txt2img_stage_config


class PromptPackStageChain:
    """Builds the stage part of a prompt; a mixin of ``PromptPackNormalizedJobBuilder``."""

    def _build_stage_chain(
        self, merged_config: dict[str, Any], stage_flags: dict[str, bool]
    ) -> list[StageConfig]:
        stage_sections = {
            "txt2img": merged_config.get("txt2img", {}),
            "img2img": merged_config.get("img2img", {}),
            "adetailer": merged_config.get("adetailer", {}),
            "upscale": merged_config.get("upscale", {}),
            "animatediff": merged_config.get("animatediff", {}),
            "video_workflow": merged_config.get("video_workflow", {}),
        }
        chain: list[StageConfig] = []
        for stage in (
            "txt2img",
            "img2img",
            "adetailer",
            "upscale",
            "animatediff",
            "video_workflow",
        ):
            data = stage_sections.get(stage, {}) or {}
            enabled = bool(stage_flags.get(stage, stage == "txt2img"))
            extra: dict[str, Any] = {}
            if stage == "txt2img":
                data = _effective_txt2img_stage_config(data)
                extra.update(
                    {
                        "clip_skip": data.get("clip_skip"),
                        "hr_upscaler": data.get("hr_upscaler"),
                        "refiner_model": merged_config.get("refiner", {}).get("model_name"),
                        "refiner_switch_at": data.get("refiner_switch_at"),
                        "hires_steps": data.get("hires_steps"),
                        RECIPE_FLOW_SHIFT: data.get(RECIPE_FLOW_SHIFT),
                    }
                )
            if stage in {"img2img", "adetailer"}:
                extra["denoising_strength"] = data.get("denoising_strength") or data.get(
                    "adetailer_denoise"
                )
            if stage == "img2img":
                # The card saves a size only when one is set (0 is none).
                extra.update({key: data.get(key) or None for key in ("width", "height")})
            if stage == "adetailer":
                extra.update(
                    {
                        key: value
                        for key, value in data.items()
                        if key not in {"model", "vae"} and value not in (None, "", [])
                    }
                )
                extra.update(
                    {
                        "prompt": data.get("adetailer_prompt"),
                        "negative_prompt": data.get("adetailer_negative_prompt"),
                    }
                )
            if stage == "upscale":
                extra.update(upscale_stage_extra(data))
            if stage == "animatediff":
                # Inert placeholder settings only: they keep the persisted stage entry byte-compatible.
                extra.update(
                    {
                        "motion_module": data.get("motion_module"),
                        "fps": data.get("fps"),
                        "video_length": data.get("video_length"),
                        "loop_number": data.get("loop_number"),
                        "closed_loop": data.get("closed_loop"),
                        "batch_size": data.get("batch_size"),
                        "stride": data.get("stride"),
                        "overlap": data.get("overlap"),
                        "format": data.get("format"),
                    }
                )
            if stage == "video_workflow":
                extra.update(
                    {
                        "workflow_id": data.get("workflow_id"),
                        "workflow_version": data.get("workflow_version"),
                        "backend_id": data.get("backend_id"),
                        "end_anchor_path": data.get("end_anchor_path"),
                        "mid_anchor_paths": data.get("mid_anchor_paths"),
                        "motion_profile": data.get("motion_profile"),
                    }
                )
            # BUGFIX: ADetailer stage should NOT have model/VAE fields set from config
            # The 'model' in adetailer config refers to detector models (face_yolov8n.pt, mediapipe_face_full, etc.)
            # which are NOT checkpoint models and should not trigger model switching
            if stage == "adetailer":
                stage_model = None
                stage_vae = None
                stage_scheduler = None
            else:
                stage_model = data.get("model")
                stage_vae = data.get("vae")
                stage_scheduler = data.get("scheduler")

            stage_cfg = StageConfig(
                stage_type=stage,
                enabled=enabled,
                steps=data.get("steps"),
                cfg_scale=data.get("cfg_scale"),
                denoising_strength=data.get("denoising_strength"),
                sampler_name=data.get("sampler_name") or data.get("sampler"),
                scheduler=stage_scheduler,
                model=stage_model,
                vae=stage_vae,
                extra={k: v for k, v in extra.items() if v not in (None, "", [])},
            )
            if stage == "adetailer" and data.get("face_mode") in ("single", "multiple"):
                # A compiled profile may explicitly supply empty text. Preserve it at dispatch.
                prompt_keys = {name for names in FACE_PROMPT_FIELDS for name in names}
                prompt_keys.update(("adetailer_hands_prompt", "adetailer_hands_negative_prompt"))
                stage_cfg = replace(
                    stage_cfg,
                    extra={
                        **stage_cfg.extra,
                        **{key: data[key] for key in prompt_keys if key in data},
                    },
                )
            chain.append(stage_cfg)
        # Retired AnimateDiff execution: refuse an enabled stage before any NJR exists. The disabled placeholder
        # every pack carries stays in the chain unchanged.
        refuse_enabled_animatediff(chain)
        return chain

    def _normalize_stage_flags(
        self,
        pipeline_section: dict[str, Any],
        overrides: dict[str, bool],
        adetailer_section: Any = None,
    ) -> dict[str, bool]:
        # Get img2img value without default - calculate before dictionary construction
        img2img_val = pipeline_section.get("img2img_enabled")
        img2img_enabled = bool(img2img_val) if img2img_val is not None else False

        defaults = {
            "txt2img": bool(pipeline_section.get("txt2img_enabled", True)),
            "img2img": img2img_enabled,
            "adetailer": bool(pipeline_section.get("adetailer_enabled", False)),
            "upscale": bool(pipeline_section.get("upscale_enabled", False)),
            "animatediff": bool(pipeline_section.get("animatediff_enabled", False)),
            "video_workflow": bool(pipeline_section.get("video_workflow_enabled", False)),
        }
        if isinstance(adetailer_section, dict) and any(
            adetailer_section.get(key) is False for key in ("enabled", "adetailer_enabled")
        ):
            # Without the operator's own membership choice, an explicit disable in any representation wins.
            defaults["adetailer"] = False
        normalized = dict(defaults)
        for key, value in overrides.items():
            if key in normalized:
                normalized[key] = bool(value)
        return normalized
