"""FLUX.1 [dev] family profile for the existing ``forge_webui`` backend (PR-IMG-FLUX-130).

A *family* profile, the one owner-approved exception to whole-file identity (decision Q4, 2026-11-20): the diffusion
transformer is admitted by its **structural layout** (``src/assets/flux_variant.py``: a transformer-only FLUX.1 [dev]-class
file, so fine-tunes of the same layout run under the same envelope), while the CLIP-L and T5-XXL encoders and the FLUX.1
VAE are **pinned by size and SHA-256**. The transformer's own SHA-256 is computed at dispatch and recorded as evidence; it
is never an admission rule, and a file whose digest differs from the recommended download is labelled a derivative.

Like the Klein profile this is one immutable, versioned contract: the NJR persists only
``backend_options.image.model_profile = {"id", "version"}``. A published version never changes. It is not physically
qualified (STATUS.md): nothing here claims hardware or output quality.

Everything in this module is pure at import (no I/O, no hashing, no network). The one optional evidence seam is
``install_variant_lookup``: the application entry point installs a registry-snapshot lookup so the compiler can see a
checkpoint's structural variant; when nothing is installed (tests, CLI) the compiler stamps nothing and the backend's
dependency gate refuses the unprofiled transformer instead. Never a guess.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from src.assets.flux_variant import (
    VARIANT_FLUX1_DEV,
    VARIANT_FLUX1_SCHNELL,
    VARIANT_FLUX2_KLEIN_4B,
    VARIANT_FLUX2_KLEIN_9B,
    VARIANT_FLUX_UNRECOGNIZED,
)
from src.image_backends.forge_klein_profile import KleinAsset, KleinProfileError
from src.image_backends.image_backend_types import FORGE_IMAGE_BACKEND_ID
from src.image_backends.size_range import SizeRange, size_allowed, size_refusal

FLUX1_PROFILE_ID = "flux1_dev_gguf"
FLUX1_DISPLAY_NAME = "FLUX.1 [dev] (GGUF family profile)"
FLUX1_PROVENANCE_KEY = "flux1_profile"
MODE_TXT2IMG = "txt2img"
T2I_STAGE_CHAIN = ("txt2img",)
FIXED_CLIP_SKIP = 1

_COMFY_ENCODERS = "comfyanonymous/flux_text_encoders"


class Flux1ProfileError(KleinProfileError):
    """Outside the FLUX.1 [dev] envelope or unverifiable (one ``except KleinProfileError`` catches every profile)."""


@dataclass(frozen=True, slots=True)
class Flux1Profile:
    profile_id: str
    version: int
    display_name: str
    backend_id: str
    forge_revision: str
    #: The structural layout class the transformer must have (transformer-only; a bundled checkpoint is not admitted).
    transformer_variant: str
    #: Admitted transformer precisions: GGUF declared quantizations and safetensors precision classes.
    transformer_precisions: tuple[str, ...]
    #: The owner-selected download (decision Q1). Guidance and derivative labelling only, never an admission pin.
    recommended_transformer: KleinAsset
    clip_l: KleinAsset
    t5xxl: KleinAsset
    vae: KleinAsset
    sampler: str
    scheduler: str
    steps: int
    cfg_scale: float
    distilled_cfg_scale: float
    geometries: tuple[tuple[int, int], ...]
    modes: tuple[str, ...]
    min_total_ram_bytes: int
    max_loras: int = 0
    #: From v2: any size this allows runs, not only the listed ``geometries`` (the first is still the default).
    size_range: SizeRange | None = None
    #: Inclusive bounds the operator may choose within; ``None`` keeps ``steps`` / ``distilled_cfg_scale`` fixed.
    steps_range: tuple[int, int] | None = None
    guidance_range: tuple[float, float] | None = None

    def steps_allowed(self, value: Any) -> bool:
        if not isinstance(value, (int, float)) or isinstance(value, bool) or value != int(value):
            return False
        if self.steps_range is None:
            return int(value) == self.steps
        return self.steps_range[0] <= value <= self.steps_range[1]

    def guidance_allowed(self, value: Any) -> bool:
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return False
        if self.guidance_range is None:
            return float(value) == self.distilled_cfg_scale
        return self.guidance_range[0] <= value <= self.guidance_range[1]

    def run_values(self, config: Mapping[str, Any] | None) -> tuple[int, float]:
        """The steps and distilled guidance a configuration asks for, else the profile's own."""

        data = config if isinstance(config, Mapping) else {}
        sources = (_mapping(data.get("txt2img")), data)
        steps = next(
            (s["steps"] for s in sources if self.steps_allowed(s.get("steps"))), self.steps
        )
        guidance = next(
            (
                s["distilled_cfg_scale"]
                for s in sources
                if self.guidance_allowed(s.get("distilled_cfg_scale"))
            ),
            self.distilled_cfg_scale,
        )
        return int(steps), float(guidance)

    @property
    def modules(self) -> tuple[KleinAsset, KleinAsset, KleinAsset]:
        """Forge ``forge_additional_modules``: the pinned CLIP-L, T5-XXL and VAE, in that order."""

        return (self.clip_l, self.t5xxl, self.vae)

    @property
    def assets(self) -> tuple[KleinAsset, ...]:
        """The byte-pinned assets (the transformer is admitted by structure, so it is not one of them)."""

        return self.modules

    def reference(self) -> dict[str, Any]:
        return {"id": self.profile_id, "version": self.version}


