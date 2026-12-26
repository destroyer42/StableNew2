"""CONTROL-USE-COUNT: which phone names may be counted: only names that are written in the phone app's own code.

A hook name can end in an id (a character, a picture). This module reads the page's scripts and reduces each name to a
fixed one, so no id, and nothing typed or chosen, is kept. ``services/review_gateway/review_gateway/control_names.py``
is this file word for word (the gateway never imports ``src/``); a test holds the two together.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

#: The most letters a name may have.
LIMIT = 80
_SHAPE = re.compile(r"[a-z0-9_.-]+\*?")
_WHOLE = re.compile(r'"([a-z][a-z0-9_]*(?:[.-][a-z0-9_]+)+)"')
_WORD = re.compile(r'"([a-z0-9_]+)"')
_TEMPLATE = re.compile(r"`([a-z][a-z0-9_]*(?:[.-][a-z0-9_]+)*[.-])\$\{")
#: Added by code to a name that is written whole (a sheet's buttons, a table's rows).
_SUFFIXES = ("-text", "-cancel", "-confirm", ".row", "-note")
#: Where the changing end is one of the app's own words (a tab, a setting); everywhere else it is left out.
_OWN_WORDS = (
    "tabs.",
    "settings.",
    "core.setting.",
    "core.view-",
    "core.more-",
    "create.worker-",
    "clips.",
    "kit.decide-",
    "characters.step.",
    "characters.bar.",
)
_CONTROL_LINE = re.compile(r'button\(|"(?:button|input|select|textarea|summary|a)"|toggle\(')
_HOOKED = re.compile(r'(?:hook:|"data-hook":|dataset\.hook =)\s*"([a-z][a-z0-9_.-]*)"')


def shaped(name: object) -> bool:
    return isinstance(name, str) and len(name) <= LIMIT and _SHAPE.fullmatch(name) is not None


@dataclass(frozen=True)
class Vocabulary:
    whole: frozenset[str]
    words: frozenset[str]
    templates: tuple[str, ...]  # longest first
    #: Names written on a line that makes a control: what the report lists as never used.
    controls: frozenset[str]

    def fixed(self, name: object) -> str | None:
        """The fixed name to count for ``name``, or ``None`` when the code has no such name."""

        if not isinstance(name, str) or not 0 < len(name) <= 200:
            return None
        if name in self.whole:
            return name if shaped(name) else None
        for suffix in _SUFFIXES:
            if name.endswith(suffix) and name[: -len(suffix)] in self.whole:
                return name if shaped(name) else None
        if name.endswith("*"):  # already reduced once
            return name if name[:-1] in self.templates else None
        for prefix in self.templates:
            if name.startswith(prefix):
                own = prefix in _OWN_WORDS and name[len(prefix) :] in self.words
                found = name if own else f"{prefix}*"
                return found if shaped(found) else None
        return None


def vocabulary(static_dir: Path) -> Vocabulary:
    """Read the page's scripts under ``static_dir``. A file that cannot be read adds nothing."""

    whole: set[str] = set()
    words: set[str] = set()
    templates: set[str] = set()
    controls: set[str] = set()
    for path in sorted(Path(static_dir).rglob("*.js")):
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        whole.update(_WHOLE.findall(text))
        words.update(_WORD.findall(text))
        templates.update(_TEMPLATE.findall(text))
        for line in text.splitlines():
            if _CONTROL_LINE.search(line):
                controls.update(_HOOKED.findall(line))
    ordered = tuple(sorted(templates, key=lambda one: (-len(one), one)))
    return Vocabulary(frozenset(whole | controls), frozenset(words), ordered, frozenset(controls))
