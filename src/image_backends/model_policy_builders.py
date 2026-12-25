"""The per-family ``ModelPolicy`` builders of ``model_policy``, which re-exports every name here."""

from __future__ import annotations

from dataclasses import (
    replace,
)
from typing import (
    Any,
)

from src.assets.flux_variant import (
    VARIANT_FLUX1_SCHNELL,
)
from src.image_backends.comfy_ideogram46_profile import (
    Ideogram46Profile,
    ideogram46_policy_note,
)
from src.image_backends.comfy_klein_profile import (
    KLEIN_NEGATIVE_COST_NOTE,
    KleinComfyProfile,
)
from src.image_backends.comfy_qwen_edit import (
    QwenEditProfile,
)
from src.image_backends.comfy_qwen_image_profile import (
    QwenImageProfile,
)
from src.image_backends.comfy_zimage_profile import (
    ZImageComfyProfile,
)
from src.image_backends.diffusers_ideogram4_profile import (
    Ideogram4Profile,
)
from src.image_backends.exact_model_profile import (
    ExactModelProfile,
)
from src.image_backends.forge_flux1_profile import (
    Flux1Profile,
)
from src.image_backends.forge_zimage_profile import (
    ZIMAGE_TURBO_LOCK,
    SamplingLock,
    ZImageProfile,
)
from src.image_backends.image_backend_types import (
    A1111_IMAGE_BACKEND_ID,
    COMFY_IMAGE_BACKEND_ID,
    FORGE_IMAGE_BACKEND_ID,
)
from src.image_backends.model_policy_types import (
    _CONFIGURABLE,
    _SUPPORTED,
    _UNSUPPORTED,
    _UNVERIFIED,
    CONTROL_CFG,
    CONTROL_SAMPLER,
    CONTROL_SCHEDULER,
    CONTROL_STEPS,
    DIALECT_NATURAL_LANGUAGE,
    DIALECT_UNSPECIFIED,
    DIALECT_WEIGHTED_TAGS,
    EVIDENCE_PROFILE,
    EVIDENCE_STRUCTURAL,
    EVIDENCE_UNKNOWN,
    FAMILY_FLUX1,
    FAMILY_FLUX2_KLEIN,
    FAMILY_IDEOGRAM4,
    FAMILY_QWEN_IMAGE,
    FAMILY_SDXL,
    FAMILY_UNKNOWN,
    LORA_POLICY_FLUX1_NAMED,
    LORA_POLICY_IDEOGRAM4_NAMED,
    LORA_POLICY_IDEOGRAM46_NAMED,
    LORA_POLICY_KLEIN_4B_EXPLICIT,
    LORA_POLICY_QWEN_20B_NAMED,
    LORA_POLICY_QWEN_21_NAMED,
    LORA_POLICY_ZIMAGE_NAMED,
    LORA_POLICY_ZIMAGE_PINNED,
    POLICY_ID_SDXL,
    POLICY_ID_UNVERIFIED,
    SDXL_RUN_EVIDENCE,
    STAGE_ADETAILER,
    STAGE_IMG2IMG,
    STAGE_TXT2IMG,
    STAGE_UPSCALE,
    ControlMode,
    ControlPolicy,
    FeaturePolicy,
    ModelPolicy,
    Support,
    _controls,
    _features,
)
from src.image_backends.size_range import other_sizes_text


def _zimage_size_note(profile: ZImageProfile) -> str:
    width, height = profile.geometries[0]
    if profile.size_range is None:
        return f"one {width}x{height} image"
    return f"one image ({width}x{height} by default; {profile.size_range.describe()})"


def _zimage_lora_note(profile: ZImageProfile) -> str:
    if not profile.max_loras:
        return ""
    low, high = profile.lora_strength_range
    names = " and ".join(asset.logical_name for asset in profile.loras)
    return (
        f"Up to {profile.max_loras} LoRA tags are admitted: {names}, each at strength {low:g} to {high:g} and "
        f"{profile.lora_combined_strength_max:g} together; "
        + (
            "so is any LoRA whose own file says it was made for Z-Image-Turbo. "
            if profile.admits_named_loras
            else "anything else is refused. "
        )
    )


