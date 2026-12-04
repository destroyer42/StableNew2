"""PHONE-BATCH PB-3b: the word edits of Tweak prompt for many pictures (settings of ``prompt_edit``).

Every picture has its own prompt, so a batch sends *edits*, not a replacement prompt: ``replace_from`` and
``replace_to`` (one word or phrase), ``remove``, ``add`` (comma-separated terms) and ``negative_add``. The PC applies
them to each picture's recorded prompt (``src/review/prompt_ops.py``); the phone never rewrites a prompt itself. This
module only reads the request and applies the operations to the prompts ``prompt_edit`` has read. Nothing here builds
or admits a job.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from src.app.phone_control.plan import ActionRefused
from src.app.phone_control.validate import SettingError, plain_words
from src.review.prompt_ops import PromptEdits, edit_negative, edit_positive, split_terms

#: The settings keys of one edit, and the longest value of each (a longer one is refused, never cut).
EDIT_LIMITS = {
    "replace_from": 200,
    "replace_to": 200,
    "remove": 1000,
    "add": 1000,
    "negative_add": 1000,
}
#: The most terms one list may hold.
MAX_TERMS = 50
#: ``prompt_edit``'s own bounds for a whole prompt (the same numbers as ``prompt_edit.LIMITS``).
PROMPT_LIMITS = {"positive": 4000, "negative": 2000}
#: At most this many of a picture's notes ("not found") are said in its summary.
MAX_NOTES = 3


def _words(settings: Mapping[str, Any], key: str) -> str:
    raw = settings.get(key, "")
    if not isinstance(raw, str):
        raise ActionRefused("setting_invalid")
    if len(raw) > EDIT_LIMITS[key]:
        raise ActionRefused("setting_invalid")  # refused, never cut: the owner sees what was sent
    try:
        text, _cut = plain_words(raw, EDIT_LIMITS[key])
    except SettingError as error:  # a tag that names a file is refused as everywhere else
        raise ActionRefused(error.code) from error
    return text


def _terms(settings: Mapping[str, Any], key: str) -> tuple[str, ...]:
    found = tuple(split_terms(_words(settings, key)))
    if len(found) > MAX_TERMS:
        raise ActionRefused("setting_invalid")
    return found


def take_edits(settings: Mapping[str, Any]) -> tuple[PromptEdits | None, dict[str, Any]]:
    """``(the edits, the settings without them)``; ``None`` when the request names none of the edit keys."""

    named = [key for key in EDIT_LIMITS if key in settings]
    rest = {key: value for key, value in settings.items() if key not in EDIT_LIMITS}
    if not named:
        return None, rest
    old, new = _words(settings, "replace_from"), _words(settings, "replace_to")
    if "," in old or "\n" in old:  # a phrase inside one term: it can never match across two
        raise ActionRefused("setting_invalid")
    if new and not old:
        raise ActionRefused("setting_invalid")
    edits = PromptEdits(
        old,
        new,
        _terms(settings, "remove"),
        _terms(settings, "add"),
        _terms(settings, "negative_add"),
    )
    if not edits:
        raise ActionRefused("no_change")
    return edits, rest


def edited_words(
    edits: PromptEdits, recorded: Mapping[str, str], negative_editable: bool
) -> tuple[dict[str, str], list[str]]:
    """``({"positive"/"negative": the whole new prompt}, notes)`` for one picture's recorded prompts.

    Only a prompt the edits change is returned. Refuses ``no_change`` when none is, ``prompt_required`` when every
    word of the prompt would go, and ``setting_invalid`` for a result over the prompt's bound (never cut).
    """

    notes: list[str] = []
    found: dict[str, str] = {}
    if edits.replace_from or edits.remove or edits.add:
        edited = edit_positive(recorded["positive"], edits)
        notes += edited.notes
        if edited.changed:
            found["positive"] = edited.text
    if edits.negative_add:
        if not negative_editable:
            notes.append("Negative prompt: set by this model")
        else:
            edited = edit_negative(recorded["negative"], edits)
            if edited.changed:
                found["negative"] = edited.text
    if not found:
        raise ActionRefused("no_change")
    if "positive" in found and not found["positive"].strip():
        raise ActionRefused("prompt_required")
    for name, text in found.items():
        if len(text) > PROMPT_LIMITS[name]:
            raise ActionRefused("setting_invalid")
    return found, notes[:MAX_NOTES]


__all__ = ["EDIT_LIMITS", "MAX_NOTES", "edited_words", "take_edits"]