FLUX1_DEV_PROFILE_V1 = Flux1Profile(
    profile_id=FLUX1_PROFILE_ID,
    version=1,
    display_name=FLUX1_DISPLAY_NAME,
    backend_id=FORGE_IMAGE_BACKEND_ID,
    forge_revision="d70373ebcf1a96d210b78cd6f77196459e783e2a",
    transformer_variant=VARIANT_FLUX1_DEV,
    transformer_precisions=("Q4_K_S", "Q5_K_S", "Q6_K", "Q8_0", "fp8_scaled"),
    # SHA-256 as published on the Hugging Face file page on 2026-11-20 (LFS); size from the repository metadata.
    recommended_transformer=KleinAsset(
        "transformer",
        "flux1-dev-Q4_K_S.gguf",
        6_805_988_640,
        "75bb19459b5240c9f373b5af527584af15b675867fa142efadf7478d6abbf62b",
        "Stable-diffusion",
        "city96/FLUX.1-dev-gguf",
        "7e7853bc830591271db10c7aed520321d45c070e",
    ),
    clip_l=KleinAsset(
        "text_encoder",
        "clip_l.safetensors",
        246_144_152,
        "660c6f5b1abae9dc498ac2d21e1347d2abdb0cf6c0c0c8576cd796491d9a6cdd",
        "text_encoder",
        _COMFY_ENCODERS,
        "168aff54c7de740a8946f19cf87b2eda743c6342",
    ),
    t5xxl=KleinAsset(
        "text_encoder_2",
        "t5xxl_fp8_e4m3fn.safetensors",
        4_893_934_904,
        "7d330da4816157540d6bb7838bf63a0f02f573fc48ca4d8de34bb0cbfd514f09",
        "text_encoder",
        _COMFY_ENCODERS,
        "2f74b39c0606dae3b2196d79c18c2a40b71f3250",
    ),
    # The installed FLUX.1 autoencoder, byte-identical to the asset the Z-Image profile already pins.
    vae=KleinAsset(
        "vae",
        "flux1AE_v10.safetensors",
        335_304_388,
        "afc8e28272cd15db3919bacdb6918ce9c1ed22e96cb12c4d5ed0fba823529e38",
        "VAE",
        "",
        "",
    ),
    sampler="Euler",
    scheduler="Simple",
    steps=20,
    cfg_scale=1.0,
    distilled_cfg_scale=3.5,
    geometries=((1024, 1024), (896, 1152), (1152, 896), (832, 1216), (1216, 832)),
    modes=(MODE_TXT2IMG,),
    min_total_ram_bytes=32_000_000_000,
)

