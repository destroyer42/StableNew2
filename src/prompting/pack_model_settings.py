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

from src.image_backends.model_policy import (
    CONTROL_CFG,
    CONTROL_GEOMETRY,
    CONTROL_SAMPLER,
    CONTROL_SCHEDULER,
    CONTROL_STEPS,
    CONTROL_VAE,
    STAGE_ADETAILER,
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
    # LORA-ID-08: the face pass carries the LoRA tag, so it needs a face pass that takes LoRAs.
    "face_lora": ("lora", STAGE_ADETAILER),
    "global_negative_prompt": ("negative_prompt", None),
    "apply_global_negative_txt2img": ("negative_prompt", None),
}
#: Stages a pack run may switch, for the "N stages not used" line.
STAGES = (STAGE_ADETAILER, STAGE_UPSCALE)


@dataclass(frozen=True, slots=True)
class SettingsFit:
    #: Run settings this model does not use, in the order asked.
    hidden: tuple[str, ...] = ()
    #: ``(setting, value)`` for the hidden ones the model fixes (shown "Fixed: 9 steps, CFG 1").
    fixed: tuple[tuple[str, Any], ...] = ()


def _uses_feature(policy: ModelPolicy, feature: str, stage: str | None) -> bool:
    if stage is not None and stage not in policy.stages:
        return False
    if not policy.feature(feature, stage).supported:
        return False
    if feature == "lora" and stage is not None:  # the face pass needs the stage itself too
        return policy.feature("adetailer", stage).supported
    return True


def settings_fit(policy: ModelPolicy | None, keys: tuple[str, ...] | list[str]) -> SettingsFit:
    """What of ``keys`` (run setting names) ``policy`` does not use; unknown keys always apply."""

    if policy is None or not policy.explicit_capabilities:
        return SettingsFit()  # not identified: every setting, nothing converted
    hidden: list[str] = []
    fixed: list[tuple[str, Any]] = []
    for key in keys:
        if key in CONTROLS:
            control = policy.control(CONTROLS[key])
            if control.mode is ControlMode.CONFIGURABLE:
                continue
            hidden.append(key)
            if control.mode is ControlMode.FIXED and control.value not in (None, ""):
                value = control.value
                if CONTROLS[key] == CONTROL_GEOMETRY and isinstance(value, tuple | list):
                    value = value[0 if key == "width" else 1]
                fixed.append((key, value))
        elif key in FEATURES and not _uses_feature(policy, *FEATURES[key]):
            hidden.append(key)
    return SettingsFit(tuple(hidden), tuple(fixed))


def hidden_stages(policy: ModelPolicy | None) -> tuple[str, ...]:
    """The switchable stages this model does not run (the PC's "2 stages not used by this model")."""

    return tuple(key for key in settings_fit(policy, list(STAGES)).hidden)


def not_applied_text(labels: list[str]) -> str:
    """ "3 settings do not apply to this model: CFG, Sampler, Upscale." ("" for none)."""

    if not labels:
        return ""
    count = len(labels)
    verb = "does" if count == 1 else "do"
    return f"{count} setting{'s' if count != 1 else ''} {verb} not apply to this model: {', '.join(labels)}."


__all__ = [
    "CONTROLS",
    "FEATURES",
    "STAGES",
    "SettingsFit",
    "hidden_stages",
    "not_applied_text",
    "settings_fit",
]