def _locked_controls(lock: SamplingLock) -> dict[str, ControlPolicy]:
    return {
        control: ControlPolicy(ControlMode.FIXED, value, reason=lock.note)
        for control, value in (
            (CONTROL_SAMPLER, lock.sampler),
            (CONTROL_SCHEDULER, lock.scheduler),
            (CONTROL_STEPS, lock.steps),
            (CONTROL_CFG, lock.cfg_scale),
        )
    }


def _with_sampling_lock(policy: ModelPolicy, lock: SamplingLock) -> ModelPolicy:
    """``policy`` with the locked sampling controls fixed and the negative channel off; nothing else changes.

    Stages, evidence, backends and refusals are untouched, so admission of the checkpoint is exactly as before.
    """

    note = f"{lock.note[:1].upper()}{lock.note[1:]}: {lock.reason}"
    return replace(
        policy,
        controls={**policy.controls, **_locked_controls(lock)},
        features={**policy.features, "negative_prompt": _UNSUPPORTED},
        note=f"{note}\n{policy.note}" if policy.note else note,
    )


# -- policies ---------------------------------------------------------------------------------------------------


def policy_for_profile(profile: ExactModelProfile) -> ModelPolicy:
    """The policy of one exact qualified profile version (v1 admits no LoRA, v2 admits one)."""

    fixed = ControlMode.FIXED
    if isinstance(profile, Ideogram46Profile):
        return _ideogram46_policy(profile)
    if isinstance(profile, KleinComfyProfile):
        return _klein_comfy_policy(profile)
    if isinstance(profile, ZImageComfyProfile):
        return _zimage_comfy_policy(profile)
    if isinstance(profile, QwenEditProfile):
        from src.image_backends.qwen_edit_policy import qwen_edit_policy  # it uses this module

        return qwen_edit_policy(profile)
    if isinstance(profile, Ideogram4Profile):
        return _ideogram4_policy(profile)
    if isinstance(profile, QwenImageProfile):
        return _qwen_image_policy(profile)
    if isinstance(profile, Flux1Profile):
        return _flux1_policy(profile)
    if isinstance(profile, ZImageProfile):
        return ModelPolicy(
            policy_id=profile.profile_id,
            family="z_image",
            display_name=profile.display_name,
            evidence=EVIDENCE_PROFILE,
            allowed_backends=(profile.backend_id,),
            required_backend=profile.backend_id,
            profile_ref=profile.reference(),
            stages=(
                STAGE_TXT2IMG,
                *((STAGE_ADETAILER,) if "adetailer" in profile.modes else ()),
                *((STAGE_UPSCALE,) if "upscale" in profile.modes else ()),
            ),
            modes=profile.modes,
            controls=_controls(
                **_locked_controls(ZIMAGE_TURBO_LOCK),
                vae=ControlPolicy(fixed, ""),
                # A version with a size range restricts no choice here; its validator judges the size.
                geometry=_CONFIGURABLE
                if profile.size_range is not None
                else ControlPolicy(fixed, profile.geometries[0], allowed=profile.geometries),
            ),
            # ADetailer only after txt2img in the same job (v2): never a stage of its own, so not in Learning.
            features=_features(
                _UNSUPPORTED,
                adetailer=FeaturePolicy(Support.SUPPORTED, stages=(STAGE_TXT2IMG,))
                if "adetailer" in profile.modes
                else _UNSUPPORTED,
                # FP8 v6 / full precision v4: an upscaler-model upscale (never a sampling pass) ends the chain.
                upscale=FeaturePolicy(Support.SUPPORTED, stages=(STAGE_TXT2IMG,))
                if "upscale" in profile.modes
                else _UNSUPPORTED,
                lora=FeaturePolicy(
                    Support.SUPPORTED,
                    limit=profile.max_loras,
                    compatibility_policy=LORA_POLICY_ZIMAGE_NAMED
                    if profile.admits_named_loras
                    else LORA_POLICY_ZIMAGE_PINNED,
                    stages=(STAGE_TXT2IMG,),
                )
                if profile.max_loras
                else _UNSUPPORTED,
            ),
            prompt_dialect=DIALECT_NATURAL_LANGUAGE,
            note=(
                f"Limited support for {profile.transformer.filename}: exact three-file bundle, managed pinned Forge, "
                "txt2img "
                "(ADetailer may follow in the same job); "
                f"{_zimage_size_note(profile)}, Euler/Beta/9 steps/CFG 1/shift 9 (distilled_cfg_scale). "
                + _zimage_lora_note(profile)
                + "PromptPack compilation adapts weighted prose and omits "
                + ("other structured LoRAs" if profile.max_loras else "structured LoRAs")
                + ", embeddings, negative prompts and the global negative; PromptPack, generic Pipeline and Model Comparison compilation compose enabled global positive "
                "terms into the prompt and replace inherited sampling, CLIP skip and prompt-optimizer settings with the "
                "profile's own (manual prompts are validated, not adapted). "
                "Saved packs are preserved; adaptation is recorded in the queued job. "
                + (
                    "An upscaler-model upscale (Forge extras, no checkpoint run, so no sampling lock) may be the last "
                    "stage; diffusion upscale and hires fix are not admitted. "
                    if "upscale" in profile.modes
                    else ""
                )
                + "Other stages/modifiers and unresolved inline adapter/embedding tokens remain unsupported. "
                + (
                    "No GPU qualification of this file yet. "
                    + ("Its LoRA slot has not been run on the GPU. " if profile.max_loras else "")
                    if profile.qualification_status.startswith("not_gpu_qualified")
                    else "One physical generation was observed; clean-shutdown qualification and repeated-run stability "
                    "remain incomplete. "
                )
                + "Below 32-GB-class total RAM it warns and runs anyway; available RAM/commit are observational, without floors."
            ),
        )
    lora = (
        FeaturePolicy(
            Support.SUPPORTED,
            limit=profile.max_loras,
            compatibility_policy=LORA_POLICY_KLEIN_4B_EXPLICIT,
            stages=(STAGE_TXT2IMG,),
        )
        if profile.max_loras > 0
        else _UNSUPPORTED
    )
    note = (
        f"{profile.display_name} uses fixed distilled settings ({profile.sampler}, {profile.scheduler}, "
        f"{profile.steps} steps, CFG {profile.cfg_scale:g}) and the qualified 768x1024 / 1024x1024 sizes"
        f"{other_sizes_text(profile.size_range) or ' only'}. The qualified distilled path uses no standard negative prompt (CFG 1.0 ignores negative text), "
        "so describe what you want positively instead."
    )
    if profile.max_loras > 0:
        note += (
            f" Up to {profile.max_loras} LoRA is supported, and only one whose metadata explicitly names "
            "FLUX.2 Klein 4B; other adapters are shown as not verified and are rejected before generation."
        )
    return ModelPolicy(
        policy_id=profile.profile_id,
        family=FAMILY_FLUX2_KLEIN,
        display_name=profile.display_name,
        evidence=EVIDENCE_PROFILE,
        allowed_backends=(profile.backend_id,),
        required_backend=profile.backend_id,
        profile_ref=profile.reference(),
        stages=(
            STAGE_TXT2IMG,
            STAGE_IMG2IMG,
        ),  # img2img only as the single-reference edit mode, never free-form
        modes=tuple(profile.modes),
        controls=_controls(
            sampler=ControlPolicy(fixed, profile.sampler),
            scheduler=ControlPolicy(fixed, profile.scheduler),
            steps=ControlPolicy(fixed, profile.steps),
            cfg_scale=ControlPolicy(fixed, profile.cfg_scale),
            vae=ControlPolicy(
                fixed, ""
            ),  # the profile loads its own VAE module; no separate selection
            # A restricted choice, not a single value: the qualified sizes are selectable; the first is the default.
            geometry=_size_control(profile),
        ),
        features=_features(
            _UNSUPPORTED,
            lora=lora,
        ),
        prompt_dialect=DIALECT_NATURAL_LANGUAGE,
        note=note,
        stage_controls={
            STAGE_IMG2IMG: {
                "denoise_strength": ControlPolicy(fixed, profile.edit_denoising_strength),
            }
        },
    )


