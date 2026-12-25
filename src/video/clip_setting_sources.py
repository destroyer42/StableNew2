"""UXM-05: which layer supplied each setting of a clip, in words, for the clip form's "Why?" list.

Weakest first: the engine's own default, the suggested value for the task, the motion preset, what this form holds (typed,
or written into it by a recipe; the last write wins), the engine's length rule. Pure: it reads what ``suggest_settings``,
``intent_suggestions`` and ``reconcile`` returned and decides nothing.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from typing import Any, NamedTuple

from src.pipeline.setting_source_lines import SourceLines
from src.video.motion_presets import REASON_NO_DRIVER_PRESET, REASON_NO_PRESET
from src.video.workflow_tasks import FIELD_LENGTH, REASON_LENGTH, REASON_NEGATIVE, Suggestion

ENGINE = "the engine's default"
SUGGESTED = "suggested for this kind of clip"
PRESET = "the motion preset"
FORM = "set in this form"
RULES = "replaced by the engine's length rule"
UNUSED = "not used by this engine"

_ENGINE_REASONS = (REASON_LENGTH, REASON_NEGATIVE, REASON_NO_DRIVER_PRESET)


class SourceLine(NamedTuple):
    title: str
    layer: str
    text: str


def clip_source(
    suggestion: Suggestion,
    *,
    preset_fields: Collection[str],
    pinned: Collection[str],
    written: Collection[str],
) -> str:
    """The layer of one field. ``written``: the fields ``reconcile`` wrote; a pinned one among them was not legal."""

    field = suggestion.field
    if field in pinned:
        return RULES if field in written else FORM
    if field in preset_fields and suggestion.reason not in (
        REASON_NO_PRESET,
        REASON_NO_DRIVER_PRESET,
    ):
        return PRESET
    return ENGINE if suggestion.reason in _ENGINE_REASONS else SUGGESTED


def _text(field: str, value: Any) -> str:
    if isinstance(value, bool):
        return " on" if value else " off"
    if value in (None, "") or isinstance(value, str) and len(value) > 40:
        return ""
    return f" {value} frames" if field == FIELD_LENGTH else f" {value}"


def clip_sources(
    suggestions: Mapping[str, Suggestion],
    preset_fields: Collection[str],
    pinned: Collection[str],
    written: Collection[str],
    kept_length: Any,
    title: Callable[[str], str],
    held: Mapping[str, Any] | None = None,
) -> list[SourceLine]:
    """One line per setting: its value, the layer it comes from and the reason for an automatic choice.

    ``held``: what the form itself holds, for a reader who does not have the form in view (the phone's check)."""

    lines: list[SourceLine] = []

    def add(field: str, layer: str, rest: str) -> None:
        lines.append(SourceLine(title(field), layer, title(field) + rest))

    for field, item in suggestions.items():
        layer = clip_source(item, preset_fields=preset_fields, pinned=pinned, written=written)
        value = _text(field, item.value)
        own = _text(field, held[field]) if held and field in held else ""
        if layer == FORM:
            offered = f" (suggested:{value})" if value else ""
            add(field, layer, f"{own}: {FORM}{offered}")
        elif layer == RULES:
            was = f" (you set {kept_length})" if kept_length is not None else ""
            add(field, layer, f"{own or value}: {RULES}{was}")
        else:
            add(field, layer, f"{value}: {layer}. {item.reason}")
    return lines


def clip_source_lines(
    suggestions: Mapping[str, Suggestion],
    preset_fields: Collection[str],
    pinned: Collection[str],
    written: Collection[str],
    kept_length: Any,
    title: Callable[[str], str],
) -> list[str]:
    """``clip_sources`` as the PC form's "Why?" list shows them."""

    found = clip_sources(suggestions, preset_fields, pinned, written, kept_length, title)
    return [line.text for line in found]


def combined_lines(clips: Iterable[Sequence[SourceLine]]) -> SourceLines:
    """The lines of one or more clips for the phone's check: what the operator, the preset or a rule decided is always
    shown, the rest is counted. A setting whose line is not the same for every clip is said to differ."""

    texts: dict[str, dict[str, None]] = {}
    told: set[str] = set()
    for clip in clips:
        for line in clip:
            texts.setdefault(line.title, {})[line.text] = None
            if line.layer not in (ENGINE, SUGGESTED):
                told.add(line.title)
    full = {
        title: next(iter(found)) if len(found) == 1 else f"{title}: differs per clip"
        for title, found in texts.items()
    }
    short = [text for title, text in full.items() if title in told]
    rest = len(full) - len(short)
    if rest:
        what = "setting is" if rest == 1 else "settings are"
        short.append(f"{rest} more {what} the engine's default or a suggested value.")
    return SourceLines(tuple(short), tuple(full.values()))


__all__ = [
    "ENGINE",
    "FORM",
    "PRESET",
    "RULES",
    "SUGGESTED",
    "UNUSED",
    "SourceLine",
    "clip_source",
    "clip_source_lines",
    "clip_sources",
    "combined_lines",
]
