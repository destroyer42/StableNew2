"""The Review tab's last-decision strip: the PC match of the phone's bar (PHONE-UX-08).

One line under the picture for the decision Undo would take back next: a small thumbnail of that image, the decision in
one coloured word, its reasons and Undo. It is hidden while there is no decision to undo. It only shows what the
workspace session holds; Undo is the tab's own.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Sequence
from pathlib import Path
from tkinter import ttk
from typing import Any

from PIL import Image, ImageTk

from src.gui.tooltip import attach_tooltip
from src.gui.ui_tokens import TOKENS
from src.gui.view_contracts.media_inspector_contract import VIDEO_SUFFIXES

THUMBNAIL_EDGE = 40

#: The phone's words and colours (``labels.js``; ``--keep`` and ``--delete`` in ``core.css``).
_WORDS = {
    "retain": ("Kept", "#1a7f45", "#ffffff"),
    "discard": ("Deleted", "#c43a33", "#ffffff"),
    "rework": ("Rework", TOKENS.colors.status_warning, "#000000"),
}
#: A decision that left the image with none (Restore).
_CLEARED = ("Restored", TOKENS.colors.surface_tertiary, TOKENS.colors.text_muted)


def _decode_thumbnail(path: Path) -> Image.Image:
    with Image.open(path) as source:
        source.draft("RGB", (THUMBNAIL_EDGE * 2, THUMBNAIL_EDGE * 2))
        source.thumbnail((THUMBNAIL_EDGE, THUMBNAIL_EDGE))
        return source.convert("RGB")


class LastDecisionStrip(ttk.Frame):
    def __init__(self, master: tk.Misc, *, runner: Any, on_undo: Callable[[], None]) -> None:
        super().__init__(master, style="Panel.TFrame")
        self._runner = runner
        self._photo: ImageTk.PhotoImage | None = None
        self._thumbnail_path: Path | None = None
        self.columnconfigure(2, weight=1)
        # A fixed box, so the strip keeps its height while the thumbnail is read and for a clip.
        box = ttk.Frame(self, style="Panel.TFrame", width=THUMBNAIL_EDGE, height=THUMBNAIL_EDGE)
        box.grid(row=0, column=0)
        box.grid_propagate(False)
        box.columnconfigure(0, weight=1)
        box.rowconfigure(0, weight=1)
        self.thumbnail = ttk.Label(box, style="Dark.TLabel", anchor="center")
        self.thumbnail.grid(row=0, column=0)
        self.word = tk.Label(self, padx=8, pady=2)
        self.word.grid(row=0, column=1, padx=8)
        # One line: a long list of reasons is cut at the edge rather than pushing the picture down.
        self.reasons = ttk.Label(self, style="Dark.TLabel", width=1, anchor="w")
        self.reasons.grid(row=0, column=2, sticky="ew")
        self._reasons_tooltip = attach_tooltip(self.reasons, "")
        self.undo_button = ttk.Button(self, text="Undo", style="Dark.TButton", command=on_undo)
        self.undo_button.grid(row=0, column=3, padx=(8, 0))
        attach_tooltip(self.undo_button, "The same as U: undoes the last decision.")

    def show(
        self, path: Path, disposition: str, reasons: Sequence[str], *, thumbnail: bool = True
    ) -> None:
        text, background, foreground = _WORDS.get(disposition, _CLEARED)
        self.word.configure(text=text, background=background, foreground=foreground)
        joined = ", ".join(reasons)
        self.reasons.configure(text=joined)
        self._reasons_tooltip.text = f"{path.name}: {joined}" if joined else path.name
        self._show_thumbnail(path if thumbnail else None)
        self.grid()

    def hide(self) -> None:
        self._show_thumbnail(None)
        self.grid_remove()

    def _show_thumbnail(self, path: Path | None) -> None:
        if path == self._thumbnail_path:
            return
        self._thumbnail_path = path
        self._photo = None
        clip = path is not None and path.suffix.lower() in VIDEO_SUFFIXES
        self.thumbnail.configure(image="", text="▶" if clip else "")
        if path is None or clip:
            return

        def ready(image: Image.Image) -> None:
            if path == self._thumbnail_path and self.winfo_exists():
                self._photo = ImageTk.PhotoImage(image, master=self)
                self.thumbnail.configure(image=self._photo)

        def failed(_error: Exception) -> None:
            if path == self._thumbnail_path:
                self._thumbnail_path = None  # read again at the next refresh

        self._runner.submit(
            "review:last-decision-thumbnail",
            lambda: _decode_thumbnail(path),
            on_result=ready,
            on_error=failed,
            name="review-last-decision-thumbnail",
            purpose="Read the small picture for the Review tab's last-decision strip",
        )


__all__ = ["THUMBNAIL_EDGE", "LastDecisionStrip"]
