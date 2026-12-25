"""Small dispatch seam for two independent immutable model contracts, not a new registry."""

from __future__ import annotations

from collections.abc import Container, Mapping
from typing import Any

from src.image_backends.comfy_ideogram46_lora import IDEOGRAM46_RULE
from src.image_backends.comfy_ideogram46_profile import (
    IDEOGRAM46_EDIT_STAGES,
    IDEOGRAM46_PROFILE_V1,
    Ideogram46Profile,
    Ideogram46ProfileError,
    ideogram46_profile_for_model,
    ideogram46_profile_for_reference,
    validate_ideogram46_config,
    validate_ideogram46_njr,
)
from src.image_backends.comfy_klein_profile import (
    KLEIN_COMFY_PROFILE_V1,
    KLEIN_EDIT_STAGES,
    KleinComfyProfile,
    KleinComfyProfileError,
    klein_comfy_profile_for_model,
    klein_comfy_profile_for_reference,
    klein_comfy_twin,
    validate_klein_comfy_config,
    validate_klein_comfy_njr,
)
from src.image_backends.comfy_qwen_edit import (
    QWEN_EDIT_PROFILE,
    QWEN_EDIT_STAGES,
    QwenEditProfile,
    QwenEditProfileError,
    qwen_edit_profile_for_reference,
    validate_qwen_edit_config,
    validate_qwen_edit_njr,
)
from src.image_backends.comfy_qwen_image_lora import qwen_lora_rule
from src.image_backends.comfy_qwen_image_profile import (
    _MODEL_KEYS,
    QwenImageProfile,
    QwenImageProfileError,
    qwen_image_profile_for_model,
    qwen_image_profile_for_reference,
    validate_qwen_image_config,
    validate_qwen_image_njr,
)
from src.image_backends.comfy_sdxl_profile import validate_sdxl_comfy_njr
from src.image_backends.comfy_zimage_profile import (
    ZIMAGE_COMFY_PROFILE_IDS,
    ZImageComfyProfile,
    ZImageComfyProfileError,
    validate_zimage_comfy_config,
    validate_zimage_comfy_njr,
    zimage_comfy_profile_for_model,
    zimage_comfy_profile_for_reference,
    zimage_comfy_prompt_problem,
    zimage_comfy_stage_words,
    zimage_comfy_twin,
)
from src.image_backends.diffusers_ideogram4_profile import (
    IDEOGRAM4_PROFILE_LATEST,
    IDEOGRAM4_PROFILE_V1,
    Ideogram4Profile,
    Ideogram4ProfileError,
    ideogram4_profile_for_reference,
    is_ideogram4_model_name,
    validate_ideogram4_config,
    validate_ideogram4_njr,
)
from src.image_backends.forge_flux1_profile import (
    FLUX1_PROFILE_IDS,
    Flux1Profile,
    Flux1ProfileError,
    resolve_flux1_reference,
    validate_flux1_intent,
)
from src.image_backends.forge_klein_lora import (
    FLUX1_RULE,
    KLEIN_4B_RULE,
    ZIMAGE_TURBO_RULE,
    LoraResolver,
    RegistryLoraResolver,
    extract_lora_tags,
    lora_fit_problems,
    resolver_for_rule,
)
from src.image_backends.forge_klein_profile import (
    MODE_SINGLE_REFERENCE_EDIT,
    KleinProfile,
    _model_key,
    validate_klein_intent,
)
from src.image_backends.forge_klein_profile import (
    model_profile_for_model as klein_reference,
)
from src.image_backends.forge_klein_profile import (
    resolve_model_profile as resolve_klein,
)
from src.image_backends.forge_zimage_lora import spell_zimage_loras
from src.image_backends.forge_zimage_profile import (
    ZIMAGE_PROFILE_IDS,
    ZImageProfile,
    ZImageProfileError,
    validate_zimage_config,
    validate_zimage_njr,
    zimage_chain_allowed,
    zimage_chain_samples,
    zimage_modes_admit_chain,
    zimage_needs_source_picture,
    zimage_profile_for_model,
    zimage_profile_for_reference,
)
from src.image_backends.ideogram4_lora import IDEOGRAM4_RULE

