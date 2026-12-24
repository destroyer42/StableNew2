"""RECIPES-TABS: Create > Recipes > Pictures, the desktop's list of the image recipes of every model.

A view over ``src.app.image_recipe_library``, with what the phone offers for an image recipe: find, rename, delete with
Undo, order, and the recipe's text and LoRAs (the ``RecipeExtrasDialog`` of the Pipeline tab). Its sampler, steps and size
are changed in the Pipeline tab. It owns no store, lock or order file; every library call runs on a worker
(``BackgroundWorkRunner``) and names the revision the list shows, so a change made meanwhile on the phone is said, never
overwritten.
"""

from __future__ import annotations

import logging
import tkinter as tk
from collections.abc import Callable
from tkinter import simpledialog, ttk
from typing import Any

from src.controller.content_visibility_resolver import ContentVisibilityResolver
from src.gui.ui_dispatcher import tk_dispatcher_for
from src.gui.view_contracts.background_work import BackgroundWorkRunner, WorkOutcome, pooled_spawn
from src.gui.view_contracts.recipe_library_contract import (
    HIDDEN_LABEL,
    LIST_MAX,
    edited_text,
    move_in_group,
)

logger = logging.getLogger(__name__)

EMPTY_TEXT = (
    "No picture recipes yet. Save one with Save as Custom in the Pipeline tab, or on the phone."
)
_COLUMNS = (
    ("purpose", "For", 130, False),
    ("model", "Model", 200, True),
    ("settings", "Settings", 320, True),
    ("edited", "Saved", 120, False),
)


