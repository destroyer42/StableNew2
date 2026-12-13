"""PHONE-AI-SAY: the owner says what they want done with one picture or clip, and the right form opens.

The model picks one id from a list made here, from the phone's own actions for that item less what its model cannot
do, plus "none". Nothing is matched to a near name, and nothing is prepared or queued. ``assist.AssistHandler`` then
asks the ``rework_advice`` question for that action's form, with the same sentence.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any, Final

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
    (
        "fix_both",
        "Repair both the face and the hands, only when the sentence speaks of hands or fingers as well as the face.",
    ),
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
#: The way out offered with each list. A picture's is bare: playing backwards and length only concern a clip.
PICTURE_NONE = (NO_ACTION, "None of these: no action above does what the sentence asks.")
CLIP_NONE = (
    NO_ACTION,
    "None of these: no action above does what the sentence asks. Editing the finished file as it stands is one such "
    "thing: playing it backwards, trimming it or changing its sound. Wanting it longer, faster, slower or steadier "
    "is not: an action above makes the clip that way.",
)

#: What each action does when its form is left as it opens, told to the settings question: only what the sentence asks
#: beyond this is a setting. Not the picking description above. Where an action adds no words, movement or length of
#: its own, its line must say so, or what the sentence asks for is read as "just the action" and lost. How much a
#: redraw may change, how much work goes into it, and how fast or steadily something moves are asked for too.
_NO_SETTING = "The usual answer is an empty advice list."
_REPAIR = (
    "so saying only what to repair or what is wrong needs no setting. How much the redraw may change, or how much "
    "work goes into it, has to go into a setting."
)
_PACE = "how fast or steadily"
DONE_BY: Final[Mapping[str, str]] = {
    "fix_face": f"Left as it is, it repairs the face at its usual strength, {_REPAIR}",
    "fix_hands": f"Left as it is, it repairs the hands and fingers at its usual strength, {_REPAIR}",
    "fix_both": f"Left as it is, it repairs the face and hands at its usual strength, {_REPAIR}",
    "more_like_this": "Left as it is, it makes new pictures close to this one, so asking only for more of them needs "
    f"no setting. {_NO_SETTING}",
    "another_model": "Left as it is, it redoes this picture with a different model and adds nothing to its prompt. "
    "Asking only for another model needs no setting; what the sentence wants added, or how much the redraw may "
    "change, has to go into a setting.",
    "aspect_ratio": "Left as it is, it gives this picture the new shape and adds no particular thing to the new space. "
    "Asking only for the shape needs no setting; a thing the sentence wants there has to go into a setting.",
    "prompt_tweak": "On its own it changes nothing and adds no words, so what the sentence asks to add or change has "
    "to go into a setting.",
    "make_video": "Left as it is, it makes a clip from this picture but adds no words, movement or length of its own: "
    f"what should move, {_PACE}, or for how long has to go into a listed setting.",
    "storyboard_from_image": "Left as it is, it starts a storyboard from this picture, so asking only for that needs "
    f"no setting. {_NO_SETTING}",
    "continue_clip": "Left as it is, it makes the next part of this clip but adds no words, movement or length of its "
    f"own: what moves, {_PACE}, or for how long has to go into a listed setting, where one fits.",
    "rerun_clip": "Left as it is, it makes this clip again but adds no words, movement or length of its own: what "
    f"moves, {_PACE}, or for how long has to go into a listed setting, where one fits.",
    "storyboard_from_clip": "Left as it is, it starts a storyboard with this clip, so asking only for that needs no "
    f"setting. {_NO_SETTING}",
    "branch_take": "On its own it makes a new take of this shot and adds no words, movement or length, so what the "
    "sentence asks to change has to go into a setting.",
}


def action_lines(context: ControlContext, path: Path) -> Lines:
    """What may be picked for this item. The PC alone decides it: the phone sends the item and the sentence."""

    if path.suffix.lower() not in IMAGE_SUFFIXES:
        return (*CLIP_ACTIONS, CLIP_NONE)
    refused = _refused(context, path)
    return (*(line for line in PICTURE_ACTIONS if line[0] not in refused), PICTURE_NONE)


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


def first_run(question: AssistRequest, request_id: str, action: str) -> AssistRequest:
    """The settings question for the picked action's form: a first run, not a second try. No earlier look or past
    ratings, only what the sentence asks beyond what ``action`` does by itself."""

    return replace(
        question,
        request_id=request_id,
        first_run=True,
        done_by=DONE_BY[action],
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
    "CLIP_NONE",
    "DONE_BY",
    "PICTURE_ACTIONS",
    "PICTURE_NONE",
    "TARGET",
    "TITLE",
    "action_lines",
    "answer",
    "first_run",
    "question",
]