def _size_list(sizes: tuple[tuple[int, int], ...]) -> str:
    names = [f"{w}x{h}" for w, h in sizes]
    return ", ".join(names[:-1]) + " and " + names[-1]


def _ideogram46_policy(profile: Ideogram46Profile) -> ModelPolicy:
    """Ideogram 4.6 dev int8 on the managed Comfy backend (IMG-IDEOGRAM46): txt2img (v3: one edit), fixed sampling."""

    fixed = ControlMode.FIXED
    return ModelPolicy(
        policy_id=profile.profile_id,
        family=FAMILY_IDEOGRAM4,
        display_name=profile.display_name,
        evidence=EVIDENCE_PROFILE,
        allowed_backends=(profile.backend_id,),
        required_backend=profile.backend_id,
        profile_ref=profile.reference(),
        stages=(STAGE_IMG2IMG if profile.edits else STAGE_TXT2IMG,),
        modes=profile.modes,
        controls=_controls(
            sampler=ControlPolicy(fixed, profile.sampler),
            scheduler=ControlPolicy(fixed, profile.scheduler),
            steps=ControlPolicy(fixed, profile.steps),
            cfg_scale=ControlPolicy(fixed, profile.cfg_scale),
            vae=ControlPolicy(fixed, ""),
            # An edit has the size of its picture, whose limits are checked when the picture is frozen.
            **({} if profile.edits else {"geometry": _size_control(profile)}),
        ),
        features=_features(
            _UNSUPPORTED,
            lora=FeaturePolicy(
                Support.SUPPORTED,
                limit=profile.max_loras,
                stages=(STAGE_TXT2IMG,),
                compatibility_policy=LORA_POLICY_IDEOGRAM46_NAMED,
            )
            if profile.max_loras
            else _UNSUPPORTED,
        ),
        prompt_dialect=DIALECT_NATURAL_LANGUAGE,
        note=ideogram46_policy_note(profile, _size_list(profile.geometries)),
    )


