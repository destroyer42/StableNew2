"""The Recipes tab (RECIPES-3 RC-1): Create > Recipes, the one desktop place to see and manage clip recipes.

A recipe is a ``video`` record of the generation profile store, the same one the phone's Recipes screens and the Motion
ideas star read and write. This tab is a view over ``src.app.clip_recipe_library`` and owns no store, lock, order file
or second write path:

* The **list** is the library's snapshot in the owner's order, grouped by clip form, with Find, a form filter, a
  warning mark where something a recipe names is not available on this PC, and "Hidden" in SFW mode.
* The **editor** is built only from the clip form's descriptors (``recipe_forms.clip_form``): one widget per field, each
  with a *Not set* state. No field list is written here, so a new descriptor appears on the desktop and the phone together.
* **Save** writes the next revision under the library's expected-revision check; a recipe changed or deleted
  elsewhere is a banner with the choices of design 6.3 (Load theirs, Save mine as the newest, Save mine as a copy ...),
  never a silent overwrite. **Check** is the PC's own validation. **History** restores an old revision as a new one.
* **Delete** moves the recipe to the archive with **Undo** in place; **Deleted** lists and restores. Reordering permutes
  only the slots one group holds, so the pictures and the other groups keep their places.
* The library tells this tab after any write (the phone's included): a clean editor reloads, an edited one gets a banner.
* **Export all / Export selected / Import** (RC-5) write and read one ``stablenew.clip_recipes.v1`` file through
  ``src.app.clip_recipe_transfer``: an import only makes new recipes and reports every entry it renamed or skipped.

Every library call runs on a worker (``BackgroundWorkRunner``); results come back on the Tk thread. Nothing here builds
a job, queues or touches the Video Workflow tab: ``Intent -> Compiler -> NJR -> JobService`` is untouched.
"""

from __future__ import annotations

import logging
import tkinter as tk
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial
from tkinter import messagebox, ttk
from typing import Any

from src.controller.content_visibility_resolver import ContentVisibilityResolver
from src.gui.ui_dispatcher import tk_dispatcher_for
from src.gui.view_contracts import recipe_library_contract as contract
from src.gui.view_contracts.recipe_library_contract import (
    FILTER_ALL,
    GROUPS,
    NOT_SET,
    OPEN_GROUPS,
    TARGET_LABELS,
    UNSET,
    FieldSpec,
    ListView,
)
from src.gui.view_contracts.video_experiment_contract import BackgroundWorkRunner, WorkOutcome
from src.gui.views import recipes_tab_transfer_v2 as transfer_ui
from src.gui.views.recipes_tab_dialogs_v2 import DeletedDialog, HistoryDialog
from src.gui.widgets.scrollable_frame_v2 import ScrollableFrame
from src.utils.thread_registry import get_thread_registry

logger = logging.getLogger(__name__)

TAB_ID = "recipes"

#: What a refusal's closed code says to a person.
_CODE_TEXT = {
    "setting_invalid": "A value is not valid.",
    "setting_unknown": "A setting is not known to this PC.",
    "choice_unavailable": "A choice is not available on this PC.",
    "settings_stale": "The recipe changed meanwhile.",
}
NARROW_WIDTH = 880


@dataclass(frozen=True)
class Outcome:
    """What a worker's library call did: ``value`` on success, the exception when it was refused."""

    ok: bool
    value: Any = None


@dataclass(frozen=True)
class ViewData:
    snapshot: Any
    forms: Mapping[str, Any]
    warnings: Mapping[str, str]
    deleted: int


def warning_for(form: Mapping[str, Any] | None, recipe: Any) -> str:
    """Why the list marks a recipe with a warning: a value the PC no longer offers, a key the form lost."""

    if form is None:
        return "This PC cannot check this form, so the recipe is shown as saved."
    from src.app.clip_recipe_library import check_against

    try:
        found = check_against(form, recipe.values, recipe.values)
    except Exception:  # noqa: BLE001 - a recipe the PC cannot check is marked, not hidden
        return "A value in this recipe is not valid on this PC."
    return " ".join(found.warnings)


def read_view(library: Any, forms: Mapping[str, Any] | None = None) -> ViewData:
    """Everything one list refresh needs, read in one go (a worker's job: it reads the store and builds the catalog)."""

    snapshot = library.snapshot()
    found = dict(forms) if forms is not None else library.forms()
    warnings = {
        recipe.recipe_id: text
        for recipe in snapshot.entries[: contract.LIST_MAX]
        if (text := warning_for(found.get(recipe.target), recipe))
    }
    return ViewData(snapshot, found, warnings, len(library.deleted()))


def _default_confirm_discard() -> bool:
    return messagebox.askyesno("Unsaved changes", "Discard the changes in the recipe editor?")


def _default_ask_name_clash(name: str) -> str | None:
    answer = messagebox.askyesnocancel(
        "Name already used",
        f"There is already a recipe called “{name}” for this form.\n\n"
        "Yes: update that one (its next revision).\nNo: choose another name.",
    )
    if answer is None:
        return None
    return "update" if answer else "rename"


