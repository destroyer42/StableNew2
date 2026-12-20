"""The Video Workflow tab's negative box: shown only for an engine that reads it, locked with a note at CFG 1."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from src.video.video_workflow_intent import NEGATIVE_NO_EFFECT_NOTE, negative_prompt_has_no_effect

_HINT = "Things that should not appear in the clip."


def show_negative_box(
    widgets: tuple[Any, Any, Any], visible: bool, projection: Mapping[str, Any]
) -> None:
    """``widgets`` are the label, the text box and the hint; ``projection`` is the engine's ``operator_projection``."""

    label, text, hint = widgets
    for widget in widgets:
        widget.grid() if visible else widget.grid_remove()
    no_effect = negative_prompt_has_no_effect(projection)
    try:
        text.configure(state="disabled" if no_effect else "normal")
    except Exception:  # noqa: BLE001 - a widget that cannot be locked is left as it is
        pass
    hint.configure(text=NEGATIVE_NO_EFFECT_NOTE if no_effect else _HINT)
    del label
