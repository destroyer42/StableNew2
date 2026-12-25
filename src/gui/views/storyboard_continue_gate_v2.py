"""The Storyboard's Preview and Queue buttons: off while there is nothing to continue, with the reason as tooltip."""

from __future__ import annotations

from typing import Any

from src.gui.tooltip import attach_tooltip


def gate_continue(tab: Any, reason: str) -> None:
    """Both buttons of ``tab`` off while ``reason`` says why; ``""`` turns them on."""

    for button in (tab.preview_button, tab.queue_button):
        tooltip = getattr(button, "gate_tooltip", None) or attach_tooltip(button, "")
        button.gate_tooltip = tooltip
        tooltip.text = reason
        button.configure(state="disabled" if reason else "normal")
