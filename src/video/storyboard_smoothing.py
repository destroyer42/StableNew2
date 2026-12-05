"""CONT-SMOOTH: the parent take's smoothed-movie record a Continue freezes at admission (Tk-free).

Kept apart from the submission service so the controller stays under its size ratchet.
"""

from __future__ import annotations

from typing import Any

from src.video.sequence_plan import ROOT_PARENT
from src.video.storyboard_cuts import parent_smoothed_lead_in
from src.video.storyboard_tree import StoryboardTree


def smoothed_lead_in(
    repository: Any, tree: StoryboardTree, request: Any, lead_in: Any, output_root: str
) -> dict[str, Any] | None:
    """What the executor needs to reuse the parent take's already-smoothed frames, or ``None``.

    ``None`` when there is no lead-in, smoothing is off, the parent is the root clip (its smoothed movie has no
    per-frame record), the parent take is unknown, or the parent attempt's ledger shows no usable smoothed assembly;
    the job then smooths its whole cut. The executor re-checks multiplier, rate, file and hash when it runs.
    """

    if lead_in is None or not request.smooth or request.parent_id == ROOT_PARENT:
        return None
    take = next((item for item in tree.takes if item.take_id == request.parent_id), None)
    if take is None:
        return None
    try:
        return parent_smoothed_lead_in(repository, take, [output_root])
    except (OSError, ValueError, KeyError):
        return None


__all__ = ["smoothed_lead_in"]
