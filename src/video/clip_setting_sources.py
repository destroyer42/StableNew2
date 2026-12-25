"""UXM-05: which layer supplied each setting of a clip, in words, for the clip form's "Why?" list.

Weakest first: the engine's own default, the suggested value for the task, the motion preset, what this form holds (typed,
or written into it by a recipe; the last write wins), the engine's length rule. Pure: it reads what ``suggest_settings``,
``intent_suggestions`` and ``reconcile`` returned and decides nothing.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from typing import Any

from src.video.motion_presets import REASON_NO_DRIVER_PRESET, REASON_NO_PRESET
from src.video.workflow_tasks import FIELD_LENGTH, REASON_LENGTH, REASON_NEGATIVE, Suggestion

ENGINE = "the engine's default"
SUGGESTED = "suggested for this kind of clip"
PRESET = "the motion preset"
FORM = "set in this form"
RULES = "replaced by the engine's length rule"

_ENGINE_REASONS = (REASON_LENGTH, REASON_NEGATIVE, REASON_NO_DRIVER_PRESET)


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


def clip_source_lines(
    suggestions: Mapping[str, Suggestion],
    preset_fields: Collection[str],
    pinned: Collection[str],
    written: Collection[str],
    kept_length: Any,
    title: Callable[[str], str],
) -> list[str]:
    """One line per setting: its value, the layer it comes from and the reason for an automatic choice."""

    lines: list[str] = []
    for field, item in suggestions.items():
        layer = clip_source(item, preset_fields=preset_fields, pinned=pinned, written=written)
        value = _text(field, item.value)
        if layer == FORM:
            offered = f" (suggested:{value})" if value else ""
            lines.append(f"{title(field)}: {FORM}{offered}")
        elif layer == RULES:
            was = f" (you set {kept_length})" if kept_length is not None else ""
            lines.append(f"{title(field)}{value}: {RULES}{was}")
        else:
            lines.append(f"{title(field)}{value}: {layer}. {item.reason}")
    return lines


__all__ = [
    "ENGINE",
    "FORM",
    "PRESET",
    "RULES",
    "SUGGESTED",
    "clip_source",
    "clip_source_lines",
]
