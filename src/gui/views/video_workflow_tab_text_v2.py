"""Small text helpers for the Make Video tab (moved out of the large tab frame module)."""

from __future__ import annotations

from typing import Any

from src.gui.view_contracts.video_control_copy import SETTINGS_FIELD_TITLES
from src.video.workflow_tasks import FIELD_ENGINE

# PR-VID-UX-360: the fields the Settings editor holds.
_SETTINGS_FIELDS = frozenset({FIELD_ENGINE, *SETTINGS_FIELD_TITLES})


def _control_text(value: Any) -> str:
    return f"{value:g}" if isinstance(value, float) else str(value if value is not None else "")


def _frame_count_label(choice: dict[str, Any]) -> str:
    """Operator-facing label for one legal length, so nobody has to compute the duration."""

    return f"{int(choice['frames'])} frames (~{float(choice['seconds']):.1f} s)"


def _help_id(key: str) -> str:
    return "video.workflow" if key == "workflow" else f"video.workflow.{key}"
