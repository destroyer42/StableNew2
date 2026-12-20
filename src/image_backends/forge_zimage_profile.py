"""PR-IMG-MODELS-155: immutable Z-Image bundles; pure intent and wire contracts.

Two transformer files (FP8 and full precision) with one encoder, VAE and envelope; FP8 v3 adds one slot for a pinned
LoRA. Not full hardware qualification. No experimental coordinator, runtime ownership, profile registry, I/O or GPU work
lives here.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any

from src.assets.zimage_lora_pins import ZIMAGE_V3_LORA_FILES
from src.image_backends.forge_klein_lora import (
    ZIMAGE_TURBO_RULE,
    KleinLoraDecision,
    KleinLoraStatus,
    LoraResolver,
    LoraTag,
    resolver_for_rule,
    unavailable_decision,
)
from src.image_backends.forge_klein_profile import KleinAsset, KleinProfileError, _model_key


class ZImageProfileError(KleinProfileError):
    """Immutable Z-Image intent is outside its limited envelope."""


@dataclass(frozen=True, slots=True)
class ZImageSizeRange:
    """Admitted sizes: both sides a multiple of ``stride`` and the pixel count between the two bounds, any shape."""

    stride: int
    min_pixels: int
    max_pixels: int

    def allows(self, width: int, height: int) -> bool:
        return (
            width > 0
            and height > 0
            and not width % self.stride
            and not height % self.stride
            and self.min_pixels <= width * height <= self.max_pixels
        )

    def describe(self) -> str:
        return f"sides in multiples of {self.stride}, {self.min_pixels:,} to {self.max_pixels:,} pixels in total"


#: Sources (read 2026-11-30): the official inference code and diffusers' ``ZImagePipeline`` require each side to be
#: divisible by 16; the Z-Image model card states "512x512 to 2048x2048 (total pixel area, any aspect ratio)". That
#: statement is on the non-Turbo card: Turbo's card states no range and its official demo offers 774,144 to 2,359,296
#: pixels (``docs/Subsystems/Image/MODEL_PROFILES.md`` section 2.2f).
ZIMAGE_SIZE_RANGE = ZImageSizeRange(stride=16, min_pixels=512 * 512, max_pixels=2048 * 2048)


@dataclass(frozen=True, slots=True)
class ZImageProfile:
    profile_id: str = "z_image_turbo_fp8_scaled"
    version: int = 1
    display_name: str = "Z-Image-Turbo FP8 (limited support)"
    backend_id: str = "forge_webui"
    forge_revision: str = "d70373ebcf1a96d210b78cd6f77196459e783e2a"
    transformer: KleinAsset = KleinAsset(
        "transformer",
        "zImageTurboQuantized_fp8ScaledE4m3fnKJ.safetensors",
        6_158_115_074,
        "59610861d46ae8d5d1d371ab7b2532ce64c0835052b395551a8550fa0e3eb3cf",
        "Stable-diffusion",
        "",
        "",
    )
    text_encoder: KleinAsset = KleinAsset(
        "text_encoder",
        "qwen3_4b_2964436.safetensors",
        8_044_982_048,
        "6c671498573ac2f7a5501502ccce8d2b08ea6ca2f661c458e708f36b36edfc5a",
        "text_encoder",
        "",
        "",
    )
    vae: KleinAsset = KleinAsset(
        "vae",
        "flux1AE_v10.safetensors",
        335_304_388,
        "afc8e28272cd15db3919bacdb6918ce9c1ed22e96cb12c4d5ed0fba823529e38",
        "VAE",
        "",
        "",
    )
    sampler: str = "Euler"
    scheduler: str = "Beta"
    steps: int = 9
    cfg_scale: float = 1.0
    distilled_cfg_scale: float = 9.0
    #: The first is the default size. Without ``size_range`` these are also the only sizes admitted (v1 to v3).
    geometries: tuple[tuple[int, int], ...] = ((1024, 1024),)
    #: The sizes this version admits, when it is more than the list above.
    size_range: ZImageSizeRange | None = None
    modes: tuple[str, ...] = ("txt2img",)
    min_total_ram_bytes: int = 32_000_000_000
    max_loras: int = 0
    #: The only LoRA files this version admits (name, size, SHA-256); the same pins as the curated asset catalog.
    loras: tuple[KleinAsset, ...] = ()
    #: IMG-LORA-FAMILIES: also admit any LoRA whose own metadata names Z-Image-Turbo (the backend reads the evidence).
    admits_named_loras: bool = False
    #: Inclusive strength bounds of a LoRA tag.
    lora_strength_range: tuple[float, float] = (0.4, 1.0)
    #: The most the strengths of all requested LoRAs may add up to (it matters only when two are admitted).
    lora_combined_strength_max: float = 1.4
    qualification_status: str = "one_generation_observed; INSTRUMENTATION_GAP"

    @property
    def modules(self) -> tuple[KleinAsset, KleinAsset]:
        return self.text_encoder, self.vae

    @property
    def assets(self) -> tuple[KleinAsset, ...]:
        return self.transformer, *self.modules

    def reference(self) -> dict[str, Any]:
        return {"id": self.profile_id, "version": self.version}


ZIMAGE_PROFILE_V1 = ZImageProfile()
#: v2 (2026-11-29): v1's bundle and txt2img envelope, plus one ADetailer stage after txt2img under the sampling lock.
#: v1 stays exactly as published, so persisted work keeps what it froze.
ZIMAGE_PROFILE_V2 = replace(ZIMAGE_PROFILE_V1, version=2, modes=("txt2img", "adetailer"))


#: The full-precision (BF16) Turbo transformer (2026-11-29): v2's encoder, VAE, envelope and modes over a different file,
#: so a different profile id; a reference never moves a job from one transformer to the other.
ZIMAGE_BF16_PROFILE_V1 = replace(
    ZIMAGE_PROFILE_V2,
    profile_id="z_image_turbo_bf16",
    version=1,
    display_name="Z-Image-Turbo full precision (limited support)",
    transformer=KleinAsset(
        "transformer",
        "zImageTurbo_turbo.safetensors",
        12_309_866_400,
        "2407613050b809ffdff18a4ac99af83ea6b95443ecebdf80e064a79c825574a6",
        "Stable-diffusion",
        "",
        "",
    ),
    qualification_status="not_gpu_qualified",
)
#: v3 (2026-11-29): v2 plus one or both of these two Z-Image Turbo LoRAs, given as ``<lora:name:strength>`` tags in the
#: prompt, each 0.4 to 1.0 and at most 1.4 together. Everything else of v2 stays fixed. A different file is a new
#: version, never an edit of this one.
ZIMAGE_PROFILE_V3 = replace(
    ZIMAGE_PROFILE_V2,
    version=3,
    max_loras=2,
    loras=tuple(
        KleinAsset("lora", name, size, sha256, "Lora", f"civitai:{model}", version)
        for name, size, sha256, model, version in ZIMAGE_V3_LORA_FILES
    ),
    qualification_status="one_generation_observed; INSTRUMENTATION_GAP; lora_not_gpu_qualified",
)
#: v4 (2026-11-30, owner: open the model to its other resolutions): v3 admitting every size in ``ZIMAGE_SIZE_RANGE``.
ZIMAGE_PROFILE_V4 = replace(ZIMAGE_PROFILE_V3, version=4, size_range=ZIMAGE_SIZE_RANGE)
#: Full precision v2 (2026-11-30): its v1 with the same sizes.
ZIMAGE_BF16_PROFILE_V2 = replace(ZIMAGE_BF16_PROFILE_V1, version=2, size_range=ZIMAGE_SIZE_RANGE)
#: v5 (2026-12-04, LIM-IMAGE item 3): v4 plus img2img on one existing picture (Review's re-work, with or without the
#: ADetailer pass after it), under the sampling lock. Full precision v3 is its bf16 v2 with the same mode. Both still
#: refuse upscale, masks, outpaint and any txt2img chain that includes img2img.
ZIMAGE_PROFILE_V5 = replace(
    ZIMAGE_PROFILE_V4, version=5, modes=(*ZIMAGE_PROFILE_V4.modes, "img2img")
)
ZIMAGE_BF16_PROFILE_V3 = replace(
    ZIMAGE_BF16_PROFILE_V2, version=3, modes=(*ZIMAGE_BF16_PROFILE_V2.modes, "img2img")
)
#: v6 (2026-12-05, LIM-ZUP): v5 plus non-diffusion upscale, alone on one existing picture or as the final stage after any
#: chain v5 admits. Full precision v4 is its bf16 v3 with the same mode. Why this mode has no sampling lock: the admitted
#: upscale is Forge's extras upscale (``/sdapi/v1/extra-single-image`` with an upscaler model such as R-ESRGAN 4x+),
#: which never loads or runs the Z-Image transformer, text encoder or VAE. It resamples no latent, so there is no
#: sampler, scheduler, step count, CFG or shift to lock; it is a model-independent pixel operation and is judged by what
#: it is (the single mode, no Latent upscaler, no hires fix), not by the recipe. Diffusion upscale (the upscale stage's
#: ``img2img`` mode) and hires fix re-sample with the checkpoint and stay refused; they are a follow-up
#: (``docs/work_packages/LIM-ZUP_zimage_upscale.md``). v1 to v5 stay exactly as published and keep refusing upscale.
ZIMAGE_PROFILE_V6 = replace(
    ZIMAGE_PROFILE_V5, version=6, modes=(*ZIMAGE_PROFILE_V5.modes, "upscale")
)
ZIMAGE_BF16_PROFILE_V4 = replace(
    ZIMAGE_BF16_PROFILE_V3, version=4, modes=(*ZIMAGE_BF16_PROFILE_V3.modes, "upscale")
)
#: Full precision v5 (2026-12-07, audit Z9): its v4 with the FP8 line's LoRA slot (v3 on), taken from v3 so the two
#: pinned files and bounds cannot drift apart. The slot has had no GPU run on this file. v1 to v4 keep refusing LoRAs.
ZIMAGE_BF16_PROFILE_V5 = replace(
    ZIMAGE_BF16_PROFILE_V4,
    version=5,
    max_loras=ZIMAGE_PROFILE_V3.max_loras,
    loras=ZIMAGE_PROFILE_V3.loras,
    lora_strength_range=ZIMAGE_PROFILE_V3.lora_strength_range,
    lora_combined_strength_max=ZIMAGE_PROFILE_V3.lora_combined_strength_max,
    qualification_status="not_gpu_qualified; lora_not_gpu_qualified",
)
#: LIMITS-IMAGE (2026-12-07, audit Z3): FP8 v7 and full precision v6 add masked inpaint and outpaint of one existing
#: picture (Review's editors). It is the same img2img request with a mask, under the same lock; ADetailer's masked
#: passes already run it on this model, but the editors' own path has had no GPU run. Older versions keep refusing.
MASKED_EDIT_MODE = "masked_edit"
ZIMAGE_PROFILE_V7 = replace(
    ZIMAGE_PROFILE_V6, version=7, modes=(*ZIMAGE_PROFILE_V6.modes, MASKED_EDIT_MODE)
)
ZIMAGE_BF16_PROFILE_V6 = replace(
    ZIMAGE_BF16_PROFILE_V5, version=6, modes=(*ZIMAGE_BF16_PROFILE_V5.modes, MASKED_EDIT_MODE)
)
#: IMG-LORA-FAMILIES: FP8 v8 and full precision v7 admit, next to the two pinned files, any LoRA whose own metadata names
#: Z-Image-Turbo, under the same count and strength bounds. No GPU run yet. Older versions keep the two pins only.
ZIMAGE_PROFILE_V8 = replace(ZIMAGE_PROFILE_V7, version=8, admits_named_loras=True)
ZIMAGE_BF16_PROFILE_V7 = replace(ZIMAGE_BF16_PROFILE_V6, version=7, admits_named_loras=True)
#: Every published version. The last one listed for a transformer file is what fresh work on that file freezes.
ZIMAGE_PROFILES = (
    ZIMAGE_PROFILE_V1,
    ZIMAGE_PROFILE_V2,
    ZIMAGE_PROFILE_V3,
    ZIMAGE_PROFILE_V4,
    ZIMAGE_PROFILE_V5,
    ZIMAGE_PROFILE_V6,
    ZIMAGE_PROFILE_V7,
    ZIMAGE_PROFILE_V8,
    ZIMAGE_BF16_PROFILE_V1,
    ZIMAGE_BF16_PROFILE_V2,
    ZIMAGE_BF16_PROFILE_V3,
    ZIMAGE_BF16_PROFILE_V4,
    ZIMAGE_BF16_PROFILE_V5,
    ZIMAGE_BF16_PROFILE_V6,
    ZIMAGE_BF16_PROFILE_V7,
)
ZIMAGE_PROFILE_IDS = frozenset(profile.profile_id for profile in ZIMAGE_PROFILES)


def zimage_profile_for_model(name: str | None) -> ZImageProfile | None:
    """The version fresh work on exactly this transformer file freezes; ``None`` for every other name."""

    if not name:
        return None
    key = _model_key(str(name))
    return next(
        (p for p in reversed(ZIMAGE_PROFILES) if _model_key(p.transformer.filename) == key), None
    )


def latest_zimage_profile(model_name: str | None = None) -> ZImageProfile:
    """The version fresh work freezes for ``model_name`` (without an exact name: the FP8 file's)."""

    return zimage_profile_for_model(model_name) or ZIMAGE_PROFILE_V8


def zimage_profile_for_reference(reference: Any) -> ZImageProfile | None:
    """The published version a persisted ``{"id", "version"}`` reference names, exactly; otherwise ``None``."""

    for profile in ZIMAGE_PROFILES:
        if reference == profile.reference() and type(reference.get("version")) is int:
            return profile
    return None


def zimage_chain_allowed(profile: ZImageProfile, stages: Any) -> bool:
    """The stage chains a version admits (:func:`zimage_modes_admit_chain` over its modes)."""

    return zimage_modes_admit_chain(profile.modes, stages)


def zimage_modes_admit_chain(modes: Any, stages: Any) -> bool:
    """txt2img alone, or (v2 on) txt2img followed by ADetailer, or ADetailer alone on one existing picture (v2 on).

    The last is the re-work that only runs the face fix (Review, phone "Fix face"); it is judged with one source picture.
    From the versions with the ``img2img`` mode (FP8 v5, full precision v3) a re-work may also run img2img on that one
    picture, alone or followed by ADetailer. A txt2img chain with img2img after it stays refused.

    From the versions with the ``upscale`` mode (FP8 v6, full precision v4) the non-diffusion upscale may be the final
    stage after any chain above, or the only stage on one existing picture. An upscale anywhere else (before another
    stage, twice) is refused.
    """

    chain = tuple(stages)
    if chain and chain[-1] == "upscale":
        if "upscale" not in modes:
            return False
        chain = chain[:-1]
        if not chain:
            return True
    if chain == ("txt2img",):
        return True
    if chain in {("txt2img", "adetailer"), ("adetailer",)}:
        return "adetailer" in modes
    return chain in REWORK_IMG2IMG_CHAINS and all(stage in modes for stage in chain)


#: The img2img re-work chains of a version with the ``img2img`` mode: one existing picture, no txt2img.
REWORK_IMG2IMG_CHAINS = {("img2img",), ("img2img", "adetailer")}


def zimage_needs_source_picture(stages: Any) -> bool:
    """A chain with no txt2img stage works on one existing picture, whose own size the record does not state."""

    return "txt2img" not in tuple(stages)


def zimage_chain_samples(stages: Any) -> bool:
    """Whether any stage of the chain runs the Z-Image checkpoint (everything but the extras upscale does).

    A chain that only upscales has no sampler, steps, CFG or prompt that mean anything: the record's job-level values are
    the generic defaults of a re-work, so the recipe and the prompt are judged only for chains that sample.
    """

    return any(stage != "upscale" for stage in tuple(stages))


@dataclass(frozen=True, slots=True)
class SamplingLock:
    """Sampling values a model family fixes for every fresh compile (owner rule, 2026-11-29).

    Pipeline, pack, preset, recipe and phone settings never override them; a conflicting value is replaced, recorded and
    never an error. Prompt, seed, size, ADetailer on/off, upscale choices and denoise are not part of it. Stored jobs
    replay as recorded. ``src/pipeline/sampling_lock.py`` applies it; the model policy shows the fields as fixed.
    """

    lock_id: str
    version: int
    label: str
    #: Substrings of the checkpoint name with every separator removed (``zImageTurbo_turbo`` -> ``zimageturboturbo``).
    name_markers: tuple[str, ...]
    sampler: str
    scheduler: str
    steps: int
    cfg_scale: float
    reason: str
    sources: tuple[str, ...]
    #: Forge's ``distilled_cfg_scale`` (the flow shift of a Z-Image model), when the family fixes it. It is not part of
    #: ``values``: the four controls above are the ones every stage card shows; this one only goes on the wire.
    shift: float | None = None

    @property
    def note(self) -> str:
        return f"locked by the {self.label}"

    @property
    def values(self) -> dict[str, Any]:
        """The locked record values, by their canonical setting names."""

        return {
            "sampler_name": self.sampler,
            "scheduler": self.scheduler,
            "steps": self.steps,
            "cfg_scale": self.cfg_scale,
        }

    def reference(self) -> dict[str, Any]:
        return {"id": self.lock_id, "version": self.version}

    def matches(self, name: str | None) -> bool:
        key = re.sub(r"[^a-z0-9]", "", _model_key(str(name or "")))
        return any(marker in key for marker in self.name_markers)


ZIMAGE_TURBO_LOCK = SamplingLock(
    lock_id="z_image_turbo_sampling",
    version=1,
    label="Z-Image Turbo profile",
    name_markers=("zimageturbo",),
    sampler=ZIMAGE_PROFILE_V1.sampler,
    scheduler=ZIMAGE_PROFILE_V1.scheduler,
    steps=ZIMAGE_PROFILE_V1.steps,
    cfg_scale=ZIMAGE_PROFILE_V1.cfg_scale,
    shift=ZIMAGE_PROFILE_V1.distilled_cfg_scale,
    reason=(
        f"Z-Image Turbo is distilled for CFG {ZIMAGE_PROFILE_V1.cfg_scale:g}, {ZIMAGE_PROFILE_V1.steps} steps, "
        f"{ZIMAGE_PROFILE_V1.sampler}, {ZIMAGE_PROFILE_V1.scheduler}; higher CFG adds artifacts and a negative prompt "
        "is ignored, so it is not sent."
    ),
    sources=(
        "Hugging Face model card Tongyi-MAI/Z-Image-Turbo (https://huggingface.co/Tongyi-MAI/Z-Image-Turbo)",
        "Civitai Z-Image recipe",
        "WaveSpeed CFG guide for Z-Image Turbo",
    ),
)


def turbo_lock_for(model_name: str | None) -> SamplingLock | None:
    """The sampling lock of the checkpoint ``model_name``, or ``None`` for every other model."""

    return ZIMAGE_TURBO_LOCK if ZIMAGE_TURBO_LOCK.matches(model_name) else None


#: The ADetailer strength a re-work of a Z-Image Turbo picture starts from (owner: 0.2 on 2026-11-30, 0.5 on
#: 2026-12-05). The ADetailer stage card holds values for SDXL-class models (face 0.4, hands 0.35), which redraw far
#: too much on this 9-step flow model. A default only: a value the source recorded or a request names wins, and a
#: stored job keeps the strength it was compiled with, so nothing is versioned.
ZIMAGE_REWORK_ADETAILER_DENOISE = 0.5


def zimage_rework_adetailer_defaults(model_name: str | None) -> dict[str, Any]:
    """The re-work settings that replace the ADetailer card's for a Z-Image Turbo picture; ``{}`` for other models.

    A default only: values the source picture recorded under these names, and the ones a request names, go over it.
    """

    if turbo_lock_for(model_name) is None:
        return {}
    value = ZIMAGE_REWORK_ADETAILER_DENOISE
    return {
        "adetailer": {"adetailer_denoise": value, "adetailer_hands_denoise": value},
        "adetailer_denoising_strength": value,
    }


def turbo_lock_selected(config: Mapping[str, Any]) -> SamplingLock | None:
    """The sampling lock of the checkpoint a configuration selects, if any (the keys :func:`zimage_selected` reads)."""

    for section in _sections(config):
        for key in ("model", "model_name", "base_model", "sd_model_checkpoint"):
            lock = turbo_lock_for(str(section.get(key) or ""))
            if lock is not None:
                return lock
    return None


def override_locked_values(config: dict[str, Any], lock: SamplingLock) -> dict[str, Any]:
    """Replace the locked values a compiling configuration carries (in place), before any validator reads it.

    Only keys that are present are rewritten (``sampler`` is the historical alias of ``sampler_name``); a negative prompt,
    the global negative included, is cleared. Record-level application and its evidence belong to
    ``src/pipeline/sampling_lock.py``.
    """

    fixed = {
        **lock.values,
        "sampler": lock.sampler,
        "negative_prompt": "",
        "global_negative_prompt": "",
    }
    for section in (config, config.get("txt2img")):
        if not isinstance(section, dict):
            continue
        for key, value in fixed.items():
            if section.get(key) is not None:
                section[key] = value
    pipeline = config.get("pipeline")
    if isinstance(pipeline, dict) and pipeline.get("apply_global_negative_txt2img"):
        config["pipeline"] = {**pipeline, "apply_global_negative_txt2img": False}
    return config


#: The one fixed CLIP-skip value of v1; used by both the validator and the shared-baseline projection.
FIXED_CLIP_SKIP = 1

# Pinned Forge defaults reconciled in PR-154B; observe, never change server options.
SAMPLING_OPTIONS = MappingProxyType(
    {
        "beta_dist_alpha": 0.6,
        "beta_dist_beta": 0.6,
        "sigma_min": 0.0,
        "sigma_max": 0.0,
        "rho": 0.0,
        "s_churn": 0.0,
        "s_tmin": 0.0,
        "s_tmax": 0.0,
        "s_noise": 1.0,
        "skip_early_cond": 0.0,
        "s_min_uncond": 0.0,
        "s_min_uncond_all": False,
        "always_discard_next_to_last_sigma": False,
        "sgm_noise_multiplier": False,
        "eta_noise_seed_delta": 0,
        "randn_source": "CPU",
        "use_dynamic_shifting": False,
        "face_restoration": False,
        "tiling": False,
        "forge_unet_storage_dtype": "Automatic",
    }
)


def is_zimage_transformer_name(name: str | None) -> bool:
    return zimage_profile_for_model(name) is not None


def _is_transformer_of(profile: ZImageProfile, name: str | None) -> bool:
    return bool(name) and _model_key(str(name)) == _model_key(profile.transformer.filename)


#: The one tag spelling Forge applies; any other ``<...>`` token stays in the text and is refused with it.
_LORA_TAG = re.compile(r"<lora:([^<>:]+):([0-9]*\.?[0-9]+)>")


def split_zimage_loras(prompt: str) -> tuple[tuple[LoraTag, ...], str]:
    """The ``<lora:name:strength>`` tags of a prompt, and the text without them."""

    text = str(prompt or "")
    tags = tuple(LoraTag(match[1], float(match[2])) for match in _LORA_TAG.finditer(text))
    return tags, _LORA_TAG.sub(" ", text)


def zimage_lora_problems(profile: ZImageProfile, tags: Any) -> list[str]:
    """Why ``profile`` refuses these LoRA tags (empty when it admits them). Nothing is dropped or clamped."""

    problems: list[str] = []
    if len(tags) > profile.max_loras:
        problems.append(
            f"{len(tags)} LoRAs are requested but this profile admits at most {profile.max_loras}"
        )
    names = [tag.name for tag in tags]
    for name in sorted(
        {name for name in names if names.count(name) > 1}
    ):  # a repeat would stack past the bound
        problems.append(f"LoRA '{name}' is requested more than once")
    pinned = [asset.logical_name for asset in profile.loras]
    low, high = profile.lora_strength_range
    for tag in tags:
        spelled = next((name for name in pinned if name.lower() == tag.name.lower()), tag.name)
        if profile.admits_named_loras and spelled != tag.name:
            problems.append(f"LoRA '{tag.name}' must be written exactly as '{spelled}'")
        if tag.name not in pinned and not profile.admits_named_loras:
            problems.append(
                f"LoRA '{tag.name}' is not pinned for this profile (pinned: {', '.join(pinned) or 'none'})"
            )
        if not low <= tag.weight <= high:
            problems.append(
                f"LoRA '{tag.name}' strength {tag.weight:g} is outside {low:g} to {high:g}"
            )
    total = round(sum(tag.weight for tag in tags), 6)  # 0.8 + 0.6 is 1.4, not 1.4000000000000001
    if len(tags) > 1 and total > profile.lora_combined_strength_max:
        problems.append(
            f"LoRA strengths add up to {total:g}, over the combined limit of {profile.lora_combined_strength_max:g}"
        )
    return problems


def zimage_lora_decisions(
    profile: ZImageProfile, tags: Any, resolver: LoraResolver | None
) -> tuple[KleinLoraDecision, ...]:
    """Pinned files by the profile's own pin (their served bytes are verified at dispatch), the rest by metadata."""

    pins = {asset.logical_name: asset for asset in profile.loras}
    source = f"{profile.profile_id}:v{profile.version}"
    resolve = resolver_for_rule(resolver, ZIMAGE_TURBO_RULE)
    decisions = []
    for tag in tags:
        pin = pins.get(tag.name)
        if pin is not None:
            decisions.append(
                KleinLoraDecision(
                    tag.name,
                    KleinLoraStatus.COMPATIBLE,
                    "pinned by the Z-Image profile",
                    source,
                    pin.filename,
                    pin.sha256,
                )
            )
        elif profile.admits_named_loras and resolve is not None:
            decisions.append(resolve(tag.name))
        else:
            decisions.append(
                unavailable_decision(tag.name, "no LoRA compatibility resolver is available")
            )
    return tuple(decisions)


def _sections(config: Mapping[str, Any]) -> tuple[Mapping[str, Any], ...]:
    stage = config.get("txt2img")
    return (config, stage) if isinstance(stage, Mapping) else (config,)


def zimage_selected_profile(config: Mapping[str, Any]) -> ZImageProfile | None:
    """The profile of the exact transformer a configuration selects, if any (the first one it names)."""

    for section in _sections(config):
        for key in ("model", "model_name", "base_model", "sd_model_checkpoint"):
            profile = zimage_profile_for_model(str(section.get(key) or ""))
            if profile is not None:
                return profile
    return None


def zimage_selected(config: Mapping[str, Any]) -> bool:
    return zimage_selected_profile(config) is not None


def _sides(profile: ZImageProfile, width: Any, height: Any) -> tuple[Any, Any]:
    """The two sides, a missing one counting as the default size's."""

    default_width, default_height = profile.geometries[0]
    return default_width if width is None else width, default_height if height is None else height


def zimage_size_allowed(profile: ZImageProfile, width: Any, height: Any) -> bool:
    """Whether ``profile`` admits this size; a missing side fits."""

    if profile.size_range is None:
        return any(width in (None, w) and height in (None, h) for w, h in profile.geometries)
    sides = _sides(profile, width, height)
    if not all(
        isinstance(side, (int, float)) and math.isfinite(side) and side == int(side)
        for side in sides
    ):
        return False
    return profile.size_range.allows(int(sides[0]), int(sides[1]))


def _size_problems(profile: ZImageProfile, width: Any, height: Any) -> list[str]:
    if zimage_size_allowed(profile, width, height):
        return []
    if profile.size_range is not None:
        asked = "x".join(str(side) for side in _sides(profile, width, height))
        return [f"size {asked} is not supported ({profile.size_range.describe()})"]
    return [
        f"{key} {value!r} conflicts with fixed {side!r}"
        for key, value, side in zip(
            ("width", "height"), (width, height), profile.geometries[0], strict=True
        )
        if value is not None and value != side
    ]


def _shape_gap(size: tuple[int, int], shape: float) -> float:
    """How far a size's aspect ratio is from ``shape``; logarithmic, so portrait and landscape count alike."""

    return round(abs(math.log(size[0] / size[1]) - shape), 9)


def _nearest_in_range(rule: ZImageSizeRange, width: float, height: float) -> tuple[int, int] | None:
    """The admitted size closest in aspect ratio to ``width`` x ``height``, then closest to its pixel count."""

    shape = math.log(width / height)
    pixels = min(max(width * height, rule.min_pixels), rule.max_pixels)
    options = []
    for ideal in (math.sqrt(pixels * width / height), math.sqrt(pixels * height / width)):
        steps = ideal / rule.stride
        options.append(
            sorted(
                {max(1, math.floor(steps)) * rule.stride, max(1, math.ceil(steps)) * rule.stride}
            )
        )
    admitted = [(w, h) for w in options[0] for h in options[1] if rule.allows(w, h)]
    return min(
        admitted,
        key=lambda size: (_shape_gap(size, shape), abs(size[0] * size[1] - pixels)),
        default=None,
    )


def zimage_size_swap(profile: ZImageProfile, width: Any, height: Any) -> tuple[int, int] | None:
    """The size ``profile`` swaps this one for: the nearest it admits by aspect ratio.

    Of a version's list (v1 to v3) ties go to 1024x1024; in a range, to the closest pixel count, and a shape no admitted
    size comes near gets the default. ``None`` when there is nothing to swap: the size is admitted, or a given side is
    not a positive number (which the validator refuses).
    """

    if zimage_size_allowed(profile, width, height):
        return None
    try:
        sides = [float(side) for side in _sides(profile, width, height)]
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(side) and side > 0 for side in sides):
        return None
    if profile.size_range is not None:
        return _nearest_in_range(profile.size_range, *sides) or profile.geometries[0]
    shape = math.log(sides[0] / sides[1])
    return min(profile.geometries, key=lambda size: (_shape_gap(size, shape), size != (1024, 1024)))