FLUX1_SCHNELL_PROFILE_V1 = replace(
    FLUX1_DEV_PROFILE_V1,
    profile_id="flux1_schnell",
    display_name="FLUX.1 [schnell] (family profile)",
    transformer_variant=VARIANT_FLUX1_SCHNELL,
    steps=4,
    distilled_cfg_scale=1.0,
    recommended_transformer=KleinAsset(
        "transformer",
        "flux1-schnell-Q5_K_S.gguf",
        8_263_222_304,
        "19f63562d9a20d2123288dddd9abb3d5560554e5694ded951aaf6bfafe46b5df",
        "Stable-diffusion",
        "city96/FLUX.1-schnell-gguf",
        "822f72c4022ff67d51ee4d92bd731b3131542e82",
    ),
)
#: LIMITS-IMAGE (F1, F2; owner decision 2026-12-07): the five sizes, and dev's 20 steps and guidance 3.5, were chosen
#: on paper and never run, so from v2 they are the defaults and anything else is a Preview warning. Both sides stay a
#: multiple of 16 (the VAE's 8 times the transformer's 2x2 patch). Published v1 references keep v1's fixed values.
FLUX1_SIZE_RANGE = SizeRange(stride=16, min_side=256, max_side=2048)
FLUX1_DEV_PROFILE_V2 = replace(
    FLUX1_DEV_PROFILE_V1,
    version=2,
    size_range=FLUX1_SIZE_RANGE,
    steps_range=(1, 150),
    guidance_range=(0.0, 30.0),
)
FLUX1_SCHNELL_PROFILE_V2 = replace(FLUX1_SCHNELL_PROFILE_V1, version=2, size_range=FLUX1_SIZE_RANGE)
#: IMG-LORA-FAMILIES: v3 adds LoRA tags whose own metadata names FLUX.1. The pinned Forge chains any number; three is
#: StableNew's bound, not the model's. Not run on the GPU yet. v1 and v2 keep refusing every LoRA.
FLUX1_MAX_LORAS = 3
FLUX1_DEV_PROFILE_V3 = replace(FLUX1_DEV_PROFILE_V2, version=3, max_loras=FLUX1_MAX_LORAS)
FLUX1_SCHNELL_PROFILE_V3 = replace(FLUX1_SCHNELL_PROFILE_V2, version=3, max_loras=FLUX1_MAX_LORAS)
_BY_VARIANT = {
    profile.transformer_variant: profile
    for profile in (FLUX1_DEV_PROFILE_V3, FLUX1_SCHNELL_PROFILE_V3)
}
_PROFILES = {
    (profile.profile_id, profile.version): profile
    for profile in (
        FLUX1_DEV_PROFILE_V1,
        FLUX1_SCHNELL_PROFILE_V1,
        FLUX1_DEV_PROFILE_V2,
        FLUX1_SCHNELL_PROFILE_V2,
        *_BY_VARIANT.values(),
    )
}
FLUX1_PROFILE_IDS = frozenset(profile_id for profile_id, _ in _PROFILES)


def flux1_profile_for_variant(layout: tuple[str, bool] | None) -> Flux1Profile | None:
    return _BY_VARIANT.get(layout[0]) if layout is not None and not layout[1] else None


_LATEST = FLUX1_DEV_PROFILE_V3

#: Operator-facing sentence per FLUX layout class that has no executable profile (the gate and the GUI both use it).
#: Since N1 these models run with a warning; the measured Klein 9B files have their own words (``klein9b_evidence``).
FLUX_VARIANT_REFUSALS: Mapping[str, str] = {
    VARIANT_FLUX2_KLEIN_9B: (
        "This exact FLUX.2 Klein 9B file has not been tested here, or its hash is not known yet. It will be tried anyway."
    ),
    VARIANT_FLUX2_KLEIN_4B: (
        "Only the exact qualified flux-2-klein-4b-fp8.safetensors runs under the FLUX.2 Klein 4B profile. This file has "
        "the Klein 4B layout but is not that file, so it has not been tested here. It will be tried anyway."
    ),
    VARIANT_FLUX_UNRECOGNIZED: (
        "This FLUX transformer's layout matches no StableNew profile, so it has not been tested here. "
        "It will be tried anyway."
    ),
}

