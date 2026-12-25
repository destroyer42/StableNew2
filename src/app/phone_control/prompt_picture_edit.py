"""The modes of the phone's ``prompt_edit`` action that are Review's edits of one picture: Klein, Ideogram 4.6, Qwen."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from src.app.phone_control import klein_engine, prompt_edit
from src.app.phone_control.descriptors import setting_set
from src.app.phone_control.plan import ActionRefused, CompiledAction, ControlContext
from src.app.phone_control.validate import plain_words
from src.image_backends import comfy_ideogram46_edit, comfy_qwen_edit
from src.image_backends.comfy_ideogram46_profile import IDEOGRAM46_EDIT_PROFILE
from src.image_backends.comfy_qwen_edit import QWEN_EDIT_PROFILE
from src.image_backends.forge_klein_lora import extract_lora_tags
from src.image_backends.forge_klein_profile import KleinProfileError, latest_klein_profile
from src.image_backends.image_backend_types import FORGE_IMAGE_BACKEND_ID
from src.image_backends.model_policy_warnings import shown_model_warnings
from src.pipeline.klein_edit_reprocess import check_klein_edit_source
from src.review.klein_edit_engine import engine_line


def _in_hint(reason: str) -> str:
    """``reason`` within a hint's 200 characters, never ending inside a file's name."""

    if len(reason) <= 200:
        return reason
    return reason[:189].rpartition(", ")[0] + " and more."


def _klein_reason(error: KleinProfileError, path: Path) -> str:
    """The PC's own reason without folders; when it is too long for a hint, without the profile's name before it."""

    reason = str(error).replace(str(path), path.name)
    if len(reason) > 200:
        reason = reason.partition(" cannot run this work: ")[2] or reason
    if len(reason) <= 200:
        return reason
    start = reason[:199]
    return (start.rpartition("; ")[0] or start.rpartition(" ")[0]) + "…"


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

    if mode == prompt_edit.KLEIN_EDIT:
        klein_engine.check(requested)
    elif requested:
        raise ActionRefused("setting_unknown")
    if words.get("negative"):
        raise ActionRefused("setting_invalid")
    qwen, klein = mode == prompt_edit.QWEN_EDIT, mode == prompt_edit.KLEIN_EDIT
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
    comfy = None  # a Klein edit on ComfyUI; ``None`` for Forge and for the other edits
    try:
        if qwen:
            source = comfy_qwen_edit.freeze_edit_source(QWEN_EDIT_PROFILE, path)
            comfy_qwen_edit.require_qwen_edit_files()
            width, height = source.width, source.height
        elif klein:
            comfy = klein_engine.take(context, path, requested)
            width, height = comfy.size if comfy else check_klein_edit_source(path, ["img2img"])
        else:
            source = comfy_ideogram46_edit.freeze_edit_source(IDEOGRAM46_EDIT_PROFILE, path)
            width, height = source.width, source.height
        if not raw.strip():
            raise ActionRefused("prompt_required", settings=form)  # the editor starts from this
        instruction, cut = plain_words(raw, prompt_edit.LIMITS["positive"])
        if qwen:
            instruction = comfy_qwen_edit.check_edit_instruction(QWEN_EDIT_PROFILE, instruction)
        elif not klein:
            instruction = comfy_ideogram46_edit.check_edit_instruction(
                IDEOGRAM46_EDIT_PROFILE, instruction
            )
        elif any(extract_lora_tags(instruction)):
            name = latest_klein_profile().display_name
            raise KleinProfileError(f"{name} takes no LoRA with an edit.")
    except KleinProfileError as error:  # the Ideogram and Qwen refusals are kinds of it
        why = setting_set(
            prompt_edit.ACTION,
            [],
            version=prompt_edit.SETTINGS_VERSION,
            action=prompt_edit.ACTION,
            hint=_klein_reason(error, path) if klein else _in_hint(str(error)),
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
    settings = {"mode": mode, "positive": instruction, **(comfy.settings if comfy else {})}
    compile_edit = (
        context.host.compile_gateway_qwen_edit
        if qwen
        else context.host.compile_gateway_klein_edit
        if klein
        else context.host.compile_gateway_ideogram46_edit
    )
    draft = compile_edit(
        path,
        digest,
        instruction=instruction,
        metadata=prompt_edit._recorded_as(settings, [prompt_edit._diff_line(change)]),
        **(comfy.compile_options if comfy else {}),
    )
    [job] = draft.records
    if job.positive_prompt != instruction:
        prompt_edit.log.error("A phone picture edit did not reach the compiled job")
        raise ActionRefused("compile_failed")
    notes = [comfy_qwen_edit.output_size_note(source)] if qwen else []
    if klein:
        notes = [*comfy.lines] if comfy else [engine_line(FORGE_IMAGE_BACKEND_ID)]
    editor_name = "Qwen" if qwen else "Klein" if klein else "Ideogram 4.6"
    return CompiledAction(
        tuple(draft.records),
        (
            f"{editor_name} changes this exact picture ({width}x{height}) as you say.",
            *(note for note in notes if note),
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
            *(comfy.identity if comfy else ()),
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
