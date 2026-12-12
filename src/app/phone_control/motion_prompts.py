"""MOTION-PROMPTS on the phone: the ``motion_prompts`` section and the ``assist`` ask ``motion_ideas``.

* The ``motion_prompts`` section is the shared list (``src.app.motion_prompts.source_for``): the operator's saved
  motion prompts (clip recipes with motion words, P5's store) and the motion phrases of clips that worked, ranked.
  A star on the phone saves through P5's ``recipe_save`` (``for: make_video``, ``values: {motion}``); nothing here
  writes.
* ``assist`` with ``ask: motion_ideas`` (P7's control and its asynchronous answer) asks the AI for 1 to 3 motion
  phrases for the item: a picture (Make a clip), a clip's last frame (Again with changes, Continue) or the frame a
  take started from (Branch take), with a few saved and kept phrases as style examples. The answer is P7's suggestion shape, each ``{values: {motion}}``,
  checked again here. Nothing is queued.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from src.ai_assist.contracts import MAX_MOTION_IDEAS, AssistOutcome, AssistRequest
from src.app.phone_control.plan import ActionRefused, ControlContext, Section
from src.app.phone_control.validate import SettingError, validate_settings
from src.app.review_gateway_protocol import encode_json
from src.video.motion_intent import MOTION_PHRASE_MAX
from src.video.motion_prompt_ideas import (
    MotionIdea,
    MotionPromptSource,
    clip_picture,
    ideas_request,
    picture_of,
    suggested_ideas,
)

log = logging.getLogger(__name__)

SECTION = "motion_prompts"
ASK = "motion_ideas"
#: The clip forms that have a motion field (Continue's words box is filled with the same text) and Branch take's
#: words box.
TARGETS = frozenset({"make_video", "rerun_clip", "continue_clip", "branch_take"})
MAX_SECTION_BYTES = 60 * 1024 - 512
_VIDEO_SUFFIXES = frozenset({".mp4", ".webm"})
#: The one setting an idea fills, checked like a phone request (``clip_sets._words_entry``'s bound).
MOTION_SPEC: Mapping[str, Any] = {
    "key": "motion",
    "label": "Motion words",
    "kind": "text",
    "max_length": MOTION_PHRASE_MAX,
    "default": "",
}


# -- the section ----------------------------------------------------------------------------------------------------


def _saved(idea: MotionIdea) -> dict[str, Any]:
    return {
        "text": idea.text,
        "name": " ".join(idea.name.replace("/", " ").replace("\\", " ").split())[:60] or "Saved",
        "id": idea.recipe_id,
        "revision": max(1, idea.revision),
    }


def _kept(idea: MotionIdea) -> dict[str, Any]:
    found: dict[str, Any] = {"text": idea.text, "kept": idea.kept, "tried": idea.tried}
    if idea.rating is not None:
        found["rating"] = round(idea.rating, 1)
    return found


def motion_prompts_section(source: MotionPromptSource) -> Section:
    """Saved and kept-clip motion prompts within the section's bounds (the last of each list go first)."""

    saved = [_saved(idea) for idea in source.saved() if idea.recipe_id]
    kept = [_kept(idea) for idea in source.kept()]
    body: dict[str, Any] = {"can_save": source.can_save(), "saved": saved, "kept": kept}
    truncated = False
    while (saved or kept) and len(encode_json(body)) > MAX_SECTION_BYTES:
        truncated = True
        (kept if len(kept) >= len(saved) else saved).pop()
    return Section(SECTION, body, truncated)


# -- the AI ask -----------------------------------------------------------------------------------------------------


def _clip_job(context: ControlContext, path: Path) -> str:
    from src.app.site_media_files import SiteOutputError
    from src.app.site_phone_continue import published_clip_job

    try:
        return published_clip_job(context.repository, path)
    except SiteOutputError as refused:
        raise ActionRefused("operation_unsupported") from refused


def _clip_prompt(context: ControlContext, job_id: str) -> str:
    from src.video.motion_rerun import RerunRefused, load_snapshot

    try:
        return load_snapshot(context.repository, job_id).prompt
    except RerunRefused:
        return ""


def _examples(context: ControlContext) -> tuple[str, ...]:
    """The operator's saved and kept phrases for the ask; none without an app, or when they cannot be read."""

    if context.app is None:
        return ()
    from src.app.motion_prompts import source_for

    try:
        return source_for(context.app).examples()
    except Exception as error:  # noqa: BLE001 - examples never block an ask
        log.debug("No example phrases for motion ideas (%s)", type(error).__name__)
        return ()


def _start_picture(context: ControlContext, job_id: str) -> bytes:
    """The picture a branch of the take that made ``job_id`` starts from. Refused when the clip is no take."""

    from src.app.site_phone_continue import phone_storyboard_service
    from src.controller.continue_clip import (
        ContinueRefused,
        branch_start_picture,
        inspect_continuation,
    )
    from src.video.storyboard_tree import StoryboardTreeError

    if context.output_root is None:
        raise ActionRefused("video_unavailable")
    service = phone_storyboard_service(context.repository, context.output_root, lambda: None)
    try:
        return picture_of(branch_start_picture(service, inspect_continuation(service, job_id)))
    except (ContinueRefused, StoryboardTreeError) as error:
        raise ActionRefused("not_a_take") from error


def question(
    context: ControlContext, item: tuple[Path, str], request_id: str, target: str = ""
) -> AssistRequest:
    """The AI request for the item: a picture as it is, a clip by its last frame, or for ``branch_take`` by the frame
    the take started from. Refused when there is no picture."""

    path = item[0]
    prompt = ""
    try:
        if path.suffix.lower() in _VIDEO_SUFFIXES:
            if context.repository is None:
                raise ActionRefused("video_unavailable")
            job_id = _clip_job(context, path)
            if target == "branch_take":
                picture = _start_picture(context, job_id)
            else:
                picture = clip_picture(context.repository, job_id)
            prompt = _clip_prompt(context, job_id)
        else:
            picture = picture_of(path)
            if context.host is not None:
                try:
                    prompt = str(context.host.image_baseline(path).get("prompt") or "")
                except Exception as error:  # noqa: BLE001 - a picture without a recipe still has a picture
                    log.debug("The picture's prompt could not be read (%s)", type(error).__name__)
    except (OSError, ValueError) as error:
        log.info("No picture for motion ideas (%s)", type(error).__name__)
        raise ActionRefused("operation_unsupported") from error
    try:
        return ideas_request(request_id, prompt, picture, _examples(context))
    except ValueError as error:
        raise ActionRefused("setting_invalid") from error


def suggestions(outcome: AssistOutcome, request_id: str, target: str) -> list[dict[str, Any]]:
    """The answer as P7's suggestions, each motion words checked like a phone request. Pure."""

    why = {
        "make_video": "For this picture.",
        "branch_take": "For the frame this take started from.",
    }.get(target, "For this clip's last frame.")
    found: list[dict[str, Any]] = []
    for idea in suggested_ideas(outcome, request_id):
        try:
            checked = validate_settings({"settings": [dict(MOTION_SPEC)]}, {"motion": idea.text})
        except SettingError:
            continue
        words = checked.values.get("motion")
        if isinstance(words, str) and words:
            found.append({"values": {"motion": words}, "label": words[:200], "why": why})
        if len(found) >= MAX_MOTION_IDEAS:
            break
    return found


__all__ = [
    "ASK",
    "MOTION_SPEC",
    "SECTION",
    "TARGETS",
    "motion_prompts_section",
    "question",
    "suggestions",
]
