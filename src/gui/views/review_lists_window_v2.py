"""REVIEW-LANES 5.3: the "Review reasons and lanes" window (opened from Settings and from the Review tab's lane filter).

Three lists (Delete reasons, Keep reasons, Lanes), each with Image and Clip columns, Add, Rename, Hide, Retire, Move
up, Move down and Delete; the default lane per media, the album list, and the rescue of a custom Delete reason. Save
writes the overlay file atomically on a worker; the next publish carries the new lists to the phone. A built-in entry
cannot be deleted. "Used by" counts the current decisions that name each entry, read from the evidence on a worker.

All edits are the Tk-free :class:`~src.review.review_lists_editor.ListsDraft`; this window only shows and asks.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from functools import partial
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any

from src.gui.theme_v2 import apply_toplevel_theme
from src.gui.tooltip import attach_tooltip
from src.gui.view_contracts.edit_work_runner import build_edit_work_runner
from src.review.review_desk_lanes import action_label, usage_counts
from src.review.review_lists import CLIP, DONE_LANE, IMAGE, ReviewLists, default_overlay_path
from src.review.review_lists_editor import (
    DELETE_REASONS,
    KEEP_REASONS,
    KINDS,
    LANES,
    EditRefused,
    EntryRow,
    ListsDraft,
)

TITLE = "Review reasons and lanes"
_KIND_TITLES = {
    DELETE_REASONS: "Delete reasons",
    KEEP_REASONS: "Keep reasons",
    LANES: "Lanes",
}
_NO_RESCUE = "(no rescue)"
_NO_ACTION = "(no action)"


class ReviewListsWindow(tk.Toplevel):
    def __init__(
        self,
        master: tk.Misc,
        *,
        overlay_path: Path | None = None,
        records_path: Callable[[], Path | None] | None = None,
        on_saved: Callable[[ReviewLists], None] | None = None,
        confirm: Callable[[str, str], bool] | None = None,
    ) -> None:
        super().__init__(master)
        self.title(TITLE)
        apply_toplevel_theme(self)
        self.geometry("780x560")
        self._path = overlay_path or default_overlay_path()
        self._records_path = records_path or (lambda: None)
        self._on_saved = on_saved
        #: Replaced by tests: a real modal would hang the run.
        self._confirm = confirm or self._ask
        self._work = build_edit_work_runner(self)
        self.draft: ListsDraft | None = None
        self._used: tuple[dict[str, int], dict[str, int]] = ({}, {})
        self.status_var = tk.StringVar(value="Reading the lists…")
        self.trees: dict[str, ttk.Treeview] = {}
        self.label_vars = {kind: tk.StringVar() for kind in KINDS}
        self.image_vars = {kind: tk.BooleanVar(value=True) for kind in KINDS}
        self.clip_vars = {kind: tk.BooleanVar(value=False) for kind in KINDS}
        self.rescue_lane_var = tk.StringVar(value=_NO_RESCUE)
        self.rescue_action_var = tk.StringVar(value=_NO_ACTION)
        self.default_vars = {IMAGE: tk.StringVar(), CLIP: tk.StringVar()}
        self.album_var = tk.StringVar()
        self._build()
        self.protocol("WM_DELETE_WINDOW", self.close)
        self._load()

    # -- layout -----------------------------------------------------------------------------------------------------

    def _build(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.notebook = ttk.Notebook(self)
        self.notebook.grid(row=0, column=0, sticky="nsew", padx=8, pady=8)
        for kind in KINDS:
            self.notebook.add(self._build_list(kind), text=_KIND_TITLES[kind])
        self.notebook.add(self._build_defaults(), text="Defaults and albums")
        bottom = ttk.Frame(self, style="Panel.TFrame", padding=(8, 0, 8, 8))
        bottom.grid(row=1, column=0, sticky="ew")
        bottom.columnconfigure(0, weight=1)
        ttk.Label(bottom, textvariable=self.status_var, style="Dark.TLabel", wraplength=560).grid(
            row=0, column=0, sticky="w"
        )
        self.save_button = ttk.Button(bottom, text="Save", style="Dark.TButton", command=self.save)
        self.save_button.grid(row=0, column=1, padx=(6, 0))
        attach_tooltip(
            self.save_button,
            "Saves your changes to the lists (built-in entries are never deleted). The phone gets the new lists "
            "with the next publish; decisions already made keep their reasons and lanes.",
        )
        ttk.Button(bottom, text="Close", style="Dark.TButton", command=self.close).grid(
            row=0, column=2, padx=(6, 0)
        )

    def _build_list(self, kind: str) -> ttk.Frame:
        frame = ttk.Frame(self.notebook, style="Panel.TFrame", padding=6)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        columns = ["label", "id", "image", "clip", "state", "used"]
        if kind == DELETE_REASONS:
            columns.append("rescue")
        tree = ttk.Treeview(frame, columns=columns, show="headings", selectmode="browse", height=12)
        for column, heading, width in (
            ("label", "Label", 170),
            ("id", "Id", 120),
            ("image", "Image", 55),
            ("clip", "Clip", 50),
            ("state", "State", 70),
            ("used", "Used by", 70),
            ("rescue", "Rescue", 150),
        ):
            if column in columns:
                tree.heading(column, text=heading)
                tree.column(column, width=width, stretch=column in ("label", "rescue"))
        tree.grid(row=0, column=0, sticky="nsew")
        tree.bind("<<TreeviewSelect>>", partial(self._on_select_event, kind))
        scroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        tree.configure(yscrollcommand=scroll.set)
        self.trees[kind] = tree

        edit = ttk.Frame(frame, style="Panel.TFrame")
        edit.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        ttk.Label(edit, text="Label", style="Dark.TLabel").pack(side="left")
        ttk.Entry(edit, textvariable=self.label_vars[kind], width=28).pack(side="left", padx=4)
        ttk.Checkbutton(edit, text="Image", variable=self.image_vars[kind]).pack(side="left")
        ttk.Checkbutton(edit, text="Clip", variable=self.clip_vars[kind]).pack(side="left", padx=4)
        actions = ttk.Frame(frame, style="Panel.TFrame")
        actions.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        for text, command in (
            ("Add", partial(self.add, kind)),
            ("Rename", partial(self.rename, kind)),
            ("Hide / Show", partial(self.toggle_hidden, kind)),
            ("Retire / Bring back", partial(self.toggle_retired, kind)),
            ("Move up", partial(self.move, kind, -1)),
            ("Move down", partial(self.move, kind, 1)),
            ("Delete", partial(self.delete, kind)),
        ):
            ttk.Button(actions, text=text, style="Dark.TButton", command=command).pack(
                side="left", padx=(0, 4)
            )
        if kind == DELETE_REASONS:
            rescue = ttk.Frame(frame, style="Panel.TFrame")
            rescue.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(6, 0))
            ttk.Label(rescue, text="Rescue of a custom reason", style="Dark.TLabel").pack(
                side="left"
            )
            self.rescue_lane_box = ttk.Combobox(
                rescue, textvariable=self.rescue_lane_var, state="readonly", width=16
            )
            self.rescue_lane_box.pack(side="left", padx=4)
            self.rescue_lane_box.bind("<<ComboboxSelected>>", lambda _e: self._fill_actions())
            self.rescue_action_box = ttk.Combobox(
                rescue, textvariable=self.rescue_action_var, state="readonly", width=16
            )
            self.rescue_action_box.pack(side="left", padx=4)
            ttk.Button(
                rescue, text="Set rescue", style="Dark.TButton", command=self.set_rescue
            ).pack(side="left")
        return frame

    def _build_defaults(self) -> ttk.Frame:
        frame = ttk.Frame(self.notebook, style="Panel.TFrame", padding=6)
        self.default_boxes: dict[str, ttk.Combobox] = {}
        for row, (media, text) in enumerate(
            ((IMAGE, "Default lane for a kept image"), (CLIP, "Default lane for a kept clip"))
        ):
            ttk.Label(frame, text=text, style="Dark.TLabel").grid(row=row, column=0, sticky="w")
            box = ttk.Combobox(
                frame, textvariable=self.default_vars[media], state="readonly", width=20
            )
            box.grid(row=row, column=1, sticky="w", padx=6, pady=2)
            box.bind("<<ComboboxSelected>>", partial(self._on_default_event, media))
            self.default_boxes[media] = box
        ttk.Label(
            frame,
            text="Albums the phone offers after Gallery (Immich keeps every album it already has)",
            style="Dark.TLabel",
        ).grid(row=2, column=0, columnspan=3, sticky="w", pady=(12, 2))
        self.album_list = ttk.Treeview(
            frame, columns=("name",), show="headings", selectmode="browse", height=8
        )
        self.album_list.heading("name", text="Album")
        self.album_list.grid(row=3, column=0, columnspan=2, sticky="nsew")
        albums = ttk.Frame(frame, style="Panel.TFrame")
        albums.grid(row=4, column=0, columnspan=3, sticky="w", pady=(6, 0))
        ttk.Entry(albums, textvariable=self.album_var, width=32).pack(side="left")
        ttk.Button(albums, text="Add album", style="Dark.TButton", command=self.add_album).pack(
            side="left", padx=4
        )
        ttk.Button(
            albums, text="Remove album", style="Dark.TButton", command=self.remove_album
        ).pack(side="left")
        return frame

    # -- loading and saving -----------------------------------------------------------------------------------------

    def _load(self) -> None:
        path, records = self._path, self._records_path()

        def work() -> tuple[ListsDraft, tuple[dict[str, int], dict[str, int]]]:
            used = usage_counts(records) if records is not None else ({}, {})
            return ListsDraft.load(path), used

        def loaded(result: tuple[ListsDraft, tuple[dict[str, int], dict[str, int]]]) -> None:
            self.draft, self._used = result
            self.status_var.set(
                "Edit the lists, then Save. Built-in entries can be hidden or retired, not deleted."
            )
            self.refresh()

        self._work.submit(
            "review-lists:load",
            work,
            on_result=loaded,
            on_error=lambda error: self.status_var.set(f"The lists could not be read: {error}"),
            name="review-lists-load",
            purpose="Read the review lists overlay and how often each entry is used",
        )

    def save(self) -> None:
        draft = self.draft
        if draft is None:
            return
        path = self._path

        def saved(_unused: None) -> None:
            self.status_var.set("Saved. The phone gets the new lists with the next publish.")
            if self._on_saved is not None:
                self._on_saved(draft.lists())

        self._work.submit(
            "review-lists:save",
            lambda: draft.save(path),
            on_result=saved,
            on_error=lambda error: self.status_var.set(f"The lists were not saved: {error}"),
            name="review-lists-save",
            purpose="Save the review lists overlay atomically",
        )

    def close(self) -> None:
        draft = self.draft
        if (
            draft is not None
            and draft.dirty
            and not self._confirm(TITLE, "Close without saving your changes to the lists?")
        ):
            return
        self._work.close()
        self.destroy()

    def _ask(self, title: str, message: str) -> bool:
        return bool(messagebox.askyesno(title, message, parent=self))

    # -- showing ----------------------------------------------------------------------------------------------------

    def refresh(self) -> None:
        draft = self.draft
        if draft is None:
            return
        reasons_used, lanes_used = self._used
        for kind, tree in self.trees.items():
            chosen = tree.selection()
            tree.delete(*tree.get_children())
            used = lanes_used if kind == LANES else reasons_used
            for row in draft.rows(kind):
                values = [
                    row.label,
                    row.id,
                    "✓" if row.image else "",
                    "✓" if row.clip else "",
                    row.state,
                    str(used.get(row.id, 0)),
                ]
                if kind == DELETE_REASONS:
                    values.append(row.rescue)
                tree.insert("", "end", iid=row.id, values=values)
            kept = [iid for iid in chosen if tree.exists(iid)]
            if kept:
                tree.selection_set(kept)
        lists = draft.lists()
        for media, box in self.default_boxes.items():
            lanes = [
                lane
                for lane in lists.lanes
                if media in lane.media and not lane.retired and lane.id != DONE_LANE
            ]
            box.configure(values=[lane.label for lane in lanes])
            current = lists.lane(draft.default_lane(media))
            self.default_vars[media].set(current.label if current else "")
        rescue_lanes = [lane for lane in lists.lanes if not (lane.retired or lane.system)]
        self.rescue_lane_box.configure(
            values=[_NO_RESCUE, *(f"{lane.label} ({lane.id})" for lane in rescue_lanes)]
        )
        self.album_list.delete(*self.album_list.get_children())
        for number, name in enumerate(draft.albums()):
            self.album_list.insert("", "end", iid=str(number), values=(name,))

    def selected(self, kind: str) -> EntryRow | None:
        draft = self.draft
        chosen = self.trees[kind].selection()
        if draft is None or not chosen:
            return None
        return next((row for row in draft.rows(kind) if row.id == chosen[0]), None)

    def _on_select_event(self, kind: str, _event: object) -> None:
        self._on_select(kind)

    def _on_default_event(self, media: str, _event: object) -> None:
        self.set_default_lane(media)

    def _on_select(self, kind: str) -> None:
        row = self.selected(kind)
        if row is None:
            return
        self.label_vars[kind].set(row.label)
        self.image_vars[kind].set(row.image)
        self.clip_vars[kind].set(row.clip)

    def _fill_actions(self) -> None:
        lane = self._rescue_lane()
        actions = list(lane.actions) if lane is not None else []
        self.rescue_action_box.configure(
            values=[_NO_ACTION, *(f"{action_label(a)} ({a})" for a in actions)]
        )
        self.rescue_action_var.set(_NO_ACTION)

    def _rescue_lane(self) -> Any:
        draft = self.draft
        text = self.rescue_lane_var.get()
        if draft is None or not text.endswith(")"):
            return None
        return draft.lists().lane(text.rsplit("(", 1)[-1][:-1])

    # -- editing ----------------------------------------------------------------------------------------------------

    def _edit(self, change: Callable[[ListsDraft], object]) -> bool:
        draft = self.draft
        if draft is None:
            return False
        try:
            said = change(draft)
        except EditRefused as refused:
            self.status_var.set(str(refused))
            return False
        self.status_var.set(said if isinstance(said, str) else "Changed; Save to keep it.")
        self.refresh()
        return True

    def _need(self, kind: str) -> EntryRow | None:
        row = self.selected(kind)
        if row is None:
            self.status_var.set("Select an entry first.")
        return row

    def add(self, kind: str) -> bool:
        media = [
            m for m, var in ((IMAGE, self.image_vars), (CLIP, self.clip_vars)) if var[kind].get()
        ]

        def change(draft: ListsDraft) -> str:
            entry_id = draft.add(kind, self.label_vars[kind].get(), media)
            tree = self.trees[kind]
            tree.selection_remove(*tree.selection())
            self.after_idle(lambda: self._select(kind, entry_id))
            return f"Added {self.label_vars[kind].get().strip()} ({entry_id}); Save to keep it."

        return self._edit(change)

    def _select(self, kind: str, entry_id: str) -> None:
        tree = self.trees[kind]
        if tree.winfo_exists() and tree.exists(entry_id):
            tree.selection_set(entry_id)
            tree.see(entry_id)

    def rename(self, kind: str) -> bool:
        row = self._need(kind)
        if row is None:
            return False
        return self._edit(lambda draft: draft.rename(kind, row.id, self.label_vars[kind].get()))

    def toggle_hidden(self, kind: str) -> bool:
        row = self._need(kind)
        if row is None:
            return False
        return self._edit(lambda draft: draft.set_hidden(kind, row.id, not row.hidden))

    def toggle_retired(self, kind: str) -> bool:
        row = self._need(kind)
        if row is None:
            return False
        return self._edit(lambda draft: draft.set_retired(kind, row.id, not row.retired))

    def move(self, kind: str, step: int) -> bool:
        row = self._need(kind)
        if row is None:
            return False
        return self._edit(lambda draft: draft.move(kind, row.id, step))

    def delete(self, kind: str) -> bool:
        row = self._need(kind)
        if row is None:
            return False

        def change(draft: ListsDraft) -> str:
            outcome = draft.delete(kind, row.id)
            if outcome == "retired":
                return f"{row.label} was saved before, so it is retired (its id is never reused)."
            return f"{row.label} was removed."

        return self._edit(change)

    def set_rescue(self) -> bool:
        row = self._need(DELETE_REASONS)
        if row is None:
            return False
        lane = self._rescue_lane()
        action_text = self.rescue_action_var.get()
        action = action_text.rsplit("(", 1)[-1][:-1] if action_text.endswith(")") else ""
        return self._edit(lambda draft: draft.set_rescue(row.id, lane.id if lane else "", action))

    def set_default_lane(self, media: str) -> bool:
        draft = self.draft
        if draft is None:
            return False
        label = self.default_vars[media].get()
        lane = next((lane for lane in draft.lists().lanes if lane.label == label), None)
        return self._edit(lambda d: d.set_default_lane(media, lane.id if lane else ""))

    def add_album(self) -> bool:
        name = self.album_var.get()

        def change(draft: ListsDraft) -> str:
            draft.add_album(name)
            self.album_var.set("")
            return f"Added the album {name.strip()}; Save to keep it."

        return self._edit(change)

    def remove_album(self) -> bool:
        chosen = self.album_list.selection()
        if not chosen:
            self.status_var.set("Select an album first.")
            return False
        name = str(self.album_list.item(chosen[0], "values")[0])
        return self._edit(lambda draft: draft.remove_album(name))


#: The open window of each application window, by Tk path name.
_OPEN: dict[str, ReviewListsWindow] = {}


def open_review_lists_window(master: tk.Misc, **kwargs: Any) -> ReviewListsWindow:
    """The one window per application window (an open one is raised)."""

    top = master.winfo_toplevel()
    found = _OPEN.get(str(top))
    if found is not None and found.winfo_exists():
        found.deiconify()
        found.lift()
        return found
    window = ReviewListsWindow(top, **kwargs)
    _OPEN[str(top)] = window
    return window


__all__ = ["TITLE", "ReviewListsWindow", "open_review_lists_window"]
