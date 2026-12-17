"""PHONE-UX-16: one vocabulary. No retired word in a label, or in a text a module of the phone app holds.

Three status words plus "Needs you", and one word per thing: picture (not image), clip (not video), "the PC" (not
desktop, StableNew or gateway), "Edit prompt" (not Tweak), "Variations" (not variants or values). API fields, contract
keys, hooks and class names are not words on screen: a literal counts only when it reads as text (it holds a space or
starts with a capital), and only whole words match.
"""

from __future__ import annotations

import re
from typing import Any

from tests.review_gateway_service.labels_file import STATIC_DIR, labels

RETIRED = re.compile(
    r"\b(images?|videos?|desktop|gateway|stablenew|tweak(ed)?|variants?|values?|sending|unsent|refused"
    r"|applied|not saved|waiting for (the )?pc)\b",
    re.IGNORECASE,
)

#: The real exceptions, by exact text: product and model names, and a group name the PC supplies.
ALLOWED = (
    "StableNew Review",
    "Z-Image",
    "Qwen-Image",
    "X-Review-Gateway",
    "Tweaked prompts",
    "Clip variants",  # the PC supplies this batch name (clip_assembly.GROUP_NAME); isVariant() matches on it
    # CSS selectors, element names and class lists: never shown.
    "img, video",
    "VIDEO",
    "muted tweak-notes",
    "muted variant-state",
    "variants ${mode}",
    "actions variant-all",
    "muted recipe-values",
    "clips.vary-value-${n + 1}-${half}",
)

_LITERAL = re.compile(r'"((?:[^"\\\n]|\\.)*)"|\'((?:[^\'\\\n]|\\.)*)\'|`((?:[^`\\]|\\.)*)`')
_SKIPPED = re.compile(r"^\s*(//|/\*|\*|import\b|export \*)")
_TRAILING = re.compile(r"\s//\s.*$")


def retired_word(text: str) -> str | None:
    for allowed in ALLOWED:
        text = text.replace(allowed, "")
    found = RETIRED.search(re.sub(r"\$\{[^}]*\}|\{\w+\}", "", text))
    return found.group(0) if found else None


def _label_values(node: Any, key: str = ""):
    if isinstance(node, dict):
        for name, child in node.items():
            yield from _label_values(child, f"{key}.{name}" if key else name)
    else:
        yield key, node


def _module_texts(source: str):
    for number, line in enumerate(source.splitlines(), 1):
        if _SKIPPED.match(line):
            continue
        for match in _LITERAL.finditer(_TRAILING.sub("", line)):
            text = next(group for group in match.groups() if group is not None)
            if text in ALLOWED:
                continue
            if " " in text.strip() or text[:1].isupper():
                yield number, text


def test_no_label_holds_a_retired_word() -> None:
    bad = [f"{key}: {text}" for key, text in _label_values(labels()) if retired_word(text)]
    assert bad == []


def test_no_module_holds_a_retired_word_in_a_text() -> None:
    paths = [p for p in sorted(STATIC_DIR.rglob("*.js")) if p.name != "labels.js"]
    assert len(paths) > 100
    bad = [
        f"{path.relative_to(STATIC_DIR).as_posix()}:{number}: {text}"
        for path in paths
        for number, text in _module_texts(path.read_text(encoding="utf-8"))
        if retired_word(text)
    ]
    assert bad == []


def test_the_guard_reads_words_not_identifiers() -> None:
    assert retired_word("Delete this image?") == "image"
    assert retired_word("waiting for PC") == "waiting for PC"
    assert retired_word("img2img of the picture") is None
    assert retired_word("{value} of ${values.length}") is None
    assert list(_module_texts('send("image_id", "clip-variants"); // the old video')) == []
