"""Tk-free words and rules of a Continue row's kind: prompt-driven or motion-driven (STORY-MIX-2).

A row's kind is the ``motion`` block it carries (``src/video/storyboard_motion.py``): none is prompt-driven. This module
turns what a motion-driven row shows into that block. The service judges the block itself (a clip that was never chosen,
is gone or changed, a control out of range) in its own words; only text that is not a number is refused here.
"""

from __future__ import annotations

import math
import ntpath
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any, Final

from src.video.storyboard_motion import (
    DEFAULT_MOTION_CONTROLS,
    DEFAULT_MOTION_FRAMES,
    MOTION_FPS,
    MotionTake,
)

KIND_PROMPT: Final = "Prompt-driven"
KIND_MOTION: Final = "Motion-driven"
KINDS: Final = (KIND_PROMPT, KIND_MOTION)
KIND_TIP: Final = (
    "Prompt-driven: the scene can change; about 1.5 minutes per clip.\n"
    "Motion-driven: holds the face and the place by following a driving clip; about 10 minutes per clip."
)
NO_CLIP: Final = "No clip chosen"
#: The Advanced values, in the order they are shown: the control's name and its label.
ADVANCED_FIELDS: Final = (
    ("pose_strength", "Pose strength"),
    ("pose_start_percent", "Pose start"),
    ("pose_end_percent", "Pose end"),
    ("reference_image_strength", "Picture strength"),
)
_NAME_LIMIT: Final = 40


@dataclass(frozen=True, slots=True)
class DrivingClip:
    """The chosen driving clip; ``sha256`` is empty while the file is still being read."""

    path: str
    sha256: str = ""
    #: The Motion Library identity, when the clip came from there.
    asset: Mapping[str, Any] | None = None


def clip_name(path: str) -> str:
    """The clip's file name, whichever separator its path was recorded with."""

    return ntpath.basename(path) or path


def clip_text(clip: DrivingClip | None) -> str:
    if clip is None:
        return NO_CLIP
    name = clip_name(clip.path)
    if len(name) > _NAME_LIMIT:
        name = f"{name[: _NAME_LIMIT - 1]}…"
    return name if clip.sha256 else f"Checking {name}…"


def length_label(frames: int) -> str:
    return f"{frames} frames ({frames / MOTION_FPS:.1f} s)"


def _number(text: str, blank: float) -> float | None:
    if not text.strip():
        return blank
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def motion_take(
    number: int,
    clip: DrivingClip | None,
    *,
    start: str,
    frames: int | None,
    controls: Mapping[str, str],
    workflow: tuple[str, str] | None = None,
) -> tuple[MotionTake, list[str]]:
    """Row ``number``'s motion block and what stops it being sent.

    Always a block, even with problems: a motion-driven row is never sent as a prompt-driven one. Without a clip the
    block names none, and the service refuses it in its own words.
    """

    problems: list[str] = []
    if clip is not None and not clip.sha256:
        problems.append(
            f"Shot {number}: the driving clip is still being checked. Try again in a moment."
        )
    begin = _number(start, 0.0)
    if begin is None or begin < 0:
        problems.append(f"Shot {number}: a driving clip starts at 0 seconds or later.")
        begin = 0.0
    values = dict(DEFAULT_MOTION_CONTROLS)
    for key, label in ADVANCED_FIELDS:
        value = _number(controls.get(key, ""), values[key])
        if value is None:
            problems.append(f"Shot {number}: {label} is a number.")
        else:
            values[key] = value
    take = MotionTake(
        driver_path="" if clip is None else clip.path,
        driver_sha256="" if clip is None else clip.sha256,
        asset=None if clip is None else clip.asset,
        start=begin,
        frame_count=DEFAULT_MOTION_FRAMES if frames is None else frames,
        operator_controls=values,
    )
    if workflow is not None:
        take = replace(take, workflow_id=workflow[0], workflow_version=workflow[1])
    return take, problems


__all__ = [
    "ADVANCED_FIELDS",
    "KINDS",
    "KIND_MOTION",
    "KIND_PROMPT",
    "KIND_TIP",
    "NO_CLIP",
    "DrivingClip",
    "clip_name",
    "clip_text",
    "length_label",
    "motion_take",
]