#: Profiles that run on the WebUI-family Forge backend (the Forge code paths are typed against exactly these).
#: ``Flux1Profile`` is a family profile (structural transformer identity, PR-IMG-FLUX-130), not a whole-file one.
ForgeExactModelProfile = KleinProfile | ZImageProfile | Flux1Profile
#: Every exact profile, on any backend (PR-IMG-120 adds Ideogram 4 on Diffusers; PR-IMG-COMFY-100 adds the two
#: Qwen-Image 2.1 profiles on the Comfy still-image backend).
ExactModelProfile = (
    ForgeExactModelProfile
    | Ideogram4Profile
    | QwenImageProfile
    | Ideogram46Profile
    | KleinComfyProfile
    | ZImageComfyProfile
    | QwenEditProfile
)


def model_profile_for_model(name: str | None) -> dict[str, Any] | None:
    klein_comfy = klein_comfy_profile_for_model(name)
    if klein_comfy is not None:
        return klein_comfy.reference()
    zimage_comfy = zimage_comfy_profile_for_model(name)
    if zimage_comfy is not None:
        return zimage_comfy.reference()
    ideogram46 = ideogram46_profile_for_model(name)
    if ideogram46 is not None:
        return ideogram46.reference()
    if is_ideogram4_model_name(name):
        return IDEOGRAM4_PROFILE_LATEST.reference()
    qwen = qwen_image_profile_for_model(name)
    if qwen is not None:
        return qwen.reference()
    zimage = zimage_profile_for_model(name)
    return zimage.reference() if zimage is not None else klein_reference(name)


def comfy_twin_profile(
    model_name: str | None, options: Any
) -> KleinComfyProfile | ZImageComfyProfile | None:
    """The ComfyUI profile running the same files as this Forge selection, or ``None``: the one mapping."""

    image = options.get("image") if isinstance(options, Mapping) else None
    reference = (image or {}).get("model_profile")
    return klein_comfy_twin(model_name, reference) or zimage_comfy_twin(model_name, reference)


def rename_model(section: Mapping[str, Any], old: str, new: str) -> dict[str, Any]:
    """``section`` with every model setting that names ``old`` naming ``new`` (its txt2img block too)."""

    renamed = dict(section)
    for key in _MODEL_KEYS:
        value = renamed.get(key)
        if isinstance(value, str) and value and _model_key(value) == _model_key(old):
            renamed[key] = new
    if isinstance(renamed.get("txt2img"), Mapping):
        renamed["txt2img"] = rename_model(renamed["txt2img"], old, new)
    return renamed


def resolve_model_profile(options: Any) -> ExactModelProfile | None:
    image = options.get("image") if isinstance(options, Mapping) else None
    reference = image.get("model_profile") if isinstance(image, Mapping) else None
    if isinstance(reference, Mapping) and reference.get("id") in ZIMAGE_PROFILE_IDS:
        found = zimage_profile_for_reference(reference)
        if found is None:
            raise ZImageProfileError(
                "Unsupported Z-Image profile reference; only published immutable versions are supported"
            )
        return found
    if isinstance(reference, Mapping) and reference.get("id") == IDEOGRAM4_PROFILE_V1.profile_id:
        found_ideogram = ideogram4_profile_for_reference(reference)
        if found_ideogram is None:
            raise Ideogram4ProfileError(
                "Unsupported Ideogram 4 profile reference; only published immutable versions are supported"
            )
        return found_ideogram
    if isinstance(reference, Mapping) and reference.get("id") == IDEOGRAM46_PROFILE_V1.profile_id:
        return ideogram46_profile_for_reference(reference)
    if isinstance(reference, Mapping) and reference.get("id") == KLEIN_COMFY_PROFILE_V1.profile_id:
        return klein_comfy_profile_for_reference(reference)
    if isinstance(reference, Mapping) and reference.get("id") in ZIMAGE_COMFY_PROFILE_IDS:
        return zimage_comfy_profile_for_reference(reference)
    if isinstance(reference, Mapping) and reference.get("id") == QWEN_EDIT_PROFILE.profile_id:
        return qwen_edit_profile_for_reference(reference)
    qwen = qwen_image_profile_for_reference(reference)
    if qwen is not None:
        return qwen
    if isinstance(reference, Mapping) and reference.get("id") in FLUX1_PROFILE_IDS:
        return resolve_flux1_reference(reference)
    return resolve_klein(options)


