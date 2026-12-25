"""Review's "Save frame..." window: the frame of the clip that is on screen, kept as a picture.

It opens on the frame the preview showed, from the frames the preview already decoded, so stepping among them reads no
file. A frame of a long clip outside them is read off the Tk thread, with the frames around it; only one such part is
held at a time. Saving runs off the Tk thread too and takes the frame from the clip itself at full size.
"""

from __future__ import annotations

import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any

from PIL import ImageTk

from src.gui import theme_v2 as theme_mod
from src.gui.help_tooltip import attach_help
from src.gui.tooltip import attach_tooltip
from src.gui.view_contracts.edit_work_runner import build_edit_work_runner
from src.gui.view_contracts.review_workspace_contract import item_key
from src.gui.widgets.responsive_wrap_v2 import bind_wraplength
from src.review.clip_desk_frame import ClipFrameNotSaved, frame_origin_text, save_clip_frame
from src.review.clip_frames import ClipFrame
from src.review.clip_job import is_clip
from src.video.review_preview import PreviewClip, PreviewResult, prepare_review_preview

SAVE_FRAME_TIP = "Keep the frame that is on screen as a picture. You can step to the exact frame first. The clip is not changed."
NEEDS_CLIP_TIP = "Save frame needs a clip: open some and pick one in the Images list."


