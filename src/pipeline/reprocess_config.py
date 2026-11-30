# Subsystem: Pipeline
# Role: Reprocess stage settings and the image's recorded baseline, as pure builders

"""The settings a reprocess job starts from (CODE-HEALTH slice 4).

``build_reprocess_config`` is the fallback stage config Review, Guided Review, the phone, the mask and outpaint editors
and Learning hand to ``ReprocessJobBuilder``; ``extract_reprocess_baseline`` is the recipe an image recorded about
itself. Neither builds an NJR: ``ReprocessJobBuilder`` stays the only reprocess compiler.

The controller supplies what is its own (the "Override pack configs with current stages" setting, the stage cards, the
selected pack, the operator log and the queue's parent-job lookup); nothing here reads the GUI.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from src.utils import image_metadata

DEFAULT_ADETAILER_PROMPT = (
    "<stable_yogis_pdxl_positives>,<stable_yogis_realism_positives_v1>, highly realistic human face, natural skin "
    "texture, clear skin pores, balanced facial proportions, symmetrical facial features, well-defined eyes, natural "
    "eye reflections, accurate facial anatomy, sharp focus, photorealistic details, 8k resolution, professional "
    "lighting"
)
DEFAULT_ADETAILER_NEGATIVE_PROMPT = (
    "<stable_yogis_pdxl_negatives2-neg>,<stable_yogis_anatomy_negatives_v1-neg>,<sdxl_cyberrealistic_simpleneg-neg>,"
    "<negative_hands>,low quality,blurry,out of focus,distorted face,asymmetrical face,deformed facial features,"
    "warped eyes,crossed eyes,extra eyes,extra face,multiple faces,mutated face,plastic skin,over-smoothed skin,"
    "over-sharpened,harsh shadows,unrealistic skin texture,uncanny "
)


def fill_reprocess_stage_config(
    config: dict[str, Any], stages: list[str], settings: Any
) -> dict[str, Any]:
    """Write the global keys and each requested stage's nested and flat keys from ``settings`` into ``config``.

    Keys are written in order, so a ``settings`` that fails part-way (a stage entry that is not a mapping) leaves
    what was written before it; the caller's fallback then writes over it.
    """
    config["cfg_scale"] = settings.get("cfg_scale", 7.0)
    config["sampler_name"] = settings.get("sampler_name", "DPM++ 2M Karras")
    config["steps"] = settings.get("steps", 28)

    if "img2img" in stages:
        img2img = settings.get("img2img", {})
        config["img2img"] = {
            "steps": img2img.get("steps", settings.get("steps", 28)),
            "cfg_scale": img2img.get("cfg_scale", settings.get("cfg_scale", 7.0)),
            "sampler_name": img2img.get(
                "sampler_name", settings.get("sampler_name", "DPM++ 2M Karras")
            ),
            "scheduler": img2img.get("scheduler", settings.get("scheduler", "Karras")),
            "denoising_strength": img2img.get("denoising_strength", 0.3),
            "width": img2img.get("width", 512),
            "height": img2img.get("height", 512),
        }
        config["img2img_steps"] = config["img2img"]["steps"]
        config["img2img_cfg_scale"] = config["img2img"]["cfg_scale"]
        config["img2img_sampler_name"] = config["img2img"]["sampler_name"]
        config["img2img_denoising_strength"] = config["img2img"]["denoising_strength"]

    if "adetailer" in stages:
        adetailer = settings.get("adetailer", {})
        config["adetailer"] = {
            # Everything the settings say (masking, padding, the hand pass, ...), not only the keys defaulted below.
            # Whether the stage runs is the request's choice, so the saved membership flags do not come along.
            **{
                key: value
                for key, value in adetailer.items()
                if key not in ("enabled", "adetailer_enabled")
            },
            "adetailer_model": adetailer.get("adetailer_model", "mediapipe_face_full"),
            "adetailer_confidence": adetailer.get("adetailer_confidence", 0.69),
            "adetailer_dilate": adetailer.get("adetailer_dilate", 4),
            "adetailer_denoise": adetailer.get("adetailer_denoise", 0.25),
            "adetailer_steps": adetailer.get("adetailer_steps") or 12,
            "adetailer_cfg": adetailer.get("adetailer_cfg") or 5.7,
            "adetailer_sampler": adetailer.get("adetailer_sampler") or "DPM++ 2M Karras",
            "adetailer_prompt": adetailer.get("adetailer_prompt", DEFAULT_ADETAILER_PROMPT),
            "adetailer_negative_prompt": adetailer.get(
                "adetailer_negative_prompt", DEFAULT_ADETAILER_NEGATIVE_PROMPT
            ),
        }
        if adetailer.get("adetailer_denoise") is not None:
            config["adetailer_denoising_strength"] = adetailer["adetailer_denoise"]
        if adetailer.get("adetailer_steps") is not None:
            config["adetailer_steps"] = adetailer["adetailer_steps"]
        if adetailer.get("adetailer_cfg") is not None:
            config["adetailer_cfg_scale"] = adetailer["adetailer_cfg"]

    if "upscale" in stages:
        upscale = settings.get("upscale", {})
        config["upscale"] = {
            "upscaler": upscale.get("upscaler", "4xUltrasharp_4xUltrasharpV10"),
            "upscale_by": upscale.get("upscale_by") or upscale.get("upscale_factor", 2.0),
            "tile_size": upscale.get("tile_size", 512),
            "denoising_strength": upscale.get("denoising_strength", 0.35),
        }
        config["upscale_denoising_strength"] = config["upscale"]["denoising_strength"]
        config["upscaler"] = config["upscale"]["upscaler"]
        config["upscale_factor"] = config["upscale"]["upscale_by"]
    return config


def build_reprocess_config(
    stages: list[str],
    *,
    current_stage_configs: Callable[[], Mapping[str, Any]] | None,
    selected_pack: Callable[[], Any],
    log: Callable[[str], None],
    current_adetailer: Callable[[], Mapping[str, Any] | None] | None = None,
) -> dict[str, Any]:
    """The fallback stage config for a reprocess job.

    ``current_stage_configs`` is given only when "Override pack configs with current stages" is on: the stage cards'
    values are used, and if reading them fails the selected pack's are, over whatever was already written. Otherwise
    the selected pack's ``config`` is used, or the defaults when there is no pack or it has no ``config``. A re-work
    has no pack of its own, so with override off and no ADetailer settings from a pack, ``current_adetailer`` (the
    ADetailer stage card) supplies them: the job runs what the card shows.
    """
    config: dict[str, Any] = {}
    override_enabled = current_stage_configs is not None
    if current_stage_configs is not None:
        try:
            fill_reprocess_stage_config(config, stages, current_stage_configs())
            log("[reprocess] Using current stage configs (override enabled)")
        except Exception as e:  # noqa: BLE001 - unreadable stage cards fall back to the pack, as they always did
            log(
                f"[reprocess] Failed to extract current stage configs: {e}, falling back to pack config"
            )
            override_enabled = False

    if not override_enabled:
        pack_config: Any = {}
        pack = selected_pack()
        if pack and hasattr(pack, "config"):
            pack_config = pack.config or {}
            log(f"[reprocess] Using config from selected pack: {pack.name}")
        else:
            log("[reprocess] WARNING: No pack selected, using defaults")
        read_card = current_adetailer if current_stage_configs is None else None
        if read_card and "adetailer" in stages and not pack_config.get("adetailer"):
            try:
                card = read_card()
            except Exception as e:  # noqa: BLE001 - an unreadable card leaves the built-in defaults
                card = None
                log(f"[reprocess] Could not read the ADetailer stage card: {e}")
            if card:
                pack_config = {**pack_config, "adetailer": card}
                log("[reprocess] ADetailer settings come from the ADetailer stage card")
        fill_reprocess_stage_config(config, stages, pack_config)
        log("[reprocess] Using pack config (override disabled)")
    return config


def _known(value: Any) -> Any:
    if isinstance(value, str) and value.strip().lower() in {"unknown", "n/a"}:
        return None
    return value


def extract_reprocess_baseline(
    image_path: Path, *, parent_model: Callable[[Any], Any]
) -> dict[str, Any]:
    """The stage, prompts, model, VAE and stage config an image recorded in its own metadata; ``{}`` when none.

    ``parent_model(job_id)`` names the checkpoint of the job that wrote the image, for images that recorded none.
    """
    try:
        metadata_result = image_metadata.extract_embedded_metadata(image_path)
    except Exception:  # noqa: BLE001 - an unreadable image only means there is no recorded baseline
        return {}

    if metadata_result.status != "ok" or not isinstance(metadata_result.payload, dict):
        return {}

    payload = metadata_result.payload
    stage_manifest = payload.get("stage_manifest")
    if not isinstance(stage_manifest, dict):
        stage_manifest = {}
    config = stage_manifest.get("config")
    if not isinstance(config, dict):
        config = {}

    model_value, vae_value = image_metadata.resolve_model_vae_fields(payload)
    model_value, vae_value = _known(model_value), _known(vae_value)
    prompt_value, negative_prompt_value = image_metadata.resolve_rework_baseline(payload)[:2]
    return {
        "stage": str(stage_manifest.get("stage") or payload.get("stage") or "unknown"),
        "prompt": prompt_value,
        "negative_prompt": negative_prompt_value,
        "model": model_value or parent_model(payload.get("job_id")) or None,
        "vae": vae_value,
        "config": config,
    }
