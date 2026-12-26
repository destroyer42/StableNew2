"""UNI3C-MORE-MOVES: the phone's camera move on a new clip (the camera engine only).

The request carries three flat settings, ``camera_move``, ``camera_distance`` and ``camera_speed`` (the engine's own
control names).  They fill the form's ``operator_controls`` as the PC form does; the desktop's validator
(``src/video/workflow_controls.py``) holds each move's limits, and a refusal says why in its words.  Pure.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from src.app.phone_control.clip_helpers import refusal
from src.video import camera_guide
from src.video.workflow_controls import resolve_operator_controls

KEYS: Final = frozenset(
    {camera_guide.MOVE_CONTROL, camera_guide.DISTANCE_CONTROL, camera_guide.SPEED_CONTROL}
)
#: The engine entry's ``supports`` token: the clip form then asks for the move, how far and how fast.
SUPPORTS_TOKEN: Final = "camera_move"


def split(asked: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """``(the other settings, the camera picks)``."""

    picks = {key: value for key, value in asked.items() if key in KEYS}
    return {key: value for key, value in asked.items() if key not in KEYS}, picks


def controls(action: str, spec: Any, picks: Mapping[str, Any], version: int) -> dict[str, Any]:
    """The engine's checked camera controls (empty for an engine without them), or a refusal saying why."""

    if camera_guide.declared(spec) is None:
        if picks:
            raise refusal(action, "This engine takes no camera move.", version)
        return {}
    try:
        return resolve_operator_controls(spec, {"operator_controls": dict(picks)}) or {}
    except ValueError as wrong:
        raise refusal(action, str(wrong), version) from wrong


def text(resolved: Mapping[str, Any]) -> str:
    """The move as a change list says it."""

    names = {move.move_id: move.label for move in camera_guide.MOVES}
    return (
        f"{names[resolved[camera_guide.MOVE_CONTROL]]}, how far "
        f"{resolved[camera_guide.DISTANCE_CONTROL]:g}, how fast {resolved[camera_guide.SPEED_CONTROL]:g}"
    )


__all__ = ["KEYS", "SUPPORTS_TOKEN", "controls", "split", "text"]
