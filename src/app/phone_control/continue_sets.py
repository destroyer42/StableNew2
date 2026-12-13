"""CONT-EDIT: the Continue sheet's settings (``docs/work_packages/CONT-EDIT_continue_sheet_design.md``).

The scene prompt, negative prompt and motion words a phone may edit, which frame to continue from, and the length.
A prepare's ``receipt.settings`` carries the clip's own words as extra ``value`` and ``cut`` members (as ``prompt_edit``
does), so the sheet is filled with what the PC would use; words left as they were sent keep the clip's full text.
Pure functions.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from src.app.phone_control.descriptors import choice_entry, entry, setting_set
from src.app.phone_control.prompt_edit import diff_words, shown_words, unchanged_words
from src.app.phone_control.validate import SettingError, plain_words
from src.video.handoff_frame import DEFAULT_PICK, PICK_AT, PICK_LAST, PICK_SHARPEST

ACTION: Final = "continue_clip"
#: The words a phone may edit, with the longest it may send (OD-E4 for ``motion``, at most
#: ``motion_intent.MOTION_RECORD_MAX``).
WORD_LIMITS: Final[Mapping[str, int]] = {"prompt": 4000, "negative": 4000, "motion": 1000}
WORD_LABELS: Final[Mapping[str, str]] = {
    "prompt": "Scene prompt",
    "negative": "Negative prompt",
    "motion": "Motion",
}
PICK_LABELS: Final[Mapping[str, str]] = {
    PICK_SHARPEST: "Sharpest near end",
    PICK_LAST: "Last frame",
    PICK_AT: "This frame",
}
#: The longest time of a published video a phone may name, in seconds.
FRAME_S_MAX: Final = 3600
#: A summary change's longest side (the schema's bound).
_SHOWN: Final = 200


@dataclass(frozen=True)
class ContinueAsk:
    """What the phone asked beside the length: the words as it sent them, the hand-off and the helper slots."""

    words: Mapping[str, Any] = field(default_factory=dict)
    pick: str = DEFAULT_PICK
    at_seconds: float | None = None
    #: RECIPES-2: ``None`` keeps the source clip's own; empty asks for none.
    helpers: Sequence[Mapping[str, Any]] | None = None


def _short(text: str) -> str:
    words = " ".join(shown_words(text, len(text)).split())
    return words if len(words) <= _SHOWN else words[: _SHOWN - 1] + "…"


def _filled(item: dict[str, Any], text: str) -> dict[str, Any]:
    """The entry with the clip's own words: no drive or share path, and ``cut`` when only their start fits."""

    limit = WORD_LIMITS[item["key"]]
    shown = shown_words(text, len(text))
    cut = {"cut": True} if len(shown) > limit else {}
    return {**item, "value": shown[:limit], **cut}


def continue_set(
    length: dict[str, Any],
    *,
    version: int,
    own: Mapping[str, str] | None = None,
    hint: str = "",
    offer: Sequence[dict[str, Any]] = (),
) -> dict[str, Any]:
    """The set of ``continue_clip``; with ``own`` (a clip's words) it fills the sheet, and ``offer`` adds what a
    prepare says of this clip's kinds of take."""

    words = [
        entry(name, WORD_LABELS[name], "text", max_length=limit)
        for name, limit in WORD_LIMITS.items()
    ]
    if own is not None:
        words = [_filled(item, str(own.get(item["key"]) or "")) for item in words]
    frame = entry(
        "frame",
        "Start from",
        "choice",
        choices=[choice_entry(name, label) for name, label in PICK_LABELS.items()],
        default=DEFAULT_PICK,
    )
    at = entry("frame_s", "Moment", "number", minimum=0, maximum=FRAME_S_MAX, step=0.01, unit="s")
    return setting_set(
        ACTION,
        [*words, frame, at, length, *offer],
        version=version,
        hint=hint[:200],
        action=ACTION,
    )


def resolve_words(
    sent: Mapping[str, Any], own: Mapping[str, str]
) -> tuple[dict[str, str], frozenset[str]]:
    """``(the words the phone's edits give, by name; the names that were cut)``.

    A name not returned keeps the clip's own. ``motion`` is returned whenever it was sent, and empty asks for no motion
    words; an empty scene or negative keeps the clip's own. Raises ``SettingError``.
    """

    found: dict[str, str] = {}
    cut: set[str] = set()
    for name, limit in WORD_LIMITS.items():
        if name not in sent:
            continue
        raw = sent[name]
        if not isinstance(raw, str):
            raise SettingError("setting_invalid")
        if unchanged_words(raw, own[name], limit):
            if name == "motion":
                found[name] = own[name]
            continue
        text, was_cut = plain_words(raw, limit)
        if text or name == "motion":
            found[name] = text
        if was_cut:
            cut.add(name)
    return found, frozenset(cut)


def ask_changes(
    ask: ContinueAsk,
    words: Mapping[str, str],
    own: Mapping[str, str],
    cut: frozenset[str] = frozenset(),
) -> tuple[tuple[dict[str, str], ...], dict[str, Any]]:
    """``(summary changes, the settings recorded with the job)`` for what differs from the clip's own and the default."""

    changes: list[dict[str, str]] = []
    values: dict[str, Any] = {}
    for name in WORD_LIMITS:
        if name not in words or " ".join(words[name].split()) == " ".join(own[name].split()):
            continue
        note = "clamped" if name in cut else ""
        label = WORD_LABELS[name]
        if name == "motion" or not own[name]:
            found = [
                {
                    "key": name,
                    "label": label,
                    "from": _short(own[name]),
                    "to": _short(words[name]) or "none",
                    **({"note": note} if note else {}),
                }
            ]
        else:  # a long prompt: which words it gains and loses, not two equal-looking starts
            found = diff_words(name, own[name], words[name], note, label=label)
        changes.extend(found)
        values[name] = words[name]
    if ask.pick != DEFAULT_PICK:
        changes.append(
            {
                "key": "frame",
                "label": "Start from",
                "from": PICK_LABELS[DEFAULT_PICK],
                "to": PICK_LABELS[ask.pick],
            }
        )
        values["frame"] = ask.pick
        if ask.pick == PICK_AT and ask.at_seconds is not None:
            values["frame_s"] = ask.at_seconds
    return tuple(changes), values


__all__ = [
    "ACTION",
    "FRAME_S_MAX",
    "PICK_LABELS",
    "WORD_LABELS",
    "WORD_LIMITS",
    "ContinueAsk",
    "ask_changes",
    "continue_set",
    "resolve_words",
]
