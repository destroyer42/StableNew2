"""The model policy of the Qwen edit (QWEN-EDIT-APP); ``model_policy.policy_for_profile`` answers with it."""

from __future__ import annotations

from src.image_backends.comfy_qwen_edit import QwenEditProfile, qwen_edit_policy_note
from src.image_backends.model_policy import (
    _UNSUPPORTED,
    DIALECT_NATURAL_LANGUAGE,
    EVIDENCE_PROFILE,
    FAMILY_QWEN_IMAGE,
    STAGE_IMG2IMG,
    ControlMode,
    ControlPolicy,
    ModelPolicy,
    _controls,
    _features,
)


def qwen_edit_policy(profile: QwenEditProfile) -> ModelPolicy:
    """Qwen Image Edit 2511 on the managed Comfy backend (QWEN-EDIT-APP): one edit of one picture, fixed sampling."""

    fixed = ControlMode.FIXED
    return ModelPolicy(
        policy_id=profile.profile_id,
        family=FAMILY_QWEN_IMAGE,
        display_name=profile.display_name,
        evidence=EVIDENCE_PROFILE,
        allowed_backends=(profile.backend_id,),
        required_backend=profile.backend_id,
        profile_ref=profile.reference(),
        stages=(STAGE_IMG2IMG,),
        modes=profile.modes,
        controls=_controls(
            sampler=ControlPolicy(fixed, profile.sampler),
            scheduler=ControlPolicy(fixed, profile.scheduler),
            steps=ControlPolicy(fixed, profile.steps),
            cfg_scale=ControlPolicy(fixed, profile.cfg_scale),
            vae=ControlPolicy(fixed, ""),
        ),
        features=_features(_UNSUPPORTED, lora=_UNSUPPORTED),
        prompt_dialect=DIALECT_NATURAL_LANGUAGE,
        note=qwen_edit_policy_note(profile),
    )
