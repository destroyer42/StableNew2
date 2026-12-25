"""PC-CATCH-UP: one open rating set answered on the PC, with the questions and rules of the phone's To Rate page.

The window shows the labels a set was given and nothing else about a clip: no file name, size or engine. It plays the
copies made for the phone. All reading, decoding and saving runs off the Tk thread.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import ttk
from typing import Any

from PIL import Image, ImageOps, ImageTk

from src.app import rating_desk
from src.app.rating_desk import SetAnswers, Unit
from src.gui.help_tooltip import attach_help
from src.gui.theme_v2 import MUTED_LABEL_STYLE, apply_toplevel_theme
from src.gui.view_contracts.edit_work_runner import build_edit_work_runner
from src.gui.view_contracts.video_preview_contract import STATE_FAILED, STATE_PLAYING
from src.gui.widgets.responsive_wrap_v2 import bind_wraplength
from src.gui.widgets.scrollable_frame_v2 import ScrollableFrame
from src.gui.widgets.video_preview_widget_v2 import VideoPreviewWidget
from src.video.review_preview import prepare_review_preview
from src.video.video_eval_rating_task import RatingConflict

EDGE = 512
_FRAMES, _BYTES = 240, 128 * 1024 * 1024
_START = "Start picture"
_HIDDEN = "Hidden in SFW mode. Leave SFW mode to answer this set."
_NOT_THERE = "The copy to look at is not there now. Close this window and open the set again."
REFUSED = {
    "already_rated": "This set is already answered, here or on the phone.",
    "unknown_task": "This set was taken back.",
    "clip_changed": "A clip or picture of this set is gone or was changed, so it cannot be answered.",
    "invalid_record": "An answer is missing or does not fit. Look through the set again.",
}


def refusal(error: Exception) -> str:
    if isinstance(error, RatingConflict):
        return REFUSED.get(error.reason, "The answers do not fit the set's files.")
    return "This did not work. Try again."


def _decode(path: str, cancel: Any) -> Any:
    return prepare_review_preview(
        path, cancel=cancel, max_edge=EDGE, max_frames=_FRAMES, max_bytes=_BYTES
    )


def _picture(path: Path) -> Image.Image:
    with Image.open(path) as opened:
        image = ImageOps.exif_transpose(opened).convert("RGB")
        image.thumbnail((EDGE, EDGE))
        return image


class RateSetWindow(tk.Toplevel):
    """``open_file`` hands a copy to the system player; ``on_done`` runs when the answers are written."""

    def __init__(
        self,
        master: tk.Misc,
        folder: Path,
        answers: SetAnswers,
        *,
        open_file: Callable[[Path], Any],
        sfw: Callable[[], bool] = lambda: False,
        on_done: Callable[[], Any] = lambda: None,
        decode: Any = _decode,
    ) -> None:
        super().__init__(master)
        self._folder, self._open_file, self._sfw, self._on_done = folder, open_file, sfw, on_done
        self.answers, self.spec = answers, answers.spec
        self._work = build_edit_work_runner(self)
        self._copies: dict[str, Path | None] = {}
        self._photo: ImageTk.PhotoImage | None = None
        self._place, self._sending, self.finished = 0, False, False
        self._note_vars: list[tuple[Unit, tk.StringVar]] = []
        self.title(str(self.spec.data["title"]))
        self.geometry(
            f"{min(1120, self.winfo_screenwidth() - 40)}x{min(820, self.winfo_screenheight() - 96)}"
        )
        apply_toplevel_theme(self)

        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")
        self.head_var, self.status_var = tk.StringVar(self), tk.StringVar(self)
        head = ttk.Label(top, textvariable=self.head_var, justify="left")
        head.pack(fill="x")
        bind_wraplength(head)

        bottom = ttk.Frame(self, padding=8)
        bottom.pack(side="bottom", fill="x")
        self.previous_button = ttk.Button(bottom, text="Previous", command=lambda: self.move(-1))
        self.previous_button.pack(side="left")
        self.next_button = ttk.Button(bottom, text="Next", command=lambda: self.move(1))
        self.next_button.pack(side="left", padx=4)
        self.submit_button = ttk.Button(bottom, text="Submit ratings", command=self.submit)
        self.submit_button.pack(side="right")
        attach_help(self.submit_button, "ratings.to_rate")
        status = ttk.Label(bottom, textvariable=self.status_var, style=MUTED_LABEL_STYLE)
        status.pack(side="left", fill="x", expand=True, padx=8)

        self.body = ttk.Frame(self, padding=(8, 0))
        self.body.pack(fill="both", expand=True)
        self.body.columnconfigure(1, weight=1)
        self.body.rowconfigure(0, weight=1)
        viewer = ttk.Frame(self.body)
        viewer.grid(row=0, column=0, sticky="n", padx=(0, 12))
        self.shown_var = tk.StringVar(self)
        self.pick_row = ttk.Frame(viewer)
        self.pick_row.pack(anchor="w")
        self.video = VideoPreviewWidget(viewer, edge=EDGE, decode=decode)
        self.video.caption.grid_remove()  # it says sizes and lengths of the copy, which the phone does not
        self.video.bind("<<VideoPreviewChanged>>", self._video_changed, add="+")
        self.picture = ttk.Label(viewer, anchor="center")
        self.media_var = tk.StringVar(self)
        ttk.Label(
            viewer, textvariable=self.media_var, style=MUTED_LABEL_STYLE, wraplength=EDGE
        ).pack(side="bottom", anchor="w")
        self.full_button = ttk.Button(viewer, text="Open full size", command=self._open_full)
        self.full_button.pack(side="bottom", anchor="w", pady=4)
        self.form = ScrollableFrame(self.body)
        self.form.grid(row=0, column=1, sticky="nsew")
        self._show_item(self._first_open())

    # -- the item on screen ----------------------------------------------------------------------------------------

    @property
    def item(self) -> dict[str, Any]:
        return self.spec.items[self._place]

    @property
    def shown(self) -> str:
        return self.shown_var.get()

    def _first_open(self) -> int:
        left = (
            i for i, one in enumerate(self.spec.items) if not self.answers.complete(one["item_id"])
        )
        return next(left, 0)

    def _show_item(self, place: int) -> None:
        self._place, item = place, self.spec.items[place]
        lines = [str(self.spec.data.get("instructions", ""))]
        lines += [str(item.get("title", "")), str(item.get("context", ""))]
        lines += [f"• {line}" for line in item.get("checklist", [])]
        count = f"{place + 1} of {len(self.spec.items)}"
        self.head_var.set("\n".join([count, *filter(None, lines)]))
        for child in self.pick_row.winfo_children():
            child.destroy()
        clips = [(clip["clip_id"], clip["label"]) for clip in item.get("clips", [])]
        for clip_id, label in [("", _START), *clips] if item.get("reference") else clips:
            pick = ttk.Radiobutton(
                self.pick_row,
                text=label,
                value=clip_id,
                variable=self.shown_var,
                command=self._show_media,
            )
            pick.pack(side="left", padx=(0, 8))
            attach_help(pick, "ratings.to_rate")
        self._copies = {}
        self.shown_var.set(clips[0][0] if clips else "")
        self._clear_media("" if not clips and not item.get("reference") else "Reading...")
        self._build_form()
        folder, spec = self._folder, self.spec
        self._work.submit(
            "copies",
            lambda: rating_desk.item_copies(folder, spec, item),
            on_result=self._have_copies,
            on_error=lambda _error: self.media_var.set(_NOT_THERE),
        )

    def _have_copies(self, copies: dict[str, Path | None]) -> None:
        self._copies = copies
        if copies and not self.finished:
            self._show_media()

    def _clear_media(self, words: str) -> None:
        self.video.stop()
        self.video.pack_forget()
        self.picture.pack_forget()
        self._photo = None
        self.picture.configure(image="")
        self.full_button.configure(state="disabled")
        self.media_var.set(words)

    def _show_media(self) -> None:
        clip_id, path = self.shown, self._copies.get(self.shown)
        self._build_form()  # a score sheet asks its questions of the clip on screen
        if self._sfw():
            self._clear_media(_HIDDEN)
            return
        if path is None:
            self._clear_media(_NOT_THERE)
            return
        self._clear_media("Reading...")
        self.full_button.configure(state="normal")
        if path.suffix == ".mp4":
            self.video.pack()
            self.video.show(str(path))
            return

        def have(image: Image.Image) -> None:
            if not self.finished and self.shown == clip_id and self._copies.get(clip_id) == path:
                self._photo = ImageTk.PhotoImage(image, master=self)
                self.picture.configure(image=self._photo)
                self.picture.pack()
                self.media_var.set("")

        self._work.submit(
            "picture",
            lambda: _picture(path),
            on_result=have,
            on_error=lambda _error: self.media_var.set(_NOT_THERE),
        )

    def _video_changed(self, _event: Any = None) -> None:
        session = self.video.session
        if session.state == STATE_FAILED:
            self.media_var.set("This clip cannot be shown here. Open full size plays it.")
        elif session.state == STATE_PLAYING and session.clip is not None:
            clip = session.clip
            part = f"Shows the first {clip.frame_count} frames. " if clip.truncated else ""
            self.media_var.set(f"{part}Open full size plays the whole clip, with sound if any.")

    def _open_full(self) -> None:
        path = self._copies.get(self.shown)
        if path is None:
            return
        try:
            self._open_file(path)
        except OSError:
            self.media_var.set(_NOT_THERE)

    # -- the questions -----------------------------------------------------------------------------------------------

    def _units(self) -> list[Unit]:
        """The item, the clip on screen, or both: whatever of them this set asks something of."""

        item_id = self.item["item_id"]
        wanted = [(item_id, "")] + ([(item_id, self.shown)] if self.shown else [])
        return [unit for unit in wanted if unit in self.answers.values]

    def _build_form(self) -> None:
        self._take_notes()
        for child in self.form.inner.winfo_children():
            child.destroy()
        self._note_vars = []
        clips = {clip["clip_id"]: clip["label"] for clip in self.item.get("clips", [])}
        units = self._units()
        if not units:
            ttk.Label(self.form.inner, text="Pick a clip to rate it.").pack(anchor="w")
        for unit in units:
            if unit[1]:
                ttk.Label(self.form.inner, text=clips[unit[1]], padding=(0, 8, 0, 0)).pack(
                    anchor="w"
                )
            for criterion in self.answers.criteria(unit):
                self._question(unit, criterion)
            row = ttk.Frame(self.form.inner)
            row.pack(fill="x", pady=(8, 0))
            ttk.Label(row, text="Notes (optional)").pack(side="left")
            note = tk.StringVar(self, value=self.answers.notes[unit])
            entry = ttk.Entry(row, textvariable=note)
            entry.pack(side="left", fill="x", expand=True, padx=(8, 0))
            attach_help(entry, "ratings.to_rate")
            self._note_vars.append((unit, note))
        self._buttons()

    def _question(self, unit: Unit, criterion: dict[str, Any]) -> None:
        name, optional = criterion["criterion_id"], "" if criterion["required"] else " (optional)"
        box = ttk.Frame(self.form.inner)
        box.pack(fill="x", pady=(8, 0))
        label = ttk.Label(box, text=f"{criterion['label']}{optional}")
        label.pack(anchor="w")
        if criterion["type"] == "rank":
            self._order_row(box, name)
            return
        chosen = tk.StringVar(self, value=self.answers.values[unit].get(name, ""))
        row = ttk.Frame(box)
        row.pack(anchor="w")
        choices = [*self.answers.options(unit[0], criterion), ("", "Not set")]
        recommended = {o["value"] for o in criterion.get("options", []) if o.get("recommended")}
        across = 6 if all(len(text) < 12 for _value, text in choices) else 1
        for place, (value, text) in enumerate(choices):
            shown = f"{text} (recommended)" if value in recommended else text
            button = ttk.Radiobutton(
                row,
                text=shown,
                value=value,
                variable=chosen,
                command=lambda: self._give(unit, name, chosen.get()),
            )
            attach_help(button, "ratings.to_rate")
            button.grid(row=place // across, column=place % across, sticky="w", padx=(0, 8))
        # The variable lives as long as its row.
        row.chosen = chosen  # type: ignore[attr-defined]

    def _order_row(self, box: ttk.Frame, name: str) -> None:
        item_id = self.item["item_id"]
        order = self.answers.orders.get((item_id, name), [])
        kept = self.answers.kept(item_id)
        row = ttk.Frame(box)
        row.pack(anchor="w")
        for place, clip in enumerate(self.item["clips"]):
            clip_id = clip["clip_id"]
            number = f"{order.index(clip_id) + 1}. " if clip_id in order else ""
            ttk.Button(
                row,
                text=f"{number}{clip['label']}",
                state="normal" if clip_id in kept else "disabled",
                command=lambda c=clip_id: self._tap(name, c),  # type: ignore[misc]
            ).grid(row=place // 6, column=place % 6, padx=(0, 4), pady=2)
        words = "Press them best first. Press one again to take its place back."
        if not self.spec.clip_scoped:
            tied = self.answers.values[(item_id, "")].get(name) == rating_desk.TIE
            ttk.Button(
                box,
                text="✓ All the same" if tied else "All the same",
                command=lambda: self._tie(name),
            ).pack(anchor="w", pady=2)
        ttk.Label(box, text=words, style=MUTED_LABEL_STYLE).pack(anchor="w")

    def _give(self, unit: Unit, name: str, value: str) -> None:
        self.answers.give(unit, name, value)
        self._changed(rebuild=self.spec.clip_scoped)

    def _tap(self, name: str, clip_id: str) -> None:
        self.answers.tap(self.item["item_id"], name, clip_id)
        self._changed(rebuild=True)

    def _tie(self, name: str) -> None:
        self.answers.tie(self.item["item_id"], name)
        self._changed(rebuild=True)

    def _changed(self, *, rebuild: bool) -> None:
        if rebuild:
            self._build_form()
        self._buttons()
        self._keep_draft()

    def _take_notes(self) -> None:
        for unit, note in self._note_vars:
            self.answers.notes[unit] = note.get()[:1000]

    def _keep_draft(self) -> None:
        """What is answered so far, so that closing the window loses nothing."""

        self._take_notes()
        folder, task_id, draft = self._folder, self.spec.task_id, self.answers.draft()
        self._work.submit("draft", lambda: rating_desk.keep_draft(folder, task_id, draft))

    def _buttons(self) -> None:
        def state(allowed: bool) -> str:
            return "normal" if allowed and not self._sending else "disabled"

        done, count = self.answers.answered(), len(self.spec.items)
        self.previous_button.configure(state=state(self._place > 0))
        self.next_button.configure(state=state(self._place < count - 1))
        self.submit_button.configure(state=state(done == count and not self._sfw()))
        self.status_var.set(f"{done} of {count} answered")

    # -- moving and sending --------------------------------------------------------------------------------------------

    def move(self, by: int) -> None:
        self._keep_draft()
        self._show_item(max(0, min(self._place + by, len(self.spec.items) - 1)))

    def submit(self) -> None:
        self._take_notes()
        self._sending = True
        self._buttons()
        self.status_var.set("Saving...")
        folder, task_id, answers = self._folder, self.spec.task_id, self.answers.payload()
        self._work.submit(
            "submit",
            lambda: rating_desk.submit(folder, task_id, answers),
            on_result=self._submitted,
            on_error=self._failed,
        )

    def _failed(self, error: Exception) -> None:
        self._sending = False
        self._buttons()
        self.status_var.set(refusal(error))

    def _submitted(self, reveal: list[dict[str, Any]]) -> None:
        self.finished = True
        self._note_vars = []
        self.video.stop()
        self.body.destroy()
        for button in (self.previous_button, self.next_button):
            button.destroy()
        self.submit_button.configure(text="Close", state="normal", command=self.destroy)
        self.head_var.set("Your answers are saved. The phone shows this set as done soon.")
        self.status_var.set("")
        tables = ScrollableFrame(self)
        tables.pack(fill="both", expand=True, padx=8)
        for table in reveal:
            ttk.Label(tables.inner, text=table["title"], padding=(0, 12, 0, 4)).pack(anchor="w")
            grid = ttk.Frame(tables.inner)
            grid.pack(anchor="w")
            for r, cells in enumerate([table["columns"], *table["rows"]]):
                for c, cell in enumerate(cells):
                    ttk.Label(grid, text=cell, wraplength=240).grid(
                        row=r, column=c, sticky="nw", padx=(0, 16), pady=1
                    )
        self._on_done()

    def destroy(self) -> None:
        if not self.finished and not self._sending:
            self._keep_draft()
        self._work.close()
        self._photo = None
        super().destroy()


__all__ = ["RateSetWindow", "refusal"]