def validate_profile_njr(njr: Any) -> None:
    """The pure exact-profile NJR admission check the NJR builders already apply (a no-op for every other model).

    Callers that freeze work outside those builders (Learning's Model Comparison arms) reuse it so a refusal surfaces
    before JobService admission. Klein's NJR validation needs live backend evidence and stays with the backend.
    """
    validate_zimage_njr(njr)
    refuse_unproven_loras(njr)
    validate_ideogram4_njr(njr)
    validate_qwen_image_njr(njr)
    validate_ideogram46_njr(njr)
    validate_klein_comfy_njr(njr)
    validate_zimage_comfy_njr(njr)
    validate_qwen_edit_njr(njr)
    validate_sdxl_comfy_njr(
        njr
    )  # PR-IMG-COMFY-381: an ordinary checkpoint bound for the comfyui backend


def _typed_lora_refusal(
    profile: ExactModelProfile | None,
    text: str,
    resolver: LoraResolver | None,
    declared: Container[tuple[str, float]] = (),
) -> str | None:
    """Why a ``<lora:...>`` tag in this prompt text may not run on a model that asks for named LoRAs, or ``None``.

    ``declared`` tags come from the pack's own LoRA list, which the compiler has already judged.
    """
    if isinstance(profile, Flux1Profile) and profile.max_loras:
        rule, pins = FLUX1_RULE, frozenset[str]()
    elif isinstance(profile, ZImageProfile) and profile.admits_named_loras:
        rule, pins = ZIMAGE_TURBO_RULE, frozenset(asset.logical_name for asset in profile.loras)
    elif isinstance(profile, QwenImageProfile) and profile.max_loras:
        rule, pins = qwen_lora_rule(profile), frozenset[str]()
    elif isinstance(profile, Ideogram4Profile) and profile.max_loras:
        rule, pins = IDEOGRAM4_RULE, frozenset[str]()
    elif isinstance(profile, Ideogram46Profile) and profile.max_loras:
        rule, pins = IDEOGRAM46_RULE, frozenset[str]()
    elif isinstance(profile, KleinComfyProfile) and profile.max_loras:
        rule, pins = KLEIN_4B_RULE, frozenset[str]()
    else:
        return None
    tags, malformed = extract_lora_tags(text)
    typed = [tag for tag in tags if tag.name not in pins and (tag.name, tag.weight) not in declared]
    problems = [f"malformed LoRA tag {tag!r}" for tag in malformed]
    if not isinstance(profile, ZImageProfile) and len(tags) > profile.max_loras:
        problems.append(
            f"{len(tags)} LoRAs are requested but this model takes at most {profile.max_loras}"
        )
    if typed:
        # The saved LoRA list only: no scan or hashing here. The backend reads it afresh before it generates.
        resolve = resolver_for_rule(resolver or RegistryLoraResolver(cache_only=True), rule)
        assert resolve is not None
        problems.extend(lora_fit_problems([resolve(tag.name) for tag in typed], rule))
    return "; ".join(problems) or None


