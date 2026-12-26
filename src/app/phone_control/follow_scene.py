"""COMPOSE-SCENE-FORM on the phone: the optional setting picture of Follow a movement.

``follow`` checks and prepares the clip as always. With a setting the job it queues is another: the still that puts the
person into the setting (``scene_clip_service``), carrying the clip's form; the PC makes the clip from that still when it
is ready, as it does for its own form. The movement is therefore prepared without lining it up with the start picture.

The setting is named by its id and digest beside the clip's own settings, and only by a phone whose gateway lists
``follow_setting`` and whose PC says it is ``offered``. It is not part of the published settings set: an older phone, or a
recipe, would show it as two text boxes.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from src.app.phone_control.clip_assembly import Clip
from src.app.phone_control.item_files import resolve_item
from src.app.phone_control.plan import (
    ActionRefused,
    CompiledAction,
    ControlContext,
    Section,
    SectionSource,
)
from src.app.review_gateway_protocol import ActionInput
from src.controller.scene_clip_service import SCENE_LINES, scene_clip_request
from src.image_backends import comfy_qwen_edit
from src.image_backends.comfy_qwen_edit import QWEN_EDIT_PROFILE, QwenEditProfileError
from src.utils.review_gateway_flags import FOLLOW_SETTING
from src.video.motion_alignment_support import OUTCOME_FIELD

if TYPE_CHECKING:
    from src.app.phone_control.follow import _Done

ID_KEY: Final = "setting_library_id"
SHA_KEY: Final = "setting_sha256"

#: ``refuse(code, why)`` of the Follow handler.
Refuse = Callable[[str, str], ActionRefused]


@dataclass(frozen=True, slots=True)
class Setting:
    path: Path
    library_id: str
    sha256: str


def offered() -> bool:
    """Whether this PC can make the still: its ComfyUI has the edit's files."""

    return comfy_qwen_edit.qwen_edit_files_problem() is None


def section_source() -> SectionSource:
    return SectionSource(
        lambda: (Section(FOLLOW_SETTING, {"offered": offered()}),),
        build_every=60.0,
        feature=FOLLOW_SETTING,
    )


def take(
    context: ControlContext, options: ActionInput, refuse: Refuse
) -> tuple[Setting | None, ActionInput]:
    """``(the setting asked for or None, the clip's own options)``."""

    asked = {key: value for key, value in options.settings if key in (ID_KEY, SHA_KEY)}
    if not asked:
        return None, options
    item, digest = asked.get(ID_KEY), asked.get(SHA_KEY)
    if not (isinstance(item, str) and item and isinstance(digest, str) and digest):
        raise ActionRefused("setting_invalid")
    if options.variants is not None:
        raise ActionRefused("operation_unsupported")  # one still, one clip
    if context.ledger is None or context.output_root is None or context.host is None:
        raise ActionRefused("control_unavailable")
    try:
        path, _ = resolve_item(context.ledger, context.output_root, item, digest)
    except ActionRefused as error:
        changed = error.detail == "source_changed"
        raise refuse("setting_changed" if changed else "setting_missing", "") from error
    kept = tuple((key, value) for key, value in options.settings if key not in asked)
    return Setting(path, item, digest), replace(options, settings=kept)


def first_the_still(
    context: ControlContext,
    setting: Setting,
    done: _Done,
    form: Mapping[str, Any],
    clip: Clip,
    refuse: Refuse,
    *,
    lined: bool,
) -> Clip:
    """``clip`` with the still's job in place of its own; ``done.start`` is the person and ``form`` the clip's, for the PC to
    submit later.

    ``lined``: line the movement up with the still, so that the start picture was not lined up is no choice to keep.
    """

    path, prepared = done.start, done.prepared
    try:
        comfy_qwen_edit.require_qwen_edit_files()
        comfy_qwen_edit.freeze_edit_source(QWEN_EDIT_PROFILE, path)
        comfy_qwen_edit.freeze_edit_setting(setting.path)
    except QwenEditProfileError as error:
        raise refuse("setting_unusable", str(error)) from error
    kept = {key: value for key, value in form.items() if not (lined and key == OUTCOME_FIELD)}
    whole = prepared.whole is not None
    request = scene_clip_request(
        kept,
        window=None if whole else prepared.window,
        whole=prepared.window if whole else None,
    )
    draft = context.host.compile_gateway_scene_still(path, done.start_sha, setting.path, request)
    [still] = draft.records
    clip_current = clip.require_current

    def require_current() -> None:
        clip_current()
        draft.require_current()

    return replace(
        clip,
        record=still,
        require_current=require_current,
        identity=(*clip.identity, "setting", setting.sha256),
        values={**clip.values, ID_KEY: setting.library_id, SHA_KEY: setting.sha256},
        shown={**clip.shown, ID_KEY: "the picture you chose"},
        was={**clip.was, ID_KEY: ("", "")},
    )


def as_still(compiled: CompiledAction) -> CompiledAction:
    """What is admitted is a picture's job, as for every edit of a picture."""

    return replace(compiled, kind="rework", reprocess=True)


__all__ = [
    "ID_KEY",
    "SCENE_LINES",
    "SHA_KEY",
    "Setting",
    "as_still",
    "first_the_still",
    "offered",
    "section_source",
    "take",
]
