"""Small pieces of the Video Workflow tab kept beside it: its file-picker types and the time of each length."""

from __future__ import annotations

from typing import Any

from src.gui.views.video_workflow_source_card_v2 import run_target_size
from src.video.length_times import length_times_line
from src.video.motion_intent import DurationOption, duration_label, duration_options

IMAGE_FILETYPES = [
    ("PNG files", "*.png"),
    ("Image files", "*.png *.jpg *.jpeg *.webp *.bmp *.tiff *.tif"),
    ("All files", "*.*"),
]
VIDEO_FILETYPES = [
    ("Video files", "*.mp4 *.webm *.mov *.mkv"),
    ("All files", "*.*"),
]


def sync_length_times(
    tab: Any, source_size: tuple[int, int] | None = None, *, resized: bool = False
) -> None:
    """CLIP-LENGTH-COST: the expected time beside each length (cached history; nothing is read here).

    ``resized``: the source picture was looked at again and is ``source_size`` (``None``: there is none).
    """

    if resized:
        meta = tab._workflow_map.get(tab.workflow_var.get().strip(), {})
        policy = (meta.get("motion_readiness") or {}).get("source_preparation")
        tab._length_times_size = run_target_size(policy, source_size)
    policy = tab._length_policy()
    stats = getattr(tab.app_controller, "duration_stats_service", None)
    if policy is None or stats is None:
        tab.motion_intent_panel.set_times("")
        return
    options = duration_options(policy)
    current = tab._current_frames()
    if current is not None and current not in [option.frames for option in options]:
        options = (*options, DurationOption(duration_label(current, policy), current))
    tab.motion_intent_panel.set_times(
        length_times_line(
            stats,
            tab._selected_workflow_identity(),
            getattr(tab, "_length_times_size", None),
            options,
        )
    )


__all__ = ["IMAGE_FILETYPES", "VIDEO_FILETYPES", "sync_length_times"]
