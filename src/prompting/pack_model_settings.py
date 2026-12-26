"""PACK-MODEL-FIRST PMF-2: which of a pack run's settings and stages the chosen model uses (design sections 6 and 9).

One pure reading of ``ModelPolicy``: each run setting names the policy control or feature it belongs to, and the
policy alone says whether it applies. A control the policy fixes or does not support is not shown (its fixed value is
said in one line); a stage or feature it does not support is not shown. A model StableNew cannot identify (no explicit
position on every feature) shows every setting, as before. The phone's run settings and the PC's pack settings read
this, so they cannot disagree. Nothing is written, nothing is cleared: callers keep hidden values and only leave them
out of the job.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from src.image_backends.comfy_klein_profile import KLEIN_COMFY_FACE_PASS_PROFILE
from src.image_backends.model_policy import (
    CONTROL_CFG,
    CONTROL_GEOMETRY,
    CONTROL_SAMPLER,
    CONTROL_SCHEDULER,
    CONTROL_STEPS,
    CONTROL_VAE,
    FAMILY_IDEOGRAM4,
    FAMILY_SDXL,
    STAGE_ADETAILER,
    STAGE_IMG2IMG,
    STAGE_UPSCALE,
    ControlMode,
    ModelPolicy,
)

#: Run setting -> the policy control it is. Glue, not a rule: the policy decides.
CONTROLS: Mapping[str, str] = {
    "sampler": CONTROL_SAMPLER,
    "scheduler": CONTROL_SCHEDULER,
    "steps": CONTROL_STEPS,
    "cfg_scale": CONTROL_CFG,
    "vae": CONTROL_VAE,
    "width": CONTROL_GEOMETRY,
    "height": CONTROL_GEOMETRY,
}
#: Run setting -> (policy feature, the stage it runs in, or ``None`` for the whole job).
FEATURES: Mapping[str, tuple[str, str | None]] = {
    "adetailer": ("adetailer", STAGE_ADETAILER),
    "upscale": ("upscale", STAGE_UPSCALE),
    # The upscale card's own settings go with its stage; the hires model with the second pass.
    "upscale_mode": ("upscale", STAGE_UPSCALE),
    "upscaler": ("upscale", STAGE_UPSCALE),
    "upscaler_tile_size": ("upscale", STAGE_UPSCALE),
    "upscale_face_restorer": ("upscale", STAGE_UPSCALE),
    "hr_second_pass_model": ("hires", None),
    # LORA-ID-08: the face pass carries the LoRA tag, so it needs a face pass that takes LoRAs.
    "face_lora": ("lora", STAGE_ADETAILER),
    "global_negative_prompt": ("negative_prompt", None),
    "apply_global_negative_txt2img": ("negative_prompt", None),
}
#: KLEIN-FACE-PASS: the off-by-default switch, shown for FLUX.2 Klein on ComfyUI only.
KLEIN_FACE_PASS = "klein_face_pass"
#: EYE-REPAIR-PASS: the eye repair's switch, strength and words, for SDXL only.
EYE_REPAIR = "eye_repair"
EYE_STRENGTH = "eye_strength"
EYE_PROMPT = "eye_prompt"
EYE_NEGATIVE = "eye_negative"
EYE_KEYS = (EYE_REPAIR, EYE_STRENGTH, EYE_PROMPT, EYE_NEGATIVE)
#: The variation seed's two rows, and the families whose engine starts from one seed only.
_VARIATION_KEYS = ("subseed", "subseed_strength")
_ONE_SEED_FAMILIES = (FAMILY_IDEOGRAM4,)
#: Stages the PC may switch, for the "N stages not used" line. img2img has no policy feature: ``policy.stages`` alone
#: says whether the model runs it.
STAGES = (STAGE_IMG2IMG, STAGE_ADETAILER, STAGE_UPSCALE)


@dataclass(frozen=True, slots=True)
class SettingsFit:
    #: Run settings this model does not use, in the order asked.
    hidden: tuple[str, ...] = ()
    #: ``(setting, value)`` for the hidden ones the model fixes (shown "Fixed: 9 steps, CFG 1").
    fixed: tuple[tuple[str, Any], ...] = ()


def _uses_feature(policy: ModelPolicy, feature: str, stage: str | None) -> bool:
    if stage is None:
        return policy.feature(feature).supported
    # A stage's own feature names the stages it may follow (Z-Image: a face pass after txt2img), not itself, so it is
    # asked without a stage; ``policy.stages`` says whether the model runs it.
    if stage not in policy.stages or not policy.feature(stage).supported:
        return False
    return feature == stage or policy.feature(feature, stage).supported


def settings_fit(policy: ModelPolicy | None, keys: tuple[str, ...] | list[str]) -> SettingsFit:
    """What of ``keys`` (run setting names) ``policy`` does not use; unknown keys always apply."""

    klein = policy is not None and policy.policy_id == KLEIN_COMFY_FACE_PASS_PROFILE.profile_id
    if policy is None or not policy.explicit_capabilities:
        # not identified: every setting, nothing converted
        return SettingsFit(tuple(key for key in keys if key == KLEIN_FACE_PASS and not klein))
    hidden: list[str] = []
    fixed: list[tuple[str, Any]] = []
    for key in keys:
        if key in CONTROLS:
            control = policy.control(CONTROLS[key])
            if control.mode is ControlMode.CONFIGURABLE:
                continue
            hidden.append(key)
            if control.mode is ControlMode.FIXED and control.value not in (None, ""):
                value = control.value if control.at_steps is None else control.value_text
                if CONTROLS[key] == CONTROL_GEOMETRY and isinstance(value, tuple | list):
                    value = value[0 if key == "width" else 1]
                fixed.append((key, value))
        elif key == KLEIN_FACE_PASS:
            if not klein:
                hidden.append(key)
        elif key in EYE_KEYS:
            if policy.family != FAMILY_SDXL:
                hidden.append(key)
        elif key in _VARIATION_KEYS:
            if policy.family in _ONE_SEED_FAMILIES:
                hidden.append(key)
        elif key == STAGE_ADETAILER and klein:
            continue  # shown: its Klein switch lets the stage run
        elif key == STAGE_IMG2IMG:
            if key not in policy.stages:
                hidden.append(key)
        elif key in FEATURES and not _uses_feature(policy, *FEATURES[key]):
            hidden.append(key)
    return SettingsFit(tuple(hidden), tuple(fixed))


def panel_keys() -> list[str]:
    """The run settings that have a row of their own on the PC's Base Generation panel."""

    return [*CONTROLS, *_VARIATION_KEYS]