def _zimage_comfy_policy(profile: ZImageComfyProfile) -> ModelPolicy:
    """Z-Image Turbo on the managed Comfy backend: Forge's locked recipe and LoRA pins, and the stages this version has."""

    # As on Forge, image to image on an existing picture is a mode and not a stage of a new picture's job.
    face_pass = "adetailer" in profile.modes
    return ModelPolicy(
        policy_id=profile.profile_id,
        family="z_image",
        display_name=profile.display_name,
        evidence=EVIDENCE_PROFILE,
        allowed_backends=(profile.backend_id,),
        required_backend=profile.backend_id,
        profile_ref=profile.reference(),
        stages=(STAGE_TXT2IMG, *((STAGE_ADETAILER,) if face_pass else ())),
        modes=profile.modes,
        controls=_controls(
            **_locked_controls(ZIMAGE_TURBO_LOCK),
            vae=ControlPolicy(ControlMode.FIXED, ""),
            geometry=_CONFIGURABLE,  # any size in the range; the profile's validator judges it
        ),
        features=_features(
            _UNSUPPORTED,
            lora=FeaturePolicy(
                Support.SUPPORTED,
                limit=profile.max_loras,
                compatibility_policy=LORA_POLICY_ZIMAGE_PINNED,
                stages=(STAGE_TXT2IMG,),
            ),
            **(
                {"adetailer": FeaturePolicy(Support.SUPPORTED, stages=(STAGE_TXT2IMG,))}
                if face_pass
                else {}
            ),
        ),
        prompt_dialect=DIALECT_NATURAL_LANGUAGE,
        note=(
            f"{profile.display_name} runs the same files as the Forge entry on StableNew's ComfyUI, with the same "
            f"locked recipe (Euler, Beta, {profile.steps} steps, CFG {profile.cfg_scale:g}, shift {profile.shift:g}). "
            + (
                "Text to image, the face pass, and image to image on one existing picture"
                if face_pass
                else "Text to image only"
            )
            + f": {_zimage_size_note(profile.forge)}. {_zimage_lora_note(profile.forge)}"
            + ("No masked edit" if face_pass else "No face pass, editing")
            + ", upscale, negative prompt or other LoRA here: use the Forge entry for those. "
            "Its pictures have not been compared with Forge's yet."
        ),
    )


