"""Plain names for a video engine's declared controls (VIDEO-UX VUX-8, design 4.1 and 4.14).

Wording and display units only.  The catalog labels, the control names and the 0-1 values the job freezes are
unchanged: a "% of the generation steps" control is shown as 0-100 and converted back before it leaves the form.
The words live here, not in ``src.gui.help_text``: that package imports the toolkit, and contracts must not.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

from src.video.motion_presets import CONTROL_FIELD_PREFIX, FIELD_MOTION_PHRASE
from src.video.workflow_tasks import (
    FIELD_LENGTH,
    FIELD_MOTION,
    FIELD_NEGATIVE,
    FIELD_SEED,
    FIELD_SMOOTH,
)

#: VUX-8 (design 4.14): the plain name and one-line hint of each control a video engine declares.
VIDEO_WORKFLOW_CONTROL_COPY = {
    "pose_prompt": (
        "Motion words",
        "Describes only the movement. Empty: the words above are used.",
    ),
    "pose_strength": ("Follow strength", "How closely the pose is copied."),
    "reference_image_strength": (
        "Likeness strength",
        "How closely the person stays like your picture.",
    ),
    "pose_start_percent": (
        "When following starts",
        "% of the generation steps. Not time in the clip.",
    ),
    "pose_end_percent": ("When following ends", "% of the generation steps. Not time in the clip."),
}

# PR-VID-UX-360: how a suggestion's reason is titled, per field of the Settings editor.
SETTINGS_FIELD_TITLES = {
    FIELD_LENGTH: "Length",
    FIELD_MOTION: "Motion",
    FIELD_SMOOTH: "Smoothing",
    FIELD_SEED: "Seed",
    FIELD_NEGATIVE: "Negative",
    FIELD_MOTION_PHRASE: "Motion words",
}


def settings_title(field: str) -> str:
    """The plain name of a clip setting, in the PC's "Why?" list and on the phone (UXM-05)."""

    name = field.removeprefix(CONTROL_FIELD_PREFIX)
    copy = VIDEO_WORKFLOW_CONTROL_COPY.get(name)
    return SETTINGS_FIELD_TITLES.get(field) or (
        copy[0] if copy else name.replace("_", " ").capitalize()
    )


#: Controls the engine takes as a 0-1 fraction of its generation steps.
PERCENT_CONTROLS = frozenset({"pose_start_percent", "pose_end_percent"})

_NUMBER = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?!\w)")


def control_name(control: Mapping[str, Any]) -> str:
    """The plain name of a declared control; its own label when it has none."""

    copy = VIDEO_WORKFLOW_CONTROL_COPY.get(str(control.get("name") or ""))
    return copy[0] if copy else str(control.get("label") or control.get("name") or "")


def control_hint(control: Mapping[str, Any]) -> str:
    """The one-line hint under a declared control; its catalog help when it has none."""

    copy = VIDEO_WORKFLOW_CONTROL_COPY.get(str(control.get("name") or ""))
    return copy[1] if copy else str(control.get("help") or "")


def _scaled(text: str, factor: float) -> str:
    try:
        value = float(text)
    except ValueError:
        return text  # not a number: the existing validation refuses it
    return f"{value * factor:g}"


def to_shown(name: str, value: object) -> str:
    """The form text for an engine value."""

    text = str(value).strip()
    return _scaled(text, 100.0) if name in PERCENT_CONTROLS and text else text


def to_engine(name: str, text: object) -> str:
    """The engine value for what the operator typed."""

    shown = str(text).strip()
    return _scaled(shown, 0.01) if name in PERCENT_CONTROLS and shown else shown


def plain_message(message: str, controls: Iterable[Mapping[str, Any]]) -> str:
    """A refusal or experiment message with the plain control names (and 0-100 numbers) in place of the catalog's."""

    declared = sorted(controls, key=lambda item: -len(str(item.get("label") or "")))
    text = str(message)
    percent = any(
        item.get("name") in PERCENT_CONTROLS and text.startswith(str(item.get("label") or "\0"))
        for item in declared
    )
    if percent:
        for item in declared:  # take the names out first, so only values are rescaled
            text = text.replace(str(item.get("label") or "\0"), f"<{item.get('name')}>")
        text = _NUMBER.sub(lambda match: _scaled(match.group(0), 100.0), text)
        for item in declared:
            text = text.replace(f"<{item.get('name')}>", control_name(item))
        return text
    for item in declared:
        label = str(item.get("label") or "")
        if label:
            text = text.replace(label, control_name(item))
    return text


__all__ = [
    "PERCENT_CONTROLS",
    "VIDEO_WORKFLOW_CONTROL_COPY",
    "control_hint",
    "control_name",
    "plain_message",
    "to_engine",
    "to_shown",
]