def refuse_unproven_loras(njr: Any) -> None:
    """Refuse a job whose prompt text loads a LoRA not proven to fit its model, where LoRAs must be named (a no-op otherwise).

    A pack job's own LoRA list was judged when the prompt was adapted. Learning declares LoRAs without that step, so there
    every tag in the text is judged, declared or not.
    """
    text = str(getattr(njr, "positive_prompt", "") or "")
    if "<" not in text:
        return
    profile = resolve_model_profile(getattr(njr, "backend_options", None))
    kind = getattr(getattr(njr, "source", None), "kind", None)
    judged = (
        () if getattr(kind, "value", kind) == "learning" else getattr(njr, "lora_tags", None) or ()
    )
    declared = {(str(tag.name), float(tag.weight)) for tag in judged}
    refusal = _typed_lora_refusal(profile, text, None, declared)
    if refusal:
        if isinstance(profile, QwenImageProfile):
            raise QwenImageProfileError(refusal)
        if isinstance(profile, Ideogram4Profile):
            raise Ideogram4ProfileError(refusal)
        if isinstance(profile, Ideogram46Profile):
            raise Ideogram46ProfileError(refusal)
        if isinstance(profile, KleinComfyProfile):
            raise KleinComfyProfileError(refusal)
        error = ZImageProfileError if isinstance(profile, ZImageProfile) else Flux1ProfileError
        raise error(refusal)


def zimage_lora_profile(backend_options: Any) -> ZImageProfile | None:
    """The Z-Image profile whose LoRA rules a job follows, on Forge or on ComfyUI (which runs the same LoRA pins)."""

    profile = resolve_model_profile(backend_options)
    if isinstance(profile, ZImageComfyProfile):
        return profile.forge
    return profile if isinstance(profile, ZImageProfile) else None


def profile_prompt_refusal(
    profile: ExactModelProfile | None, text: str, lora_resolver: LoraResolver | None = None
) -> str | None:
    """The exact profile's own refusal of one *executable* positive prompt, or ``None``.

    Reuses the profile validator the compiler applies (never a second parser). Only Z-Image validates prompt text
    purely; Klein's inline-token decisions need LoRA evidence and stay with the compiler/backend.
    """
    if isinstance(profile, QwenImageProfile):
        # Plain natural-language text; only a LoRA tag in it is profile-owned (and only from the LoRA versions on).
        return _typed_lora_refusal(profile, text, lora_resolver)
    if isinstance(profile, Ideogram46Profile):
        if profile.max_loras:
            return _typed_lora_refusal(profile, text, lora_resolver)
        return "Ideogram 4.6 takes no LoRA tags in its prompt" if "<lora:" in text.lower() else None
    if isinstance(profile, QwenEditProfile):
        return "The Qwen edit takes no LoRA tags" if "<lora:" in text.lower() else None
    if isinstance(profile, KleinComfyProfile):
        if profile.max_loras:
            return _typed_lora_refusal(profile, text, lora_resolver)
        return (
            f"{profile.display_name} takes no LoRA tags in its prompt"
            if "<lora:" in text.lower()
            else None
        )
    if isinstance(profile, ZImageComfyProfile):
        return zimage_comfy_prompt_problem(profile, spell_zimage_loras(profile.forge, text))
    if isinstance(profile, Ideogram4Profile):
        try:
            validate_ideogram4_config({}, prompt=text, profile=profile)
        except Ideogram4ProfileError as exc:
            return str(exc)
        return _typed_lora_refusal(profile, text, lora_resolver)
    if not isinstance(profile, ZImageProfile):
        return _typed_lora_refusal(profile, text, lora_resolver)
    text = spell_zimage_loras(profile, text)  # as the compiler writes them
    try:
        validate_zimage_config({}, prompt=text, profile=profile)
    except ZImageProfileError as exc:
        return str(exc)
    return _typed_lora_refusal(profile, text, lora_resolver)


