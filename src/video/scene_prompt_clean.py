"""A picture's SDXL prompt as the scene text of a clip (Wan reads plain sentences, not Stable Diffusion syntax).

``clip_scene_from_picture_prompt`` removes what only the picture model understands: ``<lora:...>`` / ``<...>`` tags,
``(word:1.2)`` weights and ``(word)`` / ``[word]`` brackets (the words stay), ``embedding:`` names and any embedding
or quality term the caller names (the global positive tail).  Plain descriptive words are kept in order.

``typed_video_words`` is the same cleaning for words a person typed or pasted: it only acts when they carry SDXL
syntax, so plain sentences (brackets, ratios such as 16:9 and trailing full stops included) are sent as written.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

_TAG = re.compile(r"<[^<>]*>")
_EMBEDDING = re.compile(r"\bembedding:[^\s,()]+", re.IGNORECASE)
_WEIGHTED = re.compile(r"\(([^()]*?):\s*-?(?:\d+(?:\.\d+)?|\.\d+)\s*\)")
_BREAK = re.compile(r"\bBREAK\b")
_SPACES = re.compile(r"\s+")
#: What plain prose never holds. A weight needs a decimal point here, so "(16:9)" or "(at 12:30)" is not one.
_SDXL_SYNTAX = re.compile(
    r"<(?i:lora|lyco|hypernet):|\b(?i:embedding):[^\s,()]|\bBREAK\b|\([^()]*:\s*-?\d*\.\d+\s*\)"
)


def _key(term: str) -> str:
    return _SPACES.sub(" ", term.strip().lower())


def clip_scene_from_picture_prompt(prompt: str | None, drop_terms: Iterable[str] = ()) -> str:
    """The picture prompt as plain scene words.  ``drop_terms``: comma terms to remove (global positive, embeddings)."""

    text = str(prompt or "")
    text = _TAG.sub(" ", text)
    text = _EMBEDDING.sub(" ", text)
    text = _BREAK.sub(",", text)
    for _ in range(4):  # nested weights: ((word:1.1), other:1.2)
        replaced = _WEIGHTED.sub(r"\1", text)
        if replaced == text:
            break
        text = replaced
    text = re.sub(r"[()\[\]{}]", " ", text)
    dropped = {_key(term) for term in drop_terms if _key(term)}
    kept: list[str] = []
    seen: set[str] = set()
    for term in text.split(","):
        words = _SPACES.sub(" ", term).strip(" .;")
        key = _key(words)
        if not words or key in dropped or key in seen or re.fullmatch(r"[-:\d.\s]+", words):
            continue
        seen.add(key)
        kept.append(words)
    return ", ".join(kept)


def typed_video_words(text: str | None) -> str:
    """Typed or pasted words as a video model should get them: unchanged unless they carry SDXL syntax."""

    words = str(text or "").strip()
    return clip_scene_from_picture_prompt(words) if _SDXL_SYNTAX.search(words) else words


def terms_of(text: str | None) -> list[str]:
    """The comma terms of a global prompt, for ``drop_terms`` (weights and brackets removed so they match)."""

    return [_key(term) for term in clip_scene_from_picture_prompt(text).split(",") if term.strip()]


__all__ = ["clip_scene_from_picture_prompt", "terms_of", "typed_video_words"]
