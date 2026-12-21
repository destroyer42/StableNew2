"""Ideogram 4 structured-caption verification and prompt mapping (PR-IMG-120, owner decision 2).

Ideogram 4 is trained on structured JSON captions; plain text is off its preferred distribution. This module is the one
place StableNew turns a positive prompt into the caption the model receives:

* **authored**: a prompt that parses as a JSON object is the operator's caption. It must pass verification, otherwise the
  work is refused with the findings; it is never rewritten.
* **automatic**: any other prompt is wrapped by one of two published mappings, chosen by the job's frozen profile
  version. Mapping 1 (stored work) is the minimal valid caption ``{"high_level_description": <text>,
  "compositional_deconstruction": {"background": "", "elements": []}}``. Mapping 2 (IDEO-CAPTION, fresh work) adds a
  ``style_description``, a non-empty background and one element, all from fixed keyword rules over the text.

``verify_caption`` / ``verify_caption_text`` implement the rules of the official ``CaptionVerifier``
(``ideogram4/caption_verifier.py`` of ideogram-oss/ideogram4 @ 990fe1c4). The code is an independent implementation of
those rules, not a copy. StableNew treats every finding as a refusal, matching the official pipeline's default
``raise_on_caption_issues=True``.

Each mapping is versioned and pure: the same positive prompt and version always yield the same caption, so a frozen NJR
(its prompt and profile reference) fully determines what the model receives and replay re-derives it exactly. A published
mapping is never edited; a change is a new version. Nothing here performs I/O or imports a model library.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from src.prompting.lora_syntax import opener_source

#: Mapping 1: what profiles v1 and v2 (stored work) derive. Mapping 2 (IDEO-CAPTION): what profile v3 derives.
CAPTION_MAPPING_VERSION = 1
CAPTION_MAPPING_VERSION_2 = 2
MODE_AUTHORED = "authored"
MODE_AUTOMATIC = "automatic"

_TOP_LEVEL_KEYS = frozenset(
    {"high_level_description", "style_description", "compositional_deconstruction"}
)
_STYLE_KEYS = frozenset({"aesthetics", "lighting", "photo", "art_style", "medium", "color_palette"})
_STYLE_ORDER_PHOTO = ("aesthetics", "lighting", "photo", "medium", "color_palette")
_STYLE_ORDER_NON_PHOTO = ("aesthetics", "lighting", "medium", "art_style", "color_palette")
_DECONSTRUCTION_ORDER = ("background", "elements")
_ELEMENT_KEYS = frozenset({"type", "bbox", "text", "desc", "color_palette"})
_ELEMENT_ORDER = {
    "obj": ("type", "bbox", "desc", "color_palette"),
    "text": ("type", "bbox", "text", "desc", "color_palette"),
}
#: Keys that appear in the expected order only when the caption carries them.
_OPTIONAL_ORDERED = frozenset({"bbox", "color_palette"})
_BBOX_MIN, _BBOX_MAX = 0, 1000
_STYLE_PALETTE_MAX = 16
_ELEMENT_PALETTE_MAX = 5
_HEX_DIGITS = frozenset("0123456789ABCDEF")
#: ``\uXXXX`` escapes of non-ASCII code points (U+0080 and above).
_NON_ASCII_ESCAPE = re.compile(
    r"\\u(?:00[89a-fA-F][0-9a-fA-F]|0[1-9a-fA-F][0-9a-fA-F]{2}|[1-9a-fA-F][0-9a-fA-F]{3})"
)
#: Tokens that are StableNew/WebUI authoring syntax, not prose: never sent to Ideogram.
_FOREIGN_TOKEN = re.compile(
    opener_source(("lora", "lyco", "hypernet")) + r"|embedding\s*:", re.IGNORECASE
)
MAX_PROMPT_CHARS = 20_000


class CaptionError(ValueError):
    """A prompt cannot become a valid Ideogram 4 caption; ``findings`` lists every problem."""

    def __init__(self, message: str, findings: Sequence[str] = ()) -> None:
        super().__init__(message if not findings else f"{message}: " + "; ".join(findings))
        self.findings = tuple(findings)


@dataclass(frozen=True, slots=True)
class CaptionResolution:
    """What the model receives for one positive prompt (recorded in the image manifest)."""

    mode: str
    caption: Mapping[str, Any]
    caption_json: str
    sha256: str
    mapping_version: int = CAPTION_MAPPING_VERSION

    def to_manifest(self) -> dict[str, Any]:
        return {
            "caption_mode": self.mode,
            "caption_json": self.caption_json,
            "caption_sha256": self.sha256,
            "caption_mapping_version": self.mapping_version,
        }


# -- verification -----------------------------------------------------------------------------------------------


def _unknown_keys(
    obj: Mapping[str, Any], known: frozenset[str], path: str, findings: list[str]
) -> None:
    unknown = [key for key in obj if key not in known]
    if unknown:
        findings.append(f"{path}: unknown keys {unknown} (not in schema)")


def _key_order(
    obj: Mapping[str, Any], expected: Sequence[str], path: str, findings: list[str]
) -> None:
    present = tuple(key for key in obj if key in expected)
    if present != tuple(expected):
        findings.append(f"{path}: key order is {present}, expected {tuple(expected)}")
    extra = [key for key in obj if key not in expected]
    if extra:
        findings.append(f"{path}: keys {extra} are not allowed in this context")


def _expected_order(order: Sequence[str], obj: Mapping[str, Any]) -> tuple[str, ...]:
    return tuple(key for key in order if key not in _OPTIONAL_ORDERED or key in obj)


def _palette(palette: Any, path: str, limit: int, findings: list[str]) -> None:
    if not isinstance(palette, list):
        findings.append(f"{path}: expected a list")
        return
    if len(palette) > limit:
        findings.append(f"{path}: too many colors ({len(palette)}), expected at most {limit}")
        return
    for index, colour in enumerate(palette):
        if not (
            isinstance(colour, str)
            and len(colour) == 7
            and colour[0] == "#"
            and set(colour[1:]) <= _HEX_DIGITS
        ):
            findings.append(f"{path}[{index}]: '{colour}' is not a valid #RRGGBB hex color")


def _style(style: Any, findings: list[str]) -> None:
    if not isinstance(style, dict):
        findings.append("style_description: expected a dict")
        return
    _unknown_keys(style, _STYLE_KEYS, "style_description", findings)
    has_photo, has_art = "photo" in style, "art_style" in style
    if has_photo == has_art:
        findings.append(
            "style_description: contains both 'photo' and 'art_style'; expected exactly one"
            if has_photo
            else "style_description: expected one of 'photo' (for photo captions) or 'art_style' (for non-photo captions)"
        )
        return
    order = _STYLE_ORDER_PHOTO if has_photo else _STYLE_ORDER_NON_PHOTO
    _key_order(style, _expected_order(order, style), "style_description", findings)
    if "color_palette" in style:
        _palette(
            style["color_palette"], "style_description.color_palette", _STYLE_PALETTE_MAX, findings
        )


def _bbox(index: int, bbox: Any, findings: list[str]) -> None:
    path = f"elements[{index}].bbox"
    if not isinstance(bbox, list) or len(bbox) != 4:
        findings.append(f"{path}: expected [ymin, xmin, ymax, xmax]")
        return
    # ``bool`` is an ``int`` subclass; a JSON caption never carries one, so reject it explicitly.
    if not all(isinstance(value, int) and not isinstance(value, bool) for value in bbox):
        findings.append(f"{path}: all values must be int")
        return
    ymin, xmin, ymax, xmax = bbox
    if not all(_BBOX_MIN <= value <= _BBOX_MAX for value in bbox):
        findings.append(f"{path}: values must be in [{_BBOX_MIN}, {_BBOX_MAX}], got {bbox}")
    if ymin > ymax:
        findings.append(f"{path}: ymin ({ymin}) > ymax ({ymax})")
    if xmin > xmax:
        findings.append(f"{path}: xmin ({xmin}) > xmax ({xmax})")


def _element(index: int, element: Any, findings: list[str]) -> None:
    path = f"elements[{index}]"
    if not isinstance(element, dict):
        findings.append(f"{path}: expected a dict")
        return
    _unknown_keys(element, _ELEMENT_KEYS, path, findings)
    if "type" not in element:
        findings.append(f"{path}: 'type' must exist")
        return
    kind = element.get("type")
    if kind not in _ELEMENT_ORDER:
        findings.append(f"{path}: 'type' must be one of {sorted(_ELEMENT_ORDER)}")
        return
    _key_order(element, _expected_order(_ELEMENT_ORDER[kind], element), path, findings)
    if "bbox" in element:
        _bbox(index, element["bbox"], findings)
    if "color_palette" in element:
        _palette(element["color_palette"], f"{path}.color_palette", _ELEMENT_PALETTE_MAX, findings)


def _deconstruction(value: Any, findings: list[str]) -> None:
    if not isinstance(value, dict):
        findings.append("compositional_deconstruction: expected a dict")
        return
    if "background" not in value:
        findings.append("compositional_deconstruction: 'background' must exist")
        return
    if not isinstance(value["background"], str):
        findings.append(
            f"compositional_deconstruction.background: expected a string, got {type(value['background']).__name__}"
        )
        return
    if "elements" not in value:
        findings.append("compositional_deconstruction: 'elements' must exist")
        return
    _key_order(value, _DECONSTRUCTION_ORDER, "compositional_deconstruction", findings)
    elements = value["elements"]
    if not isinstance(elements, list):
        findings.append("compositional_deconstruction.elements: expected a list")
        return
    for index, element in enumerate(elements):
        _element(index, element, findings)


def verify_caption(caption: Any) -> list[str]:
    """Every schema finding for a parsed caption (empty when it passes)."""

    findings: list[str] = []
    if not isinstance(caption, dict):
        return [f"root: expected a JSON object (dict), got {type(caption).__name__}"]
    _unknown_keys(caption, _TOP_LEVEL_KEYS, "root", findings)
    if "high_level_description" in caption and not isinstance(
        caption["high_level_description"], str
    ):
        findings.append(
            f"high_level_description: expected a string, got {type(caption['high_level_description']).__name__}"
        )
    if "style_description" in caption:
        _style(caption["style_description"], findings)
    if "compositional_deconstruction" in caption:
        _deconstruction(caption["compositional_deconstruction"], findings)
    else:
        findings.append("root: 'compositional_deconstruction' must exist")
    return findings


def ascii_escape_findings(raw_text: str) -> list[str]:
    """Flag ``\\uXXXX`` escapes of non-ASCII characters in text that has no literal non-ASCII (``ensure_ascii=True``)."""

    matches = _NON_ASCII_ESCAPE.findall(raw_text)
    if not matches or any(ord(char) > 0x7F for char in raw_text):
        return []
    return [
        f"raw text: found {len(matches)} non-ASCII unicode escape(s) and no literal non-ASCII characters; "
        "write the caption with literal UTF-8 characters (json.dumps(..., ensure_ascii=False))"
    ]


def verify_caption_text(raw_text: str) -> list[str]:
    """Every finding for a raw JSON caption string (escape check, then JSON, then schema)."""

    findings = ascii_escape_findings(raw_text)
    try:
        caption = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        return [*findings, f"invalid JSON: {exc}"]
    return findings + verify_caption(caption)


# -- serialization and mapping ----------------------------------------------------------------------------------


def serialize_caption(caption: Mapping[str, Any]) -> str:
    """Compact, key order preserved, non-ASCII literal: exactly the official guide's serialization."""

    return json.dumps(caption, separators=(",", ":"), ensure_ascii=False)


