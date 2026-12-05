"""LEARN-PAIR P1a: a picture's kind as closed values, read from its positive prompt and its size (rules version 1).

Design: ``docs/work_packages/LEARN-PAIR_picture_to_clip_preference_design.md`` section 3.4. Pure and deterministic:
no model, no I/O, no stored result (the kind is derived on read, so a better lexicon replaces it without a migration).

* Only the **positive** prompt is read. The function has no parameter for a negative prompt, so one cannot leak in.
* Backend syntax (LoRA tags, embedding weights, ``(word:1.2)`` emphasis) is stripped before any word is matched.
* A feature takes a value only when exactly one of its classes has a cue. No cue, or cues of two classes, is
  ``unknown``: the rules never guess.
* The result holds closed values only, never the prompt or any word of it.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

from src.prompting.prompt_intent_analyzer import classify_subject_count

RULES_VERSION = 1
UNKNOWN = "unknown"

SUBJECT_COUNTS = ("single", "multiple", UNKNOWN)
FRAMINGS = ("full_body", "upper_body", "close_up", "partial", "no_subject", UNKNOWN)
VIEWPOINTS = ("front", "three_quarter", "side", "back", "top_down", "low_angle", UNKNOWN)
ORIENTATIONS = ("portrait", "square", "landscape", UNKNOWN)
SCENES = ("indoor", "outdoor", UNKNOWN)

#: A width and height within this ratio of each other read as square.
_SQUARE_TOLERANCE = 0.05

_FRAMING_CUES: Mapping[str, tuple[str, ...]] = {
    "close_up": (
        "close up",
        "closeup",
        "extreme close",
        "headshot",
        "face focus",
        "face only",
        "macro",
    ),
    "upper_body": (
        "upper body",
        "bust shot",
        "waist up",
        "half body",
        "cowboy shot",
        "medium shot",
        "chest up",
        "from the waist",
    ),
    "full_body": (
        "full body",
        "full length",
        "head to toe",
        "wide shot",
        "long shot",
        "entire body",
    ),
    "partial": (
        "cropped",
        "partial view",
        "head out of frame",
        "lower body",
        "legs only",
        "torso only",
        "hands only",
        "feet focus",
    ),
    "no_subject": (
        "no humans",
        "no people",
        "scenery",
        "still life",
        "empty room",
        "cityscape",
    ),
}
_VIEWPOINT_CUES: Mapping[str, tuple[str, ...]] = {
    "back": ("from behind", "back view", "rear view", "seen from the back"),
    "side": ("side view", "from the side", "profile view", "in profile"),
    "three_quarter": ("three quarter", "3 4 view", "three quarters view"),
    "front": ("front view", "facing viewer", "facing the viewer", "facing the camera"),
    "top_down": ("from above", "top down", "overhead", "birds eye", "high angle"),
    "low_angle": ("from below", "low angle", "worms eye"),
}
_SCENE_CUES: Mapping[str, tuple[str, ...]] = {
    "indoor": (
        "indoors",
        "indoor",
        "bedroom",
        "living room",
        "kitchen",
        "bathroom",
        "studio",
        "office",
        "interior",
    ),
    "outdoor": (
        "outdoors",
        "outdoor",
        "beach",
        "forest",
        "street",
        "park",
        "garden",
        "mountain",
        "meadow",
        "field",
        "city",
    ),
}

#: ``<lora:name:0.8>``-style tags and other angle-bracket syntax.
_TAGS = re.compile(r"<[^<>]*>")
#: ``(word:1.2)`` and ``[word]`` emphasis: the brackets and the weight go, the word stays.
_WEIGHT = re.compile(r":\s*-?\d+(?:\.\d+)?\s*(?=[)\]])")
_SEPARATORS = re.compile(r"[^a-z0-9]+")


@dataclass(frozen=True, slots=True)
class PictureKind:
    """What a picture is, as closed values (``rules_version`` names the lexicon that produced them)."""

    subject_count: str = UNKNOWN
    framing: str = UNKNOWN
    viewpoint: str = UNKNOWN
    orientation: str = UNKNOWN
    scene: str = UNKNOWN
    rules_version: int = RULES_VERSION

    @property
    def label(self) -> str:
        """The three features Stage 1 groups by, e.g. ``close_up / single / portrait``."""

        return f"{self.framing} / {self.subject_count} / {self.orientation}"


def _normalized(positive: str) -> str:
    text = _TAGS.sub(" ", str(positive or "")).casefold().replace("'", "").replace("’", "")
    text = _WEIGHT.sub(" ", text)
    return f" {_SEPARATORS.sub(' ', text).strip()} "


def _one_class(text: str, cues: Mapping[str, tuple[str, ...]]) -> str:
    matched = [name for name, words in cues.items() if any(f" {word} " in text for word in words)]
    return matched[0] if len(matched) == 1 else UNKNOWN


def orientation_of(width: object, height: object) -> str:
    """``portrait``, ``square`` or ``landscape`` from the picture's size; ``unknown`` when it is not a positive size."""

    try:
        wide, high = int(width), int(height)  # type: ignore[call-overload]
    except (TypeError, ValueError):
        return UNKNOWN
    if wide <= 0 or high <= 0:
        return UNKNOWN
    if abs(wide - high) <= _SQUARE_TOLERANCE * max(wide, high):
        return "square"
    return "portrait" if high > wide else "landscape"


def picture_kind(positive_prompt: str, width: object = None, height: object = None) -> PictureKind:
    """The kind of a picture from its positive prompt and size. Reads no negative prompt and keeps no text."""

    text = _normalized(positive_prompt)
    return PictureKind(
        subject_count=classify_subject_count(str(positive_prompt or "")).classification,
        framing=_one_class(text, _FRAMING_CUES),
        viewpoint=_one_class(text, _VIEWPOINT_CUES),
        orientation=orientation_of(width, height),
        scene=_one_class(text, _SCENE_CUES),
    )


__all__ = [
    "FRAMINGS",
    "ORIENTATIONS",
    "RULES_VERSION",
    "SCENES",
    "SUBJECT_COUNTS",
    "UNKNOWN",
    "VIEWPOINTS",
    "PictureKind",
    "orientation_of",
    "picture_kind",
]
