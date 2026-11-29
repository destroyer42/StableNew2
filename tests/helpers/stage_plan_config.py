"""The stage-plan config a controller's current settings describe (CODE-HEALTH slice 3).

Until slice 3 ``AppController._build_stage_plan_config_for_tests`` built this on every run and handed it to
``PipelineController.validate_stage_plan``, whose stored plan only tests read. It is a test aid, so it lives here.
"""

from __future__ import annotations

from typing import Any


def _val(obj: object, name: str, default: Any) -> Any:
    try:
        value = getattr(obj, name)
    except Exception:
        value = default
    return default if value in (None, "") else value


def build_stage_plan_config(controller: Any) -> dict[str, Any]:
    """Construct a minimal config dict for ``build_stage_execution_plan`` from an ``AppController``."""

    cfg = getattr(controller.state, "current_config", None)
    stage_flags = controller._build_stage_flags()

    model_name = _val(cfg, "model_name", "model")
    sampler_name = _val(cfg, "sampler_name", "Euler")
    scheduler_name = _val(cfg, "scheduler_name", None)
    steps = int(_val(cfg, "steps", 20) or 20)
    cfg_scale = float(_val(cfg, "cfg_scale", 7.0) or 7.0)
    width = int(_val(cfg, "width", 512) or 512)
    height = int(_val(cfg, "height", 512) or 512)

    hires_enabled = bool(_val(cfg, "hires_enabled", False))
    hires_upscale = float(_val(cfg, "hires_upscale_factor", 2.0) or 2.0)
    hires_upscaler = _val(cfg, "hires_upscaler_name", "Latent")
    hires_denoise = float(_val(cfg, "hires_denoise", 0.3) or 0.3)
    hires_steps = _val(cfg, "hires_steps", None)

    refiner_enabled = bool(_val(cfg, "refiner_enabled", False))
    refiner_model = _val(cfg, "refiner_model_name", None)
    refiner_switch = _val(cfg, "refiner_switch_at", None)

    return {
        "pipeline": {
            "txt2img_enabled": stage_flags.get("txt2img", True),
            "img2img_enabled": stage_flags.get("img2img", False),
            "adetailer_enabled": stage_flags.get("adetailer", False),
            "upscale_enabled": stage_flags.get("upscale", False),
        },
        "txt2img": {
            "enabled": stage_flags.get("txt2img", True),
            "model": model_name,
            "sampler_name": sampler_name,
            "scheduler": scheduler_name,
            "steps": steps,
            "cfg_scale": cfg_scale,
            "width": width,
            "height": height,
            "refiner_enabled": refiner_enabled,
            "refiner_model_name": refiner_model,
            "refiner_switch_at": refiner_switch,
        },
        "img2img": {
            "enabled": stage_flags.get("img2img", False),
            "model": model_name,
            "sampler_name": sampler_name,
            "steps": steps,
            "cfg_scale": cfg_scale,
        },
        "upscale": {
            "enabled": stage_flags.get("upscale", False),
            "upscaler": hires_upscaler,
        },
        "adetailer": {
            "enabled": stage_flags.get("adetailer", False),
        },
        "hires_fix": {
            "enabled": hires_enabled,
            "upscale_factor": hires_upscale,
            "upscaler_name": hires_upscaler,
            "denoise": hires_denoise,
            "steps": hires_steps,
        },
    }