def _parse_object(text: str) -> dict[str, Any] | None:
    stripped = text.strip()
    if not stripped.startswith("{"):
        return None
    try:
        value = json.loads(stripped)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def is_authored_caption(prompt: str) -> bool:
    """Whether a positive prompt is an operator-authored caption (a JSON object), by content alone."""

    return _parse_object(str(prompt or "")) is not None


def automatic_caption(text: str) -> dict[str, Any]:
    """Mapping 1. Published: stored jobs replay these exact bytes, so it is never changed."""

    return {
        "high_level_description": text,
        "compositional_deconstruction": {"background": "", "elements": []},
    }


# -- mapping 2 (IDEO-CAPTION) -----------------------------------------------------------------------------------
# Fixed word tables; the first matching row wins. Published with mapping version 2: changing a table, a sentence or the
# order changes the caption bytes, so any change is a new mapping version.


def _words(pattern: str) -> re.Pattern[str]:
    return re.compile(rf"\b(?:{pattern})\b", re.IGNORECASE)


#: An explicit photographic request wins over any art word ("a photograph of an oil painting").
_PHOTO_WORDS = _words(
    r"photo|photograph|photography|photographic|photorealistic|dslr|\d{2,3} ?mm|product shot|packshot|headshot"
)
#: (words, medium, art_style, aesthetics, lighting) of each non-photographic style.
_ART_STYLES: tuple[tuple[re.Pattern[str], str, str, str, str], ...] = (
    (
        _words(r"anime|manga"),
        "digital illustration",
        "anime style with clean line work and cel shading",
        "vivid, stylized, expressive",
        "bright, even cel-shaded light",
    ),
    (
        _words(r"comic book|comic strip|comic art|graphic novel"),
        "comic illustration",
        "comic book style with bold ink outlines and flat colour",
        "bold, graphic, high contrast",
        "strong directional light with hard shadows",
    ),
    (
        _words(r"watercolou?r"),
        "watercolour painting",
        "loose watercolour with soft washes and visible paper texture",
        "gentle, airy, hand painted",
        "soft diffuse light",
    ),
    (
        _words(r"oil painting|acrylic painting"),
        "oil painting",
        "traditional painting with visible brush strokes",
        "rich, textured, painterly",
        "warm directional light",
    ),
    (
        _words(
            r"pencil (?:sketch|drawing)|charcoal (?:sketch|drawing)|line art|ink drawing|sketch of"
        ),
        "drawing",
        "hand drawn line work with shading",
        "clean, simple, hand drawn",
        "soft even light",
    ),
    (
        _words(r"pixel art"),
        "pixel art",
        "crisp pixel art with a limited colour palette",
        "retro, crisp, playful",
        "flat even light",
    ),
    (
        _words(r"3d render|3d rendering|3d illustration|cgi"),
        "3D render",
        "polished three dimensional render",
        "smooth, dimensional, detailed",
        "soft global illumination",
    ),
    (
        _words(r"vector|flat design|logo design|icon design|infographic"),
        "vector graphic",
        "flat vector design with clean shapes",
        "minimal, crisp, balanced",
        "flat even light",
    ),
    (
        _words(r"cartoon|caricature"),
        "cartoon illustration",
        "friendly cartoon style with rounded shapes",
        "cheerful, simple, colourful",
        "bright even light",
    ),
    (
        _words(r"illustration|digital painting|painting of|drawing of|concept art"),
        "digital illustration",
        "detailed digital illustration",
        "stylized, detailed, cohesive",
        "soft cinematic light",
    ),
)
#: A photo studio set-up, not any use of the word ("a potter in a studio", an art studio's name).
_STUDIO = (
    r"studio (?:portrait|photo|photograph|photography|shot|light|lighting|backdrop|background)|"
    r"product shot|product photo|product photography|packshot"
)
#: (words, lens field) of each photographic subject kind.
_PHOTO_LENSES: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        _words(r"product shot|product photo|product photography|packshot|still life"),
        "studio product photography, sharp focus, true-to-life detail",
    ),
    (
        _words(r"portrait|headshot"),
        "85mm portrait lens, shallow depth of field, eye-level",
    ),
    (_words(r"close-up|closeup|macro"), "close-up lens, shallow depth of field"),
    (
        _words(r"landscape|mountains?|valley|seascape|skyline|panorama"),
        "wide-angle lens, deep depth of field",
    ),
)
_DEFAULT_LENS = "natural lens perspective, sharp focus, true-to-life detail"
_LIGHTING: tuple[tuple[re.Pattern[str], str], ...] = (
    (_words(r"golden hour|sunset|sunrise|dawn|dusk"), "warm low sunlight with long soft shadows"),
    (_words(r"night|moonlight|moonlit|neon"), "low night-time light with gentle highlights"),
    (_words(_STUDIO), "soft studio lighting"),
    (_words(r"window light"), "soft window light with gentle shadows"),
    (_words(r"overcast|fog|foggy|mist|misty"), "soft diffused overcast light"),
)
_DEFAULT_LIGHTING = "soft, even natural light"
#: "on a white background": the operator named the backdrop, so use exactly that colour.
_NAMED_BACKDROP = _words(
    r"(?P<colour>white|black|grey|gray|beige|cream|red|orange|yellow|green|blue|purple|pink|brown) "
    r"(?:background|backdrop)"
)
_BACKGROUNDS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        _words(_STUDIO),
        "A seamless plain studio backdrop with a soft gradient and a gentle shadow under the subject.",
    ),
    (
        _words(r"beach|ocean|sea|seascape|coast|shore"),
        "An open coastal setting with water, sky and a distant horizon.",
    ),
    (
        _words(
            r"mountains?|valley|forest|woods|lake|river|meadow|fields|countryside|desert|landscape"
        ),
        "A wide natural landscape with sky and distant scenery fading into the haze.",
    ),
    (
        _words(r"city|street|skyline|town|market"),
        "An urban setting with buildings and street details receding into the distance.",
    ),
    (
        _words(r"room|indoors|interior|kitchen|office|library|cafe|workshop"),
        "An indoor setting with walls, furniture and everyday details, softly out of focus.",
    ),
)
_DEFAULT_BACKGROUND = "A softly detailed setting that suits the subject, with natural depth."
#: Where one clause of a prompt ends: a comma, semicolon or line break, or sentence punctuation before a space.
_CLAUSE_END = re.compile(r"[,;\n]|[.!?](?=\s|$)")
#: Tag-style boilerplate that names no subject; such a clause is skipped when the subject element is picked.
_QUALITY_CLAUSE = re.compile(
    r"(?:(?:masterpiece|best|high|highest|top|ultra|extremely|very|quality|detail|details|detailed|highly|"
    r"sharp|focus|photorealistic|realistic|hyperrealistic|raw|photo|8k|4k|uhd|hdr|highres|absurdres)\b[\s-]*)+",
    re.IGNORECASE,
)
_SUBJECT_MIN_WORDS = 3
_SUBJECT_MAX_CHARS = 240