FLUX1_UNPROFILED_HINT = (
    "A FLUX.1 [dev]-class transformer runs only under the FLUX.1 [dev] family profile (flux1_dev_gguf). The job was "
    "built without it, usually because the model inventory had not recorded this file's structure yet: refresh the model "
    "inventory, then build the job again."
)


def flux_variant_refusal(variant: str | None) -> str:
    return FLUX_VARIANT_REFUSALS.get(str(variant or ""), "")


def latest_flux1_profile() -> Flux1Profile:
    return _LATEST


def resolve_flux1_reference(reference: Mapping[str, Any]) -> Flux1Profile:
    """Exact ``{"id", "version"}`` (int version, no extra keys) or a ``Flux1ProfileError``; never reinterpreted."""

    version = reference.get("version")
    profile = _PROFILES.get((str(reference.get("id")), version)) if type(version) is int else None
    if profile is None or dict(reference) != profile.reference():
        raise Flux1ProfileError(
            f"Unsupported FLUX.1 profile reference {dict(reference)}; supported: "
            f"{sorted(f'{pid}@v{ver}' for pid, ver in _PROFILES)}"
        )
    return profile


# -- structural selection (the one optional evidence seam) --------------------------------------------------------

#: model name -> ``(variant, bundled)`` from the registry snapshot, or ``None`` when nothing is recorded.
VariantLookup = Callable[[str], "tuple[str, bool] | None"]
_variant_lookup: VariantLookup | None = None


def install_variant_lookup(lookup: VariantLookup | None) -> VariantLookup | None:
    """Install (or clear, with ``None``) the structural variant lookup; returns the previous one (for tests)."""

    global _variant_lookup
    previous, _variant_lookup = _variant_lookup, lookup
    return previous


def variant_for_model(model_name: str | None) -> tuple[str, bool] | None:
    name = str(model_name or "").strip()
    if not name or _variant_lookup is None:
        return None
    try:
        return _variant_lookup(name)
    except Exception:  # noqa: BLE001 - an unreadable snapshot is absent evidence, never a guess
        return None


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def frozen_profile_is_flux1(backend_options: Any) -> bool:
    reference = _mapping(_mapping(backend_options).get("image")).get("model_profile")
    return isinstance(reference, Mapping) and reference.get("id") in FLUX1_PROFILE_IDS


def selected_model_name(config: Mapping[str, Any] | None) -> str:
    data = config if isinstance(config, Mapping) else {}
    for source in (_mapping(data.get("txt2img")), data):
        for key in ("model", "model_name", "sd_model_checkpoint", "base_model"):
            if str(source.get(key) or "").strip():
                return str(source[key]).strip()
    return ""


def flux1_selected(config: Mapping[str, Any] | None) -> bool:
    """Whether the registry identifies a supported standalone FLUX.1 transformer."""

    return flux1_profile_for_variant(variant_for_model(selected_model_name(config))) is not None


# -- intent validation ---------------------------------------------------------------------------------------------