def _klein_comfy_policy(profile: KleinComfyProfile) -> ModelPolicy:
    """FLUX.2 Klein 4B on the managed Comfy backend (KLEIN-COMFY-1): Forge's locked recipe, txt2img and (v4) edits."""

    fixed = ControlMode.FIXED
    return ModelPolicy(
        policy_id=profile.profile_id,
        family=FAMILY_FLUX2_KLEIN,
        display_name=profile.display_name,
        evidence=EVIDENCE_PROFILE,
        allowed_backends=(profile.backend_id,),
        required_backend=profile.backend_id,
        profile_ref=profile.reference(),
        stages=(
            STAGE_TXT2IMG,
            *((STAGE_IMG2IMG,) if profile.max_references else ()),
            *((STAGE_ADETAILER,) if profile.supports_face_pass else ()),
        ),
        modes=profile.modes,
        controls=_controls(
            sampler=ControlPolicy(fixed, profile.sampler),
            scheduler=ControlPolicy(fixed, profile.scheduler),
            steps=ControlPolicy(fixed, profile.steps),
            cfg_scale=ControlPolicy(fixed, profile.cfg_scale),
            vae=ControlPolicy(fixed, ""),
            geometry=_size_control(profile),
        ),
        features=_features(
            _UNSUPPORTED,
            negative_prompt=_SUPPORTED if profile.supports_negative_prompt else _UNSUPPORTED,
            lora=FeaturePolicy(
                Support.SUPPORTED,
                limit=profile.max_loras,
                stages=(
                    STAGE_TXT2IMG,
                    *((STAGE_ADETAILER,) if profile.supports_face_pass else ()),
                ),
                compatibility_policy=LORA_POLICY_KLEIN_4B_EXPLICIT,
            )
            if profile.max_loras
            else _UNSUPPORTED,
            **(
                {"adetailer": FeaturePolicy(Support.SUPPORTED, stages=(STAGE_TXT2IMG,))}
                if profile.supports_face_pass
                else {}
            ),
        ),
        prompt_dialect=DIALECT_NATURAL_LANGUAGE,
        global_negative_applies=profile.supports_negative_prompt,
        negative_prompt_note=KLEIN_NEGATIVE_COST_NOTE if profile.supports_negative_prompt else "",
        note=(
            "FLUX.2 Klein 4B FP8 on StableNew's managed ComfyUI, the same files and locked recipe as the Forge profile "
            f"({profile.steps} steps, CFG {profile.cfg_scale:g}), tested sizes {_size_list(profile.geometries)}"
            f"{other_sizes_text(profile.size_range)}, one image per job. "
            + (
                "Face and hand pass, one LoRA made for Klein 4B and a negative prompt (NAG); not yet compared. No "
                if profile.supports_face_pass
                else "A negative prompt is applied with NAG (it adds about a second a picture). No LoRA, "
                if profile.supports_negative_prompt
                else "One LoRA made for Klein 4B (not yet compared). No negative prompt, "
                if profile.max_loras
                else "No negative prompt (it has no effect at CFG 1), LoRA, "
            )
            + (
                "embeddings or extra stages. An explicit edit takes one or two reference pictures and no LoRA (not yet "
                "compared). Forge stays the default."
                if profile.max_references
                else "embeddings, editing or extra stages yet. Forge stays the default."
            )
        ),
    )