def _first_match(rules: Sequence[tuple[re.Pattern[str], str]], text: str, default: str) -> str:
    return next((value for words, value in rules if words.search(text)), default)


def _style_description(text: str) -> dict[str, Any]:
    lighting = _first_match(_LIGHTING, text, "")
    if not _PHOTO_WORDS.search(text):
        for words, medium, art_style, aesthetics, style_lighting in _ART_STYLES:
            if words.search(text):
                return {
                    "aesthetics": aesthetics,
                    "lighting": lighting or style_lighting,
                    "medium": medium,
                    "art_style": art_style,
                }
    return {
        "aesthetics": "clear, natural, well composed",
        "lighting": lighting or _DEFAULT_LIGHTING,
        "photo": _first_match(_PHOTO_LENSES, text, _DEFAULT_LENS),
        "medium": "photograph",
    }


def _background(text: str) -> str:
    named = _NAMED_BACKDROP.search(text)
    if named:
        return f"A plain, evenly lit {named.group('colour').lower()} backdrop."
    return _first_match(_BACKGROUNDS, text, _DEFAULT_BACKGROUND)


def _subject(text: str) -> str:
    """The leading clauses, quality tags skipped, joined to at least three words and bounded in length."""

    clauses: list[str] = []
    for clause in _CLAUSE_END.split(text):
        words = clause.split()
        if words and not _QUALITY_CLAUSE.fullmatch(" ".join(words)):
            clauses.append(" ".join(words))
        if sum(len(item.split()) for item in clauses) >= _SUBJECT_MIN_WORDS:
            break
    subject = ", ".join(clauses) or " ".join(text.split())
    if len(subject) > _SUBJECT_MAX_CHARS:
        cut = subject[: _SUBJECT_MAX_CHARS + 1]
        subject = cut.rsplit(" ", 1)[0] if " " in cut else cut[:_SUBJECT_MAX_CHARS]
    return subject