def _judging_profile(config: Mapping[str, Any]) -> ZImageProfile | None:
    """The version a configuration is judged by: the published one it already names for its file, else the latest."""

    selected = zimage_selected_profile(config)
    if selected is None:
        return None
    backend_options = config.get("backend_options")
    image = backend_options.get("image") if isinstance(backend_options, Mapping) else None
    frozen = zimage_profile_for_reference(
        image.get("model_profile") if isinstance(image, Mapping) else None
    )
    return frozen if frozen and frozen.transformer == selected.transformer else selected


def validate_zimage_config(
    config: Mapping[str, Any],
    *,
    prompt: str = "",
    negative: str = "",
    adetailer: bool = False,
    profile: ZImageProfile | None = None,
    img2img: bool = False,
    upscale: bool = False,
) -> None:
    """Reject every represented conflict before projection/adaptation; missing values get the profile's defaults.

    ``adetailer`` admits the ADetailer stage after txt2img (its own settings: ``validate_zimage_adetailer``).
    ``img2img`` admits the img2img stage of a re-work of one existing picture (its own settings:
    ``zimage_img2img_problems``). ``upscale`` admits the final non-diffusion upscale stage, and only for a profile with
    the ``upscale`` mode (its own settings: ``zimage_upscale_problems``). ``profile`` names the one transformer the
    configuration may name; without it, that is the one it selects itself,
    so a configuration naming both exact files is refused either way.
    """
    p = profile or zimage_selected_profile(config) or ZIMAGE_PROFILE_V1
    allowed_stage = {"adetailer_enabled", "adetailer"} if adetailer else set()
    chains = (
        {("txt2img",), ("txt2img", "adetailer"), ("adetailer",)} if adetailer else {("txt2img",)}
    )
    if img2img:
        allowed_stage |= {"img2img_enabled", "img2img"}
        chains |= REWORK_IMG2IMG_CHAINS
    upscaling = upscale and "upscale" in p.modes
    if upscaling:
        allowed_stage |= {"upscale_enabled", "upscale"}
        chains |= {(*chain, "upscale") for chain in chains} | {("upscale",)}
    problems: list[str] = []
    fixed = {
        "sampler": p.sampler,
        "sampler_name": p.sampler,
        "scheduler": p.scheduler,
        "steps": p.steps,
        "cfg_scale": p.cfg_scale,
        "shift": p.distilled_cfg_scale,
        "distilled_cfg_scale": p.distilled_cfg_scale,
        "batch_size": 1,
        "n_iter": 1,
        "images_per_prompt": 1,
        "loop_count": 1,
        "subseed_strength": 0,
        "clip_skip": FIXED_CLIP_SKIP,
        "apply_global_positive_txt2img": False,
        "apply_global_negative_txt2img": False,
    }
    for section in (*_sections(config), config.get("pipeline") or {}):
        if not isinstance(section, Mapping):
            continue
        for key, expected in fixed.items():
            value = section.get(key)
            if value is not None and value != expected:
                problems.append(f"{key} {value!r} conflicts with fixed {expected!r}")
        problems.extend(_size_problems(p, section.get("width"), section.get("height")))
        for key in ("model", "model_name", "base_model", "sd_model_checkpoint"):
            if section.get(key) and not _is_transformer_of(p, str(section[key])):
                problems.append(f"conflicting checkpoint {section[key]}")
        if section.get("sd_model") and not _is_transformer_of(p, str(section["sd_model"])):
            problems.append("conflicting effective checkpoint")
        for key in ("seed_resize_from_h", "seed_resize_from_w"):
            if section.get(key) not in (None, -1, 0):
                problems.append(f"{key} is unsupported")
        seed = section.get("seed")
        if seed is not None and (type(seed) is not int or not -1 <= seed <= 4_294_967_295):
            problems.append("seed must be an integer from -1 through 4294967295")
        for key in ("vae", "sd_vae", "vae_name"):
            value = str(section.get(key) or "").strip()
            if value.lower() not in {
                "",
                "none",
                "automatic",
                "no vae (model default)",
            } and _model_key(value) != _model_key(p.vae.filename):
                problems.append(f"conflicting VAE {value}")
        for key in ("negative_prompt", "global_positive_prompt", "global_negative_prompt"):
            if str(section.get(key) or "").strip():
                problems.append(f"{key} is unsupported")
        for key in ("additional_modules", "forge_additional_modules"):
            modules = section.get(key)
            if modules is not None and (
                not isinstance(modules, (list, tuple))
                or sorted(_model_key(str(x)) for x in modules)
                != sorted(_model_key(a.filename) for a in p.modules)
            ):
                problems.append("conflicting additional modules")
        for key in (
            "enable_hr",
            "use_refiner",
            "refiner_enabled",
            "adetailer_enabled",
            "upscale_enabled",
            "img2img_enabled",
            "restore_faces",
            "tiling",
            "styles",
            "alwayson_scripts",
            "lora_strengths",
            "positive_embeddings",
            "negative_embeddings",
            "adaptive_refinement",
        ):
            if section.get(key) and key not in allowed_stage:
                problems.append(f"{key} is unsupported{_REFUSAL_REASONS.get(key, '')}")
        if (
            section.get("hypernetworks")
            or section.get("override_settings")
            or section.get("aesthetic_enabled")
        ):
            problems.append("hypernetwork/override/aesthetic modifiers are unsupported")
        if section.get("stages") and tuple(section["stages"]) not in chains:
            problems.append("only txt2img, optionally followed by ADetailer, is supported")
        for key in (
            "prompt_optimizer",
            "hires_fix",
            "refiner",
            "adetailer",
            "upscale",
            "img2img",
            "aesthetic",
            "style_lora",
            "animatediff",
            "video_workflow",
        ):
            value = section.get(key)
            if isinstance(value, Mapping) and value.get("enabled") and key not in allowed_stage:
                problems.append(f"{key} is unsupported{_REFUSAL_REASONS.get(key, '')}")
        for key, value in section.items():
            if "controlnet" in str(key).lower() and value:
                problems.append("ControlNet is unsupported")
        if str(section.get("hypernetwork") or "none").lower() not in {"", "none"}:
            problems.append("hypernetwork is unsupported")
    if upscaling:
        block = config.get("upscale")
        pipeline_flags = config.get("pipeline")
        enabled = bool(config.get("upscale_enabled")) or (
            isinstance(pipeline_flags, Mapping) and bool(pipeline_flags.get("upscale_enabled"))
        )
        if isinstance(block, Mapping) and (enabled or block.get("enabled")):
            problems.extend(zimage_upscale_problems(block))
    if negative.strip():
        problems.append("negative prompt is unsupported")
    text = prompt or str(config.get("prompt") or _sections(config)[-1].get("prompt") or "")
    if text:
        if (
            p.max_loras
        ):  # v3: the pinned LoRA tag is judged on its own; the rest of the prompt as before
            tags, text = split_zimage_loras(text)
            problems.extend(zimage_lora_problems(p, tags))
        if (
            not text.strip()
            or len(text) > 10_000
            or re.search(r"<|>|\([^)]*:\s*[\d.]+\)|\[|\]|embedding:", text, re.I)
        ):
            problems.append(
                "use a natural-language positive prompt without weighted syntax or adapter/embedding tokens"
            )
    if problems:
        raise ZImageProfileError(
            f"{p.display_name} cannot run this work: " + "; ".join(dict.fromkeys(problems))
        )