def _ideogram4_policy(profile: Ideogram4Profile) -> ModelPolicy:
    """Ideogram 4 NF4 via Diffusers (PR-IMG-120): txt2img only, the official presets, the 110R-tested sizes."""

    fixed = ControlMode.FIXED
    return ModelPolicy(
        policy_id=profile.profile_id,
        family=FAMILY_IDEOGRAM4,
        display_name=profile.display_name,
        evidence=EVIDENCE_PROFILE,
        allowed_backends=(profile.backend_id,),
        required_backend=profile.backend_id,
        profile_ref=profile.reference(),
        stages=(STAGE_TXT2IMG,),
        modes=profile.modes,
        controls=_controls(
            sampler=ControlPolicy(fixed, profile.sampler),
            scheduler=ControlPolicy(fixed, profile.scheduler),
            # A restricted choice: each allowed step count is one official preset (the first listed is the default).
            steps=ControlPolicy(
                ControlMode.CONFIGURABLE,
                allowed=(
                    profile.default_steps,
                    *(s for s in profile.allowed_steps if s != profile.default_steps),
                ),
            ),
            cfg_scale=ControlPolicy(fixed, profile.cfg_scale),
            vae=ControlPolicy(fixed, ""),
            geometry=_size_control(profile),
        ),
        features=_features(
            _UNSUPPORTED,
            lora=FeaturePolicy(
                Support.SUPPORTED,
                limit=profile.max_loras,
                stages=(STAGE_TXT2IMG,),
                compatibility_policy=LORA_POLICY_IDEOGRAM4_NAMED,
            )
            if profile.max_loras
            else _UNSUPPORTED,
        ),
        prompt_dialect=DIALECT_NATURAL_LANGUAGE,
        note=(
            "Ideogram 4 NF4 runs in its own contained Diffusers process, one job at a time, after StableNew releases "
            "its own Forge/A1111, Comfy and SVD runtimes. Steps choose the official preset: 12 Turbo, 20 Default, "
            f"48 Quality; tested sizes are {_size_list(profile.geometries)}"
            + other_sizes_text(profile.size_range)
            + "; 1-4 images per job. "
            "For best results paste an Ideogram JSON caption (checked against the official caption schema before "
            "queueing). Plain text is wrapped into an automatic caption, which is not qualified and may come back as a "
            "grey 'blocked by safety filter' card. "
            + (
                f"Takes {profile.max_loras} LoRA made for Ideogram 4 (not 4.6). No negative prompt, "
                if profile.max_loras
                else "No negative prompt, LoRA, "
            )
            + "embeddings or extra stages. Each job loads "
            "the model again "
            "(about 20 s). Non-commercial licence. Not yet physically qualified in StableNew."
        ),
    )


def _size_control(profile: Any) -> ControlPolicy:
    """A version with a size range lists its sizes without restricting the choice; its validator judges the size."""

    if profile.size_range is not None:
        return ControlPolicy(
            ControlMode.CONFIGURABLE, offered=profile.geometries, size_rule=profile.size_range
        )
    return ControlPolicy(ControlMode.CONFIGURABLE, allowed=profile.geometries)


def _flux1_policy(profile: Flux1Profile) -> ModelPolicy:
    """FLUX.1 txt2img family policy with fixed sampling and verified separate modules."""

    fixed = ControlMode.FIXED
    return ModelPolicy(
        policy_id=profile.profile_id,
        family=FAMILY_FLUX1,
        display_name=profile.display_name,
        evidence=EVIDENCE_STRUCTURAL,
        allowed_backends=(profile.backend_id,),
        required_backend=profile.backend_id,
        profile_ref=profile.reference(),
        stages=(STAGE_TXT2IMG,),
        modes=profile.modes,
        controls=_controls(
            sampler=ControlPolicy(fixed, profile.sampler),
            scheduler=ControlPolicy(fixed, profile.scheduler),
            steps=ControlPolicy(fixed, profile.steps)
            if profile.steps_range is None
            else ControlPolicy(
                ControlMode.CONFIGURABLE,
                reason=f"{profile.steps} steps is the default; other counts are not tested",
            ),
            cfg_scale=ControlPolicy(fixed, profile.cfg_scale),
            vae=ControlPolicy(fixed, ""),
            geometry=_size_control(profile),
        ),
        features=_features(
            _UNSUPPORTED,
            lora=FeaturePolicy(
                Support.SUPPORTED,
                limit=profile.max_loras,
                compatibility_policy=LORA_POLICY_FLUX1_NAMED,
                stages=(STAGE_TXT2IMG,),
            )
            if profile.max_loras
            else _UNSUPPORTED,
        ),
        prompt_dialect=DIALECT_NATURAL_LANGUAGE,
        note=(
            f"{profile.display_name} on managed Forge: {profile.sampler} / {profile.scheduler} / "
            f"{profile.steps} steps{' by default' if profile.steps_range else ''} / CFG {profile.cfg_scale:g}, "
            "one image, txt2img only. "
            f"Tested sizes are {_size_list(profile.geometries)}{other_sizes_text(profile.size_range)}. "
            f"Requires {', '.join(asset.filename for asset in profile.modules)}. "
            "The transformer SHA-256 is recorded at dispatch. "
            + (
                f"Up to {profile.max_loras} LoRAs, each with a file that says it was made for FLUX.1. "
                "No negative prompt, embeddings or extra stages. "
                if profile.max_loras
                else "No negative prompt, LoRA, embeddings or extra stages. "
            )
            + (
                "Apache-2.0. "
                if profile.transformer_variant == VARIANT_FLUX1_SCHNELL
                else f"Distilled guidance {profile.distilled_cfg_scale:g}"
                + (" by default" if profile.guidance_range else "")
                + ". Non-commercial licence. "
            )
            + "Physical qualification is pending."
        ),
    )