class ImageRecipesFrameV2(ttk.Frame):
    """The Pictures page. ``library_provider`` gives the app's ``ImageRecipeLibrary`` (``None`` without a store)."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        library_provider: Callable[[], Any],
        app_state: Any = None,
        runner: BackgroundWorkRunner | None = None,
        dispatch: Callable[[Callable[[], None]], None] | None = None,
        ask_name: Callable[[str], str | None] | None = None,
        open_extras: Callable[[Any, Callable[..., tuple[bool, str]]], Any] | None = None,
        on_loaded: Callable[[int], None] | None = None,
        on_changed: Callable[[], None] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(master, style="Panel.TFrame", padding=8, **kwargs)
        self.app_state = app_state
        self._provider = library_provider
        self._dispatch_fn = dispatch
        self._runner = runner or BackgroundWorkRunner(
            spawn=pooled_spawn("Read or write image recipes without blocking Tk"),
            dispatch=self._deliver,
        )
        self._ask_name = ask_name or self._default_ask_name
        self._open_extras = open_extras or self._default_open_extras
        self._on_loaded = on_loaded
        self._on_changed = on_changed
        self._lib: Any = None
        self._closed = False
        self._loaded_once = False
        self._reading = False
        self._read_again = False
        self._writing = False
        self._entries: tuple[Any, ...] = ()
        self._by_id: dict[str, Any] = {}
        self._order_revision = 0
        self._selected_id = ""
        self._undo: Callable[[], None] | None = None
        self._build()
        self.bind("<Map>", self._on_map, add="+")
        self.bind("<Destroy>", self._on_destroy, add="+")
        self._refresh_buttons()

    # ------------------------------------------------------------------ build

    def _build(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        bar = ttk.Frame(self, style="Panel.TFrame")
        bar.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        bar.columnconfigure(1, weight=1)
        ttk.Label(bar, text="Find").grid(row=0, column=0, padx=(0, 6))
        self.find_var = tk.StringVar(self)
        self.find_entry = ttk.Entry(bar, textvariable=self.find_var)
        self.find_entry.grid(row=0, column=1, sticky="ew")
        self.find_var.trace_add("write", lambda *_a: self._render())
        self.tree = ttk.Treeview(
            self, columns=[name for name, *_rest in _COLUMNS], selectmode="browse", height=14
        )
        self.tree.heading("#0", text="Recipe")
        self.tree.column("#0", width=220, stretch=True)
        for name, title, width, stretch in _COLUMNS:
            self.tree.heading(name, text=title)
            self.tree.column(name, width=width, stretch=stretch)
        self.tree.grid(row=1, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        scroll.grid(row=1, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.bind("<<TreeviewSelect>>", self._on_select, add="+")
        self.tree.bind("<Delete>", lambda _e: self.delete_selected(), add="+")
        actions = ttk.Frame(self, style="Panel.TFrame")
        actions.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        self.up_button = ttk.Button(actions, text="Up", width=5, command=lambda: self.move(-1))
        self.down_button = ttk.Button(actions, text="Down", width=5, command=lambda: self.move(1))
        self.rename_button = ttk.Button(actions, text="Rename...", command=self.rename)
        self.extras_button = ttk.Button(actions, text="Text and LoRAs...", command=self.edit_extras)
        self.delete_button = ttk.Button(actions, text="Delete", command=self.delete_selected)
        for column, button in enumerate(
            (
                self.up_button,
                self.down_button,
                self.rename_button,
                self.extras_button,
                self.delete_button,
            )
        ):
            button.grid(row=0, column=column, padx=(0, 6))
        status = ttk.Frame(self, style="Panel.TFrame")
        status.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        status.columnconfigure(0, weight=1)
        self.hint_var = tk.StringVar(self)
        ttk.Label(status, textvariable=self.hint_var, wraplength=700, justify="left").grid(
            row=0, column=0, sticky="w"
        )
        self.status_var = tk.StringVar(self)
        ttk.Label(status, textvariable=self.status_var, wraplength=700, justify="left").grid(
            row=1, column=0, sticky="w"
        )
        self.undo_button = ttk.Button(status, text="Undo", command=self.undo)
        self.undo_button.grid(row=1, column=1, padx=(6, 0))
        self.undo_button.grid_remove()

    # ------------------------------------------------------------------ plumbing

    def _library(self) -> Any:
        if self._lib is None:
            self._lib = self._provider()
            if self._lib is not None:
                self._lib.add_listener(self._on_library_change)
        return self._lib

    def _alive(self) -> bool:
        if self._closed:
            return False
        try:
            return bool(self.winfo_exists())
        except tk.TclError:
            return False

    def _deliver(self, fn: Callable[[], None]) -> None:
        """Run ``fn`` on the Tk thread, unless the page is gone by then."""

        def run() -> None:
            if self._alive():
                fn()

        if self._dispatch_fn is not None:
            self._dispatch_fn(run)
        else:
            tk_dispatcher_for(self).invoke(run)

    def _call(
        self, name: str, work: Callable[[], Any], done: Callable[[WorkOutcome], None]
    ) -> None:
        """Run a library call off the Tk thread; a refusal comes back as ``error`` with the exception as ``value``."""

        def job() -> WorkOutcome:
            try:
                return WorkOutcome(value=work())
            except (RuntimeError, ValueError, OSError) as error:  # the store's and the library's
                return WorkOutcome(value=error, error=str(error) or type(error).__name__)

        self._runner.start(name, job, done)

    def _write(
        self, name: str, work: Callable[[], Any], done: Callable[[WorkOutcome], None]
    ) -> None:
        """One write at a time: the next one starts from the list this one leaves."""

        self._writing = True
        self._set_undo(None)
        self._refresh_buttons()

        def finish(outcome: WorkOutcome) -> None:
            self._writing = False
            done(outcome)
            self.reload()
            self._refresh_buttons()
            if not outcome.error and self._on_changed is not None:
                self._on_changed()

        self._call(name, work, finish)

    def _on_library_change(self) -> None:
        """Any write of the profile directory, by any writer, on the writer's thread: hop to Tk and reread."""

        try:
            self._deliver(self._changed_elsewhere)
        except (RuntimeError, tk.TclError):  # the window is gone; there is nothing to refresh
            logger.debug("image recipes could not be told of a change", exc_info=True)

    def _changed_elsewhere(self) -> None:
        if self._loaded_once:
            self.reload()

    def _on_map(self, event: Any) -> None:
        if event.widget is self:
            self.reload()

    def _on_destroy(self, event: Any) -> None:
        if event.widget is self:
            self._closed = True
            if self._lib is not None:
                self._lib.remove_listener(self._on_library_change)

    # ------------------------------------------------------------------ reading and the list

    def reload(self) -> None:
        """Reread the recipes on a worker; newest wins, one read at a time."""

        library = self._library()
        if library is None:
            self.hint_var.set("Recipes are not available: this app has no profile store.")
            return
        if self._reading:
            self._read_again = True
            return
        self._reading = True
        self._call("ImageRecipesRead", library.snapshot, self._read_done)

    def _read_done(self, outcome: WorkOutcome) -> None:
        self._reading = False
        if self._read_again:
            self._read_again = False
            self.reload()
            return
        if outcome.error:
            self.hint_var.set(f"Could not read the recipes: {outcome.error}")
            return
        self._loaded_once = True
        snapshot = outcome.value
        self._entries = snapshot.entries
        self._by_id = {recipe.recipe_id: recipe for recipe in self._entries}
        self._order_revision = snapshot.order_revision
        hint = "" if self._entries else EMPTY_TEXT
        if snapshot.notes:
            hint = "Skipped unreadable files: " + "; ".join(snapshot.notes[:3])
        elif len(self._entries) > LIST_MAX:
            hint = f"Showing the first {LIST_MAX} recipes; {len(self._entries) - LIST_MAX} more are not listed."
        self.hint_var.set(hint)
        self._render()
        if self._on_loaded is not None:
            self._on_loaded(len(self._entries))

    def _visible(self, recipe: Any) -> bool:
        mode = str(getattr(self.app_state, "content_visibility_mode", "nsfw") or "nsfw")
        item = {"name": recipe.name, "prompt": recipe.words}
        return bool(ContentVisibilityResolver(mode).is_visible(item))

    def _shown_name(self, recipe: Any) -> str:
        return f"“{recipe.name}”" if self._visible(recipe) else "a hidden recipe"

    def _render(self) -> None:
        tokens = self.find_var.get().casefold().split()
        self.tree.delete(*self.tree.get_children())
        for recipe in self._entries[:LIST_MAX]:
            visible = self._visible(recipe)
            name, settings = (
                (recipe.name, recipe.settings) if visible else (HIDDEN_LABEL, HIDDEN_LABEL)
            )
            words = f"{recipe.name} {recipe.words}" if visible else HIDDEN_LABEL
            haystack = f"{words} {recipe.purpose} {recipe.model}".casefold()
            if not all(token in haystack for token in tokens):
                continue
            self.tree.insert(
                "",
                "end",
                iid=recipe.recipe_id,
                text=name,
                values=(
                    recipe.purpose,
                    recipe.model,
                    settings,
                    edited_text(recipe.created_at, recipe.surface),
                ),
            )
        if self._selected_id and self.tree.exists(self._selected_id):
            self.tree.selection_set(self._selected_id)
            self.tree.see(self._selected_id)
        self._refresh_buttons()

    def list_ids(self) -> tuple[str, ...]:
        """The recipe ids the list shows, top to bottom."""

        return tuple(self.tree.get_children())

    def on_content_visibility_mode_changed(self, mode: str | None = None) -> None:
        if not self._closed:
            self._render()

    def _on_select(self, _event: Any = None) -> None:
        chosen = self.tree.selection()
        if chosen:  # a refresh that empties the list keeps what was chosen
            self._selected_id = chosen[0]
        self._refresh_buttons()

    def select_recipe(self, recipe_id: str) -> bool:
        """Select a row; a recipe not listed yet is selected by the read that brings it (``False``)."""

        self._selected_id = recipe_id
        if not self.tree.exists(recipe_id):
            return False
        self.tree.selection_set(recipe_id)
        self.tree.see(recipe_id)
        self._refresh_buttons()
        return True

    def _selected(self) -> Any:
        """The selected recipe, if the list shows it: an action never touches a row that Find has hidden."""

        return self._by_id.get(self._selected_id) if self.tree.exists(self._selected_id) else None

    def _refresh_buttons(self) -> None:
        recipe = None if self._writing else self._selected()
        ids = self.list_ids()
        readable = recipe is not None and self._visible(recipe)
        for button, on in (
            (self.up_button, recipe is not None and ids[0] != recipe.recipe_id),
            (self.down_button, recipe is not None and ids[-1] != recipe.recipe_id),
            (self.rename_button, readable),
            (self.extras_button, readable),
            (self.delete_button, recipe is not None),
        ):
            button.state(["!disabled" if on else "disabled"])

    # ------------------------------------------------------------------ actions

    def _refusal(self, outcome: WorkOutcome, what: str) -> str:
        from src.app.image_recipe_library import RecipeChanged, RecipeGone

        if isinstance(outcome.value, RecipeChanged):
            return f"That recipe changed meanwhile, so it was not {what}. The list was refreshed; try again."
        if isinstance(outcome.value, RecipeGone):
            return f"That recipe was deleted meanwhile, so it was not {what}."
        return f"The recipe was not {what}. {outcome.error}"

    def _default_ask_name(self, name: str) -> str | None:
        return simpledialog.askstring("Rename recipe", "Name", initialvalue=name, parent=self)

    def rename(self) -> None:
        recipe, library = self._selected(), self._library()
        if recipe is None or library is None or self._writing or not self._visible(recipe):
            return
        name = self._ask_name(recipe.name)
        if name is None or name.strip() == recipe.name:
            return

        def done(outcome: WorkOutcome) -> None:
            self.status_var.set(
                self._refusal(outcome, "renamed")
                if outcome.error
                else f"Renamed “{recipe.name}” to “{outcome.value.name}”."
            )

        self._write(
            "ImageRecipesRename",
            lambda: library.rename(recipe.recipe_id, name, expected_revision=recipe.revision),
            done,
        )

    def _default_open_extras(self, edit: Any, save: Callable[..., tuple[bool, str]]) -> Any:
        from src.config.app_config import STABLENEW_WEBUI_ROOT
        from src.gui.views.recipe_extras_dialog import RecipeExtrasDialog

        return RecipeExtrasDialog(self, edit, save, webui_root=STABLENEW_WEBUI_ROOT or None)

    def edit_extras(self) -> None:
        """Open the recipe's text and LoRAs, as stored now, in the dialog the Pipeline tab uses."""

        recipe, library = self._selected(), self._library()
        if recipe is None or library is None or self._writing or not self._visible(recipe):
            return

        def opened(outcome: WorkOutcome) -> None:
            if outcome.error:
                self.status_var.set(self._refusal(outcome, "opened"))
                self.reload()
                return
            edit = outcome.value
            dialog: Any = None

            def save(name: str, extras: Any) -> tuple[bool, str]:
                # The dialog wants an answer now and the save runs on a worker: it stays open until the save is done.
                if self._writing:
                    return False, "Another change is being saved. Try again in a moment."

                def done(saved: WorkOutcome) -> None:
                    text = (
                        self._refusal(saved, "saved")
                        if saved.error
                        else f"Saved the text and LoRAs of “{saved.value.name}”."
                    )
                    self.status_var.set(text)
                    if dialog is None or not dialog.winfo_exists():
                        return
                    if saved.error:
                        dialog.message.configure(text=text)
                    else:
                        dialog.destroy()

                self._write(
                    "ImageRecipesExtras", lambda: library.save_extras(edit, name, extras), done
                )
                return False, "Saving..."

            dialog = self._open_extras(edit, save)

        self._call("ImageRecipesEdit", lambda: library.edit(recipe.recipe_id), opened)

    def delete_selected(self) -> None:
        """Move the selected recipe to the archive, with Undo in place; no question box."""

        recipe, library = self._selected(), self._library()
        if recipe is None or library is None or self._writing:
            return

        def done(outcome: WorkOutcome) -> None:
            if outcome.error:
                self.status_var.set(self._refusal(outcome, "deleted"))
                return
            self._selected_id = ""
            self.status_var.set(f"Deleted {self._shown_name(recipe)}.")
            self._set_undo(lambda: self._restore(outcome.value))

        self._write(
            "ImageRecipesDelete",
            lambda: library.delete(recipe.recipe_id, expected_revision=recipe.revision),
            done,
        )

    def _restore(self, entry_id: str) -> None:
        library = self._library()

        def done(outcome: WorkOutcome) -> None:
            if outcome.error:
                self.status_var.set(f"Could not restore: {outcome.error}")
                return
            self._selected_id = outcome.value.recipe_id
            self.status_var.set(f"Restored {self._shown_name(outcome.value)}.")

        self._write("ImageRecipesRestore", lambda: library.restore(entry_id), done)

    def move(self, delta: int) -> None:
        """Move the selected recipe one place among the listed ones (saved at once, with Undo)."""

        library, ids = self._library(), list(self.list_ids())
        wanted = move_in_group(ids, self._selected_id, delta)
        if library is None or wanted is None or self._writing:
            return
        self._save_order(wanted, self._order_revision, "Order saved.", undo=ids)

    def _save_order(
        self, wanted: list[str], revision: int, text: str, undo: list[str] | None = None
    ) -> None:
        from src.app.image_recipe_library import RecipeChanged

        library = self._library()

        def done(outcome: WorkOutcome) -> None:
            if isinstance(outcome.value, RecipeChanged):
                self.status_var.set(
                    "The order changed meanwhile. The list was reloaded; the move was not applied."
                )
            elif outcome.error:
                self.status_var.set(f"Could not save the order: {outcome.error}")
            else:
                self.status_var.set(text)
                self._order_revision = int(outcome.value.revision)
                if undo is not None:
                    now = self._order_revision
                    self._set_undo(lambda: self._save_order(undo, now, "Order restored."))

        self._write("ImageRecipesOrder", lambda: library.reorder(wanted, revision), done)

    def _set_undo(self, handler: Callable[[], None] | None) -> None:
        self._undo = handler
        if handler is None:
            self.undo_button.grid_remove()
        else:
            self.undo_button.grid()

    def has_undo(self) -> bool:
        return self._undo is not None

    def undo(self) -> None:
        handler = self._undo
        if handler is not None and not self._writing:
            self._set_undo(None)
            handler()


__all__ = ["EMPTY_TEXT", "ImageRecipesFrameV2"]
