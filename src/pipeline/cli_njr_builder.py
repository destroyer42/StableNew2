"""Translate CLI stage settings into inputs for compiling a normalized job record."""

from __future__ import annotations

from copy import deepcopy
from uuid import uuid4

from src.image_backends.image_backend_types import normalize_image_backend_options
from src.image_backends.model_policy import apply_model_compile_policy
from src.pipeline.adetailer_profiles import compile_adetailer
from src.pipeline.card_settings import hires_request_settings, upscale_request_settings
from src.pipeline.config_contract_v26 import (
    canonicalize_intent_config,
    extract_adaptive_refinement_intent,
    extract_secondary_motion_intent,
)
from src.pipeline.image_engine_choice import names_image_engine
from src.pipeline.job_models_v2 import (
    ImageWorkloadSpec,
    NJRProvenance,
    NormalizedJobRecord,
    OutputPlan,
    SourceDescriptor,
    SourceKind,
    StageConfig,
    WorkloadKind,
)
from src.pipeline.njr_compiler import NjrDraft, PolicyState, compile_njr

_TXT2IMG_INACTIVE_HIRES_KEYS = (
    "hr_scale",
    "hr_upscaler",
    "denoising_strength",
    "hr_second_pass_steps",
    "hr_resize_x",
    "hr_resize_y",
)


def _txt2img_hires_enabled(data: dict[str, object]) -> bool:
    return bool(data.get("enable_hr") or data.get("hires_enabled"))


def _stage_config_from_section(stage_type: str, section: dict[str, object] | None) -> StageConfig:
    data = dict(section or {})
    denoising_strength = (
        float(data.get("denoising_strength", 0.0) or 0.0) or None
        if "denoising_strength" in data
        else None
    )
    if stage_type == "txt2img" and not _txt2img_hires_enabled(data):
        denoising_strength = None
    if stage_type == "upscale":
        data.update(upscale_request_settings(data))
    return StageConfig(
        stage_type=stage_type,
        enabled=True,
        steps=int(data.get("steps", 0) or 0) or None,
        cfg_scale=float(data.get("cfg_scale", 0.0) or 0.0) or None,
        denoising_strength=denoising_strength,
        sampler_name=str(data.get("sampler_name", "") or "") or None,
        scheduler=str(data.get("scheduler", "") or "") or None,
        model=str(data.get("model", "") or data.get("sd_model_checkpoint", "") or "") or None,
        vae=str(data.get("vae", "") or "") or None,
        extra=data,
    )


def _flatten_txt2img_config(config: dict[str, object]) -> dict[str, object]:
    txt2img = dict(config.get("txt2img", {}) or {})
    flattened = dict(txt2img)
    if not _txt2img_hires_enabled(txt2img):
        for key in _TXT2IMG_INACTIVE_HIRES_KEYS:
            flattened.pop(key, None)
    flattened.update(hires_request_settings(txt2img))
    for key in ("pipeline", "aesthetic"):
        value = config.get(key)
        if isinstance(value, dict):
            flattened[key] = deepcopy(value)
    hires_fix = config.get("hires_fix")
    if isinstance(hires_fix, dict):
        flattened["hires_fix"] = deepcopy(hires_fix)
    return flattened


def build_cli_njr(
    *,
    prompt: str,
    config: dict[str, object],
    batch_size: int,
    run_name: str | None = None,
    output_dir: str | None = None,
) -> NormalizedJobRecord:
    full_config, adetailer_decision = compile_adetailer(
        apply_model_compile_policy(deepcopy(config)), prompt
    )
    txt2img = dict(full_config.get("txt2img", {}) or {})
    pipeline = dict(full_config.get("pipeline", {}) or {})

    job_id = str(run_name or f"cli-{uuid4().hex[:12]}")
    stage_chain = [_stage_config_from_section("txt2img", txt2img)]

    if pipeline.get("img2img_enabled"):
        stage_chain.append(
            _stage_config_from_section("img2img", dict(full_config.get("img2img", {}) or {}))
        )
    if pipeline.get("adetailer_enabled"):
        stage_chain.append(
            _stage_config_from_section("adetailer", dict(full_config.get("adetailer", {}) or {}))
        )
    if pipeline.get("upscale_enabled"):
        stage_chain.append(
            _stage_config_from_section("upscale", dict(full_config.get("upscale", {}) or {}))
        )

    # The CLI runs model policy and ADetailer itself (no effective-config step); the profile check stays in the backend.
    draft = NjrDraft(
        job_id=job_id,
        workload_kind=WorkloadKind.IMAGE,
        source=SourceDescriptor(kind=SourceKind.CLI, display_name=run_name),
        workload=ImageWorkloadSpec(
            positive_prompt=prompt,
            negative_prompt=str(txt2img.get("negative_prompt", "") or ""),
            config=_flatten_txt2img_config(full_config),
            images_per_prompt=max(1, int(batch_size or 1)),
            intent_config=canonicalize_intent_config(
                {
                    "run_mode": "queue",
                    "source": "cli",
                    "prompt_source": "cli",
                    "requested_job_label": run_name,
                    "adaptive_refinement": extract_adaptive_refinement_intent(full_config),
                    "secondary_motion": extract_secondary_motion_intent(full_config),
                }
            ),
            metadata={
                "execution_source": "cli",
                **({"run_name": run_name} if run_name else {}),
            },
            backend_options=normalize_image_backend_options(
                full_config.get("backend_options"),
                model_name=str(txt2img.get("model") or "") or None,
            ),
        ),
        stages=tuple(stage_chain),
        output_plan=OutputPlan(base_output_dir=output_dir) if output_dir else OutputPlan(),
        provenance=NJRProvenance(
            seed=int(txt2img.get("seed", -1) or -1),
            metadata={
                **({"adetailer_mode": adetailer_decision} if adetailer_decision else {}),
                "execution_source": "cli",
                **({"run_name": run_name} if run_name else {}),
            },
        ),
        policy_state=PolicyState.EFFECTIVE,
        requested_config=deepcopy(config),
        engine_unnamed=not names_image_engine(config.get("backend_options")),
    )
    return compile_njr(draft)
