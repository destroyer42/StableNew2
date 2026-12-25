"""LEARNING-DAILY-TEN: the "Today's ten" window - rate the day's pictures on the PC, and the daily set's on/off switch.

It rates the same sitting the phone's To Rate list shows: an item rated here is shown as done there, and the other way
round. Every file read or write runs on a worker; the window only shows results.
"""

from __future__ import annotations

import logging
import queue
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import ttk
from typing import Any

from PIL import Image, ImageOps, ImageTk

from src.gui.help_tooltip import attach_help
from src.gui.theme_v2 import apply_toplevel_theme, style_text_widget
from src.learning.daily_ten import DailyTen, DayItem, DayView
from src.review.review_scores import OVERALL
from src.utils.thread_registry import get_thread_registry
from src.video.video_eval_rating_task import RatingConflict

log = logging.getLogger(__name__)

_PICTURE = (620, 520)
_NOT_GIVEN = "-"
_REFUSED = {
    "already_rated": "This one is already rated, here or on the phone.",
    "clip_changed": "The picture is gone or was changed, so it cannot be rated.",
}

Shown = tuple[DayView, str, "Image.Image | None"]


class DailyTenWindow(tk.Toplevel):
    """``busy`` says whether a job runs; a new set is not made meanwhile. ``sfw`` hides the pictures.
    ``phone_sets`` says, on the worker, why no other set is there to rate (TO-RATE-FLOW)."""

    def __init__(
        self,
        master: tk.Misc,
        daily: DailyTen,
        *,
        busy: Callable[[], bool] = lambda: False,
        sfw: Callable[[], bool] = lambda: False,
        phone_sets: Callable[[], str] = lambda: "",
    ) -> None:
        super().__init__(master)
        self.title("Today's ten")
        width = min(980, self.winfo_screenwidth() - 40)
        self.geometry(f"{width}x{min(860, self.winfo_screenheight() - 96)}")
        apply_toplevel_theme(self)
        self._daily, self._busy, self._sfw = daily, busy, sfw
        self._phone_sets, self._why = phone_sets, ""
        self._results: queue.Queue[tuple[Shown | None, str]] = queue.Queue()
        self._poll_id: str | None = None
        self._working = False
        self._view = DayView(True)
        self._item_id = ""
        self._photo: ImageTk.PhotoImage | None = None
        self._scores: dict[str, tk.StringVar] = {}

        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")
        self.enabled_var = tk.BooleanVar(self, value=True)
        self.switch = ttk.Checkbutton(
            top,
            text="Offer about ten pictures to rate each day (phone and PC)",
            variable=self.enabled_var,
            command=self._switched,
        )
        self.switch.pack(side="left")
        self.status_var = tk.StringVar(self, value="Reading...")
        ttk.Label(self, textvariable=self.status_var, wraplength=660, padding=(8, 0)).pack(
            anchor="w"
        )

        bottom = ttk.Frame(self, padding=8)
        bottom.pack(side="bottom", fill="x")
        self.previous_button = ttk.Button(bottom, text="Previous", command=lambda: self._move(-1))
        self.previous_button.pack(side="left")
        self.next_button = ttk.Button(bottom, text="Next", command=lambda: self._move(1))
        self.next_button.pack(side="left", padx=4)
        self.save_button = ttk.Button(bottom, text="Save Rating", command=self.save)
        self.save_button.pack(side="right")
        self.finish_button = ttk.Button(bottom, text="Done for Today", command=self.finish)
        self.finish_button.pack(side="right", padx=4)

        self.form = ttk.Frame(self, padding=8)
        self.form.pack(side="bottom", fill="x")
        self.note_var = tk.StringVar(self)
        body = ttk.Frame(self, padding=8)
        body.pack(fill="both", expand=True)
        self.asked_frame = ttk.Frame(body, padding=(8, 0, 0, 0))
        ttk.Label(self.asked_frame, text="What was asked").pack(anchor="w")
        self.asked_text = tk.Text(self.asked_frame, width=34, height=4, wrap="word")
        style_text_widget(self.asked_text)
        scroll = ttk.Scrollbar(self.asked_frame, command=self.asked_text.yview)
        self.asked_text.configure(yscrollcommand=scroll.set, state="disabled")
        scroll.pack(side="right", fill="y")
        self.asked_text.pack(side="left", fill="both", expand=True)
        self.picture = ttk.Label(body, anchor="center")
        self.picture.pack(side="left", fill="both", expand=True)
        self.bind("<Destroy>", self._on_destroy, add="+")
        self.reload()

    # -- work ----------------------------------------------------------------------------------------------------

    def reload(self) -> None:
        busy = self._busy()
        self._run(lambda: self._daily.step(busy=busy) and None)

    def _run(self, act: Callable[[], Any], wanted: str | None = None) -> None:
        """Do ``act`` on a worker, then show the sitting at ``wanted`` (default: the first item left)."""

        if self._working:
            return
        self._working = True
        self._buttons()
        daily, results, hidden = self._daily, self._results, self._sfw()

        def work() -> None:
            message = ""
            # Put whatever happens, so the window never waits for a worker that ended.
            result: tuple[Shown | None, str] = (None, "This did not work. Try again.")
            try:
                try:
                    act()
                except RatingConflict as error:
                    message = _REFUSED.get(error.reason, "The rating was not saved.")
                view = daily.view()
                item = _choose(view, wanted)
                image = None if hidden or item is None else _load(item.path)
                if item is None:
                    self._why = self._phone_sets()
                result = ((view, item.item_id if item else "", image), message)
            except (OSError, ValueError):
                log.warning("The daily ten could not be read or saved", exc_info=True)
            finally:
                results.put(result)

        get_thread_registry().spawn(target=work, name="daily-ten", purpose="daily ten ratings")
        self._poll_id = self.after(50, self._poll)

    def _poll(self) -> None:
        self._poll_id = None
        try:
            shown, message = self._results.get_nowait()
        except queue.Empty:
            self._poll_id = self.after(50, self._poll)
            return
        self._working = False
        if shown is None:
            self.status_var.set(message)
            self._buttons()
            return
        self._show(*shown, message)

    def _on_destroy(self, event: Any) -> None:
        if event.widget is self and self._poll_id is not None:
            self.after_cancel(self._poll_id)
            self._poll_id = None

    # -- showing -------------------------------------------------------------------------------------------------

    def _show(self, view: DayView, item_id: str, image: Image.Image | None, message: str) -> None:
        self._view, self._item_id = view, item_id
        self.enabled_var.set(view.enabled)
        self._photo = ImageTk.PhotoImage(image, master=self) if image is not None else None
        for child in self.form.winfo_children():
            child.destroy()
        self._scores = {}
        self.note_var.set("")
        item = self._item()
        self._show_asked(item.asked if item is not None and not self._sfw() else "")
        if item is None:
            self.picture.configure(image="", text="")
            text = "Nothing to rate now." if view.enabled else "The daily set is off."
            why = f"Other sets: {self._why}" if self._why else ""
            self.status_var.set(" ".join(filter(None, (message, text, why))))
            self._buttons()
            return
        words = "Hidden in SFW mode." if self._sfw() else "The picture is gone."
        self.picture.configure(image=self._photo or "", text="" if self._photo else words)
        place = [found.item_id for found in view.items].index(item_id) + 1
        rated = sum(found.rated for found in view.items)
        text = f"Picture {place} of {len(view.items)}; {rated} rated."
        if item.rated:
            text += " This one is rated."
        self.status_var.set(" ".join(filter(None, (message, text))))
        if not item.rated:
            self._build_form(view)
        self._buttons()

    def _show_asked(self, text: str) -> None:
        """The prompt beside the picture. A set made before prompts were kept has none, and SFW mode hides it too."""

        self.asked_text.configure(state="normal")
        self.asked_text.delete("1.0", "end")
        self.asked_text.insert("1.0", text)
        self.asked_text.configure(state="disabled")
        if text:
            self.asked_frame.pack(side="right", fill="y", before=self.picture)
        else:
            self.asked_frame.pack_forget()

    def _build_form(self, view: DayView) -> None:
        for row, (name, label) in enumerate(view.criteria):
            needed = name == OVERALL
            ttk.Label(self.form, text=label if needed else f"{label} (optional)").grid(
                row=row, column=0, sticky="w", padx=(0, 12)
            )
            score = tk.StringVar(self, value=_NOT_GIVEN)
            for column, value in enumerate((_NOT_GIVEN, "1", "2", "3", "4", "5"), start=1):
                ttk.Radiobutton(
                    self.form, text=value, value=value, variable=score, command=self._buttons
                ).grid(row=row, column=column, padx=4)
            self._scores[name] = score
        row = len(view.criteria)
        ttk.Label(self.form, text="Note (optional)").grid(row=row, column=0, sticky="w")
        ttk.Entry(self.form, textvariable=self.note_var).grid(
            row=row, column=1, columnspan=6, sticky="ew", pady=(4, 0)
        )

    def _item(self) -> DayItem | None:
        return next((item for item in self._view.items if item.item_id == self._item_id), None)

    def _buttons(self) -> None:
        def state(allowed: bool) -> str:
            return "normal" if allowed and not self._working else "disabled"

        ids = [item.item_id for item in self._view.items]
        place = ids.index(self._item_id) if self._item_id in ids else -1
        overall = self._scores.get(OVERALL)
        self.switch.configure(state=state(True))
        self.previous_button.configure(state=state(place > 0))
        self.next_button.configure(state=state(0 <= place < len(ids) - 1))
        self.finish_button.configure(state=state(bool(ids)))
        self.save_button.configure(state=state(overall is not None and overall.get() != _NOT_GIVEN))

    # -- actions -------------------------------------------------------------------------------------------------

    def _switched(self) -> None:
        wanted = bool(self.enabled_var.get())
        self._run(lambda: self._daily.set_enabled(wanted), self._item_id)

    def _move(self, by: int) -> None:
        ids = [item.item_id for item in self._view.items]
        self._run(lambda: None, ids[ids.index(self._item_id) + by])

    def save(self) -> None:
        scores = {
            name: int(value.get())
            for name, value in self._scores.items()
            if value.get() != _NOT_GIVEN
        }
        task_id, item_id, note = self._view.task_id, self._item_id, self.note_var.get()
        if OVERALL in scores:
            self._run(lambda: self._daily.rate(task_id, item_id, scores, note))

    def finish(self) -> None:
        task_id = self._view.task_id
        self._run(lambda: self._daily.finish(task_id))


