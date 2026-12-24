"""IMG-IDEOGRAM46-EDIT: the ``edit`` mode of the phone's ``prompt_edit`` action (Review's Ideogram 4.6 edit)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from src.app.phone_control import prompt_edit
from src.app.phone_control.descriptors import setting_set
from src.app.phone_control.plan import ActionRefused, CompiledAction, ControlContext
from src.app.phone_control.validate import plain_words
from src.image_backends import comfy_ideogram46_edit, comfy_qwen_edit
from src.image_backends.comfy_ideogram46_profile import (
    IDEOGRAM46_EDIT_PROFILE,
    Ideogram46ProfileError,
)
from src.image_backends.comfy_qwen_edit import QWEN_EDIT_PROFILE, QwenEditProfileError
from src.image_backends.model_policy_warnings import shown_model_warnings


def _in_hint(reason: str) -> str:
    """``reason`` within a hint's 200 characters, never ending inside a file's name."""

    if len(reason) <= 200:
        return reason
    return reason[:189].rpartition(", ")[0] + " and more."


def picture_edit(
    mode: str,
    context: ControlContext,
    path: Path,
    digest: str,
    words: Mapping[str, Any],
    requested: Mapping[str, Any],
    modes: tuple[str, ...],
) -> CompiledAction:
    """Review's edit named by ``mode``; a picture it cannot take is refused in one plain sentence."""

    if requested:
        raise ActionRefused("setting_unknown")
    if words.get("negative"):
        raise ActionRefused("setting_invalid")
    qwen = mode == prompt_edit.QWEN_EDIT
    empty = {"positive": "", "negative": ""}
    form = prompt_edit._editor(
        prompt_edit._descriptor_set(mode, modes=modes),
        mode,
        empty,
        negative_editable=False,
    )
    raw = words.get("positive") or ""
    if not isinstance(raw, str):
        raise ActionRefused("setting_invalid")
    try:
        if qwen:
            source = comfy_qwen_edit.freeze_edit_source(QWEN_EDIT_PROFILE, path)
            comfy_qwen_edit.require_qwen_edit_files()
        else:
            source = comfy_ideogram46_edit.freeze_edit_source(IDEOGRAM46_EDIT_PROFILE, path)
        if not raw.strip():
            raise ActionRefused("prompt_required", settings=form)  # the editor starts from this
        instruction, cut = plain_words(raw, prompt_edit.LIMITS["positive"])
        instruction = (
            comfy_qwen_edit.check_edit_instruction(QWEN_EDIT_PROFILE, instruction)
            if qwen
            else comfy_ideogram46_edit.check_edit_instruction(IDEOGRAM46_EDIT_PROFILE, instruction)
        )
    except (Ideogram46ProfileError, QwenEditProfileError) as error:
        why = setting_set(
            prompt_edit.ACTION,
            [],
            version=prompt_edit.SETTINGS_VERSION,
            action=prompt_edit.ACTION,
            hint=_in_hint(str(error)),
        )
        raise ActionRefused("setting_invalid", settings=why) from error
    change = {
        "key": "positive",
        "label": "Edit",
        "from": "",
        "to": prompt_edit._brief([instruction]),
    }
    if cut:
        change["note"] = "clamped"
    settings = {"mode": mode, "positive": instruction}
    compile_edit = (
        context.host.compile_gateway_qwen_edit
        if qwen
        else context.host.compile_gateway_ideogram46_edit
    )
    draft = compile_edit(
        path,
        digest,
        instruction=instruction,
        metadata=prompt_edit._recorded_as(settings, [prompt_edit._diff_line(change)]),
    )
    [job] = draft.records
    if job.positive_prompt != instruction:
        prompt_edit.log.error("A phone picture edit did not reach the compiled job")
        raise ActionRefused("compile_failed")
    size_note = comfy_qwen_edit.output_size_note(source) if qwen else ""
    return CompiledAction(
        tuple(draft.records),
        (
            f"{'Qwen' if qwen else 'Ideogram 4.6'} changes this exact picture ({source.width}x{source.height}) as you say.",
            *([size_note] if size_note else []),
            "The original stays as it is; the result is a new image in Reprocess.",
            f"Checkpoint {prompt_edit._model(job)}.",
        ),
        tuple(shown_model_warnings(job)),
        (
            prompt_edit.ACTION,
            mode,
            str(job.base_model or ""),
            digest,
            prompt_edit._fingerprint(job),
        ),
        reprocess=True,
        kind="rework",
        require_current=draft.require_current,
        title=prompt_edit.MODES[mode],
        changes=(change,),
        settings=settings,
        settings_version=prompt_edit.SETTINGS_VERSION,
        adjustable=form,
    )
