"""PHONE-AI-SAY: the owner says what they want done with one picture or clip, and the right form opens.

The model picks one id from a list made here, from the phone's own actions for that item less what its model cannot
do, plus "none". Nothing is matched to a near name, and nothing is prepared or queued. ``assist.AssistHandler`` then
asks the ``rework_advice`` question for that action's form, with the same sentence.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from pathlib import Path
from typing import Any

from src.ai_assist.contracts import NO_ACTION, AssistRequest, SuggestionKind
from src.ai_assist.framing import ADVICE_RESERVED_MARKERS
from src.app.phone_control.assist_kept import IMAGE_SUFFIXES
from src.app.phone_control.plan import ActionRefused, ControlContext
from src.review.correction_advice import unavailable_rework

log = logging.getLogger(__name__)

#: The phone's ``ask`` and the ``for`` it goes with: no form is open yet.
ASK = "phone_action"
TARGET = "say"
TITLE = "Say what you want"

Lines = tuple[tuple[str, str], ...]

#: The phone's actions for a picture, and what each does in the words the model reads. An action the phone offers but
#: this list leaves out cannot be asked for by a sentence.
PICTURE_ACTIONS: Lines = (
    (
        "fix_face",
        "Repair the face in this picture, or any part of it such as the eyes or the mouth.",
    ),
    ("fix_hands", "Repair the hands or fingers in this picture."),
    ("fix_both", "Repair both the face and the hands in this picture."),
    ("more_like_this", "Make more pictures like this one, with the same prompt and new seeds."),
    ("another_model", "Make this picture again with a different checkpoint model."),
    (
        "aspect_ratio",
        "Change the shape of the picture: portrait, landscape, square or wider. The sentence may also say what to "
        "put in the new space.",
    ),
    (
        "prompt_tweak",
        "Add, remove or change something the picture shows, by changing the words of its prompt: a thing or a detail "
        "in it, an expression, the lighting, a colour, clothing, the background or the style.",
    ),
    ("make_video", "Animate this picture into a short video clip in which something moves."),
    ("storyboard_from_image", "Start a storyboard, a planned series of clips, from this picture."),
)
#: The same for a clip.
CLIP_ACTIONS: Lines = (
    (
        "continue_clip",
        "Make what happens next: a new clip that carries on from where this one ends. This is also how a clip is "
        "made longer.",
    ),
    (
        "rerun_clip",
        "Make this same clip again with changed motion words, preset or other settings, when no new take is asked for.",
    ),
    (
        "storyboard_from_clip",
        "Start a storyboard, a planned series of clips, that begins with this clip.",
    ),
    (
        "branch_take",
        "Make a new take: another version of this shot, kept beside this one in its storyboard.",
    ),
)
NONE_LINE = (
    NO_ACTION,
    "None of these: no action above does what the sentence asks. Editing the finished file is one such thing: "
    "playing it backwards, trimming it or changing its sound.",
)


def action_lines(context: ControlContext, path: Path) -> Lines:
    """What may be picked for this item. The PC alone decides it: the phone sends the item and the sentence."""

    if path.suffix.lower() not in IMAGE_SUFFIXES:
        return (*CLIP_ACTIONS, NONE_LINE)
    refused = _refused(context, path)
    return (*(line for line in PICTURE_ACTIONS if line[0] not in refused), NONE_LINE)


def _refused(context: ControlContext, path: Path) -> tuple[str, ...]:
    """The actions this picture's own model cannot run; none when it cannot be told (the action still refuses)."""

    if context.host is None:
        return ()
    try:
        _family, actions = unavailable_rework(context.host.image_baseline(path))
    except Exception as error:  # noqa: BLE001 - unknown: the PC still refuses when the action is asked for
        log.debug("The picture's model could not be judged (%s)", type(error).__name__)
        return ()
    return actions


def question(request_id: str, said: str, lines: Lines) -> AssistRequest:
    """The question that picks the action. The sentence is data for the model, refused if it poses as the frame."""

    if not said:
        raise ActionRefused("prompt_required")
    if any(marker in said for marker in ADVICE_RESERVED_MARKERS):
        raise ActionRefused("setting_invalid")
    try:
        return AssistRequest(
            request_id,
            SuggestionKind.PHONE_ACTION,
            content_class="sensitive",
            goal_text=said,
            action_lines=lines,
        )
    except ValueError as error:
        raise ActionRefused("setting_invalid") from error


def first_run(question: AssistRequest, request_id: str, done_by: str) -> AssistRequest:
    """The settings question for the picked action's form: a first run, not a second try. No earlier look or past
    ratings, only what the sentence asks beyond what the action does by itself."""

    return replace(
        question,
        request_id=request_id,
        first_run=True,
        done_by=done_by,
        advice_findings=(),
        kept_settings=(),
    )


def answer(action: str, lines: Lines, details: Any) -> dict[str, Any]:
    """The phone's answer before any settings: the action, and what could have been picked."""

    provider = details.get("provider")
    return {
        "action": action,
        "offered": [name for name, _line in lines if name != NO_ACTION],
        "suggestions": [],
        "by": provider if provider in ("local", "remote") else "",
        "preview": details.get("trust_tier") == "preview",
    }


__all__ = [
    "ASK",
    "CLIP_ACTIONS",
    "NONE_LINE",
    "PICTURE_ACTIONS",
    "TARGET",
    "TITLE",
    "action_lines",
    "answer",
    "first_run",
    "question",
]
