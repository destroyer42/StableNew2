"""RECIPES-3 RC-1: the two windows of the Recipes tab, History and Deleted.

Both are lists the tab fills from a worker read and ask the tab to act on: they hold no library, store or thread of
their own. ``read`` is the tab's ``(name, work, done)`` starter, so a call never runs on the Tk thread.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Sequence
from tkinter import ttk
from typing import Any

from src.gui.view_contracts.recipe_library_contract import (
    FieldSpec,
    changed_keys,
    edited_text,
    labels_for,
)

#: ``start(name, work, done)``: runs ``work`` off the Tk thread and calls ``done(ok, value)`` back on it.
Starter = Callable[[str, Callable[[], Any], Callable[[bool, Any], None]], None]


class _ListDialog(tk.Toplevel):
    def __init__(
        self, master: tk.Misc, title: str, columns: Sequence[tuple[str, str, int]], action: str
    ) -> None:
        super().__init__(master)
        self.title(title)
        self.transient(master.winfo_toplevel())
        self._closed = False
        self.status_var = tk.StringVar(self, value="Reading...")
        body = ttk.Frame(self, padding=10)
        body.grid(row=0, column=0, sticky="nsew")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(1, weight=1)
        ttk.Label(body, textvariable=self.status_var, justify="left", wraplength=520).grid(
            row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6)
        )
        self.tree = ttk.Treeview(
            body,
            columns=[name for name, _text, _width in columns],
            show="headings",
            height=10,
            selectmode="browse",
        )
        for name, text, width in columns:
            self.tree.heading(name, text=text)
            self.tree.column(name, width=width, stretch=name == columns[0][0])
        self.tree.grid(row=1, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(body, orient="vertical", command=self.tree.yview)
        scroll.grid(row=1, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scroll.set)
        buttons = ttk.Frame(body)
        buttons.grid(row=2, column=0, columnspan=2, sticky="e", pady=(6, 0))
        self.action_button = ttk.Button(buttons, text=action, command=self._act)
        self.action_button.grid(row=0, column=0, padx=(0, 6))
        ttk.Button(buttons, text="Close", command=self.destroy).grid(row=0, column=1)
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._sync(), add="+")
        self.bind("<Escape>", lambda _e: self.destroy())
        self.bind("<Destroy>", self._on_destroy, add="+")

    def _on_destroy(self, event: Any) -> None:
        if event.widget is self:
            self._closed = True

    def alive(self) -> bool:
        try:
            return not self._closed and bool(self.winfo_exists())
        except tk.TclError:
            return False

    def selected_index(self) -> int | None:
        chosen = self.tree.selection()
        return int(chosen[0]) if chosen else None

    def select_index(self, index: int) -> None:
        self.tree.selection_set(str(index))
        self._sync()

    def _sync(self) -> None:
        self.action_button.configure(
            state="normal" if self.selected_index() is not None else "disabled"
        )

    def _act(self) -> None:  # pragma: no cover - overridden
        raise NotImplementedError


class HistoryDialog(_ListDialog):
    """The revisions of one recipe, newest first, with the fields each changed; Restore writes one as a new revision."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        name: str,
        specs: Sequence[FieldSpec],
        read: Callable[[Starter], None],
        start: Starter,
        on_restore: Callable[[Any], None],
    ) -> None:
        super().__init__(
            master,
            f"History: {name}",
            (("revision", "Revision", 70), ("edited", "Edited", 130), ("changed", "Changed", 300)),
            "Restore this version",
        )
        self._specs = tuple(specs)
        self._start = start
        self._on_restore = on_restore
        self._read = read
        self.revisions: list[Any] = []
        self._sync()

    def reload(self) -> None:
        """Read the revisions (the tab calls it once the dialog exists, so an answer always finds it)."""

        self.status_var.set("Reading...")
        self._read(self._start)

    def show(self, revisions: Sequence[Any]) -> None:
        """``revisions``: newest first. The oldest one shows what it holds, the others what they changed."""

        if not self.alive():
            return
        self.revisions = list(revisions)
        self.tree.delete(*self.tree.get_children())
        for index, recipe in enumerate(self.revisions):
            older = self.revisions[index + 1] if index + 1 < len(self.revisions) else None
            if older is None:
                changed = "first version"
            else:
                parts = ["name"] if recipe.name != older.name else []
                keys = changed_keys(recipe.values, older.values)
                if keys:
                    parts.append(labels_for(self._specs, keys))
                changed = ", ".join(parts) or "nothing"
            self.tree.insert(
                "",
                "end",
                iid=str(index),
                values=(
                    recipe.revision,
                    edited_text(recipe.created_at, str(recipe.provenance.get("surface") or "")),
                    changed,
                ),
            )
        self.status_var.set(
            f"{len(self.revisions)} revision(s). Restoring one writes it as a new revision; "
            "nothing is lost."
            if self.revisions
            else "No readable revision."
        )
        self._sync()

    def fail(self, text: str) -> None:
        if self.alive():
            self.status_var.set(text)

    def _act(self) -> None:
        index = self.selected_index()
        if index is not None and 0 <= index < len(self.revisions):
            self._on_restore(self.revisions[index])


class DeletedDialog(_ListDialog):
    """Deleted recipes (the recipe archive, never purged); Restore brings one back with every revision."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        read: Callable[[Starter], None],
        start: Starter,
        on_restore: Callable[[Any], None],
    ) -> None:
        super().__init__(
            master,
            "Deleted recipes",
            (
                ("name", "Recipe", 220),
                ("deleted", "Deleted", 130),
                ("where", "From", 70),
                ("revisions", "Revisions", 70),
            ),
            "Restore",
        )
        self._start = start
        self._on_restore = on_restore
        self._read = read
        self.entries: list[Any] = []
        self._sync()

    def reload(self) -> None:
        """Read the archive (the tab calls it once the dialog exists)."""

        self.status_var.set("Reading...")
        self._read(self._start)

    def show(self, entries: Sequence[Any]) -> None:
        if not self.alive():
            return
        self.entries = list(entries)
        self.tree.delete(*self.tree.get_children())
        for index, entry in enumerate(self.entries):
            name = entry.latest.name if entry.latest is not None else entry.recipe_id
            self.tree.insert(
                "",
                "end",
                iid=str(index),
                values=(
                    name,
                    edited_text(entry.deleted_at, entry.surface).split(", ", 1)[-1],
                    "phone" if entry.surface == "phone" else "PC",
                    entry.revisions,
                ),
            )
        self.status_var.set(
            "Restore brings a recipe back with every revision."
            if self.entries
            else "Nothing has been deleted."
        )
        self._sync()

    def fail(self, text: str) -> None:
        if self.alive():
            self.status_var.set(text)

    def _act(self) -> None:
        index = self.selected_index()
        if index is not None and 0 <= index < len(self.entries):
            self._on_restore(self.entries[index])


__all__ = ["DeletedDialog", "HistoryDialog", "Starter"]