def _qwen_steps_policy(profile: QwenImageProfile) -> ControlPolicy:
    if profile.steps_range is None:
        return ControlPolicy(ControlMode.FIXED, profile.steps)
    low, high = profile.steps_range
    fast = "" if profile.fast is None else f"{profile.fast.steps}, or "
    return ControlPolicy(
        ControlMode.CONFIGURABLE, reason=f"{fast}{low} to {high} steps (default {profile.steps})"
    )


def _qwen_cfg_policy(profile: QwenImageProfile) -> ControlPolicy:
    """CFG is the profile's; the fast recipe has its own at its one step count."""

    fast = profile.fast
    if fast is None:
        return ControlPolicy(ControlMode.FIXED, profile.cfg_scale)
    return ControlPolicy(
        ControlMode.FIXED,
        fast.cfg_scale,
        at_steps=fast.steps,
        other_value=profile.cfg_scale,
    )


def _qwen_fast_note(profile: QwenImageProfile) -> str:
    """What was rated about the fast recipe, and what was not."""

    fast = profile.fast
    if fast is None:
        return "Not yet physically qualified in StableNew."
    return (
        f"{fast.steps} steps use {fast.lora.filename} at cfg {fast.cfg_scale:g}, which StableNew adds by itself. "
        f"{fast.negative_note} Rated on this PC against {fast.steps_without} steps at 1328x1328 without other "
        "LoRAs only: other sizes and your own LoRAs are not tested at this step count."
    )


def _qwen_image_policy(profile: QwenImageProfile) -> ModelPolicy:
    """Qwen-Image txt2img on the managed Comfy backend with immutable graph values."""

    fixed = ControlMode.FIXED
    return ModelPolicy(
        policy_id=profile.profile_id, family=FAMILY_QWEN_IMAGE, display_name=profile.display_name,
        evidence=EVIDENCE_STRUCTURAL if profile.structural_transformer else EVIDENCE_PROFILE, allowed_backends=(profile.backend_id,), required_backend=profile.backend_id,
        profile_ref=profile.reference(), stages=(STAGE_TXT2IMG,), modes=profile.modes,
        controls=_controls(
            sampler=ControlPolicy(fixed, profile.sampler), scheduler=ControlPolicy(fixed, profile.scheduler),
            steps=_qwen_steps_policy(profile), cfg_scale=_qwen_cfg_policy(profile),
            vae=ControlPolicy(fixed, ""), geometry=_size_control(profile),
        ),
        features=_features(
            _UNSUPPORTED, negative_prompt=_SUPPORTED if profile.supports_negative_prompt else _UNSUPPORTED,
            lora=FeaturePolicy(
                Support.SUPPORTED, limit=profile.max_loras, stages=(STAGE_TXT2IMG,),
                compatibility_policy=LORA_POLICY_QWEN_20B_NAMED if profile.structural_transformer
                else LORA_POLICY_QWEN_21_NAMED,
            ) if profile.max_loras else _UNSUPPORTED,
        ),
        prompt_dialect=DIALECT_NATURAL_LANGUAGE,
        note=(f"{profile.display_name} runs on StableNew's own managed ComfyUI, one image per job, after StableNew "
              f"releases its own Forge/A1111 and SVD runtimes; ComfyUI is stopped after each job, so each job loads the "
              f"model again. "
              + (
                  _qwen_steps_policy(profile).reason + ", "
                  if profile.steps_range else f"Fixed {profile.steps} steps, "
              )
              + f"cfg {_qwen_cfg_policy(profile).value_text}; listed sizes are "
              + (
                  "the model card's own: 1328x1328, 1664x928, 928x1664, 1584x1056 and 1056x1584. "
                  if profile.structural_transformer and profile.version > 1
                  else "the 1-megapixel set (1024x1024 and six aspect ratios). "
              )
              + (
                  f"Other sizes run too ({profile.size_range.describe()}), with a warning above the listed ones. "
                  if profile.size_range else ""
              )
              + "Plain natural-language prompts only: "
              + ("a negative prompt is sent; " if profile.supports_negative_prompt else "no negative prompt, ")
              + (f"up to {profile.max_loras} LoRAs made for this model, no embeddings" if profile.max_loras
                 else "no LoRA, embeddings")
              + " or extra stages. Weights are never downloaded by StableNew. "
              + (
                  f"Requires {profile.text_encoder.filename} and {profile.vae.filename}. "
                  f"Licence: {profile.licence}. "
                  if profile.structural_transformer else "Non-commercial licence (Qwen Research License). "
              )
              + _qwen_fast_note(profile)),
        negative_prompt_note=profile.fast.negative_note if profile.fast else "",
    )  # fmt: skip


