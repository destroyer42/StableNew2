"""RECIPES-TABS: Create > Recipes as two tabs, Pictures and Clips, each with its count.

Clips is the recipe library's own page (``RecipesTabFrameV2``), unchanged; Pictures is ``ImageRecipesFrameV2``. This frame
holds only the two tabs: which one is shown, the counts, and the tab remembered on this PC. Whoever opens a recipe from
elsewhere in the app calls this frame, which shows the recipe's tab first. Changing tabs hides a page and never rebuilds
it, so an edit that is not saved stays in the clip editor.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk
from typing import Any

from src.gui.help_tooltip import attach_help
from src.gui.views.image_recipes_tab_v2 import ImageRecipesFrameV2
from src.gui.views.recipes_tab_v2 import Outcome, RecipesTabFrameV2

IMAGES = "images"
CLIPS = "clips"
HELP_ID = "recipes.tabs"
#: The key of the remembered tab in the UI state file.
STATE_KEY = "recipes_page_tab"
EMPTY_CLIPS_TEXT = "No clip recipes yet. Choose New recipe... above, or save one from a clip form here or on the phone."


class _ClipRecipesTab(RecipesTabFrameV2):
    """The clip page, telling its count after each read and how a first recipe is made."""

    def __init__(self, master: tk.Misc, *, on_loaded: Callable[[int], None], **kwargs: Any) -> None:
        self._on_loaded = on_loaded
        super().__init__(master, **kwargs)

    def _read_done(self, result: Outcome) -> None:
        super()._read_done(result)
        if self._reading or not result.ok:
            return
        if self._entries and self.status_var.get() == EMPTY_CLIPS_TEXT:
            self.status_var.set("")
        elif not self._entries and not self.status_var.get():
            self.status_var.set(EMPTY_CLIPS_TEXT)
        self._on_loaded(len(self._entries))


class RecipesPageFrameV2(ttk.Frame):
    """The two tabs. ``remembered`` is the tab last used here ("" the first time); ``remember`` keeps a new one."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        clips: dict[str, Any],
        images: dict[str, Any],
        remembered: str = "",
        remember: Callable[[str], object] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(master, style="Panel.TFrame", **kwargs)
        self._remember = remember
        self.tabs: Any = ttk.Notebook(self)  # typeshed leaves its select and tab untyped
        self.tabs.pack(fill="both", expand=True)
        self.images = ImageRecipesFrameV2(
            self.tabs, on_loaded=lambda count: self._counted(IMAGES, count), **images
        )
        self.clips = _ClipRecipesTab(
            self.tabs, on_loaded=lambda count: self._counted(CLIPS, count), **clips
        )
        self._frames: dict[str, ImageRecipesFrameV2 | _ClipRecipesTab] = {
            IMAGES: self.images,
            CLIPS: self.clips,
        }
        self._titles = {IMAGES: "Pictures", CLIPS: "Clips"}
        for name, frame in self._frames.items():
            self.tabs.add(frame, text=self._titles[name])
        #: Nothing remembered and nothing chosen yet: Clips is shown when there are no image recipes.
        self._undecided = remembered not in self._frames
        self._current = IMAGES if self._undecided else remembered
        self._select(self._current)
        self.tabs.bind("<<NotebookTabChanged>>", self._on_tab_changed, add="+")
        self.bind("<Map>", self._on_map, add="+")
        attach_help(self.tabs, HELP_ID)

    # ------------------------------------------------------------------ the tabs

    def current_tab(self) -> str:
        shown = self.tabs.select()
        return next(name for name, frame in self._frames.items() if str(frame) == shown)

    def _select(self, name: str) -> None:
        self.tabs.select(self._frames[name])

    def show_tab(self, name: str) -> None:
        """Show ``name`` because someone asked for it, and remember it."""

        self._undecided = False
        self._select(name)
        self._on_tab_changed()

    def _on_tab_changed(self, _event: Any = None) -> None:
        name = self.current_tab()
        if name == self._current:
            return
        self._current = name
        self._undecided = False
        if self._remember is not None:
            self._remember(name)

    def _counted(self, name: str, count: int) -> None:
        self.tabs.tab(self._frames[name], text=f"{self._titles[name]} ({count})")
        if name == IMAGES and self._undecided:
            self._undecided = False
            if not count:
                self._current = CLIPS  # the app's choice, not the person's: it is not remembered
                self._select(CLIPS)

    def _on_map(self, event: Any) -> None:
        """The shown tab reads itself; the other one is read too, for its count."""

        if event.widget is self:
            hidden = CLIPS if self.current_tab() == IMAGES else IMAGES
            self._frames[hidden].reload()

    # ------------------------------------------------------------------ what the rest of the app calls

    def show_recipe(self, recipe_id: str = "") -> bool:
        """Manage recipes...: the tab ``recipe_id`` belongs to, on that recipe (Clips when none is named)."""

        if recipe_id and not recipe_id.startswith("clip-"):
            self.show_tab(IMAGES)
            if self.images.select_recipe(recipe_id):
                return True
            self.images.reload()
            return False
        self.show_tab(CLIPS)
        return self.clips.show_recipe(recipe_id)

    def select_recipe(self, recipe_id: str) -> bool:
        self.show_tab(CLIPS)
        return self.clips.select_recipe(recipe_id)

    def open_recipe(self, recipe_id: str) -> bool:
        self.show_tab(CLIPS)
        return self.clips.open_recipe(recipe_id)

    def is_dirty(self) -> bool:
        return self.clips.is_dirty()

    def reload(self, refresh_forms: bool = False) -> None:
        self.images.reload()
        self.clips.reload(refresh_forms)

    def on_content_visibility_mode_changed(self, mode: str | None = None) -> None:
        self.images.on_content_visibility_mode_changed(mode)
        self.clips.on_content_visibility_mode_changed(mode)


def build_recipes_page(parent: tk.Misc, window: Any) -> RecipesPageFrameV2:
    """The page of the main window ``window``, over its app's one profile store."""

    from src.app.clip_recipe_library import library_of
    from src.app.image_recipe_library import image_library_of
    from src.services.ui_state_store import get_ui_state_store

    def changed() -> None:
        # The Pipeline tab's profile list shows the same recipes.
        notify = getattr(
            getattr(window.app_controller, "generation_profiles", None), "notify_changed", None
        )
        if callable(notify):
            notify()

    state = get_ui_state_store().load_state() or {}
    return RecipesPageFrameV2(
        parent,
        clips={
            "library_provider": lambda: library_of(window.app_controller),
            "app_state": window.app_state,
            "use_in_video": window.use_recipe_in_video,
        },
        images={
            "library_provider": lambda: image_library_of(window.app_controller),
            "app_state": window.app_state,
            "on_changed": changed,
        },
        remembered=str(state.get(STATE_KEY) or ""),
        remember=lambda name: get_ui_state_store().update_state({STATE_KEY: name}),
    )


__all__ = ["CLIPS", "EMPTY_CLIPS_TEXT", "IMAGES", "RecipesPageFrameV2", "build_recipes_page"]
