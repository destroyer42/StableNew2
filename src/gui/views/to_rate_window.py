"""PC-CATCH-UP: the "To Rate" window - the open rating sets the phone's To Rate page shows, to be answered on the PC."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import ttk
from typing import Any
from urllib.parse import quote

from src.app import rating_desk
from src.app.rating_desk import DAILY, HERE, PHONE, OpenSet, SetAnswers
from src.gui.help_tooltip import attach_help
from src.gui.theme_v2 import MUTED_LABEL_STYLE, apply_toplevel_theme
from src.gui.view_contracts.edit_work_runner import build_edit_work_runner
from src.gui.views.rate_set_window import RateSetWindow, refusal

_WHERE = {HERE: "Here", DAILY: "In Today's Ten"}
_PHONE_ONLY = "On the phone: it asks for a drawing"
_NO_ADDRESS = (
    "There is no address for the phone yet. Press Phone Review at the top of the main window, enter it as Phone app"
    " address and save it, then press this again."
)


def phone_page(address: str, task_id: str) -> str:
    """Where the phone app shows this set (its ``#/rate/:task`` screen)."""

    return f"{address.rstrip('/')}/#/rate/{quote(task_id, safe='')}"


class ToRateWindow(tk.Toplevel):
    """``why_empty`` says, on the worker, why there is nothing to rate; ``phone_address``, there too, where the phone
    app is opened ("" until that is entered)."""

    def __init__(
        self,
        master: tk.Misc,
        folder: Path,
        *,
        open_file: Callable[[Path], Any],
        open_daily: Callable[[], Any],
        sfw: Callable[[], bool] = lambda: False,
        why_empty: Callable[[], str] = lambda: "",
        phone_address: Callable[[], str] = lambda: "",
    ) -> None:
        super().__init__(master)
        self._folder, self._open_file, self._open_daily = folder, open_file, open_daily
        self._sfw, self._why_empty, self._phone_address = sfw, why_empty, phone_address
        self._work = build_edit_work_runner(self)
        self.sets: dict[str, OpenSet] = {}
        self.rating: RateSetWindow | None = None
        self.title("To Rate")
        self.geometry(f"760x{min(420, self.winfo_screenheight() - 96)}")
        apply_toplevel_theme(self)

        bottom = ttk.Frame(self, padding=8)
        bottom.pack(side="bottom", fill="x")
        self.rate_button = ttk.Button(
            bottom, text="Rate", command=self.rate_chosen, state="disabled"
        )
        self.rate_button.pack(side="right")
        attach_help(self.rate_button, "ratings.to_rate")
        self.phone_button = ttk.Button(
            bottom, text="Copy phone page", command=self.copy_phone_page, state="disabled"
        )
        self.phone_button.pack(side="right", padx=4)
        attach_help(self.phone_button, "ratings.to_rate")
        self.refresh_button = ttk.Button(bottom, text="Refresh", command=self.reload)
        self.refresh_button.pack(side="right", padx=4)
        self.status_var = tk.StringVar(self)
        ttk.Label(
            bottom, textvariable=self.status_var, style=MUTED_LABEL_STYLE, wraplength=420
        ).pack(side="left")

        self.tree = ttk.Treeview(
            self, columns=("title", "items", "where"), show="headings", selectmode="browse"
        )
        for name, text, width in (
            ("title", "Set", 420),
            ("items", "Items", 60),
            ("where", "Answer It", 240),
        ):
            self.tree.heading(name, text=text)
            self.tree.column(name, width=width, stretch=name == "title")
        self.tree.pack(fill="both", expand=True, padx=8, pady=(8, 0))
        self.tree.bind("<<TreeviewSelect>>", lambda _event: self._buttons())
        self.tree.bind("<Double-1>", lambda _event: self.rate_chosen())
        self.tree.bind("<Return>", lambda _event: self.rate_chosen())
        self.reload()

    def reload(self) -> None:
        self.status_var.set("Reading...")
        folder, why_empty = self._folder, self._why_empty

        def read() -> tuple[list[OpenSet], str]:
            found = rating_desk.open_sets(folder)
            return found, "" if found else why_empty()

        self._work.submit("sets", read, on_result=self._show, on_error=self._failed)

    def _show(self, result: tuple[list[OpenSet], str]) -> None:
        found, why = result
        self.sets = {one.spec.task_id: one for one in found}
        self.tree.delete(*self.tree.get_children())
        for task_id, one in self.sets.items():
            values = (
                one.spec.data["title"],
                len(one.spec.items),
                _WHERE.get(one.where, _PHONE_ONLY),
            )
            self.tree.insert("", "end", iid=task_id, values=values)
        count = len(found)
        self.status_var.set(
            f"{count} open set{'' if count == 1 else 's'}, the same as on the phone."
            if found
            else f"Nothing to rate now. {why}".strip()
        )
        self._buttons()

    def _failed(self, error: Exception) -> None:
        self.status_var.set(refusal(error))
        self._buttons()

    def chosen(self) -> OpenSet | None:
        return next((self.sets[name] for name in self.tree.selection() if name in self.sets), None)

    def _buttons(self) -> None:
        one = self.chosen()
        usable = one is not None and one.where in _WHERE
        self.rate_button.configure(state="normal" if usable else "disabled")
        self.phone_button.configure(
            state="normal" if one is not None and one.where == PHONE else "disabled"
        )

    def copy_phone_page(self) -> None:
        """Show the address of the drawing set's page on the phone and put it on the clipboard."""

        one = self.chosen()
        if one is None or one.where != PHONE:
            return
        task_id = one.spec.task_id
        self._work.submit(
            "phone-page",
            self._phone_address,
            on_result=lambda address: self._phone_page(address, task_id),
            on_error=self._failed,
        )

    def _phone_page(self, address: str, task_id: str) -> None:
        if not address:
            self.status_var.set(_NO_ADDRESS)
            return
        page = phone_page(address, task_id)
        self.clipboard_clear()
        self.clipboard_append(page)
        self.status_var.set(f"Copied. Open it on the phone: {page}")

    def rate_chosen(self) -> None:
        one = self.chosen()
        if one is None or one.where not in _WHERE:
            return
        if one.where == DAILY:
            self._open_daily()
            return
        if self.rating is not None and self.rating.winfo_exists():
            if self.rating.spec.task_id == one.spec.task_id and not self.rating.finished:
                self.rating.lift()
                return
            self.rating.destroy()  # its answers so far are kept
        folder, task_id = self._folder, one.spec.task_id
        self._work.submit(
            "begin",
            lambda: rating_desk.begin(folder, task_id),
            on_result=self._begin,
            on_error=self._failed,
        )

    def _begin(self, answers: SetAnswers) -> None:
        self.rating = RateSetWindow(
            self,
            self._folder,
            answers,
            open_file=self._open_file,
            sfw=self._sfw,
            on_done=self.reload,
        )

    def destroy(self) -> None:
        self._work.close()
        super().destroy()


def open_to_rate(owner: Any) -> ToRateWindow:
    """Open (or raise) the window for the Learning tab ``owner``."""

    from src.app.daily_ten_source import phone_sets_text
    from src.app.review_gateway_ratings import default_rating_folder
    from src.gui.views.daily_ten_window import open_daily_ten

    existing: ToRateWindow | None = getattr(owner, "_to_rate_window", None)
    if existing is not None and existing.winfo_exists():
        existing.lift()
        existing.reload()
        return existing
    app = getattr(owner, "app_controller", None)
    folder = default_rating_folder()

    def phone_address() -> str:
        sync = getattr(app, "review_gateway_sync", None)
        return "" if sync is None else str(sync.phone_address())

    def open_file(path: Path) -> None:
        if app is not None:
            app.open_path_in_file_browser(path)

    window = ToRateWindow(
        owner,
        folder,
        open_file=open_file,
        open_daily=lambda: open_daily_ten(owner),
        sfw=lambda: str(getattr(owner, "_content_visibility_mode", "nsfw")).lower() == "sfw",
        why_empty=lambda: phone_sets_text(app, folder),
        phone_address=phone_address,
    )
    owner._to_rate_window = window
    return window


__all__ = ["ToRateWindow", "open_to_rate"]
