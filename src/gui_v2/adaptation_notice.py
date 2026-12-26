"""Compact, content-free adaptation notice for the job Preview (PR-IMG-MODELS-159).

Toolkit-neutral and pure: it reads the frozen ``prompt_adaptation`` manifest (operation codes and counts, never prompt
text) of an already-compiled NJR and says in one short line what the compiler adapted or omitted for the target, so the
operator can see why the previewed prompt and settings differ from the authored ones. It decides nothing.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from src.pipeline.hires_steps_limit import HIRES_STEPS_SETTING
from src.pipeline.policy_warnings import (
    CODE_IMAGE_AUTOMATIC_CAPTION,
    CODE_IMAGE_SETTING_UNTESTED,
    PolicyWarning,
)

_PHRASES = {
    "global_positive_composed": "global positive composed into the prompt",
    "global_positive_not_applied": "global positive disabled (not applied)",
    "negative_prompt_dropped_unsupported": "negative prompt omitted",
    "global_negative_not_applied": "global negative omitted",
    "optimizer_not_applied": "prompt optimizer off",
    "weighted_attention_flattened": "weighted syntax flattened",
    "break_separator_normalized": "BREAK normalized",
    "positive_embedding_dropped_unsupported": "embeddings omitted",
    "negative_embedding_dropped_unsupported": "embeddings omitted",
    "lora_dropped_unsupported": "LoRAs omitted",
}
_LORA_WRONG_MODEL = "LoRA left out: made for another model"
#: Why a LoRA of unknown family was left out, and what the owner can do about it.
_LORA_LEFT_OUT = {
    "model_not_named": (
        "LoRA left out: its file does not say which model it was made for (to use it, add a <LoRA name>.civitai.info "
        "file next to it that names the model, then refresh the LoRA list)"
    ),
    "not_located": "LoRA left out: its file was not found, or two files share the name (refresh the LoRA list)",
    "conflicting": "LoRA left out: its file names more than one model (correct its .civitai.info file)",
}
#: Prompt channels the compiler cleared for the target (never their content), by the setting that carried them. The
#: global negative is deliberately absent: whether it was omitted by adaptation is stated by its own operation, so a
#: stored-but-disabled global negative is never described as omitted.
_CLEARED_PHRASES = {
    "negative_prompt": "negative prompt omitted",
    "global_positive_left_out": "global positive omitted",
}
_MAX_PHRASES = 5


def manifest_from_effective_configuration(evidence: Mapping[str, Any] | None) -> dict[str, Any]:
    """Adapt the generic builder's ``effective_configuration/1`` evidence to the same operation vocabulary."""

    if not isinstance(evidence, Mapping):
        return {}
    operations: list[dict[str, Any]] = [
        {"code": "profile_value_normalized", "details": dict(change)}
        for change in evidence.get("normalized") or ()
        if isinstance(change, Mapping)
    ]
    operations.extend(
        dict(operation)
        for operation in evidence.get("operations") or ()
        if isinstance(operation, Mapping)
    )
    status = str(evidence.get("global_positive") or "")
    if status == "composed":
        operations.append({"code": "global_positive_composed", "details": {}})
    elif status == "not_applied":
        operations.append({"code": "global_positive_not_applied", "details": {}})
    if str(evidence.get("global_negative") or "") == "omitted":
        operations.append({"code": "global_negative_not_applied", "details": {}})
    return {"operations": operations}


_NEGATIVE_CODES = ("negative_prompt_dropped_unsupported", "global_negative_not_applied")


def _negative_reason(operation: Mapping[str, Any]) -> str:
    details = operation.get("details")
    if operation.get("code") not in _NEGATIVE_CODES or not isinstance(details, Mapping):
        return ""
    return str(details.get("reason") or "").rstrip(".")


def negative_left_out(job: Any) -> str:
    """Why this compiled job leaves its negative words out, when its own settings decide it; else ``""``."""

    metadata = getattr(job, "extra_metadata", None) or {}
    manifest = metadata.get("prompt_adaptation") or manifest_from_effective_configuration(
        metadata.get("effective_configuration")
    )
    operations = manifest.get("operations") if isinstance(manifest, Mapping) else None
    for operation in operations or ():
        if isinstance(operation, Mapping) and (reason := _negative_reason(operation)):
            return f"{reason}."
    return ""


