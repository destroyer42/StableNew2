"""One canonical spec, translated to each family's prompt form (design section 4). Pure and deterministic.

Three forms, chosen by the checkpoint and never by the job: ``tags`` (SDXL: a quality prefix plus the spec's tag list, with the
set's one standard negative), ``nl`` (FLUX, Z-Image, Qwen-Image: the spec's natural-language paragraph, unchanged) and
``caption`` (Ideogram 4: a full structured JSON caption, built here and verified by ``src/image_backends/ideogram4_caption.py``).

The Ideogram caption is complete on purpose: a thin auto-wrapped caption made Ideogram paint a learned "blocked" card on 5 of 6
pictures in LIM-IDEO, so a bare wrapper would measure the wrapper and not the model. Every spec therefore needs layout
elements; each one's coarse ``region`` word becomes a 0 to 1000 box.

``TRANSLATOR_VERSION`` is bumped on any change here. It is not the only safeguard: the plan digest also binds the SHA-256 of
every job's translated prompt, so an unannounced change to this module changes the digest.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

TRANSLATOR_VERSION = 1
FORM_TAGS, FORM_NL, FORM_CAPTION = "tags", "nl", "caption"
FORMS = (FORM_TAGS, FORM_NL, FORM_CAPTION)

PHOTO_PREFIX = "masterpiece, best quality, photorealistic"
ILLUSTRATION_PREFIX = "masterpiece, best quality, detailed illustration"
#: Fixed wording of the caption fields the spec has no value for (versioned with ``TRANSLATOR_VERSION``).
PHOTO_FIELD = "natural lens perspective, sharp focus, true-to-life detail"
PHOTO_MEDIUM = "digital photograph"
ILLUSTRATION_MEDIUM = "digital illustration"
_WORD = re.compile(r"[a-z]+")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


class SpecError(ValueError):
    """A spec cannot be translated (a missing field or a form that does not exist). ``problems`` lists each one."""

    def __init__(self, problems: Sequence[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = list(problems)


@dataclass(frozen=True)
class Translation:
    """What one family receives for one spec. ``caption_sha256`` is set for the caption form only."""

    form: str
    positive: str = ""
    negative: str = ""
    caption_sha256: str = ""

    def __repr__(self) -> str:  # prompt text is private: never in a log or a failure message
        return (
            f"Translation(form={self.form!r}, positive_sha256={sha256_text(self.positive)[:12]}, "
            f"negative_sha256={sha256_text(self.negative)[:12]})"
        )


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def is_photo(spec: Mapping[str, Any]) -> bool:
    """A photographic spec: its ``style`` names a photo. Anything else (illustration, fantasy, cinematic art) is not."""

    return "photo" in str(spec.get("style", "")).lower()


def _needs(spec: Mapping[str, Any], fields: Sequence[str]) -> None:
    missing = [name for name in fields if not spec.get(name)]
    if missing:
        raise SpecError([f"the spec has no {name}" for name in missing])


# --------------------------------------------------------------------------------------------------- SDXL tags form


def sdxl_positive(spec: Mapping[str, Any]) -> str:
    """The quality prefix for the spec's look, then its tags (a tag repeating a prefix word is dropped)."""

    _needs(spec, ("tags",))
    prefix = PHOTO_PREFIX if is_photo(spec) else ILLUSTRATION_PREFIX
    seen = {part.strip().lower() for part in prefix.split(",")}
    parts = [prefix]
    for tag in spec["tags"]:
        text = str(tag).strip()
        if text and text.lower() not in seen:
            seen.add(text.lower())
            parts.append(text)
    return ", ".join(parts)


def negative_for(spec: Mapping[str, Any], standard: str) -> str:
    """The set's one standard negative; a spec that asks for text in the picture loses the ``text`` term."""

    terms = [term.strip() for term in str(standard).split(",") if term.strip()]
    if spec.get("text_in_image"):
        terms = [term for term in terms if term.lower() != "text"]
    return ", ".join(terms)


# ------------------------------------------------------------------------------------------- Ideogram caption form


_H_TOKENS, _V_TOKENS = {"left", "right"}, {"top", "bottom"}
_H_SPANS = {"left": (0, 500), "right": (500, 1000), "center": (250, 750), "full": (0, 1000)}
_V_SPANS = {"top": (0, 500), "bottom": (500, 1000), "center": (250, 750), "full": (0, 1000)}