#: Why a stage switch is refused, appended to "<key> is unsupported" so the operator knows what is and is not admitted.
_REFUSAL_REASONS = {
    "enable_hr": (
        " (hires fix re-samples the picture with the Z-Image checkpoint, which is not admitted; "
        "the plain upscaler-model upscale is, from FP8 v6 and full precision v4)"
    ),
    "hires_fix": (
        " (hires fix re-samples the picture with the Z-Image checkpoint, which is not admitted; "
        "the plain upscaler-model upscale is, from FP8 v6 and full precision v4)"
    ),
    "upscale": " (the upscaler-model upscale is admitted from FP8 v6 and full precision v4)",
    "upscale_enabled": " (the upscaler-model upscale is admitted from FP8 v6 and full precision v4)",
}


def zimage_upscale_problems(stage: Mapping[str, Any]) -> list[str]:
    """Why a Z-Image upscale stage cannot run (empty when it can).

    Only Forge's extras upscale is admitted: an upscaler model applied to the picture's pixels, which never runs the
    Z-Image checkpoint, so it needs no sampling lock. The upscale stage's ``img2img`` mode (a diffusion pass over the
    enlarged picture) and a Latent upscaler (the hires-fix family; they need the checkpoint) re-sample and are refused.
    ``stage`` may carry its settings flat or under ``extra``.
    """

    settings: dict[str, Any] = dict(stage)
    extra = settings.pop("extra", None)
    if isinstance(extra, Mapping):
        settings.update(extra)
    problems: list[str] = []
    mode = str(settings.get("upscale_mode") or "single").strip().lower()
    if mode != "single":
        problems.append(
            f"upscale mode {settings.get('upscale_mode')!r} re-samples the picture with the Z-Image checkpoint "
            "(diffusion upscale), which is not admitted; use the single mode (an upscaler model only)"
        )
    upscaler = str(settings.get("upscaler") or "").strip()
    if upscaler.lower().startswith("latent"):
        problems.append(
            f"upscaler {upscaler!r} is a latent (hires fix) upscaler that needs the checkpoint; "
            "choose an upscaler model such as R-ESRGAN 4x+"
        )
    return problems


