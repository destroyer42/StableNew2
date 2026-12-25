"""UXM-05: the clip form's "Why?" list names, per setting, the layer that supplied it (weakest first: 1 to 5)."""

from __future__ import annotations

from typing import Any

from src.video.clip_setting_sources import (
    ENGINE,
    FORM,
    PRESET,
    RULES,
    SUGGESTED,
    clip_source_lines,
)
from src.video.workflow_tasks import (
    FIELD_LENGTH,
    FIELD_MOTION,
    TASK_ANIMATE,
    Suggestion,
    reconcile,
    suggest_settings,
)

RECORD: dict[str, Any] = {
    "workflow_id": "made-up",
    "frame_count": {
        "default": 49,
        "choices": [{"frames": 25, "seconds": 1.0}, {"frames": 49, "seconds": 2.0}],
    },
}
SHORTER = {FIELD_LENGTH: Suggestion(FIELD_LENGTH, 25, "Slow push preset: made up")}


def _line(
    field: str,
    *,
    preset: dict[str, Suggestion] | None = None,
    pinned: tuple[str, ...] = (),
    length: Any = 49,
) -> str:
    """The real suggestions and the real length rule, in the order the form applies them."""

    suggestions = suggest_settings(TASK_ANIMATE, RECORD, rife_available=True)
    suggestions.update(preset or {})
    written, _notes = reconcile({FIELD_LENGTH: length}, pinned, suggestions, RECORD)
    lines = clip_source_lines(suggestions, preset or {}, pinned, written, length, lambda name: name)
    (line,) = [line for line in lines if line.startswith(field)]
    return line


def test_layer_1_the_engines_own_default_is_named() -> None:
    assert _line(FIELD_LENGTH).startswith(f"{FIELD_LENGTH} 49 frames: {ENGINE}.")


def test_layer_2_a_suggested_value_is_named_with_its_reason() -> None:
    line = _line(FIELD_MOTION)
    assert line == f"{FIELD_MOTION} gentle: {SUGGESTED}. A safe starting point."


def test_layer_3_the_motion_preset_wins_over_the_default() -> None:
    line = _line(FIELD_LENGTH, preset=SHORTER)
    assert line == f"{FIELD_LENGTH} 25 frames: {PRESET}. Slow push preset: made up"


def test_layer_4_the_forms_own_value_wins_over_the_preset() -> None:
    line = _line(FIELD_LENGTH, preset=SHORTER, pinned=(FIELD_LENGTH,))
    assert line == f"{FIELD_LENGTH}: {FORM} (suggested: 25 frames)"


def test_layer_5_the_engines_length_rule_replaces_a_length_it_does_not_offer() -> None:
    line = _line(FIELD_LENGTH, pinned=(FIELD_LENGTH,), length=60)
    assert line == f"{FIELD_LENGTH} 49 frames: {RULES} (you set 60)"