def compact_adaptation_notice(manifest: Mapping[str, Any] | None) -> str:
    """One short line for a ``prompt_adaptation`` manifest, or ``""`` when nothing was adapted."""

    if not isinstance(manifest, Mapping):
        return ""
    operations = manifest.get("operations")
    if not isinstance(operations, (list, tuple)):
        return ""
    phrases: list[str] = []
    settings: list[str] = []
    sizes: list[
        str
    ] = []  # named with their values and shown first, so a cut-off line never hides the swap
    lora_notes: list[str] = []  # shown right after the size, for the same reason
    for operation in operations:
        if not isinstance(operation, Mapping):
            continue
        code = str(operation.get("code") or "")
        if code == "profile_value_normalized":
            details = operation.get("details")
            details = details if isinstance(details, Mapping) else {}
            name = str(details.get("setting") or "")
            if name == "size":
                sizes.append(f"size {details.get('from')} \u2192 {details.get('to')}")
            elif name == HIRES_STEPS_SETTING:
                sizes.append(
                    f"hires steps {details.get('from')} \u2192 {details.get('to')} (the most allowed)"
                )
            elif details.get("cleared"):
                phrase = _CLEARED_PHRASES.get(name)
                if phrase and phrase not in phrases:
                    phrases.append(phrase)
            elif (
                name
                and not name.startswith(("global_", "apply_global_"))
                and name != "prompt_optimizer"
            ):
                settings.append(name)
            continue
        if code in {"lora_dropped_incompatible", "style_lora_dropped_incompatible"}:
            lora_notes.append(_LORA_WRONG_MODEL)
            continue
        if code in {"lora_dropped_unverified", "style_lora_dropped_unverified"}:
            details = operation.get("details")
            cause = str(details.get("cause") or "") if isinstance(details, Mapping) else ""
            lora_notes.append(_LORA_LEFT_OUT.get(cause, _LORA_LEFT_OUT["model_not_named"]))
            continue
        phrase = _negative_reason(operation) or _PHRASES.get(code)
        if phrase and phrase not in phrases:
            phrases.append(phrase)
    if settings:
        phrases.append("profile values set: " + ", ".join(dict.fromkeys(settings)))
    phrases[:0] = dict.fromkeys(
        sizes
        + [
            f"{lora_notes.count(note)} x {note}" if lora_notes.count(note) > 1 else note
            for note in lora_notes
        ]
    )
    if not phrases:
        return ""
    shown = phrases[:_MAX_PHRASES]
    extra = len(phrases) - len(shown)
    return "Adapted for target: " + "; ".join(shown) + (f"; +{extra} more" if extra else "")


def preview_warning_notice(warnings: Iterable[PolicyWarning]) -> str:
    """The job's own Preview warnings (automatic caption, untested size or setting), one line each, or ``""``."""

    shown = (CODE_IMAGE_AUTOMATIC_CAPTION, CODE_IMAGE_SETTING_UNTESTED)
    return "\n".join(
        f"Warning: {item.title} {item.fix}".strip() for item in warnings if item.code in shown
    )


def job_notice(job: Any) -> str:
    """What the model's saved recipe added to this job, what its model left out, then its pending warnings."""

    from src.pipeline.batch_extras_fit import LEFT_OUT_NOTICE_KEY
    from src.pipeline.policy_warnings import pending_warnings
    from src.pipeline.recipe_extras import record_extras_lines

    left_out = str((getattr(job, "extra_metadata", None) or {}).get(LEFT_OUT_NOTICE_KEY) or "")
    lines = [*record_extras_lines(job), left_out, preview_warning_notice(pending_warnings(job))]
    return "\n".join(line for line in lines if line)


__all__ = [
    "job_notice",
    "negative_left_out",
    "compact_adaptation_notice",
    "manifest_from_effective_configuration",
    "preview_warning_notice",
]
