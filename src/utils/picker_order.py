"""The one order for every list of names a person picks from, on the PC and on the phone.

Alphabetical by the text shown: case is ignored, digits count as numbers (``v2`` before ``v10``) and a mark this app
adds after a name, such as ``(unqualified)``, does not count. Entries that are not names (``None``, ``Automatic``) stay
on top in the order they came.

Only what is *shown* is sorted. A caller that falls back to the first entry takes it from its own list, before sorting,
so a default never depends on the alphabet; a caller that cuts a long list cuts first and sorts what is left.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from typing import Any, TypeVar

T = TypeVar("T")

_DIGITS = re.compile(r"(\d+)")
_MARKS = re.compile(
    r"(?:\s*\((?:unqualified|unsupported|unverified|recommended|experimental)\))+\s*$",
    re.IGNORECASE,
)
# Entries that mean "no choice of my own". Lists with other such entries name them with ``top``.
_NOT_NAMES = frozenset(
    {
        "",
        "none",
        "(none)",
        "automatic",
        "not set",
        "all",
        "no vae (model default)",
        "use base model",
        "inherit base generation",
        "use the pc's model",
        "(no template)",
    }
)


def picker_key(text: object) -> tuple[Any, ...]:
    """Sort key of one shown name."""

    shown = str(text).strip()
    parts = _DIGITS.split(_MARKS.sub("", shown).casefold())
    # ``split`` with a group alternates text and digits, so equal positions always compare alike.
    natural = tuple(int(part) if index % 2 else part for index, part in enumerate(parts))
    return natural, shown.casefold(), shown


def in_picker_order(
    values: Iterable[T], *, top: Iterable[str] = (), key: Callable[[T], object] = str
) -> list[T]:
    """``values`` as a picker shows them; ``key`` gives an entry's shown text, ``top`` more entries that stay first."""

    fixed = _NOT_NAMES | {str(item).strip().casefold() for item in top}
    first: list[T] = []
    names: list[T] = []
    for value in values:
        (first if str(key(value)).strip().casefold() in fixed else names).append(value)
    return first + sorted(names, key=lambda value: picker_key(key(value)))


__all__ = ["in_picker_order", "picker_key"]
