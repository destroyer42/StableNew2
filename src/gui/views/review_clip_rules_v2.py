"""What a clip in the Review list may do: Retain, Discard and Hold, as on the phone. The picture tools are off for it.

Compare and Make Video are also off while there is nothing to act on. A tool that is off says why in its tooltip. A handler that a key, a double-click or an old button state can still
reach refuses with the same words (``refuse_clips``).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from pathlib import Path
from tkinter import messagebox
from typing import Any

from src.gui.views.review_clip_frame_v2 import refresh_frame_action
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
}
#: The tools that work on the highlighted rows.
_HIGHLIGHTED_TOOLS = {
    "send_video_button": "Make Video",
    "send_to_button": "Send to",
    "apply_selected_button": "Apply rating",
}


NOTHING_SHOWN_TEXT = "Compare needs an image: open some and pick one in the Images list."
NOTHING_HIGHLIGHTED_TEXT = "Make Video needs an image highlighted in the Images list."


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

    It touches a tool only while it is off for a clip (or, for Compare and Make Video, while there is nothing to act
    on), so otherwise a list of pictures behaves as if there were no gate.
    """

    def __init__(self) -> None:
        self._tips: dict[str, str] = {}

    def refresh(self, tab: Any) -> None:
        refresh_frame_action(tab)
        shown = [tab._selected_image_path] if tab._selected_image_path is not None else []
        selected = tab._highlighted_image_paths()
        highlighted = selected or shown
        empty = {
            "compare_button": "" if shown else NOTHING_SHOWN_TEXT,
            "send_video_button": "" if selected else NOTHING_HIGHLIGHTED_TEXT,
        }
        for tools, paths in ((_SHOWN_TOOLS, shown), (_HIGHLIGHTED_TOOLS, highlighted)):
            for name, tool in tools.items():
                reason = clip_reason(tool, paths) or empty.get(name, "")
                self._apply(name, getattr(tab, name), reason)

    def _apply(self, name: str, widget: Any, reason: str) -> None:
        if reason:
            self._tips.setdefault(name, widget.tooltip.text)
            widget.configure(state="disabled")
            widget.tooltip.text = reason
        elif name in self._tips:
            widget.configure(state="normal")
            widget.tooltip.text = self._tips.pop(name)