class RecipesTabFrameV2(ttk.Frame):
    """The Recipes page. ``library_provider`` gives the app's ``ClipRecipeLibrary`` (or ``None`` without a store)."""

    NEW_PROMPT = "New recipe..."

    def __init__(
        self,
        master: tk.Misc,
        *,
        library_provider: Callable[[], Any],
        app_state: Any = None,
        runner: BackgroundWorkRunner | None = None,
        dispatch: Callable[[Callable[[], None]], None] | None = None,
        ask_name_clash: Callable[[str], str | None] = _default_ask_name_clash,
        confirm_discard: Callable[[], bool] = _default_confirm_discard,
        use_in_video: Callable[[str], None] | None = None,
        ask_export_path: Callable[[], str | None] | None = None,
        ask_import_path: Callable[[], str | None] | None = None,
        show_report: Callable[[str, str], None] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(master, style="Panel.TFrame", **kwargs)
        self._use_in_video = use_in_video
        self._ask_export_path = ask_export_path or (lambda: transfer_ui.ask_export_path(self))
        self._ask_import_path = ask_import_path or (lambda: transfer_ui.ask_import_path(self))
        self._show_report = show_report or (
            lambda title, text: transfer_ui.show_report(self, title, text)
        )
        self.app_state = app_state
        self._provider = library_provider
        self._runner = runner
        self._dispatch_fn = dispatch
        self._ask_name_clash = ask_name_clash
        self._confirm_discard = confirm_discard
        self._lib: Any = None
        self._closed = False
        self._loaded_once = False
        self._reading = False
        self._read_again = False
        self._writing = False
        self._data: ViewData | None = None
        self._entries: list[Any] = []
        self._by_id: dict[str, Any] = {}
        self._view = ListView(())
        self._open_groups: set[str] = set(OPEN_GROUPS)
        self._suppress_select = False
        self._selected_id = ""
        self._select_after = ""
        self._undo: Callable[[], None] | None = None
        self._dialogs: list[Any] = []
        # The editor's state.
        self._rec: Any = None
        self._target = ""
        self._specs: tuple[FieldSpec, ...] = ()
        self._baseline: dict[str, Any] = {}
        self._baseline_name = ""
        self._dropped: set[str] = set()
        self._loading = False
        self._gone = False
        self._banner_revision = 0
        self._banner_actions: dict[str, Callable[[], None]] = {}
        self._pending: dict[str, Any] | None = None
        self.widgets: dict[str, tk.Misc] = {}
        self._vars: dict[str, tk.StringVar] = {}
        self._notes: dict[str, ttk.Label] = {}
        self._narrow: bool | None = None

        self._build_left()
        self._build_right()
        self._place(False)
        self.bind("<Configure>", self._on_configure, add="+")
        self.bind("<Map>", self._on_map, add="+")
        self.bind("<Destroy>", self._on_destroy, add="+")
        self._refresh_buttons()

    # ------------------------------------------------------------------ build

    def _build_left(self) -> None:
        self.left = ttk.Frame(self, style="Panel.TFrame", padding=8)
        left = self.left
        left.columnconfigure(0, weight=1)
        left.rowconfigure(1, weight=1)
        bar = ttk.Frame(left, style="Panel.TFrame")
        bar.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        bar.columnconfigure(1, weight=1)
        # A readonly list, not a tk.Menu: Tk allows a bounded number of menus per interpreter and every window
        # of the app (and of the tests) would spend one.
        self.new_var = tk.StringVar(self, value=self.NEW_PROMPT)
        self.new_button = ttk.Combobox(
            bar,
            textvariable=self.new_var,
            state="readonly",
            width=14,
            values=[self.NEW_PROMPT, *TARGET_LABELS.values()],
        )
        self.new_button.grid(row=0, column=0, padx=(0, 6))
        self.new_button.bind("<<ComboboxSelected>>", self._on_new_chosen, add="+")
        self.find_var = tk.StringVar(self)
        self.find_entry = ttk.Entry(bar, textvariable=self.find_var)
        self.find_entry.grid(row=0, column=1, sticky="ew")
        self.find_var.trace_add("write", lambda *_a: self._render_list())
        self.filter_var = tk.StringVar(self, value=FILTER_ALL)
        self.filter_box = ttk.Combobox(
            bar,
            textvariable=self.filter_var,
            state="readonly",
            width=18,
            values=[FILTER_ALL, *(label for _id, label in GROUPS)],
        )
        self.filter_box.grid(row=0, column=2, padx=(6, 0))
        self.filter_box.bind("<<ComboboxSelected>>", lambda _e: self._render_list(), add="+")
        self.tree = ttk.Treeview(
            left, columns=("summary", "edited", "warn"), selectmode="browse", height=14
        )
        self.tree.heading("#0", text="Recipe")
        self.tree.heading("summary", text="Summary")
        self.tree.heading("edited", text="Last edited")
        self.tree.heading("warn", text="")
        self.tree.column("#0", width=200, stretch=True)
        self.tree.column("summary", width=120, stretch=False)
        self.tree.column("edited", width=110, stretch=False)
        self.tree.column("warn", width=24, stretch=False, anchor="center")
        self.tree.grid(row=1, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        scroll.grid(row=1, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.bind("<<TreeviewSelect>>", self._on_select, add="+")
        self.tree.bind("<<TreeviewOpen>>", lambda _e: self._group_toggled(True), add="+")
        self.tree.bind("<<TreeviewClose>>", lambda _e: self._group_toggled(False), add="+")
        self.tree.bind("<Delete>", lambda _e: self.delete_selected(), add="+")
        actions = ttk.Frame(left, style="Panel.TFrame")
        actions.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        self.up_button = ttk.Button(actions, text="Up", width=5, command=lambda: self.move(-1))
        self.down_button = ttk.Button(actions, text="Down", width=5, command=lambda: self.move(1))
        self.copy_button = ttk.Button(actions, text="Copy", command=self.copy_recipe)
        self.delete_button = ttk.Button(actions, text="Delete", command=self.delete_selected)
        for column, button in enumerate(
            (self.up_button, self.down_button, self.copy_button, self.delete_button)
        ):
            button.grid(row=0, column=column, padx=(0, 6))
        self.deleted_button = ttk.Button(left, text="Deleted...", command=self.show_deleted)
        self.deleted_button.grid(row=3, column=0, sticky="w", pady=(6, 0))
        files = ttk.Frame(left, style="Panel.TFrame")
        files.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        self.export_all_button = ttk.Button(
            files, text="Export all...", command=lambda: self.export_recipes()
        )
        self.export_one_button = ttk.Button(
            files, text="Export selected...", command=lambda: self.export_recipes(True)
        )
        self.import_button = ttk.Button(files, text="Import...", command=self.import_recipes)
        for column, button in enumerate(
            (self.export_all_button, self.export_one_button, self.import_button)
        ):
            button.grid(row=0, column=column, padx=(0, 6))
        status = ttk.Frame(left, style="Panel.TFrame")
        status.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        status.columnconfigure(0, weight=1)
        self.status_var = tk.StringVar(self, value="")
        self.status_label = ttk.Label(
            status, textvariable=self.status_var, wraplength=360, justify="left"
        )
        self.status_label.grid(row=0, column=0, sticky="w")
        self.undo_button = ttk.Button(status, text="Undo", command=self.undo)
        self.undo_button.grid(row=0, column=1, padx=(6, 0))
        self.undo_button.grid_remove()

    def _build_right(self) -> None:
        self.right = ttk.Frame(self, style="Panel.TFrame", padding=8)
        right = self.right
        right.columnconfigure(0, weight=1)
        right.rowconfigure(3, weight=1)
        head = ttk.Frame(right, style="Panel.TFrame")
        head.grid(row=0, column=0, sticky="ew")
        head.columnconfigure(1, weight=1)
        ttk.Label(head, text="Name").grid(row=0, column=0, padx=(0, 6))
        self.name_var = tk.StringVar(self)
        self.name_entry = ttk.Entry(head, textvariable=self.name_var)
        self.name_entry.grid(row=0, column=1, sticky="ew")
        self.name_var.trace_add("write", lambda *_a: self._on_edit())
        self.history_button = ttk.Button(head, text="History...", command=self.show_history)
        self.history_button.grid(row=0, column=2, padx=(6, 0))
        self.info_var = tk.StringVar(self, value="Choose a recipe, or make a new one.")
        ttk.Label(right, textvariable=self.info_var, wraplength=520, justify="left").grid(
            row=1, column=0, sticky="w", pady=(4, 0)
        )
        self.banner = ttk.Frame(right, style="Panel.TFrame", padding=6, relief="groove")
        self.banner_var = tk.StringVar(self)
        ttk.Label(self.banner, textvariable=self.banner_var, wraplength=500, justify="left").grid(
            row=0, column=0, sticky="w"
        )
        self.banner_buttons = ttk.Frame(self.banner, style="Panel.TFrame")
        self.banner_buttons.grid(row=1, column=0, sticky="w", pady=(4, 0))
        self.banner.grid(row=2, column=0, sticky="ew", pady=(6, 0))
        self.banner.grid_remove()
        self.page = ScrollableFrame(right, style="Panel.TFrame")
        self.page.grid(row=3, column=0, sticky="nsew", pady=(6, 0))
        self.fields_frame = ttk.Frame(self.page.inner, style="Panel.TFrame")
        self.fields_frame.grid(row=0, column=0, sticky="nsew")
        self.page.inner.columnconfigure(0, weight=1)
        self.fields_frame.columnconfigure(1, weight=1)
        self.unused_frame = ttk.Frame(self.page.inner, style="Panel.TFrame")
        self.unused_frame.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        buttons = ttk.Frame(right, style="Panel.TFrame")
        buttons.grid(row=4, column=0, sticky="ew", pady=(8, 0))
        self.save_button = ttk.Button(buttons, text="Save", command=self.save)
        self.check_button = ttk.Button(buttons, text="Check", command=self.check)
        self.revert_button = ttk.Button(buttons, text="Revert", command=self.revert)
        self.use_button = ttk.Button(buttons, text="Use in Video", command=self.use)
        for column, button in enumerate(
            (self.save_button, self.check_button, self.revert_button, self.use_button)
        ):
            button.grid(row=0, column=column, padx=(0, 6))
        self.message_var = tk.StringVar(self, value="")
        ttk.Label(right, textvariable=self.message_var, wraplength=520, justify="left").grid(
            row=5, column=0, sticky="w", pady=(6, 0)
        )

    def _place(self, narrow: bool) -> None:
        self._narrow = narrow
        self.left.grid_forget()
        self.right.grid_forget()
        if narrow:
            self.columnconfigure(0, weight=1)
            self.columnconfigure(1, weight=0)
            self.rowconfigure(0, weight=1)
            self.rowconfigure(1, weight=2)
            self.left.grid(row=0, column=0, sticky="nsew")
            self.right.grid(row=1, column=0, sticky="nsew")
        else:
            self.columnconfigure(0, weight=1, minsize=380)
            self.columnconfigure(1, weight=2)
            self.rowconfigure(0, weight=1)
            self.rowconfigure(1, weight=0)
            self.left.grid(row=0, column=0, sticky="nsew")
            self.right.grid(row=0, column=1, sticky="nsew")

    def _on_configure(self, event: Any) -> None:
        if event.widget is self:
            narrow = event.width < NARROW_WIDTH
            if narrow != self._narrow:
                self._place(narrow)

    # ------------------------------------------------------------------ plumbing

    def _library(self) -> Any:
        if self._lib is None:
            try:
                self._lib = self._provider()
            except Exception:  # noqa: BLE001 - a store that cannot be opened is "not available"
                logger.debug("recipe library unavailable", exc_info=True)
                self._lib = None
            if self._lib is not None:
                self._lib.add_listener(self._on_library_change)
        return self._lib

    def _dispatch(self, fn: Callable[[], None]) -> None:
        if self._dispatch_fn is not None:
            self._dispatch_fn(fn)
        else:
            tk_dispatcher_for(self).invoke(fn)

    def _deliver(self, finish: Callable[[], None]) -> None:
        if self._closed:
            return
        try:
            if self.winfo_exists():
                finish()
        except tk.TclError:
            pass

    def _work_runner(self) -> BackgroundWorkRunner:
        if self._runner is None:
            self._runner = BackgroundWorkRunner(
                spawn=lambda name, target: get_thread_registry().spawn(
                    target=target,
                    name=name,
                    daemon=False,
                    purpose="Read or write clip recipes without blocking Tk",
                ),
                dispatch=lambda fn: self._dispatch(lambda: self._deliver(fn)),
            )
        return self._runner

    def _call(self, name: str, work: Callable[[], Any], done: Callable[[Outcome], None]) -> None:
        """Run a library call off the Tk thread; ``done`` gets what it returned or the refusal it raised."""

        def job() -> WorkOutcome:
            try:
                return WorkOutcome(value=Outcome(True, work()))
            except Exception as error:  # noqa: BLE001 - every refusal is shown, none escapes the worker
                return WorkOutcome(value=Outcome(False, error))

        def finish(outcome: WorkOutcome) -> None:
            done(outcome.value if outcome.value is not None else Outcome(False, outcome.error))

        self._work_runner().start(name, job, finish)

    def _start(self, name: str, work: Callable[[], Any], done: Callable[[bool, Any], None]) -> None:
        self._call(name, work, lambda result: done(result.ok, result.value))

    def _on_library_change(self) -> None:
        """Any write of the profile directory, by any writer, on the writer's thread: hop to Tk and reread."""

        try:
            self._dispatch(self._changed_elsewhere)
        except Exception:  # noqa: BLE001 - the window is gone; there is nothing to refresh
            logger.debug("recipes tab could not be told of a change", exc_info=True)

    def _changed_elsewhere(self) -> None:
        if self._closed:
            return
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        if self._loaded_once:
            self.reload()

    def _on_map(self, event: Any) -> None:
        """The recipes are read when the page is shown (the forms again too), not polled."""

        if event.widget is self:
            self.reload(refresh_forms=True)

    def _on_destroy(self, event: Any) -> None:
        if event.widget is self:
            self._closed = True
            if self._lib is not None:
                try:
                    self._lib.remove_listener(self._on_library_change)
                except Exception:  # noqa: BLE001 - closing: a listener already gone is fine
                    logger.debug("recipes tab listener was already removed", exc_info=True)

    def on_content_visibility_mode_changed(self, mode: str | None = None) -> None:
        if self._closed:
            return
        self._render_list()
        if self._rec is not None and self._hidden(self._rec):
            self._clear_editor("Hidden in SFW mode.")

    def _visible_check(self) -> Callable[[Any], bool]:
        mode = str(getattr(self.app_state, "content_visibility_mode", "nsfw") or "nsfw")
        resolver = ContentVisibilityResolver(mode)
        return lambda recipe: bool(
            resolver.is_visible({"name": recipe.name, "prompt": contract.words_of(recipe.values)})
        )

    def _hidden(self, recipe: Any) -> bool:
        return not self._visible_check()(recipe)

    # ------------------------------------------------------------------ reading

    def reload(self, refresh_forms: bool = False) -> None:
        """Reread the library on a worker; newest wins, one read at a time."""

        library = self._library()
        if library is None:
            self.status_var.set("Recipes are not available: this app has no profile store.")
            return
        if self._reading:
            self._read_again = True
            return
        self._reading = True
        cached = None if refresh_forms or self._data is None else self._data.forms
        self._call("RecipesRead", lambda: read_view(library, cached), self._read_done)

    def _read_done(self, result: Outcome) -> None:
        self._reading = False
        if self._read_again:
            self._read_again = False
            self.reload()
            return
        if not result.ok:
            self.status_var.set(f"Could not read the recipes: {result.value}")
            return
        self._loaded_once = True
        self._data = result.value
        snapshot = result.value.snapshot
        self._entries = list(snapshot.entries)
        self._by_id = {recipe.recipe_id: recipe for recipe in self._entries}
        self.deleted_button.configure(text=f"Deleted ({result.value.deleted})...")
        self._render_list()
        if snapshot.notes:
            self.status_var.set("Skipped unreadable files: " + "; ".join(snapshot.notes[:3]))
        elif self._view.hidden_by_limit:
            self.status_var.set(
                f"Showing the first {contract.LIST_MAX} recipes; {self._view.hidden_by_limit} more are not listed."
            )
        wanted, self._select_after = self._select_after, ""
        if wanted and wanted in self._by_id:
            if self._rec is not None and self._rec.recipe_id == wanted:
                self._selected_id = wanted
                self._restore_selection()
            else:
                self.select_recipe(wanted)
        self._sync_editor()
        self._refresh_buttons()

    def order_revision(self) -> int:
        return int(self._data.snapshot.order_revision) if self._data is not None else 0

    # ------------------------------------------------------------------ the list

    def _render_list(self) -> None:
        if self._data is None:
            return
        query = self.find_var.get()
        form_filter = self.filter_var.get()
        label_to_id = {label: group_id for group_id, label in GROUPS}
        filtering = bool(query.strip()) or form_filter != FILTER_ALL
        view = contract.build_list(
            self._entries,
            query=query,
            form_filter=label_to_id.get(form_filter, FILTER_ALL),
            warnings=self._data.warnings,
            is_visible=self._visible_check(),
            # A Find or form filter opens every group that has a match; otherwise the person's own open groups.
            open_groups={group_id for group_id, _label in GROUPS}
            if filtering
            else self._open_groups,
        )
        self._view = view
        keep = self._selected_id
        self._suppress_select = True
        try:
            self.tree.delete(*self.tree.get_children())
            for group in view.groups:
                group_iid = f"g:{group.group_id}"
                self.tree.insert("", "end", iid=group_iid, text=group.title, open=group.open)
                for row in group.rows:
                    self.tree.insert(
                        group_iid,
                        "end",
                        iid=f"r:{row.recipe_id}",
                        text=row.name,
                        values=(row.summary, row.edited, "!" if row.warning else ""),
                    )
            if keep and self.tree.exists(f"r:{keep}"):
                self.tree.selection_set(f"r:{keep}")
                self.tree.see(f"r:{keep}")
        finally:
            self._suppress_select = False

    def list_ids(self) -> tuple[str, ...]:
        """The recipe ids the list shows, top to bottom."""

        return self._view.ids()

    def row_warning(self, recipe_id: str) -> str:
        return self._data.warnings.get(recipe_id, "") if self._data is not None else ""

    def _group_toggled(self, opened: bool) -> None:
        iid = self.tree.focus()
        if iid.startswith("g:"):
            (self._open_groups.add if opened else self._open_groups.discard)(iid[2:])

    def _on_select(self, _event: Any = None) -> None:
        if self._suppress_select:
            return
        chosen = self.tree.selection()
        if not chosen or not chosen[0].startswith("r:"):
            self._selected_id = ""
            self._refresh_buttons()
            return
        recipe_id = chosen[0][2:]
        if recipe_id == self._selected_id:
            return
        self.open_recipe(recipe_id)

    def select_recipe(self, recipe_id: str) -> bool:
        """Select a row and open it in the editor (the hook for "Manage recipes..."); ``False`` when not listed."""

        if not self.tree.exists(f"r:{recipe_id}"):
            return False
        self._suppress_select = True
        try:
            self.tree.selection_set(f"r:{recipe_id}")
            self.tree.see(f"r:{recipe_id}")
        finally:
            self._suppress_select = False
        return self.open_recipe(recipe_id)

    def show_recipe(self, recipe_id: str) -> bool:
        """Manage recipes...: open ``recipe_id`` (a recipe saved a moment ago is read first); ``False`` when it is not
        listed yet and has been asked for."""

        if recipe_id and self.select_recipe(recipe_id):
            return True
        if recipe_id:
            self._select_after = recipe_id
        self.reload()
        return False

    def use(self) -> None:
        """Use in Video: the Video Workflow tab, filled from the saved revision of the open recipe (never queued)."""

        recipe_id = self._selected_id
        if self._use_in_video is None or recipe_id not in self._by_id:
            return
        note = (
            "Unsaved edits here are not used; Save first to use them." if self._is_dirty() else ""
        )
        self.message_var.set(note)
        self._use_in_video(recipe_id)

    def open_recipe(self, recipe_id: str) -> bool:
        recipe = self._by_id.get(recipe_id)
        if recipe is None:
            return False
        if self._is_dirty() and recipe_id != getattr(self._rec, "recipe_id", None):
            if not self._confirm_discard():
                self._restore_selection()
                return False
        self._selected_id = recipe_id
        if self._hidden(recipe):
            self._clear_editor("Hidden in SFW mode.")
            self._selected_id = recipe_id
            self._restore_selection()
        else:
            self._load_editor(recipe)
        self._refresh_buttons()
        return True

    def _restore_selection(self) -> None:
        self._suppress_select = True
        try:
            keep = f"r:{self._selected_id}"
            if self._selected_id and self.tree.exists(keep):
                self.tree.selection_set(keep)
            else:
                self.tree.selection_remove(*self.tree.selection())
        finally:
            self._suppress_select = False

    # ------------------------------------------------------------------ the editor

    def _on_new_chosen(self, _event: Any = None) -> None:
        label = self.new_var.get()
        self.new_var.set(self.NEW_PROMPT)
        for target, name in TARGET_LABELS.items():
            if name == label:
                self.new_recipe(target)
                return

    def new_recipe(self, target: str) -> bool:
        """An empty editor for a clip form."""

        if self._is_dirty() and not self._confirm_discard():
            return False
        self._selected_id = ""
        self._restore_selection()
        self._rec = None
        self._target = target
        self._baseline = {}
        self._baseline_name = ""
        self._dropped = set()
        self._gone = False
        self._build_fields(target)
        self._fill({}, "")
        self.info_var.set(f"New recipe for {TARGET_LABELS.get(target, target)}.")
        self._hide_banner()
        self.message_var.set("")
        self._refresh_buttons()
        return True

    def _forms(self) -> Mapping[str, Any]:
        return self._data.forms if self._data is not None else {}

    def _load_editor(self, recipe: Any, note: str = "") -> None:
        self._rec = recipe
        self._target = recipe.target
        self._baseline = dict(recipe.values)
        self._baseline_name = recipe.name
        self._dropped = set()
        self._gone = False
        self._pending = None
        self._build_fields(recipe.target)
        self._fill(recipe.values, recipe.name)
        surface = str(recipe.provenance.get("surface") or "")
        self.info_var.set(
            f"{TARGET_LABELS.get(recipe.target, recipe.target)} - revision {recipe.revision} - "
            f"edited on the {contract.edited_text(recipe.created_at, surface)}"
        )
        self._hide_banner()
        warning = self.row_warning(recipe.recipe_id)
        self.message_var.set(
            (note + " " if note else "") + (f"Warning: {warning}" if warning else "")
        )
        self._show_field_errors(contract.EditorValues({}, {}))
        self._refresh_buttons()

    def _clear_editor(self, text: str = "Choose a recipe, or make a new one.") -> None:
        self._rec = None
        self._target = ""
        self._specs = ()
        self._baseline = {}
        self._baseline_name = ""
        self._dropped = set()
        self._selected_id = ""
        self._build_fields("")
        self._loading = True
        self.name_var.set("")
        self._loading = False
        self.info_var.set(text)
        self._hide_banner()
        self.message_var.set("")
        self._restore_selection()
        self._refresh_buttons()

    def _build_fields(self, target: str) -> None:
        for child in self.fields_frame.winfo_children():
            child.destroy()
        self.widgets.clear()
        self._vars.clear()
        self._notes.clear()
        form = self._forms().get(target)
        self._specs = contract.field_specs(form) if form else ()
        if not target:
            return
        if not self._specs:
            ttk.Label(
                self.fields_frame,
                text="This PC cannot check this form right now, so it cannot be edited here.",
                wraplength=480,
            ).grid(row=0, column=0, columnspan=2, sticky="w")
            return
        frame = self.fields_frame
        row = 0
        plain = [s for s in self._specs if not s.helper and s.group != "advanced"]
        more = [s for s in self._specs if not s.helper and s.group == "advanced"]
        helpers = [s for s in self._specs if s.helper]
        for spec in plain:
            row = self._field_row(frame, row, spec)
        for spec in more:
            row = self._field_row(frame, row, spec)
        if helpers:
            self.helper_open = tk.BooleanVar(self, value=False)
            toggle = ttk.Checkbutton(
                frame,
                text="Advanced: helper LoRAs",
                variable=self.helper_open,
                command=self._toggle_helpers,
            )
            toggle.grid(row=row, column=0, columnspan=2, sticky="w", pady=(10, 0))
            self.helper_frame = ttk.Frame(frame, style="Panel.TFrame")
            self.helper_frame.grid(row=row + 1, column=0, columnspan=2, sticky="ew")
            self.helper_frame.columnconfigure(1, weight=1)
            self._helper_rows(helpers)
            self.helper_frame.grid_remove()
        self._build_unused()

    def _toggle_helpers(self) -> None:
        if self.helper_open.get():
            self.helper_frame.grid()
        else:
            self.helper_frame.grid_remove()

    def _make_widget(self, parent: tk.Misc, spec: FieldSpec) -> Any:
        kind = spec.widget
        if kind == "text":
            box = tk.Text(parent, height=3, width=48, wrap="word", undo=True)

            def on_modified(_event: Any, b: tk.Text = box, k: str = spec.key) -> None:
                self._text_modified(b, k)

            box.bind("<<Modified>>", on_modified)
            self.widgets[spec.key] = box
            return box
        var = tk.StringVar(self)
        self._vars[spec.key] = var
        if kind == "choice":
            widget: tk.Misc = ttk.Combobox(parent, textvariable=var, state="readonly", width=34)
        elif kind == "entry":
            widget = ttk.Entry(parent, textvariable=var, width=16)
        else:
            widget = ttk.Label(parent, text="(shown as saved; not editable here)")
        var.trace_add("write", lambda *_a: self._on_edit())
        self.widgets[spec.key] = widget
        return widget

    def _field_row(self, parent: tk.Misc, row: int, spec: FieldSpec) -> int:
        label = spec.label + (f" ({spec.unit})" if spec.unit else "")
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="nw", padx=(0, 8), pady=(6, 0))
        widget = self._make_widget(parent, spec)
        widget.grid(row=row, column=1, sticky="ew" if spec.widget == "text" else "w", pady=(6, 0))
        note = ttk.Label(
            parent, text=spec.help, wraplength=460, justify="left", foreground="gray40"
        )
        note.grid(row=row + 1, column=1, sticky="w")
        self._notes[spec.key] = note
        return row + 2

    def _helper_rows(self, helpers: list[FieldSpec]) -> None:
        slots: dict[int, dict[str, FieldSpec]] = {}
        for spec in helpers:
            number, half = spec.helper or (0, "")
            slots.setdefault(number, {})[half] = spec
        for row, (number, parts) in enumerate(sorted(slots.items())):
            line = ttk.Frame(self.helper_frame, style="Panel.TFrame")
            line.grid(row=row, column=0, columnspan=2, sticky="w", pady=(4, 0))
            ttk.Label(line, text=f"Helper {number}").grid(row=0, column=0, padx=(0, 8))
            column = 1
            for half in ("", "high", "low"):
                found = parts.get(half)
                if found is None:
                    continue
                spec = found
                if half:
                    ttk.Label(line, text=half).grid(row=0, column=column, padx=(8, 4))
                    column += 1
                self._make_widget(line, spec).grid(row=0, column=column)
                column += 1

    def _text_modified(self, box: tk.Text, key: str) -> None:
        if not box.edit_modified():
            return
        box.edit_modified(False)
        lines = int(box.index("end-1c").split(".")[0])
        box.configure(height=max(3, min(10, lines + 1)))
        self._on_edit()

    def _get(self, key: str) -> str:
        widget = self.widgets.get(key)
        if isinstance(widget, tk.Text):
            return widget.get("1.0", "end-1c")
        var = self._vars.get(key)
        return var.get() if var is not None else ""

    def _set(self, key: str, text: str) -> None:
        widget = self.widgets.get(key)
        if isinstance(widget, tk.Text):
            widget.delete("1.0", "end")
            widget.insert("1.0", text)
            widget.edit_modified(False)
        elif key in self._vars:
            self._vars[key].set(text)

    def field_text(self, key: str) -> str:
        """What the editor shows in a field (for tests and the Check line)."""

        return self._get(key)

    def set_field(self, key: str, text: str) -> None:
        """Set a field as typing would."""

        self._set(key, text)
        self._on_edit()

    def _fill(self, values: Mapping[str, Any], name: str) -> None:
        self._loading = True
        try:
            self.name_var.set(name)
            for spec in self._specs:
                current = values.get(spec.key, UNSET)
                widget = self.widgets.get(spec.key)
                if isinstance(widget, ttk.Combobox):
                    widget.configure(
                        values=[text for text, _v in contract.choice_options(spec, current)]
                    )
                self._set(spec.key, contract.shown_text(spec, current))
            self._build_unused()
        finally:
            self._loading = False

    def _build_unused(self) -> None:
        for child in self.unused_frame.winfo_children():
            child.destroy()
        if not self._baseline:
            return
        gone = [
            key
            for key in contract.unused_keys(self._specs, self._baseline)
            if key not in self._dropped
        ]
        if not gone:
            return
        ttk.Label(self.unused_frame, text="No longer used by this form").grid(
            row=0, column=0, columnspan=2, sticky="w"
        )
        for row, key in enumerate(gone, start=1):
            ttk.Label(self.unused_frame, text=f"{key} = {self._baseline[key]}").grid(
                row=row, column=0, sticky="w"
            )
            ttk.Button(
                self.unused_frame, text="Remove", command=partial(self.remove_unused, key)
            ).grid(row=row, column=1, padx=(8, 0))

    def remove_unused(self, key: str) -> None:
        """Drop a key the form no longer has; the next save leaves it out."""

        self._dropped.add(key)
        self._build_unused()
        self._on_edit()

    def unused_listed(self) -> tuple[str, ...]:
        """The keys shown under *No longer used* (not yet removed)."""

        return tuple(
            key
            for key in contract.unused_keys(self._specs, self._baseline)
            if key not in self._dropped
        )

    def _values(self) -> contract.EditorValues:
        texts = {spec.key: self._get(spec.key) for spec in self._specs}
        return contract.values_from_texts(self._specs, texts, self._baseline, dropped=self._dropped)

    def _show_field_errors(self, parsed: contract.EditorValues) -> None:
        for key, note in self._notes.items():
            spec = next((s for s in self._specs if s.key == key), None)
            error = parsed.errors.get(key, "")
            note.configure(
                text=error or (spec.help if spec else ""),
                foreground="#b3261e" if error else "gray40",
            )

    def _is_dirty(self) -> bool:
        if not self._target or not self._specs:
            return False
        name = " ".join(self.name_var.get().split())
        if name != self._baseline_name or self._dropped:
            return True
        parsed = self._values()
        return bool(parsed.errors) or parsed.values != self._baseline

    def is_dirty(self) -> bool:
        return self._is_dirty()

    def _on_edit(self) -> None:
        if self._loading or self._closed:
            return
        self._refresh_buttons()

    def _refresh_buttons(self) -> None:
        editing = bool(self._target and self._specs)
        dirty = editing and self._is_dirty()
        has_rec = self._rec is not None

        def state(on: bool) -> str:
            return "normal" if on and not self._writing else "disabled"

        self.save_button.configure(state=state(editing and (dirty or not has_rec)))
        self.check_button.configure(state=state(editing))
        self.revert_button.configure(state=state(dirty))
        shown = bool(
            self._selected_id in self._by_id and not self._hidden(self._by_id[self._selected_id])
        )
        self.use_button.configure(state=state(shown and self._use_in_video is not None))
        self.history_button.configure(state=state(has_rec))
        picked = bool(self._selected_id and self._selected_id in self._by_id)
        self.copy_button.configure(state=state(picked))
        self.delete_button.configure(state=state(picked))
        self.export_all_button.configure(state=state(True))
        self.export_one_button.configure(state=state(picked))
        self.import_button.configure(state=state(True))
        movable = self._movable_ids()
        self.up_button.configure(state=state(bool(movable) and movable[0] != self._selected_id))
        self.down_button.configure(state=state(bool(movable) and movable[-1] != self._selected_id))

    def _movable_ids(self) -> list[str]:
        """The recipe ids of the selected recipe's group as listed (empty when nothing is selected)."""

        for group in self._view.groups:
            ids = [row.recipe_id for row in group.rows]
            if self._selected_id in ids:
                return ids
        return []

    # ------------------------------------------------------------------ banner

    def _show_banner(self, text: str, actions: list[tuple[str, Callable[[], None]]]) -> None:
        self.banner_var.set(text)
        for child in self.banner_buttons.winfo_children():
            child.destroy()
        self._banner_actions = dict(actions)
        for column, (key, _handler) in enumerate(actions):
            ttk.Button(
                self.banner_buttons,
                text=contract.CONFLICT_LABELS.get(key, key),
                command=partial(self.banner_action, key),
            ).grid(row=0, column=column, padx=(0, 6))
        self.banner.grid()

    def _hide_banner(self) -> None:
        self._banner_actions = {}
        self.banner.grid_remove()

    def banner_keys(self) -> tuple[str, ...]:
        """The choices the banner offers now (empty when it is hidden)."""

        return tuple(self._banner_actions)

    def banner_text(self) -> str:
        return self.banner_var.get() if self._banner_actions else ""

    def banner_action(self, key: str) -> None:
        handler = self._banner_actions.get(key)
        if handler is not None:
            handler()

    def _sync_editor(self) -> None:
        """After a reread: a recipe changed or deleted elsewhere while it is open (design 6.3)."""

        rec = self._rec
        if rec is None or self._writing:
            return
        latest = self._by_id.get(rec.recipe_id)
        if latest is None:
            if not self._gone:
                self._gone = True
                self._show_gone()
            return
        if latest.revision <= rec.revision:
            return
        if not self._is_dirty():
            surface = str(latest.provenance.get("surface") or "")
            self._load_editor(latest, contract.updated_note(surface, latest.created_at))
            return
        if self._banner_revision == latest.revision:
            return
        self._banner_revision = latest.revision
        changed = contract.changed_keys(latest.values, self._baseline)
        surface = str(latest.provenance.get("surface") or "")
        self._show_banner(
            f"Changed on {contract.surface_word(surface)}"
            + (f": {contract.labels_for(self._specs, changed)}." if changed else ".")
            + " You have unsaved edits here.",
            [
                ("load_theirs", partial(self._load_editor, latest)),
                ("keep_editing", self._hide_banner),
            ],
        )

    def _show_gone(self) -> None:
        self._show_banner(
            "This recipe was deleted elsewhere. Your edits are still here.",
            [("save_as_new", self._save_as_new), ("close", lambda: self._clear_editor())],
        )

    # ------------------------------------------------------------------ save and check

    def _problems(self) -> tuple[contract.EditorValues, str] | None:
        """The parsed editor and its name, or ``None`` after saying what is wrong."""

        parsed = self._values()
        self._show_field_errors(parsed)
        if parsed.errors:
            self.message_var.set("Fix the marked fields first.")
            return None
        name = " ".join(self.name_var.get().split())
        if not name:
            self.message_var.set("Give the recipe a name.")
            return None
        if len(name) > 60 or "/" in name or "\\" in name:
            self.message_var.set("A name is 1 to 60 characters, without / or \\.")
            return None
        return parsed, name

    def save(self) -> None:
        """Write the next revision (or a new recipe), under the library's expected-revision check."""

        if not self._target or not self._specs or self._writing:
            return
        checked = self._problems()
        if checked is None:
            return
        parsed, name = checked
        rec = self._rec
        recipe_id = rec.recipe_id if rec is not None else None
        revision = rec.revision if rec is not None else None
        previous = dict(rec.values) if rec is not None else None
        clash = next(
            (
                other
                for other in self._entries
                if other.target == self._target
                and other.recipe_id != recipe_id
                and contract.same_name(other.name, name)
            ),
            None,
        )
        if clash is not None:
            if self._ask_name_clash(name) != "update":
                self.name_entry.focus_set()
                return
            recipe_id, revision, previous = clash.recipe_id, clash.revision, dict(clash.values)
        self._pending = {
            "name": name,
            "target": self._target,
            "values": dict(parsed.values),
            "dropped": set(self._dropped),
        }
        self._write(recipe_id, revision, previous)

    def _write(
        self, recipe_id: str | None, revision: int | None, previous: Mapping[str, Any] | None
    ) -> None:
        library = self._library()
        pending = self._pending
        if library is None or pending is None:
            return
        form = self._forms().get(pending["target"]) or {}
        version = int(form.get("settings_version") or 1)

        def work() -> tuple[Any, Any]:
            result = library.check(
                pending["target"], pending["values"], previous, drop_unused=pending["dropped"]
            )
            saved = library.save(
                pending["name"],
                pending["target"],
                result.values,
                expected_revision=revision,
                recipe_id=recipe_id,
                surface="desktop",
                settings_version=version,
            )
            return saved, result

        self._writing = True
        self._refresh_buttons()
        self._call("RecipesSave", work, self._saved)

    def _saved(self, result: Outcome) -> None:
        self._writing = False
        if not result.ok:
            self._write_failed(result.value)
            return
        saved, checked = result.value
        self._pending = None
        notes = [f"Saved as revision {saved.revision}."]
        if checked.clamped:
            notes.append(
                "Moved to a bound or cut: "
                + contract.labels_for(self._specs, sorted(checked.clamped))
                + "."
            )
        notes.extend(checked.warnings)
        self._by_id[saved.recipe_id] = saved
        self._selected_id = saved.recipe_id
        self._load_editor(saved, " ".join(notes))
        self.status_var.set(f"Saved “{saved.name}”.")
        self._select_after = saved.recipe_id
        self.reload()

    def _write_failed(self, error: Any) -> None:
        from src.app.clip_recipe_library import RecipeChanged, RecipeGone, RecipeInvalid

        self._refresh_buttons()
        if isinstance(error, RecipeChanged):
            self._conflict_changed()
        elif isinstance(error, RecipeGone):
            self._gone = True
            self._show_gone()
        elif isinstance(error, RecipeInvalid):
            code = getattr(error, "code", "")
            self.message_var.set(
                "Not saved. "
                + _CODE_TEXT.get(code, str(error) or code or "The values cannot be saved.")
            )
        else:
            self.message_var.set(f"Not saved: {error}")

    def _conflict_changed(self) -> None:
        library = self._library()
        rec = self._rec
        if library is None or rec is None:
            self.message_var.set("Not saved: the recipe changed elsewhere.")
            return

        def work() -> Any:
            return library.load(rec.recipe_id)

        def done(result: Outcome) -> None:
            latest = result.value if result.ok else None
            if latest is None:
                self._gone = True
                self._show_gone()
                return
            surface = str(latest.provenance.get("surface") or "")
            self._show_banner(
                f"This recipe changed on {contract.surface_word(surface)} since you opened it "
                f"(now revision {latest.revision}). Nothing was saved.",
                [
                    ("load_theirs", partial(self._load_editor, latest)),
                    ("save_mine_newest", partial(self._save_mine_newest, latest)),
                    ("save_mine_copy", self._save_mine_copy),
                ],
            )

        self._call("RecipesConflict", work, done)

    def _save_mine_newest(self, latest: Any) -> None:
        self._hide_banner()
        self._write(latest.recipe_id, latest.revision, dict(latest.values))

    def _save_mine_copy(self) -> None:
        pending = self._pending
        if pending is None:
            return
        self._hide_banner()
        taken = [r.name for r in self._entries if r.target == pending["target"]]
        pending["name"] = contract.copy_name(pending["name"], taken)
        self._write(None, None, None)

    def _save_as_new(self) -> None:
        checked = self._problems()
        if checked is None:
            return
        parsed, name = checked
        self._hide_banner()
        taken = [r.name for r in self._entries if r.target == self._target]
        if any(contract.same_name(item, name) for item in taken):
            name = contract.copy_name(name, taken)
        self._pending = {
            "name": name,
            "target": self._target,
            "values": dict(parsed.values),
            "dropped": set(self._dropped),
        }
        self._rec = None
        self._write(None, None, None)

    def check(self) -> None:
        """The PC's own validation, with nothing written: what would be saved and what would be moved or kept."""

        library = self._library()
        if library is None or not self._target or not self._specs:
            return
        checked = self._problems()
        if checked is None:
            return
        parsed, _name = checked
        target, dropped = self._target, set(self._dropped)
        previous = dict(self._rec.values) if self._rec is not None else None

        def work() -> Any:
            return library.check(target, parsed.values, previous, drop_unused=dropped)

        def done(result: Outcome) -> None:
            if not result.ok:
                code = getattr(result.value, "code", "")
                self.message_var.set("Check: " + _CODE_TEXT.get(code, str(result.value)))
                return
            found = result.value
            lines = [f"Check: {len(found.values)} setting(s) would be saved."]
            if found.clamped:
                lines.append(
                    "Moved to a bound or cut: "
                    + contract.labels_for(self._specs, sorted(found.clamped))
                    + "."
                )
            if found.carried:
                lines.append("No longer used, kept as saved: " + ", ".join(found.carried) + ".")
            if found.unavailable:
                lines.append(
                    "Not available on this PC, kept as saved: "
                    + contract.labels_for(self._specs, found.unavailable)
                    + "."
                )
            self.message_var.set("\n".join(lines))

        self._call("RecipesCheck", work, done)

    def revert(self) -> None:
        """Back to the revision on screen (or empty, for a new recipe)."""

        if self._rec is not None:
            self._load_editor(self._rec)
        elif self._target:
            self.new_recipe(self._target)

    # ------------------------------------------------------------------ copy, delete, restore, order

    def copy_recipe(self) -> None:
        """A new recipe from the revision on screen, named "... copy"."""

        library = self._library()
        recipe = self._by_id.get(self._selected_id)
        if library is None or recipe is None or self._writing:
            return
        taken = [r.name for r in self._entries if r.target == recipe.target]
        name = contract.copy_name(recipe.name, taken)

        def work() -> Any:
            return library.save(
                name,
                recipe.target,
                dict(recipe.values),
                surface="desktop",
                settings_version=recipe.settings_version,
                provenance={"copy_of": recipe.recipe_id},
            )

        def done(result: Outcome) -> None:
            if not result.ok:
                self.status_var.set(f"Could not copy: {result.value}")
                return
            made = result.value
            self._by_id[made.recipe_id] = made
            self.status_var.set(f"Copied to “{made.name}”.")
            self._select_after = made.recipe_id
            self.reload()

        self._call("RecipesCopy", work, done)

    # ------------------------------------------------------------------ files (RC-5)

    def export_recipes(self, selected_only: bool = False) -> None:
        """Write every clip recipe (or the selected one) to one ``stablenew.clip_recipes.v1`` file.

        In SFW mode a recipe the resolver hides is left out of the file, and the status says how many.
        """

        from src.app.clip_recipe_transfer import export_file

        library = self._library()
        if library is None or self._writing:
            return
        shown = self._visible_check()
        chosen = self._by_id.get(self._selected_id)
        if selected_only and chosen is None:
            return
        pool = [chosen] if selected_only and chosen is not None else list(self._entries)
        ids = [recipe.recipe_id for recipe in pool if shown(recipe)]
        hidden = len(pool) - len(ids)
        if not ids and hidden:
            self.status_var.set("Nothing to export: every recipe is hidden in SFW mode.")
            return
        path = self._ask_export_path()
        if not path:
            return
        wanted = None if not selected_only and hidden == 0 else ids

        def done(result: Outcome) -> None:
            if not result.ok:
                self.status_var.set(f"Could not export: {result.value}")
                return
            note = f" {hidden} hidden in SFW mode left out." if hidden else ""
            made = result.value
            self.status_var.set(f"Exported {made.count} recipe(s) to {made.path}.{note}")

        self._call("RecipesExport", lambda: export_file(library, path, wanted), done)

    def import_recipes(self) -> None:
        """Add the recipes of a recipe file as new ones; nothing is overwritten and every entry is reported."""

        from src.app.clip_recipe_transfer import import_file

        library = self._library()
        if library is None or self._writing:
            return
        path = self._ask_import_path()
        if not path:
            return
        self._writing = True
        self._refresh_buttons()
        self.status_var.set("Importing recipes...")

        def done(result: Outcome) -> None:
            self._writing = False
            self._refresh_buttons()
            if not result.ok:
                self.status_var.set(f"Could not import: {result.value}")
                self._show_report("Import recipes", f"Nothing was imported.\n{result.value}")
                return
            report = result.value
            self.status_var.set(f"Import done: {report.summary()}")
            if report.text().count("\n"):
                self._show_report("Import recipes", report.text())
            self.reload()

        self._call("RecipesImport", lambda: import_file(library, path), done)

    def delete_selected(self) -> None:
        """Move the selected recipe to the archive, with Undo in place; no question box."""

        library = self._library()
        recipe = self._by_id.get(self._selected_id)
        if library is None or recipe is None or self._writing:
            return
        is_open = self._rec is not None and self._rec.recipe_id == recipe.recipe_id
        if is_open and self._is_dirty() and not self._confirm_discard():
            return

        def work() -> Any:
            return library.delete(
                recipe.recipe_id, expected_revision=recipe.revision, surface="desktop"
            )

        def done(result: Outcome) -> None:
            from src.app.clip_recipe_library import RecipeChanged, RecipeGone

            if not result.ok:
                if isinstance(result.value, RecipeChanged):
                    self.status_var.set(
                        "That recipe changed meanwhile. The list was refreshed; delete it again if you still want to."
                    )
                elif isinstance(result.value, RecipeGone):
                    self.status_var.set("That recipe was already deleted.")
                else:
                    self.status_var.set(f"Could not delete: {result.value}")
                self.reload()
                return
            entry = result.value
            if is_open:
                self._clear_editor()
            self._selected_id = ""
            self.status_var.set(f"Deleted “{recipe.name}”.")
            self._set_undo(lambda: self._restore(entry, undo=True))
            self.reload()

        self._call("RecipesDelete", work, done)

    def _set_undo(self, handler: Callable[[], None] | None) -> None:
        self._undo = handler
        if handler is None:
            self.undo_button.grid_remove()
        else:
            self.undo_button.grid()

    def undo(self) -> None:
        handler, self._undo = self._undo, None
        self._set_undo(None)
        if handler is not None:
            handler()

    def has_undo(self) -> bool:
        return self._undo is not None

    def _restore(self, entry: Any, undo: bool = False) -> None:
        library = self._library()
        if library is None:
            return

        def done(result: Outcome) -> None:
            if not result.ok:
                self.status_var.set(f"Could not restore: {result.value}")
                return
            made = result.value
            self.status_var.set(f"Restored “{made.name}”.")
            self._select_after = made.recipe_id
            self.reload()
            for dialog in self._dialogs:
                if isinstance(dialog, DeletedDialog) and dialog.alive():
                    dialog.reload()

        self._call("RecipesRestore", lambda: library.restore(entry.entry_id), done)

    def move(self, delta: int) -> None:
        """Move the selected recipe one place within its group (saved at once, with Undo)."""

        library = self._library()
        ids = self._movable_ids()
        wanted = contract.move_in_group(ids, self._selected_id, delta)
        if library is None or wanted is None or self._writing:
            return
        revision = self.order_revision()

        def work() -> Any:
            return library.reorder_slots(wanted, revision, surface="desktop")

        def done(result: Outcome) -> None:
            from src.app.clip_recipe_library import RecipeChanged

            if not result.ok:
                if isinstance(result.value, RecipeChanged):
                    self.status_var.set(
                        "The order changed on the phone. The list was reloaded; the move was not applied."
                    )
                else:
                    self.status_var.set(f"Could not save the order: {result.value}")
                self.reload()
                return
            self.status_var.set("Order saved.")
            self._set_undo(lambda: self._undo_order(ids, int(result.value.revision)))
            self.reload()

        self._call("RecipesOrder", work, done)

    def _undo_order(self, ids: list[str], revision: int) -> None:
        library = self._library()
        if library is None:
            return

        def done(result: Outcome) -> None:
            self.status_var.set(
                "Order restored." if result.ok else f"Could not undo: {result.value}"
            )
            self.reload()

        self._call(
            "RecipesOrderUndo",
            lambda: library.reorder_slots(ids, revision, surface="desktop"),
            done,
        )

    # ------------------------------------------------------------------ History and Deleted

    def show_history(self) -> HistoryDialog | None:
        library = self._library()
        rec = self._rec
        if library is None or rec is None:
            return None

        def read(start: Any) -> None:
            def done(ok: bool, value: Any) -> None:
                if ok:
                    dialog.show(value)
                else:
                    dialog.fail(f"Could not read the history: {value}")

            start("RecipesHistory", lambda: library.history(rec.recipe_id), done)

        dialog = HistoryDialog(
            self,
            name=rec.name,
            specs=self._specs,
            read=read,
            start=self._start,
            on_restore=self._restore_version,
        )
        self._dialogs.append(dialog)
        dialog.reload()
        return dialog

    def _restore_version(self, old: Any) -> None:
        """Write an old revision as a new one; nothing in the history is lost."""

        library = self._library()
        if library is None:
            return
        if (
            self._rec is not None
            and self._rec.recipe_id == old.recipe_id
            and self._is_dirty()
            and not self._confirm_discard()
        ):
            return

        def work() -> Any:
            latest = library.load(old.recipe_id)
            if latest is None:
                from src.app.clip_recipe_library import RecipeGone

                raise RecipeGone(f"{old.recipe_id} is not stored")
            result = library.check(old.target, old.values, old.values)
            return library.save(
                old.name,
                old.target,
                result.values,
                expected_revision=latest.revision,
                recipe_id=old.recipe_id,
                surface="desktop",
                settings_version=old.settings_version,
                provenance={"restored_from": old.revision},
            )

        def done(result: Outcome) -> None:
            if not result.ok:
                self.status_var.set(f"Could not restore that version: {result.value}")
                return
            saved = result.value
            self._by_id[saved.recipe_id] = saved
            self._selected_id = saved.recipe_id
            self._load_editor(
                saved, f"Restored revision {old.revision} as revision {saved.revision}."
            )
            self._select_after = saved.recipe_id
            self.reload()
            for dialog in self._dialogs:
                if isinstance(dialog, HistoryDialog) and dialog.alive():
                    dialog.reload()

        self._call("RecipesRestoreVersion", work, done)

    def show_deleted(self) -> DeletedDialog | None:
        library = self._library()
        if library is None:
            return None

        def read(start: Any) -> None:
            start(
                "RecipesDeleted",
                library.deleted,
                lambda ok, value: dialog.show(value)
                if ok
                else dialog.fail(f"Could not read: {value}"),
            )

        dialog = DeletedDialog(self, read=read, start=self._start, on_restore=self._restore)
        self._dialogs.append(dialog)
        dialog.reload()
        return dialog


__all__ = [
    "TAB_ID",
    "NARROW_WIDTH",
    "NOT_SET",
    "Outcome",
    "RecipesTabFrameV2",
    "ViewData",
    "read_view",
    "warning_for",
]
