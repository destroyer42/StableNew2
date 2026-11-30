"""The Driving video card's "Pick from Library..." window (VIDEO-UX VUX-7, design section 4.5).

A compact list over the Motion Library index (thumbnail, name, length, tags), pre-filtered by the Movement chip's
``library_tags`` and searchable.  "Use this clip" is the library's own Use in Video: it runs the same
``MotionLibrarySession.use_as_driving`` (re-hash and engine check on a worker, dropped if the selection or engine
changed meanwhile) and hands the verified plan to the same tab handler.  It lists and chooses only; nothing is built,
queued, imported or edited here.  Content visibility is the session's: hidden clips are not listed.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk
from typing import Any

from PIL import Image, ImageTk

from src.gui.theme_v2 import BACKGROUND_DARK
from src.gui.ui_dispatcher import tk_dispatcher_for
from src.gui.view_contracts.motion_library_contract import (
    LibraryView,
    MotionLibraryPorts,
    MotionLibrarySession,
)
from src.gui.view_contracts.video_experiment_contract import BackgroundWorkRunner, WorkOutcome
from src.gui.widgets.responsive_wrap_v2 import bind_wraplength
from src.utils.thread_registry import get_thread_registry
from src.video.motion_library.handoff import HandoffPlan
from src.video.motion_library.search import SearchQuery

_THUMB = (72, 48)
_ROW_HEIGHT = 54
_STYLE = "DriverPicker.Treeview"


class DriverLibraryPicker(tk.Toplevel):
    """One non-modal window; ``on_handoff`` receives the verified plan, then the window closes."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        ports: MotionLibraryPorts,
        selected_workflow: Callable[[], tuple[str, str]],
        on_handoff: Callable[[HandoffPlan], None],
        tags: tuple[str, ...] = (),
        mode_provider: Callable[[], str] = lambda: "nsfw",
        on_open_library: Callable[[], None] | None = None,
        runner: BackgroundWorkRunner | None = None,
    ) -> None:
        super().__init__(master)
        self.title("Pick a driving video")
        self.configure(background=BACKGROUND_DARK)
        self.transient(master.winfo_toplevel())
        self.geometry("620x440")
        self.tags = tuple(tags)
        self._on_handoff = on_handoff
        self._on_open_library = on_open_library
        self._runner = runner
        self._thumbs: dict[str, ImageTk.PhotoImage] = {}
        self._thumbs_pending: set[str] = set()
        self.session = MotionLibrarySession(
            ports=ports,
            runner=self._work_runner(),
            mode_provider=mode_provider,
            selected_workflow=selected_workflow,
            on_change=self._render,
            on_handoff=self._use,
        )
        self.search_var = tk.StringVar(self, value="")
        self.tagged_var = tk.BooleanVar(self, value=bool(self.tags))
        self.status_var = tk.StringVar(self, value="Reading the Motion Library...")
        self._build()
        self.search_var.trace_add("write", lambda *_args: self._apply_query())
        self.bind("<Destroy>", self._on_destroy, add="+")
        self._apply_query()
        self.session.refresh()

    # ------------------------------------------------------------------ layout

    def _build(self) -> None:
        body = ttk.Frame(self, style="Panel.TFrame", padding=8)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(2, weight=1)
        search = ttk.Frame(body, style="Panel.TFrame")
        search.grid(row=0, column=0, sticky="ew")
        search.columnconfigure(1, weight=1)
        ttk.Label(search, text="Search", style="Dark.TLabel").grid(row=0, column=0, padx=(0, 6))
        self.search_entry = ttk.Entry(search, textvariable=self.search_var, style="Dark.TEntry")
        self.search_entry.grid(row=0, column=1, sticky="ew")
        self.tagged_check = ttk.Checkbutton(
            body,
            text=f"Only clips tagged: {', '.join(self.tags)}",
            variable=self.tagged_var,
            command=self._apply_query,
            style="Dark.TCheckbutton",
        )
        if self.tags:
            self.tagged_check.grid(row=1, column=0, sticky="w", pady=(6, 0))
        ttk.Style(self).configure(_STYLE, rowheight=_ROW_HEIGHT)
        listing = ttk.Frame(body, style="Panel.TFrame")
        listing.grid(row=2, column=0, sticky="nsew", pady=(6, 0))
        listing.columnconfigure(0, weight=1)
        listing.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(
            listing, columns=("length", "tags"), style=_STYLE, selectmode="browse"
        )
        for column, heading, width in (
            ("#0", "Name", 260),
            ("length", "Length", 120),
            ("tags", "Tags", 180),
        ):
            self.tree.heading(column, text=heading)
            self.tree.column(column, width=width, stretch=column != "length")
        self.tree.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(listing, orient="vertical", command=self.tree.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Double-Button-1>", lambda _e: self.use_selected())
        status = ttk.Label(body, textvariable=self.status_var, style="Muted.TLabel", justify="left")
        status.grid(row=3, column=0, sticky="ew", pady=(6, 0))
        bind_wraplength(status)
        buttons = ttk.Frame(body, style="Panel.TFrame")
        buttons.grid(row=4, column=0, sticky="e", pady=(6, 0))
        self.use_button = ttk.Button(
            buttons, text="Use this clip", style="Dark.TButton", command=self.use_selected
        )
        self.use_button.pack(side="left")
        if self._on_open_library is not None:
            ttk.Button(
                buttons,
                text="Open Motion Library",
                style="Dark.TButton",
                command=self._open_library,
            ).pack(side="left", padx=(8, 0))
        ttk.Button(buttons, text="Close", style="Dark.TButton", command=self.destroy).pack(
            side="left", padx=(8, 0)
        )

    # ------------------------------------------------------------------ commands

    def _apply_query(self) -> None:
        tagged = self.tags if self.tagged_var.get() else ()
        self.session.set_query(SearchQuery(text=self.search_var.get(), any_tags=tagged))

    def _on_select(self, _event: Any = None) -> None:
        selection = self.tree.selection()
        if selection:
            self.session.select(selection[0])

    def use_selected(self) -> None:
        selection = self.tree.selection()
        if selection:
            self.session.select(selection[0])
        self.session.use_as_driving()

    def _use(self, plan: HandoffPlan) -> None:
        self._on_handoff(plan)
        if plan.form_fields:
            self.destroy()

    def _open_library(self) -> None:
        if self._on_open_library is not None:
            self._on_open_library()
        self.destroy()

    # ------------------------------------------------------------------ rendering

    def _render(self) -> None:
        try:
            if not self.winfo_exists():
                return
            view = self.session.view()
            self._render_rows(view)
            self.status_var.set(self._status(view))
            self.use_button.configure(
                state="disabled" if view.busy or not view.selected_id else "normal"
            )
        except tk.TclError:
            pass  # the window is going away

    def _status(self, view: LibraryView) -> str:
        if view.configured and view.total and not view.rows and not view.busy:
            if self.tags and self.tagged_var.get():
                return (
                    f"No clip tagged {', '.join(self.tags)} matches. Untick the tag filter to see all "
                    f"{view.total} clip(s)."
                )
            return f"Nothing matches. The library has {view.total} clip(s)."
        return self.session.status

    def _render_rows(self, view: LibraryView) -> None:
        wanted = [row.asset_id for row in view.rows]
        if list(self.tree.get_children()) != wanted:
            self.tree.delete(*self.tree.get_children())
            for row in view.rows:
                name = row.name if not row.file_label else f"{row.name} ({row.file_label})"
                self.tree.insert(
                    "", "end", iid=row.asset_id, text=name, values=(row.length_text, row.tags_text)
                )
        for row in view.rows:
            photo = self._thumbs.get(row.thumbnail_path)
            if photo is not None:
                self.tree.item(row.asset_id, image=photo)
        if view.selected_id in wanted and self.tree.selection() != (view.selected_id,):
            self.tree.selection_set(view.selected_id)
        self._load_thumbnails(tuple(row.thumbnail_path for row in view.rows))

    def _load_thumbnails(self, paths: tuple[str, ...]) -> None:
        """Decode on a worker (never on the Tk thread); Tk only shows them."""

        missing = tuple(
            dict.fromkeys(
                p for p in paths if p and p not in self._thumbs and p not in self._thumbs_pending
            )
        )
        if not missing:
            return
        self._thumbs_pending.update(missing)

        def work() -> WorkOutcome:
            decoded: dict[str, Image.Image] = {}
            for path in missing:
                try:
                    with Image.open(path) as image:
                        image.thumbnail(_THUMB)
                        decoded[path] = image.copy()
                except (OSError, ValueError):
                    continue  # this row stays without a picture
            return WorkOutcome(value=decoded)

        def done(outcome: WorkOutcome) -> None:
            if not outcome.value:
                return
            try:
                if not self.winfo_exists():
                    return
                for path, image in outcome.value.items():
                    self._thumbs[path] = ImageTk.PhotoImage(image, master=self)
                self._render_rows(self.session.view())
            except tk.TclError:
                pass

        self._work_runner().start("DriverPickerThumbnails", work, done)

    # ------------------------------------------------------------------ plumbing

    def _work_runner(self) -> BackgroundWorkRunner:
        if self._runner is None:
            dispatcher = tk_dispatcher_for(self)
            self._runner = BackgroundWorkRunner(
                spawn=lambda name, target: get_thread_registry().spawn(
                    target=target,
                    name=name,
                    daemon=False,
                    purpose="Read the Motion Library for the driving video picker without blocking Tk",
                ),
                dispatch=dispatcher.invoke,
            )
        return self._runner

    def _on_destroy(self, event: Any = None) -> None:
        if event is None or event.widget is self:
            self.session.close()  # cancels a running verification and drops late results


__all__ = ["DriverLibraryPicker"]