def validate_flux1_intent(
    profile: Flux1Profile,
    *,
    backend_id: str,
    stage_names: Iterable[str],
    model_name: str | None = None,
    sampler: str | None,
    scheduler: str | None,
    steps: int | float | None,
    cfg_scale: float | None,
    width: int | None,
    height: int | None,
    negative_prompt: str | None,
    unsupported_features: Iterable[str] = (),
) -> str:
    """Reject anything outside the envelope (one error listing every conflict); return the mode.

    The transformer's identity is structural and is checked at dispatch against the served file's header, not here.
    """

    problems: list[str] = []
    if backend_id != profile.backend_id:
        problems.append(
            f"backend '{backend_id}' is not supported (the profile requires '{profile.backend_id}'; StableNew never "
            "switches the configured backend for you)"
        )
    stages = tuple(str(stage) for stage in stage_names)
    if stages != T2I_STAGE_CHAIN:
        problems.append(
            f"stage chain {list(stages)} is not supported (only {list(T2I_STAGE_CHAIN)}; no img2img, "
            "ADetailer, upscale, hires or ControlNet)"
        )
    if not str(model_name or "").strip():
        problems.append("a checkpoint must be selected")
    if str(sampler or "") != profile.sampler:
        problems.append(f"sampler '{sampler}' conflicts with fixed '{profile.sampler}'")
    if str(scheduler or "") != profile.scheduler:
        problems.append(f"scheduler '{scheduler}' conflicts with fixed '{profile.scheduler}'")
    if steps is None or not profile.steps_allowed(float(steps)):
        if profile.steps_range is None:
            problems.append(f"steps {steps} conflicts with fixed {profile.steps}")
        else:
            low, high = profile.steps_range
            problems.append(f"steps {steps} is not a whole number from {low} through {high}")
    if cfg_scale is None or float(cfg_scale) != profile.cfg_scale:
        problems.append(f"CFG {cfg_scale} conflicts with fixed {profile.cfg_scale}")
    if not size_allowed(profile.geometries, profile.size_range, width, height):
        problems.append(size_refusal(profile.geometries, profile.size_range, width, height))
    if str(negative_prompt or "").strip():
        problems.append("a negative prompt is not supported (CFG 1.0 ignores negative text)")
    problems.extend(f"{feature} is not supported" for feature in unsupported_features)
    if problems:
        raise Flux1ProfileError(
            f"{profile.display_name} (profile v{profile.version}) cannot run this work: "
            + "; ".join(problems)
        )
    return MODE_TXT2IMG


def distilled_cfg_conflicts(config: Mapping[str, Any] | None, profile: Flux1Profile) -> list[str]:
    """A ``distilled_cfg_scale`` anywhere in the config must be one this version runs (never rewritten here)."""

    data = config if isinstance(config, Mapping) else {}
    found: list[str] = []
    for source in (data, _mapping(data.get("txt2img"))):
        value = source.get("distilled_cfg_scale")
        if value is None or profile.guidance_allowed(float(value)):
            continue
        if profile.guidance_range is None:
            rule = f"the profile fixes {profile.distilled_cfg_scale:g}"
        else:
            rule = "from {:g} through {:g}".format(*profile.guidance_range)
        found.append(f"distilled CFG {value} ({rule})")
    return found


# -- compile policy ------------------------------------------------------------------------------------------------


def apply_flux1_compile_policy(config: dict[str, Any]) -> dict[str, Any]:
    """Freeze the profile's own values into a merged txt2img config (in place; returns it).

    Fixes sampler, scheduler, CFG and CLIP skip; sets steps and distilled guidance to the profile's own unless the
    version lets the operator choose them and the configuration asks for a value it admits; clears negative and global
    prompt text; turns the prompt optimizer off; stamps the profile reference. Geometry, counts, stages, LoRA and
    optional features are left for the fail-closed validators, so a conflict is refused, never rewritten. A frozen
    reference is never upgraded.
    """

    options = dict(config.get("backend_options") or {})
    image = dict(_mapping(options.get("image")))
    reference = image.get("model_profile")
    selected = flux1_profile_for_variant(variant_for_model(selected_model_name(config)))
    if isinstance(reference, Mapping) and reference.get("id") is not None:
        if reference.get("id") not in FLUX1_PROFILE_IDS:
            raise Flux1ProfileError(
                f"The selected checkpoint is a FLUX.1 transformer, but the work is frozen to profile "
                f"{reference.get('id')!r}; rebuild the job"
            )
        profile = resolve_flux1_reference(reference)
        if selected is not None and selected is not profile:
            raise Flux1ProfileError(
                f"The selected checkpoint conflicts with {profile.display_name}; rebuild the job"
            )
    else:
        profile = selected or latest_flux1_profile()
    steps, guidance = profile.run_values(config)
    owned = {
        "vae": "",
        "sampler_name": profile.sampler,
        "scheduler": profile.scheduler,
        "steps": steps,
        "cfg_scale": profile.cfg_scale,
        "distilled_cfg_scale": guidance,
        "clip_skip": FIXED_CLIP_SKIP,
        "negative_prompt": "",
    }
    txt2img = config.setdefault("txt2img", {})
    if not isinstance(txt2img, dict):
        txt2img = {}
        config["txt2img"] = txt2img
    txt2img.update(
        owned,
        prompt_optimizer={"enabled": False},
        global_positive_prompt="",
        global_negative_prompt="",
        global_prompt_policy_source="frozen_njr",
    )
    for key, value in (*owned.items(), ("sampler", profile.sampler)):
        if key in config:
            config[key] = value
    optimizer = config.get("prompt_optimizer")
    config["prompt_optimizer"] = {**_mapping(optimizer), "enabled": False}
    pipeline = dict(config.get("pipeline") or {})
    for key in (
        "apply_global_positive_txt2img",
        "apply_global_negative_txt2img",
        "apply_global_negative_img2img",
        "apply_global_negative_adetailer",
        "apply_global_negative_upscale",
    ):
        pipeline[key] = False
    config["pipeline"] = pipeline
    config["global_positive_prompt"] = ""
    config["global_negative_prompt"] = ""
    config["global_prompt_policy_source"] = "frozen_njr"
    image["model_profile"] = profile.reference()
    options["image"] = image
    config["backend_options"] = options
    return config