def _choose(view: DayView, wanted: str | None) -> DayItem | None:
    for item in view.items:
        if item.item_id == wanted:
            return item
    return next((item for item in view.items if not item.rated), None)


def _load(path: Path | None) -> Image.Image | None:
    if path is None:
        return None
    try:
        with Image.open(path) as opened:
            image = ImageOps.exif_transpose(opened).convert("RGB")
            image.thumbnail(_PICTURE)
            return image
    except (OSError, ValueError):
        return None


def add_rating_buttons(bar: tk.Misc, owner: Any) -> None:
    """The Learning tab's "What You Keep" (LEARN-JOIN, read-only), "Rating History" (TO-RATE-HISTORY, read-only),
    "Today's Ten" and "To Rate"; shown in Simple and Advanced."""

    from src.gui.views.keep_rates_window import open_keep_rates
    from src.gui.views.rating_history_window import open_rating_history
    from src.gui.views.to_rate_window import open_to_rate

    owner.keep_rates_button = ttk.Button(
        bar, text="What You Keep", command=lambda: open_keep_rates(owner)
    )
    owner.keep_rates_button.pack(side="right", padx=(0, 4))
    owner.rating_history_button = ttk.Button(
        bar, text="Rating History", command=lambda: open_rating_history(owner)
    )
    owner.rating_history_button.pack(side="right", padx=(0, 4))
    attach_help(owner.rating_history_button, "ratings.history")
    owner.daily_ten_button = ttk.Button(
        bar, text="Today's Ten", command=lambda: open_daily_ten(owner)
    )
    owner.daily_ten_button.pack(side="right", padx=(0, 4))
    owner.to_rate_button = ttk.Button(bar, text="To Rate", command=lambda: open_to_rate(owner))
    owner.to_rate_button.pack(side="right", padx=(0, 4))
    attach_help(owner.to_rate_button, "ratings.to_rate")


def open_daily_ten(owner: Any) -> DailyTenWindow:
    """Open (or raise) the window for the Learning tab ``owner``."""

    from src.app.daily_ten_source import daily_ten_of, phone_sets_text
    from src.controller.running_rows import jobs_in_runner

    existing: DailyTenWindow | None = getattr(owner, "_daily_ten_window", None)
    if existing is not None and existing.winfo_exists():
        existing.lift()
        existing.reload()
        return existing
    app = getattr(owner, "app_controller", None)
    writer = getattr(owner, "learning_record_writer", None)

    def busy() -> bool:
        return bool(jobs_in_runner(getattr(getattr(app, "job_service", None), "runner", None)))

    daily = daily_ten_of(app, records=getattr(writer, "records_path", None))
    window = DailyTenWindow(
        owner,
        daily,
        busy=busy,
        sfw=lambda: str(getattr(owner, "_content_visibility_mode", "nsfw")).lower() == "sfw",
        phone_sets=lambda: phone_sets_text(app, daily.folder),
    )
    owner._daily_ten_window = window
    return window
