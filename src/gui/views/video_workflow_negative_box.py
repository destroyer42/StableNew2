"""The Video Workflow tab's negative box: shown only for an engine that reads it, with a note at CFG 1 saying it does nothing (kept editable so saved values still load)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from src.video.video_workflow_intent import NEGATIVE_NO_EFFECT_NOTE, negative_prompt_has_no_effect

_HINT = "Things that should not appear in the clip."


def show_negative_box(
    widgets: tuple[Any, Any, Any], visible: bool, projection: Mapping[str, Any]
) -> None:
    """``widgets`` are the label, the text box and the hint; ``projection`` is the engine's ``operator_projection``."""

    _label, _text, hint = widgets
    for widget in widgets:
        widget.grid() if visible else widget.grid_remove()
    no_effect = negative_prompt_has_no_effect(projection)
    hint.configure(text=NEGATIVE_NO_EFFECT_NOTE if no_effect else _HINT)