class SaveFrameDialog(tk.Toplevel):
    def __init__(self, tab: Any, path: Path, clip: PreviewClip, frame: int) -> None:
        super().__init__(tab)
        self._tab, self._path, self._clip = tab, path, clip
        # Not `_root`: that name is Tk's own, and a window that hides it cannot make a variable.
        self._output, self._repository = tab._output_root(), tab._review_repository()
        self.total = max(clip.reported_frame_count or 0, clip.first_frame + clip.frame_count)
        self._part = clip.frame_count  # how many frames one part of the clip holds
        self._cancel = threading.Event()
        self._reading = False
        self.position = max(0, min(frame, clip.frame_count - 1))
        self.saved: Path | None = None
        self._photo: ImageTk.PhotoImage | None = None
        self._work = build_edit_work_runner(self)
        self.title(f"Save a frame of {path.name}")
        self.transient(tab.winfo_toplevel())
        self.columnconfigure(0, weight=1)
        body = ttk.Frame(self, style=theme_mod.SURFACE_FRAME_STYLE, padding=theme_mod.PADDING_MD)
        body.grid(row=0, column=0, sticky="nsew")
        body.columnconfigure(0, weight=1)
        self.picture = ttk.Label(body, anchor="center")
        self.picture.grid(row=0, column=0)
        self.frame_var = tk.StringVar(self)
        ttk.Label(body, textvariable=self.frame_var, style=theme_mod.MUTED_LABEL_STYLE).grid(
            row=1, column=0, pady=(6, 0)
        )
        jump = ttk.Frame(body, style=theme_mod.SURFACE_FRAME_STYLE)
        jump.grid(row=2, column=0, pady=(6, 0))
        go_label = ttk.Label(jump, text="Go to frame", style=theme_mod.MUTED_LABEL_STYLE)
        go_label.pack(side="left", padx=(0, 6))
        self.go_var = tk.StringVar(self)
        self.go_entry = ttk.Entry(jump, textvariable=self.go_var, width=7)
        self.go_entry.pack(side="left", padx=(0, 6))
        self.go_entry.bind("<Return>", lambda _event: self.go())
        self.go_button = self._button(jump, "Go", self.go)
        attach_help(go_label, "video.save_frame")
        attach_help(self.go_entry, "video.save_frame")
        attach_help(self.go_button, "video.save_frame")
        buttons = ttk.Frame(body, style=theme_mod.SURFACE_FRAME_STYLE)
        buttons.grid(row=3, column=0, pady=(6, 0))
        self.back_button = self._button(buttons, "◀ Back", lambda: self.step(-1))
        self.next_button = self._button(buttons, "Next ▶", lambda: self.step(1))
        self.save_button = self._button(
            buttons, "Save this frame", lambda: self.save(self.position)
        )
        self.last_button = self._button(buttons, "Save the last frame", lambda: self.save(None))
        self.show_button = self._button(buttons, "Show it in Review", self.show_in_review)
        self.show_button.configure(state="disabled")
        for button in (self.save_button, self.last_button):
            attach_help(button, "video.save_frame")
        self.status_var = tk.StringVar(
            self, value="Saved as a new picture; the clip stays as it is."
        )
        status = ttk.Label(body, textvariable=self.status_var, style=theme_mod.MUTED_LABEL_STYLE)
        status.grid(row=4, column=0, sticky="ew", pady=(8, 0))
        bind_wraplength(status)
        self.bind("<Left>", lambda _event: self._arrow(-1))
        self.bind("<Right>", lambda _event: self._arrow(1))
        self.bind("<Escape>", lambda _event: self.destroy())
        self._draw()

    @staticmethod
    def _button(row: ttk.Frame, text: str, command: Any) -> ttk.Button:
        button = ttk.Button(row, text=text, style="Dark.TButton", command=command)
        button.pack(side="left", padx=(0, 6))
        return button

    def _arrow(self, by: int) -> None:
        if self.focus_get() is not self.go_entry:  # there the arrows move in the number
            self.step(by)

    def step(self, by: int) -> None:
        self.show(self.position + by)

    def go(self) -> None:
        text = self.go_var.get().strip()
        if not (text.isascii() and text.isdigit()) or int(text) >= self.total:
            self.status_var.set(f"Enter a frame number from 0 to {self.total - 1}.")
            return
        self.show(int(text))

    def show(self, frame: int) -> None:
        """Show this frame of the clip; one outside the part held is read first, off the Tk thread."""

        if self._reading:
            return
        frame = max(0, min(frame, self.total - 1))
        first = self._clip.first_frame
        if first <= frame < first + self._clip.frame_count:
            self.position = frame
            self._draw()
            return
        # Going back, most of the part is before the frame, so that further steps back are held too.
        start = frame if frame > first else max(0, frame - self._part * 3 // 4)
        edge, cancel, path = max(self._clip.width, self._clip.height), self._cancel, self._path
        self._reading = True
        self._busy(True)
        self.status_var.set("Reading frames...")
        self._work.submit(
            "clip-part",
            lambda: prepare_review_preview(path, max_edge=edge, start_frame=start, cancel=cancel),
            on_result=lambda found: self._part_read(found, frame),
            on_error=self._part_failed,
        )

    def _part_read(self, found: PreviewResult, frame: int) -> None:
        clip = found.clip
        if clip is None:
            self._part_failed(RuntimeError(found.message))
            return
        self._reading = False
        self._clip, self._part = clip, max(self._part, clip.frame_count)
        end = clip.first_frame + clip.frame_count
        if frame >= end:  # the clip has fewer frames than it says
            self.total = end
        self.position = min(frame, end - 1)
        self.status_var.set("")
        self._busy(False)
        self._draw()

    def _part_failed(self, error: Exception) -> None:
        self._reading = False
        self.status_var.set(f"That frame cannot be shown: {error}")
        self._busy(False)
        self._draw()

    def _draw(self) -> None:
        image = self._clip.frame_image(self.position - self._clip.first_frame)
        self._photo = ImageTk.PhotoImage(image, master=self)
        self.picture.configure(image=self._photo)
        # Counted from 0, as on the phone and in the saved picture's file name.
        self.frame_var.set(
            f"Frame {self.position} of 0 to {self.total - 1} · {self.position / self._clip.effective_fps:.2f} s"
        )
        self._steps()

    def _steps(self) -> None:
        self.back_button.configure(state="normal" if self.position > 0 else "disabled")
        last_seen = self.position >= self.total - 1
        self.next_button.configure(state="disabled" if last_seen else "normal")

    def _busy(self, busy: bool) -> None:
        for button in (self.save_button, self.last_button, self.go_button):
            button.configure(state="disabled" if busy else "normal")
        if busy:
            self.back_button.configure(state="disabled")
            self.next_button.configure(state="disabled")
        else:
            self._steps()

    def save(self, frame: int | None) -> None:
        self._busy(True)
        self.status_var.set("Saving...")
        self._work.submit(
            "clip-frame",
            lambda: save_clip_frame(self._path, frame, self._output, self._repository),
            on_result=self._saved,
            on_error=self._failed,
        )

    def _saved(self, kept: ClipFrame) -> None:
        self._busy(False)
        self.saved = kept.path
        self.show_button.configure(state="normal")
        said = "Saved" if kept.written else "Already saved before, nothing written"
        self.status_var.set(
            f"{said}: frame {kept.lineage.frame} of {self._path.name}, {kept.width} x {kept.height}, as {kept.path.name}"
        )

    def _failed(self, error: Exception) -> None:
        self._busy(False)
        self.status_var.set(
            str(error)
            if isinstance(error, ClipFrameNotSaved)
            else f"The frame is not saved: {error}"
        )

    def show_in_review(self) -> None:
        """Add the picture to the images Review lists and select it."""

        tab, saved = self._tab, self.saved
        if saved is None or not tab._confirm_incoming_replacement():
            return
        self.destroy()
        tab._set_selected_images([*tab._session.paths(), saved])
        tab._select_key(item_key(saved))

    def destroy(self) -> None:
        self._cancel.set()
        self._work.close()
        self._photo = None
        super().destroy()


def add_frame_action(tab: Any, actions: Any) -> None:
    tab.save_frame_button = ttk.Button(
        actions, text="Save frame...", style="Dark.TButton", command=lambda: open_save_frame(tab)
    )
    actions.add(tab.save_frame_button)
    attach_tooltip(tab.save_frame_button, NEEDS_CLIP_TIP)
    tab.save_frame_button.configure(state="disabled")
    tab._save_frame_window = None


def _close_window(tab: Any) -> None:
    window = tab._save_frame_window
    if window is not None and window.winfo_exists():
        window.destroy()
    tab._save_frame_window = None


def refresh_frame_action(tab: Any) -> None:
    shown = tab._selected_image_path
    clip = shown is not None and is_clip(shown)
    tab.save_frame_button.configure(state="normal" if clip else "disabled")
    tab.save_frame_button.tooltip.text = SAVE_FRAME_TIP if clip else NEEDS_CLIP_TIP


def open_save_frame(tab: Any) -> None:
    path = tab._selected_image_path
    if path is None or not is_clip(path):
        return
    shown = tab.preview.shown_frame()
    if shown is None:
        messagebox.showinfo(
            "Save frame", "The clip is not on screen yet. Wait until it plays.", parent=tab
        )
        return
    _close_window(tab)
    window = tab._save_frame_window = SaveFrameDialog(tab, path, *shown)

    def hidden(_event: tk.Event) -> None:
        if tab._save_frame_window is window:
            _close_window(tab)  # what Review hides is not left standing in a window of its own

    tab.preview.bind("<<MediaHidden>>", hidden, add="+")


def show_without_metadata(tab: Any, context: Any, clip_text: str) -> None:
    """The metadata line of an item that carries none: a clip, a picture saved from a clip, or any other picture."""

    path = context.path
    if is_clip(path):
        tab.meta_label.config(text=clip_text)
        return
    tab.meta_label.config(text=f"Metadata: {context.metadata_status}")
    clips = [item for item in tab._session.paths() if is_clip(item)]
    names = {tab._session.facts_of(item_key(clip)).digest: clip.name for clip in clips}

    def publish(text: str) -> None:
        if text and tab._selected_image_path == path:
            tab.meta_label.config(text=text)

    tab._work.submit("frame-origin", lambda: frame_origin_text(path, names), on_result=publish)


__all__ = [
    "SaveFrameDialog",
    "add_frame_action",
    "open_save_frame",
    "refresh_frame_action",
    "show_without_metadata",
]