# -- wire seam and evidence ------------------------------------------------------------------------------------------


def project_flux1_wire_payload(
    config: Mapping[str, Any], payload: dict[str, Any]
) -> dict[str, Any]:
    """At the real executor boundary: send the job's admitted distilled guidance; ordinary payloads are untouched."""

    from src.image_backends.exact_model_profile import resolve_model_profile

    profile = resolve_model_profile(config.get("backend_options"))
    if not isinstance(profile, Flux1Profile):
        return payload
    if float(payload.get("cfg_scale", profile.cfg_scale)) != profile.cfg_scale or str(
        payload.get("negative_prompt") or ""
    ):
        raise Flux1ProfileError(
            f"{profile.display_name} CFG or negative text changed after admission"
        )
    if profile.transformer_variant == VARIANT_FLUX1_SCHNELL:
        payload.pop("distilled_cfg_scale", None)
    else:
        payload["distilled_cfg_scale"] = profile.run_values(config)[1]
    return payload


def flux1_provenance(
    profile: Flux1Profile, *, model_name: str, config: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """Durable, machine-path-free evidence recorded with the stage result."""

    steps, guidance = profile.run_values(config)
    return {
        "model_profile": profile.reference(),
        "family": "flux1",
        "backend_id": profile.backend_id,
        "mode": MODE_TXT2IMG,
        "forge_revision": profile.forge_revision,
        "identity_rule": "transformer by structural layout; encoders and VAE by size and SHA-256",
        "transformer": {"name": model_name, "required_variant": profile.transformer_variant},
        "modules": [
            {"name": a.filename, "size": a.size, "sha256": a.sha256} for a in profile.modules
        ],
        "sampler": profile.sampler,
        "scheduler": profile.scheduler,
        "steps": steps,
        "cfg_scale": profile.cfg_scale,
        "distilled_cfg_scale": guidance,
        "qualification_status": "not physically qualified",
    }


__all__ = [
    "FIXED_CLIP_SKIP",
    "FLUX1_DEV_PROFILE_V1",
    "FLUX1_DEV_PROFILE_V2",
    "FLUX1_DISPLAY_NAME",
    "FLUX1_PROFILE_ID",
    "FLUX1_PROVENANCE_KEY",
    "FLUX1_SCHNELL_PROFILE_V1",
    "FLUX1_SCHNELL_PROFILE_V2",
    "FLUX1_SIZE_RANGE",
    "FLUX1_UNPROFILED_HINT",
    "FLUX_VARIANT_REFUSALS",
    "Flux1Profile",
    "Flux1ProfileError",
    "VariantLookup",
    "apply_flux1_compile_policy",
    "distilled_cfg_conflicts",
    "flux1_provenance",
    "flux1_selected",
    "flux_variant_refusal",
    "frozen_profile_is_flux1",
    "install_variant_lookup",
    "latest_flux1_profile",
    "project_flux1_wire_payload",
    "resolve_flux1_reference",
    "selected_model_name",
    "validate_flux1_intent",
    "variant_for_model",
]