def automatic_caption_v2(text: str) -> dict[str, Any]:
    """Mapping 2: the whole prompt as the description, plus a style, a background and one subject element."""

    return {
        "high_level_description": text,
        "style_description": _style_description(text),
        "compositional_deconstruction": {
            "background": _background(text),
            "elements": [{"type": "obj", "desc": _subject(text)}],
        },
    }


_MAPPINGS = {
    CAPTION_MAPPING_VERSION: automatic_caption,
    CAPTION_MAPPING_VERSION_2: automatic_caption_v2,
}


def resolve_caption(
    prompt: str, *, mapping_version: int = CAPTION_MAPPING_VERSION
) -> CaptionResolution:
    """Map one positive prompt to the caption Ideogram 4 receives, or raise ``CaptionError``.

    ``mapping_version`` is the one the job's frozen profile names; it changes only how plain text is wrapped.
    """

    mapping = _MAPPINGS.get(mapping_version)
    if mapping is None:
        raise CaptionError(f"Unknown Ideogram 4 caption mapping version {mapping_version!r}")

    text = str(prompt or "")
    if not text.strip():
        raise CaptionError("Ideogram 4 needs a positive prompt or a JSON caption")
    if len(text) > MAX_PROMPT_CHARS:
        raise CaptionError(f"Ideogram 4 prompts are limited to {MAX_PROMPT_CHARS} characters")
    authored = _parse_object(text)
    if authored is not None:
        findings = ascii_escape_findings(text) + verify_caption(authored)
        if findings:
            raise CaptionError(
                "The JSON caption does not follow the Ideogram 4 caption schema", findings
            )
        caption, mode = authored, MODE_AUTHORED
    else:
        if text.lstrip().startswith("{"):
            raise CaptionError(
                "The prompt starts with '{' but is not a valid JSON object; write a valid JSON caption or plain text"
            )
        if _FOREIGN_TOKEN.search(text):
            raise CaptionError(
                "Ideogram 4 does not support LoRA, hypernetwork or embedding tokens in the prompt"
            )
        caption, mode = mapping(text.strip()), MODE_AUTOMATIC
        findings = verify_caption(caption)
        if findings:  # pragma: no cover - the automatic caption is valid by construction
            raise CaptionError("Internal caption mapping error", findings)
    serialized = serialize_caption(caption)
    return CaptionResolution(
        mode=mode,
        caption=caption,
        caption_json=serialized,
        sha256=hashlib.sha256(serialized.encode("utf-8")).hexdigest(),
        mapping_version=mapping_version,
    )


__all__ = [
    "CAPTION_MAPPING_VERSION",
    "CAPTION_MAPPING_VERSION_2",
    "MODE_AUTHORED",
    "MODE_AUTOMATIC",
    "CaptionError",
    "CaptionResolution",
    "ascii_escape_findings",
    "automatic_caption",
    "automatic_caption_v2",
    "is_authored_caption",
    "resolve_caption",
    "serialize_caption",
    "verify_caption",
    "verify_caption_text",
]