def _sdxl_policy(evidence: str) -> ModelPolicy:
    """Existing StableNew behavior for an SDXL-family checkpoint: nothing narrowed, nothing newly claimed qualified.

    ``comfyui`` is allowed for txt2img and img2img: the backend itself refuses hires fix, refiner, ADetailer,
    upscale and ControlNet there with guidance to switch to Forge (never a silent fallback)."""

    return ModelPolicy(
        policy_id=POLICY_ID_SDXL,
        family=FAMILY_SDXL,
        display_name="SDXL",
        evidence=evidence,
        allowed_backends=(FORGE_IMAGE_BACKEND_ID, A1111_IMAGE_BACKEND_ID, COMFY_IMAGE_BACKEND_ID),
        controls=_controls(),
        features=_features(
            _SUPPORTED, controlnet=_UNSUPPORTED
        ),  # the image path exposes no ControlNet
        prompt_dialect=DIALECT_WEIGHTED_TAGS,
    )


def sdxl_policy_with_evidence(evidence: str) -> ModelPolicy:
    """The ordinary SDXL policy carrying ``evidence`` (N1b: observed execution or an accepted unverified family).

    The capability contract is exactly the registry SDXL one; only the evidence tier differs.
    """

    if evidence not in SDXL_RUN_EVIDENCE:
        raise ValueError(f"'{evidence}' is not an SDXL run evidence tier")
    return _sdxl_policy(evidence)


def unclassified_policy(evidence: str = EVIDENCE_UNKNOWN) -> ModelPolicy:
    """The conservative projection for a checkpoint whose family evidence does not count (for example a name hint)."""

    return _unverified_policy(FAMILY_UNKNOWN, evidence)


def _unverified_policy(family: str, evidence: str) -> ModelPolicy:
    """Conservative projection: generic WebUI usability exactly as before, no capability claims, no family guess."""

    return ModelPolicy(
        policy_id=POLICY_ID_UNVERIFIED
        if family == FAMILY_UNKNOWN
        else f"{POLICY_ID_UNVERIFIED}:{family}",
        family=family,
        display_name="Unclassified model"
        if family == FAMILY_UNKNOWN
        else f"{family.upper()} (unqualified)",
        evidence=evidence,
        allowed_backends=(FORGE_IMAGE_BACKEND_ID, A1111_IMAGE_BACKEND_ID),
        controls=_controls(),
        features=_features(_UNVERIFIED, controlnet=_UNSUPPORTED),
        prompt_dialect=DIALECT_UNSPECIFIED,
    )
