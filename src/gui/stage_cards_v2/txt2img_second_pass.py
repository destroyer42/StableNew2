"""The txt2img card's Hires fix rows when the chosen model has no second pass.

The card's variables are never written: a stored choice stays stored and comes back with a model that has the pass.
While the rows are hidden the switch reads as off for everything built from the card (jobs, final size, summary).
"""

from __future__ import annotations

from typing import Any


def hires_on(card: Any) -> bool:
    """Whether hires fix is switched on and offered for the chosen model."""

    return bool(card.hires_enabled_var.get()) and not getattr(card, "_hires_rows_hidden", False)


def show_hires_rows(card: Any, shown: bool) -> None:
    if shown != getattr(card, "_hires_rows_hidden", False):
        return
    card._hires_rows_hidden = not shown
    if shown:
        card._hires_frame.grid()  # ``grid_remove`` kept its options
    else:
        card._hires_frame.grid_remove()
    card._update_final_size()
    card._refresh_advanced_generation_summary()


__all__ = ["hires_on", "show_hires_rows"]
