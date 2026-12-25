"""Review's "Rate clip..." window: the phone's four questions about the clip shown. Every answer is optional."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Mapping
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any

from src.gui import theme_v2 as theme_mod
from src.gui.help_tooltip import attach_help
from src.gui.view_contracts.edit_work_runner import build_edit_work_runner
from src.gui.widgets.responsive_wrap_v2 import bind_wraplength
from src.review.clip_desk_rating import (
    QUESTIONS,
    ClipRatingError,
    ClipToRate,
    read_clip_to_rate,
    save_clip_rating,
)
from src.review.clip_job import is_clip

RATE_CLIP_TEXT = "Rate clip..."
RATE_CLIP_TIP = (
    "Rate the clip shown: motion, action, prompt and same person, as on the phone. Every answer is optional and "
    "nothing is decided about the clip."
)
NOT_SET = "not set"


class RateClipDialog(tk.Toplevel):
    def __init__(self, master: tk.Misc, path: Path, *, writer: Any, repository: Any) -> None:
        super().__init__(master)
        self._path, self._writer, self._repository = path, writer, repository
        self._clip: ClipToRate | None = None
        self._rated = self._sent = (
            False  # whether the clip has a rating, and whether the one being saved has answers
        )
        self._work = build_edit_work_runner(self)
        self.title(f"Rate {path.name}")
        self.transient(master.winfo_toplevel())
        self.columnconfigure(0, weight=1)
        body = ttk.Frame(self, style=theme_mod.SURFACE_FRAME_STYLE, padding=theme_mod.PADDING_MD)
        body.grid(row=0, column=0, sticky="nsew")
        body.columnconfigure(1, weight=1)
        self.answers: dict[str, tk.StringVar] = {}
        self._rows: dict[str, tuple[ttk.Label, ttk.Frame]] = {}
        for row, (name, label, values) in enumerate(QUESTIONS):
            self.answers[name] = tk.StringVar(self, value="")
            title = ttk.Label(body, text=label, style=theme_mod.MUTED_LABEL_STYLE)
            title.grid(row=row, column=0, sticky="w", padx=(0, 12), pady=3)
            attach_help(title, "ratings.clip")
            choices = ttk.Frame(body, style=theme_mod.SURFACE_FRAME_STYLE)
            choices.grid(row=row, column=1, sticky="w", pady=3)
            for value in ("", *values):
                choice = ttk.Radiobutton(
                    choices,
                    text=value or NOT_SET,
                    value=value,
                    variable=self.answers[name],
                    style="Dark.TRadiobutton",
                )
                choice.pack(side="left", padx=(0, 10))
                attach_help(choice, "ratings.clip")
            self._rows[name] = (title, choices)
        self.status_var = tk.StringVar(self, value="Reading the clip...")
        status = ttk.Label(body, textvariable=self.status_var, style=theme_mod.MUTED_LABEL_STYLE)
        status.grid(row=len(QUESTIONS), column=0, columnspan=2, sticky="ew", pady=(8, 0))
        bind_wraplength(status)
        buttons = ttk.Frame(body, style=theme_mod.SURFACE_FRAME_STYLE)
        buttons.grid(row=len(QUESTIONS) + 1, column=0, columnspan=2, sticky="e", pady=(8, 0))
        self.save_button = ttk.Button(
            buttons, text="Save rating", style="Dark.TButton", command=self.save, state="disabled"
        )
        self.save_button.pack(side="left", padx=(0, 6))
        self.remove_button = ttk.Button(
            buttons,
            text="Remove rating",
            style="Dark.TButton",
            command=self.remove,
            state="disabled",
        )
        self.remove_button.pack(side="left", padx=(0, 6))
        for button in (self.save_button, self.remove_button):
            attach_help(button, "ratings.clip")
        ttk.Button(buttons, text="Close", style="Dark.TButton", command=self.destroy).pack(
            side="left"
        )
        self.bind("<Escape>", lambda _event: self.destroy())
        self._work.submit(
            "clip-rating",
            lambda: read_clip_to_rate(path, Path(writer.records_path), repository),
            on_result=self._loaded,
            on_error=self._failed,
        )

    def _loaded(self, clip: ClipToRate) -> None:
        self._clip, self._rated = clip, bool(clip.answers)
        for name, value in clip.answers.items():
            self.answers[name].set(value)
        if not clip.has_source and "identity" not in clip.answers:
            for part in self._rows[
                "identity"
            ]:  # as on the phone: asked of a clip made from a picture
                part.grid_remove()
        self.status_var.set(
            "This is the clip's last rating. Change it and save."
            if clip.answers
            else "Answer what you like; the rest stays not set."
        )
        self._ready()

    def _ready(self) -> None:
        self.save_button.configure(state="normal")
        self.remove_button.configure(state="normal" if self._rated else "disabled")

    def remove(self) -> None:
        """Take the clip's rating away: every answer back to not set, and saved."""

        for answer in self.answers.values():
            answer.set("")
        self.save()

    def save(self) -> None:
        clip = self._clip
        if clip is None:
            return
        given: Mapping[str, str] = {name: var.get() for name, var in self.answers.items()}
        self._sent = any(given.values())
        self.save_button.configure(state="disabled")
        self.remove_button.configure(state="disabled")
        self.status_var.set("Saving...")
        self._work.submit(
            "clip-rating",
            lambda: save_clip_rating(self._writer, clip, given, self._repository),
            on_result=self._saved,
            on_error=self._failed,
        )

    def _saved(self, written: bool) -> None:
        self._rated = self._sent
        if not written:
            self.status_var.set("Nothing changed: this is already its rating.")
        else:
            self.status_var.set(
                "Saved." if self._sent else "The rating is removed, here and on the phone."
            )
        self._ready()

    def _failed(self, error: Exception) -> None:
        self.status_var.set(
            str(error)
            if isinstance(error, ClipRatingError)
            else f"The rating is not saved: {error}"
        )
        if self._clip is not None:
            self._ready()

    def destroy(self) -> None:
        self._work.close()
        super().destroy()


def refresh_rate_button(tab: Any) -> None:
    """The decision bar's rating button: "Save rating" for a picture, "Rate clip..." for a clip."""

    shown, button = tab._selected_image_path, tab.save_rating_button
    clip = shown is not None and is_clip(shown)
    if not hasattr(button, "picture_tip"):
        button.picture_tip = button.tooltip.text
    button.tooltip.text = RATE_CLIP_TIP if clip else button.picture_tip
    button.configure(
        text=RATE_CLIP_TEXT if clip else "Save rating",
        state="normal" if shown is not None else "disabled",
    )


def rate_shown_clip(tab: Any) -> bool:
    """Open the window when a clip is shown; ``False`` when the shown item is not a clip."""

    path = tab._selected_image_path
    if path is None or not is_clip(path):
        return False
    writer = tab._resolve_evidence_writer()
    if writer is None:
        messagebox.showerror("Rate clip", "Learning evidence is not connected.", parent=tab)
        return True
    if not path.is_file():
        messagebox.showwarning(
            "Rate clip", "The clip is in the archive. Restore it to rate it.", parent=tab
        )
        return True
    open_window = getattr(tab, "_rate_clip_window", None)
    if open_window is not None and open_window.winfo_exists():
        open_window.destroy()
    tab._rate_clip_window = RateClipDialog(
        tab, path, writer=writer, repository=tab._review_repository()
    )
    return True


__all__ = ["RATE_CLIP_TEXT", "RateClipDialog", "rate_shown_clip", "refresh_rate_button"]
