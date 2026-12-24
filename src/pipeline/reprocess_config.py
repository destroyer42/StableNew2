# Subsystem: Pipeline
# Role: Reprocess stage settings and the image's recorded baseline, as pure builders

"""The settings a reprocess job starts from (CODE-HEALTH slice 4).

``build_reprocess_config`` is the fallback stage config Review, Guided Review, the phone, the mask and outpaint editors
and Learning hand to ``ReprocessJobBuilder``; ``extract_reprocess_baseline`` is the recipe an image recorded about
itself; ``inherit_recorded_img2img`` puts that recipe and the picture's own size above the fallback for an img2img
re-work. None of them builds an NJR: ``ReprocessJobBuilder`` stays the only reprocess compiler.

The controller supplies what is its own (the "Override pack configs with current stages" setting, the stage cards, the
selected pack, the operator log and the queue's parent-job lookup); nothing here reads the GUI.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from pathlib import Path
from typing import Any

from src.pipeline.card_settings import upscale_request_settings
from src.pipeline.sampling_lock import lock_summary
from src.utils import image_metadata
from src.utils.reused_model import reused_model_and_vae

#: The executor's side limit for an img2img request (``executor._MAX_IMAGE_DIMENSION``; a test holds them equal).
MAX_REWORK_SIDE = 4096
#: img2img stage key: send the source picture upright (its EXIF orientation applied), as its size was read.
EXIF_UPRIGHT_KEY = "apply_exif_orientation"
#: Provenance key: one plain line for each inherited value a re-work had to swap.
REWORK_NOTICES_KEY = "rework_notices"
_SCHEDULER_SUFFIXES = (" karras", " exponential", " polyexponential", " sgm uniform")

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
            **upscale_request_settings(upscale),
        }
        if (
            upscale.get("upscale_mode") == "img2img"
        ):  # the redraw reads these; the other modes do not
            for key in ("upscale_mode", "upscaling_resize", "steps", "sampler_name", "scheduler"):
                if upscale.get(key) is not None:
                    config["upscale"][key] = upscale[key]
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

    model_value, vae_value = reused_model_and_vae(payload)
    model_value, vae_value = _known(model_value), _known(vae_value)
    prompt_value, negative_prompt_value = image_metadata.resolve_rework_baseline(payload)[:2]
    baseline = {
        "stage": str(stage_manifest.get("stage") or payload.get("stage") or "unknown"),
        "prompt": prompt_value,
        "negative_prompt": negative_prompt_value,
        "model": model_value or parent_model(payload.get("job_id")) or None,
        "vae": vae_value,
        "config": config,
    }
    generation = _generation_config(payload, stage_manifest)
    if generation:  # ``config`` is the last stage's; a later ADetailer or upscale pass is not how it was generated
        baseline["generation"] = generation
    return baseline


def _generation_config(
    payload: Mapping[str, Any], stage_manifest: Mapping[str, Any]
) -> dict[str, Any]:
    """The request of the latest stage that generated the picture (txt2img or img2img); ``{}`` when none is recorded."""

    history = payload.get("stage_history")
    entries = [*(history if isinstance(history, list) else []), stage_manifest]
    for entry in reversed(entries):
        if isinstance(entry, Mapping) and entry.get("stage") in ("txt2img", "img2img"):
            config = entry.get("config")
            return dict(config) if isinstance(config, Mapping) else {}
    return {}


generation_config = (
    _generation_config  # public name for callers that read a picture's recorded generation
)


def _number(value: Any, minimum: float) -> bool:
    return (
        isinstance(value, int | float) and not isinstance(value, bool) and minimum <= value < 10**6
    )


def _listed_sampler(name: str, samplers: Sequence[str]) -> str | None:
    """``name`` as the backend can run it (its own spelling, or a "<sampler> <scheduler>" alias); ``None`` if not."""

    listed = {item.casefold(): item for item in samplers}
    key = name.casefold()
    if not listed:
        return name  # the backend's list is not loaded: nothing to judge by
    if key in listed:
        return listed[key]
    base = next((key.removesuffix(end) for end in _SCHEDULER_SUFFIXES if key.endswith(end)), "")
    return name if base in listed else None


def inherit_recorded_img2img(
    config: Any,
    baseline: Mapping[str, Any],
    *,
    size: tuple[int, int] | None = None,
    upright: bool = False,
    samplers: Sequence[str] = (),
) -> tuple[dict[str, Any], list[str]]:
    """A re-work starts from the source picture's settings (owner, 2026-11-30).

    Returns ``config`` (the picture's recorded config) with its generation sampler, scheduler, steps, CFG and CLIP
    skip, and ``size`` (the picture's actual pixels), written under every key the img2img stage reads, plus a line per
    value that had to be swapped. The recorded request names these flat, so without this the desktop's ``img2img``
    block and ``img2img_*`` keys in the fallback win over them. Denoise is not inherited. Merge the result over the
    fallback config and under what the request names. ``samplers`` are the backend's, when known.
    """

    result: dict[str, Any] = deepcopy(dict(config)) if isinstance(config, Mapping) else {}
    recorded = baseline.get("generation")
    recorded = recorded if isinstance(recorded, Mapping) else {}
    block = result.get("img2img")
    block = dict(block) if isinstance(block, Mapping) else {}
    values: dict[str, Any] = {}
    notices: list[str] = []
    sampler = str(recorded.get("sampler_name") or recorded.get("sampler") or "").strip()
    if sampler:
        usable = _listed_sampler(sampler, samplers)
        if usable is None:
            for section in (result, block):
                section.pop("sampler_name", None)
                section.pop("sampler", None)
            notices.append(
                f"Sampler {sampler} is not on this backend, so the desktop's sampler is used."
            )
        else:
            values["sampler_name"] = usable
    scheduler = str(recorded.get("scheduler") or "").strip()
    if scheduler:
        values["scheduler"] = scheduler
    for name, minimum in (("steps", 1), ("cfg_scale", 0.01), ("clip_skip", 1)):
        if _number(recorded.get(name), minimum):
            values[name] = recorded[name]
    if size:
        width, height = size
        if max(size) > MAX_REWORK_SIDE:
            scale = MAX_REWORK_SIDE / max(size)
            width, height = (max(8, round(side * scale / 8) * 8) for side in size)
            notices.append(
                f"Size {size[0]}×{size[1]} is over the {MAX_REWORK_SIDE:,} px limit, so {width}×{height} is used."
            )
        values["width"], values["height"] = width, height
    if upright:
        block[EXIF_UPRIGHT_KEY] = True
    if values or block:
        result["img2img"] = {**block, **values}
    for name in ("steps", "cfg_scale", "sampler_name"):
        if name in values:
            result[f"img2img_{name}"] = values[name]
    for name in ("width", "height", "clip_skip"):  # the record reads these at the top level
        if name in values:
            result[name] = values[name]
    return result, notices


def rework_notice_lines(metadata: Any) -> list[str]:
    """What a re-work job changed from the picture's settings, for a Preview: swapped values, then a sampling lock."""

    found = metadata.get(REWORK_NOTICES_KEY) if isinstance(metadata, Mapping) else None
    lines = [str(line) for line in found] if isinstance(found, list | tuple) else []
    locked = lock_summary(metadata)
    return [*lines, locked] if locked else lines