def validate_zimage_upscale(stage: Mapping[str, Any], profile: ZImageProfile | None = None) -> None:
    """Refuse a Z-Image upscale stage the version cannot run: the version's mode, then the stage's own settings."""

    p = profile or ZIMAGE_PROFILE_V6
    problems = zimage_upscale_problems(stage)
    if "upscale" not in p.modes:
        problems.append(
            f"{p.display_name} has no upscale mode (FP8 v6 and full precision v4 admit it)"
        )
    if problems:
        raise ZImageProfileError(
            f"{p.display_name} cannot run this upscale stage: " + "; ".join(dict.fromkeys(problems))
        )


#: Keys that make an img2img request a masked edit or an outpaint (Review's mask and canvas editors).
_MASK_KEYS = ("mask_image_path", "mask_path", "mask", "image_edit_inputs")


def zimage_img2img_problems(
    stage: Mapping[str, Any], denoise: Any = None, profile: ZImageProfile | None = None
) -> list[str]:
    """Why a Z-Image img2img stage cannot run (empty when it can). The sampling values are the lock's, judged elsewhere.

    Denoise is the operator's: Forge takes 0 to 1 and the lock (``ZIMAGE_TURBO_LOCK``) does not fix it. Nothing in the
    repository or on the model card gives a narrower range, so none is enforced here; the Preview warning says it is
    untested (``docs/Subsystems/Image/MODEL_PROFILES.md`` section 2.2g). A mask or canvas extension (masked inpaint,
    outpaint) is the ``masked_edit`` mode of FP8 v7 and full precision v6 (LIMITS-IMAGE, Z3); ``profile`` is the
    version judging it, the latest when not given.
    """

    problems: list[str] = []
    value = denoise if denoise is not None else stage.get("denoising_strength")
    if value is not None and (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not 0.0 < float(value) <= 1.0
    ):
        problems.append(f"img2img denoise {value!r} must be above 0 and at most 1")
    if (
        zimage_stage_is_masked(stage)
        and profile is not None
        and MASKED_EDIT_MODE not in profile.modes
    ):
        problems.append(
            f"{profile.display_name} v{profile.version} has no masked edit mode (FP8 v7 and full precision v6 admit "
            "it; queue new work instead of replaying this job)"
        )
    return problems