def hidden_stages(policy: ModelPolicy | None) -> tuple[str, ...]:
    """The switchable stages this model does not run (the PC's "2 stages not used by this model")."""

    return tuple(key for key in settings_fit(policy, list(STAGES)).hidden)


def uses_global_negative(policy: ModelPolicy | None) -> bool:
    """Whether the global negative prompt reaches this model's jobs (compile reads the same two policy facts)."""

    if policy is None or not policy.explicit_capabilities:
        return True
    return policy.feature("negative_prompt").supported and policy.global_negative_applies


def unused_stages_text(count: int) -> str:
    """ "2 stages not used by this model" ("" for none)."""

    return f"{count} stage{'s' if count != 1 else ''} not used by this model" if count else ""


def fixed_text(fixed: tuple[tuple[str, Any], ...]) -> str:
    """ "Fixed: 9 steps, CFG 1, Euler / Beta." from ``SettingsFit.fixed`` ("" for none)."""

    values = dict(fixed)
    parts: list[str] = []
    if "steps" in values:
        parts.append(f"{values['steps']} steps")
    if "cfg_scale" in values:
        cfg = values["cfg_scale"]
        parts.append(f"CFG {cfg}" if isinstance(cfg, str) else f"CFG {cfg:g}")
    names = [str(values[key]) for key in ("sampler", "scheduler") if key in values]
    if names:
        parts.append(" / ".join(names))
    if "width" in values and "height" in values:
        parts.append(f"{values['width']} x {values['height']}")
    if "vae" in values:
        parts.append(f"VAE {values['vae']}")
    return f"Fixed: {', '.join(parts)}." if parts else ""


def not_applied_text(labels: list[str]) -> str:
    """ "3 settings do not apply to this model: CFG, Sampler, Upscale." ("" for none)."""

    if not labels:
        return ""
    count = len(labels)
    verb = "does" if count == 1 else "do"
    return f"{count} setting{'s' if count != 1 else ''} {verb} not apply to this model: {', '.join(labels)}."


__all__ = [
    "CONTROLS",
    "EYE_KEYS",
    "FEATURES",
    "KLEIN_FACE_PASS",
    "STAGES",
    "SettingsFit",
    "fixed_text",
    "hidden_stages",
    "not_applied_text",
    "panel_keys",
    "settings_fit",
    "unused_stages_text",
    "uses_global_negative",
]