def region_to_bbox(region: str) -> list[int]:
    """``[ymin, xmin, ymax, xmax]`` on the 0 to 1000 scale for a coarse region word such as ``center-left`` or ``bottom``.

    ``left``/``right`` set the horizontal span and ``top``/``bottom`` the vertical one. ``center`` and ``full`` are ambiguous
    words: they go to the axis the other word left open (``top-center`` is a centred top box, ``bottom-full`` a full-width
    bottom box, ``center-full`` a centred full-height box); a lone ``center`` is the middle on both axes; ``background`` is
    the whole picture. An axis nothing names spans the whole picture.
    """

    tokens = _WORD.findall(str(region).lower())
    if not tokens or "background" in tokens:
        return [0, 0, 1000, 1000]
    horizontal = [t for t in tokens if t in _H_TOKENS]
    vertical = [t for t in tokens if t in _V_TOKENS]
    ambiguous = [t for t in tokens if t in ("center", "full")]
    h = "full" if len(set(horizontal)) == 2 else (horizontal[0] if horizontal else "")
    v = vertical[0] if vertical else ""
    for token in ambiguous:
        if h and v:
            break
        if not h and not v:
            h = token
            v = token if len(ambiguous) == 1 else v
        elif not h:
            h = token
        else:
            v = token
    x0, x1 = _H_SPANS.get(h, (0, 1000))
    y0, y1 = _V_SPANS.get(v, (0, 1000))
    return [y0, x0, y1, x1]


def ideogram_caption(spec: Mapping[str, Any]) -> dict[str, Any]:
    """The full structured caption for one spec, in the key order the official verifier expects."""

    _needs(spec, ("nl", "style", "lighting", "elements"))
    photo = is_photo(spec)
    style = str(spec["style"]).strip()
    style_description: dict[str, Any] = {
        "aesthetics": f"{style}, realistic and natural"
        if photo
        else f"{style}, stylized and detailed",
        "lighting": str(spec["lighting"]).strip(),
    }
    if photo:
        style_description["photo"] = PHOTO_FIELD
        style_description["medium"] = PHOTO_MEDIUM
    else:
        style_description["medium"] = ILLUSTRATION_MEDIUM
        style_description["art_style"] = style
    elements: list[dict[str, Any]] = []
    for element in spec["elements"]:
        kind = "text" if str(element.get("type", "obj")) == "text" else "obj"
        entry: dict[str, Any] = {
            "type": kind,
            "bbox": region_to_bbox(str(element.get("region", ""))),
        }
        if kind == "text":
            entry["text"] = str(element.get("text") or spec.get("text_in_image") or "").strip()
        entry["desc"] = str(element.get("desc", "")).strip()
        elements.append(entry)
    return {
        "high_level_description": str(spec["nl"]).strip(),
        "style_description": style_description,
        "compositional_deconstruction": {
            "background": str(spec.get("background", "")).strip(),
            "elements": elements,
        },
    }


def ideogram_prompt(spec: Mapping[str, Any]) -> tuple[str, str]:
    """``(caption JSON text, its SHA-256)``; raises ``SpecError`` unless the caption passes the official schema rules."""

    from src.image_backends.ideogram4_caption import (
        MODE_AUTHORED,
        CaptionError,
        resolve_caption,
        serialize_caption,
    )

    text = serialize_caption(ideogram_caption(spec))
    try:
        resolution = resolve_caption(text)
    except CaptionError as exc:
        raise SpecError(
            [f"the caption does not verify: {finding}" for finding in exc.findings] or [str(exc)]
        ) from exc
    if resolution.mode != MODE_AUTHORED:
        raise SpecError(["the caption was not read as an authored caption"])
    return resolution.caption_json, resolution.sha256


# ------------------------------------------------------------------------------------------------------- entry point


def translate(
    spec: Mapping[str, Any], *, form: str, negative_standard: str, with_negative: bool
) -> Translation:
    """The prompt (and negative) one family receives for ``spec``.

    ``with_negative`` is the checkpoint's own: SDXL and Qwen-Image 20B take the standard negative; FLUX, Z-Image, Qwen 2.1 and
    Ideogram take none (their profiles refuse or ignore it).
    """

    negative = negative_for(spec, negative_standard) if with_negative else ""
    if form == FORM_TAGS:
        return Translation(form, sdxl_positive(spec), negative)
    if form == FORM_NL:
        _needs(spec, ("nl",))
        return Translation(form, str(spec["nl"]).strip(), negative)
    if form == FORM_CAPTION:
        text, digest = ideogram_prompt(spec)
        return Translation(form, text, negative, caption_sha256=digest)
    raise SpecError([f"unknown prompt form {form!r}; the forms are {', '.join(FORMS)}"])
