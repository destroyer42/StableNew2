"""PHONE-BATCH PB-3b: edit a prompt by operations, so one edit can be applied to pictures whose prompts differ.

Pure text: no I/O, no application state. A prompt is read as comma-separated terms (a comma inside brackets does not
split). Matching ignores case and a term's weight wrapper, so ``(blue eyes:1.2)`` matches "blue eyes" and keeps its
weight when a word inside it is replaced. ``<...>`` tags are never matched or changed. Order: replace, remove, add.

* **replace** a word or phrase wherever it appears as whole words (one pair);
* **remove** whole terms only: "eyes" never cuts into "bright blue eyes" (that is what replace is for);
* **add** terms at the end, skipping any that is already there.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

#: ``(((blue eyes:1.2)))``, ``[blue eyes]``, ``(blue eyes)``: the brackets, the words, then the weight and closing brackets.
_WRAPPED = re.compile(r"([(\[]+)(.*?)((?::\s*-?(?:\d+\.?\d*|\.\d+))?[)\]]+)", re.DOTALL)
_ESCAPE = re.compile(r"\\([()\[\]{}])")
_OPEN, _CLOSE = "([<", ")]>"


@dataclass(frozen=True)
class PromptEdits:
    """The operations of one edit. Empty members do nothing."""

    replace_from: str = ""
    replace_to: str = ""
    remove: tuple[str, ...] = ()
    add: tuple[str, ...] = ()
    negative_add: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.replace_from or self.remove or self.add or self.negative_add)


@dataclass(frozen=True)
class Edited:
    """One prompt after the operations: ``notes`` say what an operation could not do, ``changed`` whether the terms
    differ at all."""

    text: str
    changed: bool
    notes: tuple[str, ...] = ()


def _balance(text: str) -> int:
    """Opening minus closing brackets (``0`` when they pair up); an escaped bracket is a letter."""

    depth, index = 0, 0
    while index < len(text):
        char = text[index]
        if char == "\\":
            index += 2
            continue
        depth += (char in _OPEN) - (char in _CLOSE)
        index += 1
    return depth


def split_terms(text: str) -> list[str]:
    """The terms of a prompt: commas and line breaks outside brackets separate them."""

    if _balance(text):  # an unbalanced bracket would swallow every comma after it: split plainly
        return [term.strip() for term in re.split(r"[,\n]", text) if term.strip()]
    terms: list[str] = []
    depth, start, index = 0, 0, 0
    while index < len(text):
        char = text[index]
        if char == "\\":
            index += 2
            continue
        if char in _OPEN:
            depth += 1
        elif char in _CLOSE:
            depth -= 1
        elif char in ",\n" and depth == 0:
            terms.append(text[start:index])
            start = index + 1
        index += 1
    terms.append(text[start:])
    return [term.strip() for term in terms if term.strip()]


def is_tag(term: str) -> bool:
    return term.startswith("<")


def _wrapped(term: str) -> tuple[str, str, str]:
    """``(opening brackets, words, weight and closing brackets)``; the words alone when the term is not wrapped."""

    found = _WRAPPED.fullmatch(term)
    if found is not None:
        opening, words, closing = found.groups()
        if len(opening) == len(closing.lstrip(":0123456789.- \t")):
            return opening, words, closing
    return "", term, ""


def _key(words: str) -> str:
    return " ".join(_ESCAPE.sub(r"\1", words).casefold().split())


def term_key(term: str) -> str:
    """What a term is matched by: its words without a weight wrapper, ignoring case and spacing."""

    return _key(_wrapped(term.strip())[1])


def _phrase(words: str) -> re.Pattern[str]:
    parts = [re.escape(part) for part in words.split()]
    return re.compile(r"(?<!\w)" + r"\s+".join(parts) + r"(?!\w)", re.IGNORECASE)


def _quoted(words: str) -> str:
    return f'"{words}"'


def edit_positive(text: str, edits: PromptEdits) -> Edited:
    """``text`` with ``replace_from``/``replace_to``, then ``remove``, then ``add`` applied."""

    return _apply(text, edits.replace_from, edits.replace_to, edits.remove, edits.add)


def edit_negative(text: str, edits: PromptEdits) -> Edited:
    """``text`` with ``negative_add`` added."""

    return _apply(text, "", "", (), edits.negative_add)


def _replaced(terms: list[str], old: str, new: str) -> tuple[list[str], bool]:
    pattern = _phrase(old)
    found, out = False, []
    for term in terms:
        if is_tag(term):
            out.append(term)
            continue
        opening, words, closing = _wrapped(term)
        changed = pattern.sub(lambda _match: new, words)
        if changed == words:
            out.append(term)
            continue
        found = True
        changed = " ".join(changed.split())
        if changed:  # a term whose only words were replaced by nothing is dropped
            out.append(f"{opening}{changed}{closing}")
    return out, found


def _apply(
    text: str, replace_from: str, replace_to: str, remove: Iterable[str], add: Iterable[str]
) -> Edited:
    original = split_terms(text)
    terms = list(original)
    notes: list[str] = []

    old, new = replace_from.strip(), replace_to.strip()
    if old:
        terms, found = _replaced(terms, old, new)
        if not found:
            notes.append(f"{_quoted(old)} not found")

    for wanted in remove:
        key = _key(wanted)
        if not key:
            continue
        kept = [term for term in terms if is_tag(term) or term_key(term) != key]
        if len(kept) != len(terms):
            terms = kept
            continue
        longer = any(
            not is_tag(term) and _phrase(key).search(_key(_wrapped(term)[1])) for term in terms
        )
        reason = "is inside a longer phrase: left as it is" if longer else "not found"
        notes.append(f"{_quoted(wanted.strip())} {reason}")

    for wanted in add:
        words = wanted.strip()
        if words and all(term_key(term) != _key(words) for term in terms):
            terms.append(words)

    return Edited(", ".join(terms), terms != original, tuple(notes))


__all__ = [
    "Edited",
    "PromptEdits",
    "edit_negative",
    "edit_positive",
    "is_tag",
    "split_terms",
    "term_key",
]
