"""Small text helpers for the Make Video tab (moved out of the large tab frame module)."""

from __future__ import annotations

from typing import Any

from src.gui.view_contracts.video_control_copy import VIDEO_WORKFLOW_CONTROL_COPY
from src.video.motion_presets import CONTROL_FIELD_PREFIX, FIELD_MOTION_PHRASE
from src.video.workflow_tasks import (
    FIELD_ENGINE,
    FIELD_LENGTH,
    FIELD_MOTION,
    FIELD_NEGATIVE,
    FIELD_SEED,
    FIELD_SMOOTH,
)

# PR-VID-UX-360: the fields the Settings editor holds, and how a suggestion's reason is titled.
_SETTINGS_FIELD_TITLES = {
    FIELD_LENGTH: "Length",
    FIELD_MOTION: "Motion",
    FIELD_SMOOTH: "Smoothing",
    FIELD_SEED: "Seed",
    FIELD_NEGATIVE: "Negative",
    FIELD_MOTION_PHRASE: "Motion words",
}
_SETTINGS_FIELDS = frozenset({FIELD_ENGINE, *_SETTINGS_FIELD_TITLES})


def _control_text(value: Any) -> str:
    return f"{value:g}" if isinstance(value, float) else str(value if value is not None else "")


def _settings_title(field: str) -> str:
    name = field.removeprefix(CONTROL_FIELD_PREFIX)
    copy = VIDEO_WORKFLOW_CONTROL_COPY.get(name)
    return _SETTINGS_FIELD_TITLES.get(field) or (
        copy[0] if copy else name.replace("_", " ").capitalize()
    )


def _frame_count_label(choice: dict[str, Any]) -> str:
    """Operator-facing label for one legal length, so nobody has to compute the duration."""

    return f"{int(choice['frames'])} frames (~{float(choice['seconds']):.1f} s)"


def _help_id(key: str) -> str:
    return "video.workflow" if key == "workflow" else f"video.workflow.{key}"