def zimage_stage_is_masked(stage: Mapping[str, Any]) -> bool:
    """Whether an img2img stage carries a mask or a canvas extension (Review's mask and outpaint editors)."""

    return any(stage.get(key) for key in _MASK_KEYS)


def validate_zimage_img2img(
    stage: Mapping[str, Any], denoise: Any = None, profile: ZImageProfile | None = None
) -> None:
    """Refuse a Z-Image img2img stage the version cannot run: the locked recipe, the size rule, a plain request."""

    p = profile or ZIMAGE_PROFILE_V7
    problems = zimage_img2img_problems(stage, denoise, p)
    if "img2img" not in p.modes:
        problems.append(
            f"{p.display_name} has no img2img mode (FP8 v5 and full precision v3 admit it)"
        )
    if problems:
        raise ZImageProfileError(
            f"{p.display_name} cannot run this img2img stage: " + "; ".join(dict.fromkeys(problems))
        )
    validate_zimage_config(stage, profile=p, img2img=True)


def _rework_size(sections: list[dict[str, Any]]) -> tuple[Any, Any] | None:
    for section in sections:
        if section.get("width") is not None or section.get("height") is not None:
            return section.get("width"), section.get("height")
    return None


def normalize_zimage_rework(
    config: dict[str, Any], model: str | None, changes: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Swap the values a re-work picture's recorded settings carry for another model with the profile's own (in place).

    LIM-IMAGE item 3: an img2img re-work inherits its source picture's size, CLIP skip, VAE and any variation seed
    (``inherit_recorded_img2img``). A Z-Image profile owns CLIP skip and the VAE, cannot apply a variation seed and
    admits sizes in multiples of 16 within a pixel range, so each is swapped (size: for the nearest admitted one by
    aspect ratio) and recorded, not refused. Other models, and a configuration with no img2img block, are untouched.
    ``changes`` receives one ``{"setting", "from", "to"}`` record per distinct change.
    """

    profile = zimage_profile_for_model(model)
    if profile is None or "img2img" not in profile.modes:
        return config
    block = config.get("img2img")
    sections = [section for section in (block, config) if isinstance(section, dict)]

    def note(record: dict[str, Any]) -> None:
        if changes is not None and record not in changes:
            changes.append(record)

    # A masked edit's size is the frozen source's: the mask must match it, so it is judged, never swapped.
    masked = isinstance(block, dict) and zimage_stage_is_masked(block)
    asked = None if masked else _rework_size(sections)
    swap = zimage_size_swap(profile, *asked) if asked is not None else None
    if asked is not None and swap is not None:
        note(
            {
                "setting": "size",
                "from": "x".join(str(side) for side in _sides(profile, *asked)),
                "to": f"{swap[0]}x{swap[1]}",
            }
        )
        for section in sections:
            if "width" in section or "height" in section or section is block:
                section["width"], section["height"] = swap
    for section in sections:
        value = section.get("clip_skip")
        if value is not None and value != FIXED_CLIP_SKIP:
            note({"setting": "clip_skip", "from": value, "to": FIXED_CLIP_SKIP})
            section["clip_skip"] = FIXED_CLIP_SKIP
        for key in _BASELINE_VAE_KEYS:
            name = str(section.get(key) or "").strip()
            if name.lower() not in {
                "",
                "none",
                "automatic",
                "no vae (model default)",
            } and _model_key(name) != _model_key(profile.vae.filename):
                note({"setting": key, "from": "set", "to": ""})
                section[key] = ""
    reset_seed_variation(config, changes)
    if isinstance(block, dict):
        reset_seed_variation(block, changes)
    reset_zimage_inapplicable(config, changes)
    _lock_flat_sampling(config, block, model, note)
    return config


def _lock_flat_sampling(
    config: dict[str, Any],
    block: Any,
    model: str | None,
    note: Callable[[dict[str, Any]], None],
) -> None:
    """Give a re-work's top-level sampling keys the locked recipe: the desktop's fallback always writes its own there.

    The compile's lock covers the img2img block and the ``img2img_*`` keys; these were left and refused at dispatch. A
    change is noted only where the img2img block states no value, so that the top-level one is what the stage would use.
    """

    lock = turbo_lock_for(model)
    if lock is None:
        return
    for key, locked in (*lock.values.items(), ("sampler", lock.sampler)):
        value = config.get(key)
        if value is None or str(value).casefold() == str(locked).casefold():
            continue
        if not (isinstance(block, dict) and block.get(key) is not None):
            note({"setting": key, "from": value, "to": locked})
        config[key] = locked


def zimage_rework_notice_lines(changes: list[dict[str, Any]]) -> list[str]:
    """One plain Preview line per change :func:`normalize_zimage_rework` made."""

    lines = []
    for change in changes:
        if change["setting"] == "size":
            lines.append(
                f"Size {change['from']} is not one Z-Image admits (multiples of 16), so {change['to']} is used."
            )
        elif change["setting"] == "clip_skip":
            lines.append(f"CLIP skip {change['from']} is set to {change['to']}: Z-Image fixes it.")
        elif change["setting"] in ("sampler_name", "sampler", "scheduler", "steps", "cfg_scale"):
            lines.append(f"{change['setting']} is set to {change['to']}: Z-Image Turbo fixes it.")
        elif change["setting"] in _INAPPLICABLE_SETTINGS:
            lines.append(
                f"{change['setting']} is set to {change['to']}: Z-Image Turbo has no use for it."
            )
        elif change["to"] == "":
            lines.append(f"{change['setting']} is cleared: the Z-Image profile pins its own VAE.")
        else:
            lines.append(
                f"{change['setting']} {change['from']} is switched off: Z-Image has no variation seed."
            )
    return lines


def validate_zimage_adetailer(
    stage: Mapping[str, Any], profile: ZImageProfile = ZIMAGE_PROFILE_V2
) -> None:
    """The ADetailer stage: this checkpoint, the locked recipe, no adapter tokens and no ControlNet.

    Denoise, detection, mask and prompt wording are the owner's.
    """
    p = profile
    problems: list[str] = []
    selection = stage.get("adetailer_checkpoint_selection")
    chosen = selection.get("checkpoint") if isinstance(selection, Mapping) else None
    for name in (
        chosen,
        stage.get("model"),
        stage.get("adetailer_checkpoint_model"),
        stage.get("sd_model_checkpoint"),
    ):
        if str(name or "").strip() not in {
            "",
            "None",
            "Inherit Base Generation",
        } and not _is_transformer_of(p, str(name)):
            problems.append(f"ADetailer must use the job's checkpoint, not {name}")
    fixed = {
        "sampler_name": p.sampler,
        "scheduler": p.scheduler,
        "steps": p.steps,
        "cfg_scale": p.cfg_scale,
    }
    for prefix in ("adetailer", "adetailer_hands"):
        fixed.update(
            {
                f"{prefix}_sampler": p.sampler,
                f"{prefix}_scheduler": p.scheduler,
                f"{prefix}_steps": p.steps,
                f"{prefix}_cfg": p.cfg_scale,
            }
        )
    for key, expected in fixed.items():
        value = stage.get(key)
        if value is not None and value != expected:
            problems.append(f"{key} {value!r} conflicts with fixed {expected!r}")
    for key, value in stage.items():
        if "controlnet" in str(key).lower() and str(value or "").strip().lower() not in {
            "",
            "none",
            "false",
        }:
            if str(key).lower().endswith("model"):
                problems.append("ControlNet is unsupported")
        if "prompt" in str(key).lower() and re.search(
            r"<(lora|lyco|hypernet):|embedding:", str(value or ""), re.I
        ):
            problems.append("ADetailer prompts cannot carry adapter or embedding tokens")
    if problems:
        raise ZImageProfileError(
            f"{p.display_name} cannot run this ADetailer stage: "
            + "; ".join(dict.fromkeys(problems))
        )


def apply_zimage_compile_policy(config: dict[str, Any]) -> dict[str, Any]:
    p = zimage_selected_profile(config)
    if p is None:
        return config
    # A configuration that already names a published version of this file is judged by that version.
    validate_zimage_config(config, adetailer=True, upscale=True, profile=_judging_profile(config))
    from src.image_backends.image_backend_types import (
        normalize_image_backend_options,
        resolve_image_backend_id,
    )

    options = normalize_image_backend_options(
        config.get("backend_options"), model_name=p.transformer.filename
    )
    from src.image_backends.exact_model_profile import resolve_model_profile

    require_zimage_options(p, resolve_image_backend_id(options), resolve_model_profile(options))
    config["backend_options"] = options
    stage = config.setdefault("txt2img", {})
    defaults = {
        "model": p.transformer.filename,
        "sampler": p.sampler,
        "sampler_name": p.sampler,
        "scheduler": p.scheduler,
        "steps": p.steps,
        "cfg_scale": p.cfg_scale,
        "width": p.geometries[0][0],
        "height": p.geometries[0][1],
        "distilled_cfg_scale": p.distilled_cfg_scale,
        "negative_prompt": "",
        "prompt_optimizer": {"enabled": False},
        "clip_skip": FIXED_CLIP_SKIP,
    }
    for target in (config, stage):
        for key, value in defaults.items():
            if target.get(key) is None:
                target[key] = value
    config.setdefault("prompt_optimizer", {"enabled": False})
    config["global_prompt_policy_source"] = "frozen_njr"
    config.setdefault("global_positive_prompt", "")
    config.setdefault("global_negative_prompt", "")
    pipeline = dict(config.get("pipeline") or {})
    pipeline.update(apply_global_positive_txt2img=False, apply_global_negative_txt2img=False)
    config["pipeline"] = pipeline
    return config


def require_zimage_options(selected: ZImageProfile, backend_id: str, frozen: Any) -> None:
    """Fresh work stays on Forge, and its frozen profile reference is the selected transformer's own."""

    if backend_id != selected.backend_id or not isinstance(frozen, ZImageProfile):
        raise ZImageProfileError("Z-Image requires Forge and its exact profile; no backend switch")
    if frozen.transformer != selected.transformer:
        raise ZImageProfileError(
            f"{selected.transformer.filename} cannot run under the frozen {frozen.profile_id} profile; "
            "rebuild the job for the selected checkpoint"
        )


_BASELINE_VAE_KEYS = ("vae", "sd_vae", "vae_name")
_BASELINE_PROMPT_CHANNEL_KEYS = (
    "prompt",
    "negative_prompt",
    "global_positive_prompt",
    "global_negative_prompt",
)
#: Settings another model's preset or pack carries that a Z-Image Turbo run cannot apply (LIMITS-IMAGE, Z3): the
#: second sampling passes (hires fix, refiner) and Forge's face restore, tiling and style presets.
_INAPPLICABLE_FLAGS = ("enable_hr", "use_refiner", "refiner_enabled", "restore_faces", "tiling")
_INAPPLICABLE_SECTIONS = ("hires_fix", "refiner")
_MODEL_UPSCALER = "R-ESRGAN 4x+"
_INAPPLICABLE_SETTINGS = (
    *_INAPPLICABLE_FLAGS,
    *_INAPPLICABLE_SECTIONS,
    "styles",
    "upscale_mode",
    "upscaler",
)


def reset_zimage_inapplicable(
    config: dict[str, Any], changes: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Switch off the settings a *fresh* run carries that Z-Image cannot apply (in place; house rule N1).

    Hires fix, refiner, restore faces, tiling and styles are switched off; a diffusion upscale becomes the
    upscaler-model upscale and a latent upscaler an upscaler model, because both would re-sample with the checkpoint.
    ``changes`` receives one ``{"setting", "from", "to"}`` record per distinct change, which Preview shows. Frozen jobs
    never pass here, so their validator still refuses the value.
    """

    def note(setting: str, before: Any, after: Any) -> None:
        record = {"setting": setting, "from": before, "to": after}
        if changes is not None and record not in changes:
            changes.append(record)

    for section in (config, config.get("txt2img"), config.get("img2img"), config.get("pipeline")):
        if not isinstance(section, dict):
            continue
        for key in _INAPPLICABLE_FLAGS:
            if section.get(key):
                note(key, "on", "off")
                section[key] = False
        for key in _INAPPLICABLE_SECTIONS:
            value = section.get(key)
            if isinstance(value, Mapping) and value.get("enabled"):
                note(key, "on", "off")
                section[key] = {**value, "enabled": False}
        if section.get("styles"):
            note("styles", "set", "off")
            section["styles"] = []
    upscale = config.get("upscale")
    if isinstance(upscale, dict):
        mode = str(upscale.get("upscale_mode") or "single").strip()
        if mode.lower() != "single":
            note("upscale_mode", mode, "single")
            upscale["upscale_mode"] = "single"
        upscaler = str(upscale.get("upscaler") or "").strip()
        if upscaler.lower().startswith("latent"):
            note("upscaler", upscaler, _MODEL_UPSCALER)
            upscale["upscaler"] = _MODEL_UPSCALER
    return config


#: Seed variation does not apply to this profile: each setting's "off" value, and what ``validate_zimage_config``
#: already accepts as off (``subseed`` is not judged, but a leftover value would be frozen into the job).
_SEED_VARIATION_OFF: tuple[tuple[str, float, tuple[Any, ...]], ...] = (
    ("subseed", -1, (None, -1)),
    ("subseed_strength", 0.0, (None, 0)),
    ("seed_resize_from_h", -1, (None, -1, 0)),
    ("seed_resize_from_w", -1, (None, -1, 0)),
)


def drop_seed_variation(
    config: dict[str, Any], changes: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Switch off the seed-variation settings an *ordinary* run carries for another model (in place).

    Subseed, subseed strength and seed resize are working values the operator leaves set between models. They are not
    part of :func:`project_shared_baseline` because a controlled comparison shares one seed request between its arms, so
    there a conflict still refuses. ``changes`` receives one ``{"setting", "from", "to"}`` record per distinct change.
    """
    if not zimage_selected(config):
        return config
    return reset_seed_variation(config, changes)


def has_seed_variation(config: Mapping[str, Any]) -> bool:
    """Whether a configuration carries any seed-variation setting that is not "off" (read-only)."""

    for section in (config, config.get("txt2img"), config.get("pipeline")):
        if isinstance(section, Mapping) and any(
            section.get(key) not in accepted for key, _off, accepted in _SEED_VARIATION_OFF
        ):
            return True
    return False


def reset_seed_variation(
    config: dict[str, Any], changes: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Switch off every seed-variation setting a configuration carries (in place), whatever model it selects.

    The shared step of :func:`drop_seed_variation` (Z-Image) and of the swap the other profiles that cannot apply a
    variation seed make (``model_policy.drop_unsupported_seed_variation``). ``changes`` receives one
    ``{"setting", "from", "to"}`` record per distinct change.
    """
    for section in (config, config.get("txt2img"), config.get("pipeline")):
        if not isinstance(section, dict):
            continue
        for key, off, accepted in _SEED_VARIATION_OFF:
            value = section.get(key)
            if value in accepted:
                continue
            record = {"setting": key, "from": value, "to": off}
            if changes is not None and record not in changes:
                changes.append(record)
            section[key] = off
    return config


def snap_zimage_size(
    config: dict[str, Any], changes: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Swap a size the profile does not admit for the admitted one nearest to it (in place).

    Owner rule (2026-11-30): a pack written for another model's sizes still runs, with a notice. Like
    :func:`drop_seed_variation` it is for ordinary runs only; a controlled comparison shares one size between its arms.
    ``changes`` receives one ``{"setting": "size", "from": "WxH", "to": "WxH"}`` record per distinct swap.
    """
    profile = _judging_profile(config)
    if profile is None:
        return config
    for section in (config.get("txt2img"), config, config.get("pipeline")):
        if not isinstance(section, dict):
            continue
        asked = section.get("width"), section.get("height")
        size = zimage_size_swap(profile, *asked)
        if size is None:
            continue
        before = "x".join(str(side) for side in _sides(profile, *asked))
        record = {"setting": "size", "from": before, "to": f"{size[0]}x{size[1]}"}
        if changes is not None and record["from"] != record["to"] and record not in changes:
            changes.append(record)
        section["width"], section["height"] = size
    return config


def project_shared_baseline(
    config: dict[str, Any], changes: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Replace the values a *shared comparison baseline* merely carries for another model with v1's own (in place).

    A Model Comparison arm is prepared independently from one shared baseline whose sampling, VAE, prompt optimizer and
    global prompt terms describe whichever model the baseline was authored for. For this exact profile those are not
    requirements the operator made: sampling/VAE are the immutable profile's, and the prompt channels are projected by the
    shared adaptation. Only those keys are replaced, and only where the baseline carries them. Geometry, counts
    (batch/sample), seed/subseed, stage flags and every optional feature are left exactly as requested, so
    ``validate_zimage_config`` still refuses a genuine conflict instead of the arm being forced to qualify.

    ``changes`` (optional) receives one content-free record per distinct setting that actually changed:
    ``{"setting", "from", "to"}`` for sampling/VAE/CLIP-skip values, and ``{"setting", "cleared": True}`` (never the
    text) for prompt channels, the prompt optimizer and global-term flags.
    """
    if not zimage_selected(config):
        return config
    p = ZIMAGE_PROFILE_V1
    fixed = {
        "sampler": p.sampler,
        "sampler_name": p.sampler,
        "scheduler": p.scheduler,
        "steps": p.steps,
        "cfg_scale": p.cfg_scale,
        "shift": p.distilled_cfg_scale,
        "distilled_cfg_scale": p.distilled_cfg_scale,
        "clip_skip": FIXED_CLIP_SKIP,
    }
    sections: list[dict[str, Any]] = [config]
    for name in ("txt2img", "pipeline"):
        section = config.get(name)
        if isinstance(section, dict):
            sections.append(section)
    seen: set[tuple[str, str]] = set()

    def note(record: dict[str, Any]) -> None:
        marker = (record["setting"], repr(record.get("from")))
        if changes is not None and marker not in seen:
            seen.add(marker)
            changes.append(record)

    for section in sections:
        for key, value in fixed.items():
            if key in section:
                if section[key] is not None and section[key] != value:
                    note({"setting": key, "from": section[key], "to": value})
                section[key] = value
        for key in _BASELINE_VAE_KEYS:
            if key in section:
                if str(section[key] or "").strip():
                    note({"setting": key, "from": "set", "to": ""})
                section[key] = ""
        for key in _BASELINE_PROMPT_CHANNEL_KEYS:
            if key in section:
                if key != "prompt" and str(section[key] or "").strip():
                    note({"setting": key, "cleared": True})
                section[key] = ""
        for key in ("apply_global_positive_txt2img", "apply_global_negative_txt2img"):
            if key in section:
                if section[key]:
                    note({"setting": key, "from": True, "to": False})
                section[key] = False
        if isinstance(section.get("prompt_optimizer"), dict) and section["prompt_optimizer"].get(
            "enabled"
        ):
            note({"setting": "prompt_optimizer", "from": True, "to": False})
            section["prompt_optimizer"] = {**section["prompt_optimizer"], "enabled": False}
    return config


def validate_zimage_njr(njr: Any, stage_names: list[str] | None = None) -> None:
    """Pure compiler/admission check; persisted/replayed work must already carry the profile's values."""
    from src.image_backends.image_backend_types import resolve_image_backend_id

    options = njr.backend_options
    reference = (options.get("image") or {}).get("model_profile")
    if not is_zimage_transformer_name(njr.base_model) and not (
        isinstance(reference, Mapping) and reference.get("id") in ZIMAGE_PROFILE_IDS
    ):
        return
    stages = (
        stage_names
        if stage_names is not None
        else [s.stage_type for s in njr.stage_chain if s.enabled]
    )
    profile = zimage_profile_for_reference(reference)
    if (
        profile is None
        or resolve_image_backend_id(options) != profile.backend_id
        or not zimage_chain_allowed(profile, stages)
    ):
        raise ZImageProfileError(
            "Z-Image requires its frozen Forge txt2img profile (ADetailer after txt2img needs v2, img2img on one existing "
            "picture needs FP8 v5 or full precision v3, the upscaler-model upscale as the last stage needs FP8 v6 or "
            "full precision v4; no other stage)"
        )
    detailed = "adetailer" in stages
    reworked = "img2img" in stages
    rework = zimage_needs_source_picture(
        stages
    )  # it keeps its picture's own size, which the record does not state
    validate_zimage_config(
        njr.config,
        prompt=njr.positive_prompt,
        negative=njr.negative_prompt,
        adetailer=detailed,
        profile=profile,
        img2img=reworked,
        upscale="upscale" in stages,
    )
    from src.image_backends.exact_model_profile import validate_profile_intent

    validate_profile_intent(
        profile,
        backend_id=resolve_image_backend_id(options),
        stage_names=stages,
        model_name=njr.base_model,
        sampler=njr.sampler_name,
        scheduler=njr.scheduler,
        steps=njr.steps,
        cfg_scale=njr.cfg_scale,
        width=None if rework else njr.width,
        height=None if rework else njr.height,
        negative_prompt=njr.negative_prompt,
    )
    sampling = zimage_chain_samples(stages)
    validate_zimage_config(
        {
            "model": njr.base_model,
            **(
                {
                    "sampler_name": njr.sampler_name,
                    "scheduler": njr.scheduler,
                    "steps": njr.steps,
                    "cfg_scale": njr.cfg_scale,
                }
                if sampling
                else {}
            ),
            "width": None if rework else njr.width,
            "height": None if rework else njr.height,
            "seed": njr.seed,
            "images_per_prompt": njr.images_per_prompt,
        },
        profile=profile,
    )
    refused_loras = njr.lora_tags and not profile.max_loras
    # A chain with no txt2img is a re-work of one existing picture; every other chain makes its own picture.
    wrong_inputs = len(njr.input_image_paths or ()) != (1 if rework else 0)
    if (
        (sampling and not str(njr.positive_prompt or "").strip())
        or wrong_inputs
        or refused_loras
        or njr.positive_embeddings
        or njr.negative_embeddings
    ):
        raise ZImageProfileError(
            "Z-Image requires a positive natural-language prompt, no LoRA/embeddings, and no input image "
            "(a re-work with no txt2img takes exactly one)"
        )
    rendered = {(tag.name, tag.weight) for tag in split_zimage_loras(njr.positive_prompt)[0]}
    for declared in njr.lora_tags or ():
        if (str(declared.name), float(declared.weight)) not in rendered:
            raise ZImageProfileError(
                f"LoRA '{declared.name}' ({float(declared.weight):g}) is declared by the job but is not in the prompt "
                "Forge would receive"
            )
    for stage in njr.stage_chain:
        if stage.enabled and stage.stage_type == "adetailer":
            validate_zimage_adetailer(dict(stage.extra or {}), profile)
        elif stage.enabled and stage.stage_type == "img2img":
            validate_zimage_img2img(dict(stage.extra or {}), stage.denoising_strength, profile)
            validate_zimage_config(
                {
                    k: getattr(stage, k, None)
                    for k in ("model", "sampler_name", "scheduler", "steps", "cfg_scale")
                },
                profile=profile,
            )
        elif stage.enabled and stage.stage_type == "upscale":
            # The extras upscale runs no sampler: its own step count, sampler and denoise are not the recipe's to judge.
            validate_zimage_upscale(dict(stage.extra or {}), profile)
        elif stage.enabled:
            validate_zimage_config(stage.extra or {}, profile=profile)
            validate_zimage_config(
                {
                    k: getattr(stage, k, None)
                    for k in ("model", "sampler_name", "scheduler", "steps", "cfg_scale")
                },
                profile=profile,
            )


def project_zimage_wire_payload(
    config: Mapping[str, Any], payload: dict[str, Any], *, prompt: str
) -> dict[str, Any]:
    """Profile-specific projection at the real executor boundary; ordinary payloads are untouched."""
    from src.image_backends.exact_model_profile import resolve_model_profile

    profile = resolve_model_profile(config.get("backend_options"))
    if not isinstance(profile, ZImageProfile):
        if is_zimage_transformer_name(str(payload.get("sd_model") or "")):
            raise ZImageProfileError("Z-Image cannot dispatch without its exact frozen profile")
        return payload
    # v2 on admits ADetailer after txt2img; the executor's config still carries that stage's switch here.
    validate_zimage_config(
        config,
        prompt=prompt,
        adetailer="adetailer" in profile.modes,
        upscale="upscale" in profile.modes,
        profile=profile,
    )
    validate_zimage_config(
        payload,
        prompt=str(payload.get("prompt") or ""),
        negative=str(payload.get("negative_prompt") or ""),
        profile=profile,
    )
    if payload.get("prompt") != prompt:
        raise ZImageProfileError("Z-Image prompt changed after admission")
    if "shift" in payload:
        raise ZImageProfileError("shift is not a Forge API field; distilled_cfg_scale is required")
    # Neutral executor defaults are omitted so pinned Forge uses the reconciled API defaults.
    keys = (
        "prompt",
        "negative_prompt",
        "seed",
        "steps",
        "sampler_name",
        "scheduler",
        "cfg_scale",
        "width",
        "height",
        "batch_size",
        "n_iter",
    )
    result = {key: payload[key] for key in keys}
    result.update(
        distilled_cfg_scale=profile.distilled_cfg_scale, send_images=True, save_images=False
    )
    return result


def verify_zimage_dispatch_state(config: Mapping[str, Any], client: Any) -> dict[str, Any] | None:
    """Final readback immediately before the actual POST; no server-option normalization."""
    from src.image_backends.exact_model_profile import resolve_model_profile

    p = resolve_model_profile(config.get("backend_options"))
    if not isinstance(p, ZImageProfile):
        return None
    options = client.get_options()
    if not isinstance(options, Mapping):
        raise ZImageProfileError("Z-Image sampling options are unavailable")
    for key, expected in SAMPLING_OPTIONS.items():
        if key not in options or options[key] != expected:
            raise ZImageProfileError(f"Z-Image requires pinned sampling option {key}={expected!r}")
    if not _is_transformer_of(p, str(options.get("sd_model_checkpoint") or "")):
        raise ZImageProfileError("Z-Image checkpoint selection drifted before dispatch")
    modules = options.get("forge_additional_modules")
    if not isinstance(modules, list) or sorted(_model_key(str(x)) for x in modules) != sorted(
        _model_key(a.filename) for a in p.modules
    ):
        raise ZImageProfileError(
            "Z-Image module selection is unconfirmed or drifted before dispatch"
        )
    return {
        "checkpoint": p.transformer.filename,
        "modules": [a.filename for a in p.modules],
        "sampling_options": dict(SAMPLING_OPTIONS),
        "verified_before_dispatch": True,
    }
