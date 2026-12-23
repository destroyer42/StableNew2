"""One place that builds the regular expressions for ``<lora:name:weight>`` tags (and ``{lora:...}`` where used).

Every image-path caller used to carry its own pattern, each slightly different (spaces, case, which characters end a
name, whether a weight is required). The parser keeps all those behaviours as *options*: a caller asks for the exact
shape it had and gets a compiled pattern that matches character for character what its own pattern matched.
``tests/prompting/test_lora_syntax_characterisation.py`` pins each caller's pattern text and its output on a shared set of
tricky prompts, so a change of behaviour shows up as a failing test, never silently.

Imports only ``re`` so any layer may use it.
"""

from __future__ import annotations

import re
from typing import Final

#: Delimiters: ``angle`` is ``<lora:...>``; ``brace`` is ``{lora:...}``. Each gives (open, close, the character that ends
#: "up to the close" inside a character class).
_DELIMITERS: Final[dict[str, tuple[str, str, str]]] = {
    "angle": ("<", ">", ">"),
    "brace": (r"\{", r"\}", "}"),
}

#: What follows the opener. ``{c}`` is the closing character inside a class. Each entry is one caller's historic shape.
BODIES: Final[dict[str, str]] = {
    "any": r"[^{c}]*",  # the whole tag, nothing captured
    "any1": r"[^{c}]+",  # the same but at least one character
    "capture_any": r"([^{c}]*)",  # one group: everything after the colon
    "named_any": r"(?P<body>[^{c}]*)",  # one named group; used with close=False for an unterminated tag
    "name_weight": r"([^:{c}]+):([^{c}]+)",  # name and a required, loosely read weight
    "name_decimal": r"([^<>:]+):([-+]?[0-9]*\.?[0-9]+)",  # name and a required plain decimal weight
    "name_opt_decimal": r"([^:{c}]+)(?::([-+]?[0-9.]+))?",  # name and an optional weight
    "spaced_signed": r"\s*([^<>:]+?)\s*(?::\s*([-+]?\d*\.?\d+)\s*)?",  # spaces allowed, signed optional weight
}

#: ``<lora:...>`` or ``<lyco:...>``: the usual pair of tag words.
LORA_OR_LYCO: Final = ("lora", "lyco")


def opener_source(
    kinds: tuple[str, ...] = ("lora",),
    *,
    spaced: bool = True,
    capture_kind: bool = False,
    delimiters: str = "angle",
) -> str:
    """The text that opens a tag, up to and including the colon, e.g. ``<\\s*(?:lora|lyco)\\s*:``."""

    opening = _DELIMITERS[delimiters][0]
    space = r"\s*" if spaced else ""
    joined = "|".join(kinds)
    if capture_kind:
        group = f"({joined})"
    elif len(kinds) == 1:
        group = joined
    else:
        group = f"(?:{joined})"
    return f"{opening}{space}{group}{space}:"


def tag_source(
    kinds: tuple[str, ...] = ("lora",),
    *,
    body: str = "any",
    spaced: bool = True,
    capture_kind: bool = False,
    close: bool = True,
    delimiters: str = "angle",
) -> str:
    """The pattern text for one tag shape (see ``BODIES`` for ``body``)."""

    _opening, closing, cls = _DELIMITERS[delimiters]
    text = opener_source(kinds, spaced=spaced, capture_kind=capture_kind, delimiters=delimiters)
    text += BODIES[body].replace("{c}", cls)
    return text + (closing if close else "")


def compile_tag(
    kinds: tuple[str, ...] = ("lora",),
    *,
    body: str = "any",
    spaced: bool = True,
    capture_kind: bool = False,
    close: bool = True,
    delimiters: str = "angle",
    ignore_case: bool = True,
) -> re.Pattern[str]:
    """``tag_source`` compiled; ``ignore_case=False`` for the callers that were case sensitive."""

    return re.compile(
        tag_source(
            kinds,
            body=body,
            spaced=spaced,
            capture_kind=capture_kind,
            close=close,
            delimiters=delimiters,
        ),
        re.IGNORECASE if ignore_case else 0,
    )
