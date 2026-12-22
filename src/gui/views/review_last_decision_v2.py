"""The Review tab's last-decision strip: the PC match of the phone's bar (PHONE-UX-08).

One line under the picture for the decision Undo would take back next: a small thumbnail of that image, the decision in
one coloured word, its reasons and Undo. It is hidden while there is no decision to undo. It only shows what the
workspace session holds; Undo is the tab's own.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path
from tkinter import ttk
from typing import Any

from PIL import Image, ImageTk

from src.gui.tooltip import attach_tooltip
from src.gui.ui_tokens import TOKENS
from src.gui.view_contracts.media_inspector_contract import VIDEO_SUFFIXES
from src.gui.view_contracts.review_workspace_contract import STATE_LABELS, LastDecision
from src.gui.widgets.media_viewer_controls import ViewerStrip
from src.review.review_evidence import DISPOSITION_HOLD

THUMBNAIL_EDGE = 40

#: The Review tab's decision keys (either case), in the tab and in the detached viewer.
DECISION_KEYS = (
    ("r", "retain"),
    ("d", "discard"),
    ("w", "rework"),
    ("h", DISPOSITION_HOLD),
    ("u", "undo"),
)

#: What Undo will take back next: the saved rating first, then the decision the strip shows.
UNDO_TEXT = "Undo decision"
UNDO_TIP = "The same as U: undoes the decision shown."
UNDO_RATING_TEXT = "Undo rating"
UNDO_RATING_TIP = (
    "The same as U: takes back the saved rating first. Undo again takes back the decision shown."
)

#: The phone's words and colours (``labels.js``; ``--keep`` and ``--delete`` in ``core.css``).
_WORDS = {
    "retain": ("Kept", "#1a7f45", "#ffffff"),
    "discard": ("Deleted", "#c43a33", "#ffffff"),
    DISPOSITION_HOLD: ("Not decided", TOKENS.colors.surface_tertiary, TOKENS.colors.text_primary),
    "rework": ("Rework", TOKENS.colors.status_warning, "#000000"),
}
#: A decision that left the image with none (Restore).
_CLEARED = ("Restored", TOKENS.colors.surface_tertiary, TOKENS.colors.text_muted)


def _decode_thumbnail(path: Path) -> Image.Image:
    with Image.open(path) as source:
        source.draft("RGB", (THUMBNAIL_EDGE * 2, THUMBNAIL_EDGE * 2))
        source.thumbnail((THUMBNAIL_EDGE, THUMBNAIL_EDGE))
        return source.convert("RGB")


def viewer_rating_status(tab: Any) -> str:
    """The shown image's decision, saved rating and the last message, as the tab records them."""

    key = tab._current_key()
    if key is None:
        return ""
    summary = tab._prior_review_summary_var.get()
    rating = next(
        (line for line in summary.splitlines() if line.startswith("Rating:")),
        "Loading rating…" if "loading" in summary else "Not rated",
    )
    parts = (STATE_LABELS[tab._session.state_of(key)], rating, tab._feedback_status_var.get())
    return "  |  ".join(part for part in parts if part)


def build_viewer_rating(tab: Any, strip: ViewerStrip) -> None:
    """The decision bar again, in its order and with its shortcuts; every control is the tab's own."""

    for button in (tab.retain_button, tab.discard_button, tab.mark_rework_button, tab.hold_button):
        strip.mirror(button)
    strip.mirror(tab.restore_button, shown=lambda: bool(tab.restore_button.winfo_manager()))
    strip.label("Rating")
    strip.spinbox(tab.rating_var, from_=1, to=5)
    strip.mirror(tab.save_rating_button)
    strip.status(partial(viewer_rating_status, tab))
    for sequence, value in DECISION_KEYS:
        for key in (sequence, sequence.upper()):
            strip.key(f"<Key-{key}>", partial(tab._on_decision_key, value))


class LastDecisionStrip(ttk.Frame):
    def __init__(self, master: tk.Misc, runner: Any, on_undo: Callable[[], None], row: int) -> None:
        super().__init__(master, style="Panel.TFrame")
        self.grid(row=row, column=0, sticky="ew", pady=(0, 8))
        self.grid_remove()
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
        self.undo_button = ttk.Button(self, text=UNDO_TEXT, style="Dark.TButton", command=on_undo)
        self.undo_button.grid(row=0, column=3, padx=(8, 0))
        self._undo_tooltip = attach_tooltip(self.undo_button, UNDO_TIP)

    def refresh_from(self, tab: Any) -> None:
        """Refresh from the Review tab's own state; the next Undo is the rating while its marker is last."""

        order = tab._undo_order
        self.refresh(
            tab._session.last_decision(),
            tab._lanes._reason_label,
            tab._content_visibility_mode != "sfw",
            undoes_rating=bool(order) and order[-1] == "rating",
        )

    def refresh(
        self,
        last: LastDecision | None,
        label: Callable[[str], str],
        thumbnail: bool,
        undoes_rating: bool = False,
    ) -> None:
        """Show ``last`` (the session's ``last_decision()``), or hide the strip when there is none.

        ``undoes_rating``: the next Undo takes back the saved rating, not the decision shown (the rating first,
        then the decision), so the button and its tooltip say so.
        """

        if last is None:
            self.hide()
            return
        self.show(
            last.path,
            last.disposition,
            [last.lane] if last.lane else [label(r) for r in last.reasons],
            thumbnail=thumbnail,
        )
        self.undo_button.configure(text=UNDO_RATING_TEXT if undoes_rating else UNDO_TEXT)
        self._undo_tooltip.text = UNDO_RATING_TIP if undoes_rating else UNDO_TIP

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


__all__ = [
    "DECISION_KEYS",
    "THUMBNAIL_EDGE",
    "LastDecisionStrip",
    "build_viewer_rating",
    "viewer_rating_status",
]
