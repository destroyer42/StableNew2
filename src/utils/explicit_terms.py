"""The one explicit-word list: content visibility classifies with it, and the LTX-2.5 admission guard refuses on it."""

from __future__ import annotations

import re

EXPLICIT_TERMS = {
    "adult",
    "areola",
    "boob",
    "boobs",
    "breast",
    "breasts",
    "cum",
    "dick",
    "explicit",
    "genital",
    "genitals",
    "lingerie",
    "naked",
    "nsfw",
    "nude",
    "nudity",
    "penis",
    "porn",
    "pussy",
    "sex",
    "sexual",
    "topless",
    "vagina",
}
EXPLICIT_PATTERN = re.compile(
    r"\b(" + "|".join(sorted(re.escape(term) for term in EXPLICIT_TERMS)) + r")\b",
    re.IGNORECASE,
)


def has_explicit_word(text: object) -> bool:
    """Whether ``text`` holds a listed word. ``_`` separates words too, so a file name like ``x_nude_v2`` matches."""

    return EXPLICIT_PATTERN.search(str(text or "").replace("_", " ")) is not None


__all__ = ["EXPLICIT_PATTERN", "EXPLICIT_TERMS", "has_explicit_word"]
