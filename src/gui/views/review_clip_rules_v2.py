"""What a clip in the Review list may do: Retain, Discard and Hold, as on the phone. The picture tools are off for it.

A tool that is off says why in its tooltip. A handler that a key, a double-click or an old button state can still
reach refuses with the same words (``refuse_clips``).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from pathlib import Path
from tkinter import messagebox
from typing import Any

from src.review.clip_job import is_clip

CLIP_METADATA_TEXT = "Metadata: a clip carries none in its file; More info shows its job."
CLIP_PROMPT_TEXT = "A clip carries no prompts in its file; More info shows its job."
MIXED_REASON_TEXT = (
    "Images and clips are highlighted together and their reasons differ. Highlight one kind, or use Discard "
    "without a reason."
)

#: The tools that work on the item shown, and what each needs a picture for.
_SHOWN_TOOLS = {
    "compare_button": "Compare",
    "use_picture_button": "Use this picture",
    "edit_image_button": "Edit image (mask and canvas)",
    "write_rating_button": "Write rating to file",
    "save_rating_button": "Save rating",
}
#: The tools that work on the highlighted rows.
_HIGHLIGHTED_TOOLS = {
    "send_video_button": "Make Video",
    "send_to_button": "Send to",
    "apply_selected_button": "Apply rating",
}


def clip_reason(tool: str, paths: Iterable[Path]) -> str:
    """Why ``tool`` is off for ``paths``, or ``""`` when no clip is among them."""

    clips = [path for path in paths if is_clip(path)]
    if not clips:
        return ""
    named = f"{len(clips)} clips are highlighted"
    if len(clips) == 1:
        named = f"{clips[0].name} is a clip"
    return f"{tool} works on images only: {named}."


def refuse_clips(tab: Any, tool: str, paths: Iterable[Path]) -> bool:
    """True after saying why, when a clip is among ``paths``."""

    reason = clip_reason(tool, paths)
    if reason:
        messagebox.showwarning(tool, reason, parent=tab)
    return bool(reason)


def one_media(keys: Sequence[str]) -> str:
    """``"image"`` or ``"clip"`` when every item is one, else ``""`` (their Delete reasons differ)."""

    clips = {is_clip(key) for key in keys}
    if len(clips) != 1:
        return ""
    return "clip" if clips.pop() else "image"


class PictureToolGate:
    """Switches the picture tools off while a clip is shown or highlighted, and back to what they were.

    It touches a tool only while it is off for a clip, so a list of pictures behaves as if there were no gate.
    """

    def __init__(self) -> None:
        self._tips: dict[str, str] = {}

    def refresh(self, tab: Any) -> None:
        shown = [tab._selected_image_path] if tab._selected_image_path is not None else []
        highlighted = tab._highlighted_image_paths() or shown
        for tools, paths in ((_SHOWN_TOOLS, shown), (_HIGHLIGHTED_TOOLS, highlighted)):
            for name, tool in tools.items():
                self._apply(name, getattr(tab, name), clip_reason(tool, paths))

    def _apply(self, name: str, widget: Any, reason: str) -> None:
        if reason:
            self._tips.setdefault(name, widget.tooltip.text)
            widget.configure(state="disabled")
            widget.tooltip.text = reason
        elif name in self._tips:
            widget.configure(state="normal")
            widget.tooltip.text = self._tips.pop(name)