def _validate_zimage_comfy_intent(profile: ZImageComfyProfile, intent: Mapping[str, Any]) -> str:
    name = profile.display_name
    stages = tuple(intent["stage_names"])
    if intent["backend_id"] != profile.backend_id:
        raise ZImageComfyProfileError(f"{name} runs only on the '{profile.backend_id}' backend")
    if not zimage_modes_admit_chain(profile.modes, stages):
        raise ZImageComfyProfileError(f"{name} {zimage_comfy_stage_words(profile)}")
    if intent.get("unsupported_features"):
        raise ZImageComfyProfileError(
            f"{name} unsupported features: " + "; ".join(intent["unsupported_features"])
        )
    validate_zimage_comfy_config(
        profile,
        {
            "model": intent["model_name"],
            "sampler_name": intent.get("sampler"),
            **{
                key: intent.get(key)
                for key in ("scheduler", "steps", "cfg_scale", "width", "height")
            },
        },
        negative=str(intent.get("negative_prompt") or ""),
        stages=stages,
    )
    return str(stages[0])


def validate_profile_intent(profile: ExactModelProfile, **intent: Any) -> str:
    if isinstance(profile, KleinProfile):
        return validate_klein_intent(profile, **intent)
    if isinstance(profile, QwenImageProfile):
        if (
            intent["backend_id"] != profile.backend_id
            or tuple(intent["stage_names"]) != profile.modes
        ):
            raise QwenImageProfileError(
                f"{profile.display_name} supports only txt2img on the '{profile.backend_id}' backend"
            )
        if intent.get("unsupported_features"):
            raise QwenImageProfileError(
                f"{profile.display_name} unsupported features: "
                + "; ".join(intent["unsupported_features"])
            )
        validate_qwen_image_config(
            profile,
            {"model": intent["model_name"], "sampler_name": intent.get("sampler"),
             "scheduler": intent.get("scheduler"), "steps": intent.get("steps"),
             "cfg_scale": intent.get("cfg_scale"), "width": intent.get("width"), "height": intent.get("height")},
            negative=str(intent.get("negative_prompt") or ""),
        )  # fmt: skip
        return "txt2img"
    if isinstance(profile, Ideogram46Profile):
        expected = IDEOGRAM46_EDIT_STAGES if profile.edits else ("txt2img",)
        if intent["backend_id"] != profile.backend_id or tuple(intent["stage_names"]) != expected:
            allowed = "an explicit edit" if profile.edits else "txt2img"
            raise Ideogram46ProfileError(
                f"{profile.display_name} supports only {allowed} on the '{profile.backend_id}' backend"
            )
        if intent.get("unsupported_features"):
            raise Ideogram46ProfileError(
                f"{profile.display_name} unsupported features: "
                + "; ".join(intent["unsupported_features"])
            )
        validate_ideogram46_config(
            profile,
            {
                "model": intent["model_name"],
                "steps": intent.get("steps"),
                **(
                    {}
                    if profile.edits
                    else {"width": intent.get("width"), "height": intent.get("height")}
                ),
            },
            negative=str(intent.get("negative_prompt") or ""),
        )
        if profile.edits:
            from src.image_backends.comfy_ideogram46_edit import check_edit_size

            if intent.get("width") is not None or intent.get("height") is not None:
                check_edit_size(profile, intent.get("width"), intent.get("height"))
        return profile.modes[0]
    if isinstance(profile, QwenEditProfile):
        if (
            intent["backend_id"] != profile.backend_id
            or tuple(intent["stage_names"]) != QWEN_EDIT_STAGES
        ):
            raise QwenEditProfileError(
                f"{profile.display_name} supports only an explicit edit on the '{profile.backend_id}' backend"
            )
        if intent.get("unsupported_features"):
            raise QwenEditProfileError(
                f"{profile.display_name} unsupported features: "
                + "; ".join(intent["unsupported_features"])
            )
        validate_qwen_edit_config(
            profile,
            {"steps": intent.get("steps"), "cfg_scale": intent.get("cfg_scale")},
            negative=str(intent.get("negative_prompt") or ""),
        )
        return MODE_SINGLE_REFERENCE_EDIT
    if isinstance(profile, ZImageComfyProfile):
        return _validate_zimage_comfy_intent(profile, intent)
    if isinstance(profile, KleinComfyProfile):
        stages = tuple(intent["stage_names"])
        edit = bool(profile.max_references) and stages == KLEIN_EDIT_STAGES
        if intent["backend_id"] != profile.backend_id or not (edit or stages == ("txt2img",)):
            allowed = "txt2img or an explicit edit" if profile.max_references else "txt2img"
            raise KleinComfyProfileError(
                f"{profile.display_name} supports only {allowed} on the '{profile.backend_id}' backend"
            )
        if intent.get("unsupported_features"):
            raise KleinComfyProfileError(
                f"{profile.display_name} unsupported features: "
                + "; ".join(intent["unsupported_features"])
            )
        validate_klein_comfy_config(
            profile,
            {
                "model": intent["model_name"],
                "steps": intent.get("steps"),
                "width": intent.get("width"),
                "height": intent.get("height"),
            },
            negative=str(intent.get("negative_prompt") or ""),
        )
        return "single_reference_edit" if edit else "txt2img"
    if isinstance(profile, Flux1Profile):
        return validate_flux1_intent(profile, **intent)
    if isinstance(profile, Ideogram4Profile):
        if (
            intent["backend_id"] != profile.backend_id
            or tuple(intent["stage_names"]) != profile.modes
        ):
            raise Ideogram4ProfileError(
                f"{profile.display_name} supports only txt2img on the '{profile.backend_id}' backend"
            )
        if intent.get("unsupported_features"):
            raise Ideogram4ProfileError(
                f"{profile.display_name} unsupported features: "
                + "; ".join(intent["unsupported_features"])
            )
        validate_ideogram4_config(
            {
                "model": intent["model_name"],
                "steps": intent["steps"],
                "width": intent["width"],
                "height": intent["height"],
            },
            negative=str(intent.get("negative_prompt") or ""),
            profile=profile,
        )
        return "txt2img"
    if intent["backend_id"] != profile.backend_id or not zimage_chain_allowed(
        profile, intent["stage_names"]
    ):
        raise ZImageProfileError(
            "Z-Image supports only Forge txt2img, with ADetailer after it from v2, img2img on one existing "
            "picture from FP8 v5 or full precision v3, and the upscaler-model upscale as the last stage from "
            "FP8 v6 or full precision v4"
        )
    if intent.get("unsupported_features"):
        raise ZImageProfileError(
            "Z-Image unsupported features: " + "; ".join(intent["unsupported_features"])
        )
    # A re-work (no txt2img stage) keeps its source picture's own size; the txt2img size rule does not apply to it.
    rework = zimage_needs_source_picture(intent["stage_names"])
    # A chain that only upscales runs no sampler (the record's job-level values are re-work defaults), so the recipe is
    # judged only for chains that run the checkpoint.
    sampling = zimage_chain_samples(intent["stage_names"])
    validate_zimage_config(
        {
            "model": intent["model_name"],
            **(
                {
                    "sampler_name": intent["sampler"],
                    "scheduler": intent["scheduler"],
                    "steps": intent["steps"],
                    "cfg_scale": intent["cfg_scale"],
                }
                if sampling
                else {}
            ),
            "width": None if rework else intent["width"],
            "height": None if rework else intent["height"],
        },
        negative=str(intent.get("negative_prompt") or ""),
        profile=profile,
    )
    required = (("sampler", "scheduler", "steps", "cfg_scale") if sampling else ()) + (
        () if rework else ("width", "height")
    )
    if (
        any(intent[key] is None for key in required)
        or zimage_profile_for_model(intent["model_name"]) is None
    ):
        raise ZImageProfileError("Z-Image immutable sampling and model values are required")
    return "txt2img"
