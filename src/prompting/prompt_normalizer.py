"""Normalize prompt matching keys while preserving attention syntax and extra-network identity."""

from __future__ import annotations

import re

_SPACE_PATTERN = re.compile(r"\s+")


def normalize_for_match(text: str) -> str:
    value = _SPACE_PATTERN.sub(" ", str(text or "").strip().lower())
    value = value.replace("( ", "(").replace(" )", ")")
    value = value.replace("[ ", "[").replace(" ]", "]")
    value = value.replace("< ", "<").replace(" >", ">")
    return value


def build_dedupe_key(text: str) -> str:
    """
    Strip cosmetic syntax while preserving attention and extra-network identity.
    """
    normalized = normalize_for_match(text)
    if not normalized:
        return ""
    # Bare parentheses/brackets also change attention in WebUI. They are not
    # cosmetic wrappers, even without an explicit numeric weight.
    if any(char in normalized for char in "()[]<>"):
        return normalized
    # The words name an embedding bare, so "bad_hands" may be a file and "bad hands" is not. An underscore always
    # counts, and a hyphen does when the chunk is one name ("bad-hands-5", but not "long-haired woman").
    if " " in normalized:
        normalized = normalized.replace("-", " ")
    normalized = re.sub(r"[\"'`]", "", normalized)
    normalized = _SPACE_PATTERN.sub(" ", normalized).strip()
    return normalized
