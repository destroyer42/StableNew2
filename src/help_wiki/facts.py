"""Defaults, ranges and choices of the settings a help page describes, read from the tables the app itself uses.

A page names a fact (``facts: finishing.deflicker_strength``) and never types its numbers again.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from src.pipeline.adetailer_limits import ADETAILER_NUMBERS
from src.video.finishing_controls import (
    CHOICE_DEFAULTS,
    CHOICE_TABLES,
    DEFAULT_DEFLICKER,
    NUMBER_KNOBS,
)
from src.video.make_modes import FINISH_LOOP_CHOICES


@dataclass(frozen=True)
class Fact:
    default: float | str | bool
    low: float | None = None
    high: float | None = None
    step: float | None = None
    #: The labels as the screens show them, the default's included.
    choices: tuple[str, ...] = ()

    def line(self) -> str:
        """The sentence shown under a help text: "Default 1. From 0 to 100."."""

        if isinstance(self.default, bool):
            return f"Default: {'on' if self.default else 'off'}."
        if isinstance(self.default, str):
            return f"Default: {self.default}. Choices: {', '.join(self.choices)}."
        text = f"Default {self.default:g}."
        if self.low is not None and self.high is not None:
            text += f" From {self.low:g} to {self.high:g}."
        return text


def _choice(table: tuple[tuple[str, str], ...], default: str) -> Fact:
    return Fact(default=dict(table)[default], choices=tuple(label for _key, label in table))


def _facts() -> dict[str, Fact]:
    found = {
        "finishing.deflicker": Fact(default=DEFAULT_DEFLICKER),
        "finishing.loop": _choice(FINISH_LOOP_CHOICES, FINISH_LOOP_CHOICES[0][0]),
    }
    for key, table in CHOICE_TABLES.items():
        found[f"finishing.{key}"] = _choice(table, CHOICE_DEFAULTS[key])
    for key, _label, low, high, step, default in NUMBER_KNOBS:
        found[f"finishing.{key}"] = Fact(default=default, low=low, high=high, step=step)
    return found


def _adetailer() -> dict[str, Fact]:
    """``adetailer.<key>`` for the face pass, ``adetailer.hands.<key>`` for the hand pass."""

    found = {}
    for row in ADETAILER_NUMBERS:
        for name, default in ((row.key, row.face), (f"hands.{row.key}", row.hands)):
            found[f"adetailer.{name}"] = Fact(
                default=default, low=row.low, high=row.high, step=row.step
            )
    return found


#: Name to a function, so a table that is slow to read is only read when a page asks for it.
FACT_TABLES: tuple[Callable[[], dict[str, Fact]], ...] = (_facts, _adetailer)


def fact(name: str) -> Fact | None:
    """The named fact, or ``None`` for a name no table has."""

    for table in FACT_TABLES:
        if (found := table().get(name)) is not None:
            return found
    return None


def fact_line(entry: Mapping[str, Any]) -> str:
    found = fact(str(entry.get("facts") or ""))
    return found.line() if found else ""
