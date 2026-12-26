"""Record metadata and config payload of the PromptPack job builder.

These are parts handed to the compiler; no record is built here.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import TYPE_CHECKING, Any

from src.contracts import PackJobEntry
from src.pipeline.card_settings import hires_request_settings
from src.pipeline.job_models_v2 import StageConfig
from src.pipeline.prompt_pack_builder_parts import (
    _TXT2IMG_INACTIVE_HIRES_KEYS,
    _effective_txt2img_stage_config,
    _mapping_dict,
    _txt2img_hires_enabled,
)
from src.pipeline.unread_settings import note_not_carried


class PromptPackRecordPayload:
    """Builds the metadata and flat config of a prompt; a mixin of ``PromptPackNormalizedJobBuilder``."""

    if TYPE_CHECKING:

        def _resolve_pack_json_path(self, pack_id: str) -> Path | None: ...

    def _build_record_metadata(
        self,
        merged_config: dict[str, Any],
        resolved_actors: list[dict[str, Any]],
        resolved_style_lora: dict[str, Any] | None,
        from_matrix: bool = False,
    ) -> dict[str, Any]:
        data = _mapping_dict(merged_config)
        metadata = copy.deepcopy(_mapping_dict(data.get("metadata")))
        plan_origin = _mapping_dict(data.get("plan_origin")) or _mapping_dict(
            metadata.get("plan_origin")
        )
        story_plan = _mapping_dict(data.get("story_plan")) or _mapping_dict(
            metadata.get("story_plan")
        )

        if resolved_actors:
            metadata["actors"] = copy.deepcopy(resolved_actors)
        if plan_origin:
            if resolved_actors and not plan_origin.get("actors"):
                plan_origin = dict(plan_origin)
                plan_origin["actors"] = copy.deepcopy(resolved_actors)
            metadata["plan_origin"] = copy.deepcopy(plan_origin)
        if story_plan:
            metadata["story_plan"] = copy.deepcopy(story_plan)
        if resolved_style_lora:
            metadata["style_lora"] = copy.deepcopy(resolved_style_lora)
        note_not_carried(data, metadata, from_matrix=from_matrix)
        return metadata

    def _build_config_payload(
        self,
        entry: PackJobEntry,
        merged_config: dict[str, Any],
        prompt_resolution: Any,
        stage_chain: list[StageConfig],
        record_metadata: dict[str, Any],
        resolved_style_lora: dict[str, Any] | None,
    ) -> dict[str, Any]:
        txt2img = _effective_txt2img_stage_config(merged_config.get("txt2img", {}))
        pipeline_section = merged_config.get("pipeline", {})
        payload: dict[str, Any] = {
            "prompt": prompt_resolution.positive,
            "negative_prompt": prompt_resolution.negative,
            # The resolved execution policy belongs to the immutable job, not
            # the editor or defaults consulted later by the executor.
            "prompt_optimizer": copy.deepcopy(merged_config.get("prompt_optimizer", {})),
            "model": txt2img.get("model"),
            "sampler": txt2img.get("sampler_name") or txt2img.get("sampler"),
            "scheduler": txt2img.get("scheduler"),
            "steps": txt2img.get("steps"),
            "cfg_scale": txt2img.get("cfg_scale"),
            "width": txt2img.get("width"),
            "height": txt2img.get("height"),
            "seed": txt2img.get("seed"),
            "clip_skip": txt2img.get("clip_skip"),
            "vae": txt2img.get("vae"),
            # Add hires fix settings from txt2img section
            "enable_hr": txt2img.get("enable_hr"),
            "hr_scale": txt2img.get("hr_scale"),
            "hr_upscaler": txt2img.get("hr_upscaler"),
            "hr_second_pass_steps": txt2img.get("hr_second_pass_steps"),
            "denoising_strength": txt2img.get("denoising_strength"),
            "hr_resize_x": txt2img.get("hr_resize_x"),
            "hr_resize_y": txt2img.get("hr_resize_y"),
            "hires_use_base_model": txt2img.get("hires_use_base_model"),
            "hr_checkpoint_name": txt2img.get("hr_checkpoint_name"),
            **hires_request_settings(txt2img),
            # Add refiner settings only if use_refiner is True
            "use_refiner": txt2img.get("use_refiner", False),
            **(
                {
                    "refiner_checkpoint": txt2img.get("refiner_checkpoint"),
                    "refiner_switch_at": txt2img.get("refiner_switch_at"),
                }
                if txt2img.get("use_refiner")
                else {}
            ),
            # Add other txt2img settings
            "subseed": txt2img.get("subseed"),
            "subseed_strength": txt2img.get("subseed_strength"),
            "seed_resize_from_h": txt2img.get("seed_resize_from_h"),
            "seed_resize_from_w": txt2img.get("seed_resize_from_w"),
            "restore_faces": txt2img.get("restore_faces"),
            "tiling": txt2img.get("tiling"),
            "do_not_save_samples": txt2img.get("do_not_save_samples"),
            "do_not_save_grid": txt2img.get("do_not_save_grid"),
            # Stage and section references
            "stages": [stage.stage_type for stage in stage_chain if stage.enabled],
            "pipeline": pipeline_section,
            "global_positive_prompt": merged_config.get("global_positive_prompt", ""),
            "global_negative_prompt": merged_config.get("global_negative_prompt", ""),
            "global_prompt_policy_source": merged_config.get("global_prompt_policy_source"),
            "randomization": merged_config.get("randomization"),
            "hires_fix": merged_config.get("hires_fix"),
            "refiner": merged_config.get("refiner"),
            "adetailer": merged_config.get("adetailer"),
            "upscale": merged_config.get("upscale"),
            "animatediff": merged_config.get("animatediff"),
            "video_workflow": merged_config.get("video_workflow"),
            "aesthetic": merged_config.get("aesthetic"),
            "style_lora": copy.deepcopy(resolved_style_lora)
            if resolved_style_lora
            else merged_config.get("style_lora"),
            "metadata": copy.deepcopy(record_metadata),
        }
        actors = record_metadata.get("actors") or []
        if actors:
            payload["actors"] = copy.deepcopy(actors)
        plan_origin = _mapping_dict(record_metadata.get("plan_origin"))
        if plan_origin:
            payload["plan_origin"] = copy.deepcopy(plan_origin)
        story_plan = _mapping_dict(record_metadata.get("story_plan"))
        if story_plan:
            payload["story_plan"] = copy.deepcopy(story_plan)
        payload["pack_name"] = entry.pack_name or entry.pack_id
        payload["pack_path"] = (
            str(self._resolve_pack_json_path(entry.pack_id))
            if self._resolve_pack_json_path(entry.pack_id)
            else None
        )
        payload["prompt_pack_id"] = entry.pack_id
        payload["prompt_pack_row_index"] = entry.pack_row_index or 0
        payload["matrix_slot_values"] = dict(entry.matrix_slot_values or {})
        if not _txt2img_hires_enabled(merged_config.get("txt2img", {})):
            for key in _TXT2IMG_INACTIVE_HIRES_KEYS:
                payload.pop(key, None)
        return payload
