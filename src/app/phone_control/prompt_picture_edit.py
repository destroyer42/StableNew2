"""IMG-IDEOGRAM46-EDIT: the ``edit`` mode of the phone's ``prompt_edit`` action (Review's Ideogram 4.6 edit)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from src.app.phone_control import prompt_edit
from src.app.phone_control.descriptors import setting_set
from src.app.phone_control.plan import ActionRefused, CompiledAction, ControlContext
from src.app.phone_control.validate import plain_words
from src.image_backends.comfy_ideogram46_edit import check_edit_instruction, freeze_edit_source
from src.image_backends.comfy_ideogram46_profile import (
    IDEOGRAM46_EDIT_PROFILE,
    Ideogram46ProfileError,
)
from src.image_backends.model_policy_warnings import shown_model_warnings


def ideogram46_edit(
    context: ControlContext,
    path: Path,
    digest: str,
    words: Mapping[str, Any],
    requested: Mapping[str, Any],
    modes: tuple[str, ...],
) -> CompiledAction:
    """Review's Ideogram 4.6 edit; a picture it cannot take is refused in one plain sentence."""

    if requested:
        raise ActionRefused("setting_unknown")
    if words.get("negative"):
        raise ActionRefused("setting_invalid")
    empty = {"positive": "", "negative": ""}
    form = prompt_edit._editor(
        prompt_edit._descriptor_set(prompt_edit.EDIT, modes=modes),
        prompt_edit.EDIT,
        empty,
        negative_editable=False,
    )
    raw = words.get("positive") or ""
    if not isinstance(raw, str):
        raise ActionRefused("setting_invalid")
    try:
        source = freeze_edit_source(IDEOGRAM46_EDIT_PROFILE, path)
        if not raw.strip():
            raise ActionRefused("prompt_required", settings=form)  # the editor starts from this
        instruction, cut = plain_words(raw, prompt_edit.LIMITS["positive"])
        instruction = check_edit_instruction(IDEOGRAM46_EDIT_PROFILE, instruction)
    except Ideogram46ProfileError as error:
        why = setting_set(
            prompt_edit.ACTION,
            [],
            version=prompt_edit.SETTINGS_VERSION,
            action=prompt_edit.ACTION,
            hint=str(error)[:200],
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
    settings = {"mode": prompt_edit.EDIT, "positive": instruction}
    draft = context.host.compile_gateway_ideogram46_edit(
        path,
        digest,
        instruction=instruction,
        metadata=prompt_edit._recorded_as(settings, [prompt_edit._diff_line(change)]),
    )
    [job] = draft.records
    if job.positive_prompt != instruction:
        prompt_edit.log.error("A phone picture edit did not reach the compiled job")
        raise ActionRefused("compile_failed")
    return CompiledAction(
        tuple(draft.records),
        (
            f"Ideogram 4.6 changes this exact picture ({source.width}x{source.height}) as you say.",
            "The original stays as it is; the result is a new image in Reprocess.",
            f"Checkpoint {prompt_edit._model(job)}.",
        ),
        tuple(shown_model_warnings(job)),
        (
            prompt_edit.ACTION,
            prompt_edit.EDIT,
            str(job.base_model or ""),
            digest,
            prompt_edit._fingerprint(job),
        ),
        reprocess=True,
        kind="rework",
        require_current=draft.require_current,
        title="Edit with Ideogram 4.6",
        changes=(change,),
        settings=settings,
        settings_version=prompt_edit.SETTINGS_VERSION,
        adjustable=form,
    )
