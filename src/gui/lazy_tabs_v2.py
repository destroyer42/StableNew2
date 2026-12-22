"""AUDIT-23C: rarely used tabs are built on first open.

The notebook holds an empty frame under the tab's title until the operator selects the tab or code reads its window
attribute. Then the real tab is built, takes the frame's place (same position, title, state and tab id) and gets its
saved state back. Until then the UI state file keeps what it already stores for the tab.

A caller that only wants a tab that already exists reads ``vars(window).get("svd_tab")``: nothing is built, and it
is safe off the GUI thread. Reading ``window.svd_tab`` builds, so only the GUI thread may do that.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk
from typing import Any, cast

from src.gui.views.analytics_tab_v2 import AnalyticsTabFrameV2
from src.gui.views.character_training_frame import CharacterTrainingFrame
from src.gui.views.movie_clips_tab_frame_v2 import MovieClipsTabFrameV2
from src.gui.views.photo_optimize_tab_frame_v2 import PhotoOptimizeTabFrame
from src.gui.views.svd_tab_frame_v2 import SVDTabFrameV2

#: (tab id, default title, constructor), in notebook order. The class names are looked up at build time.
_TABS: tuple[tuple[str, str, Callable[..., tk.Widget]], ...] = (
    ("photo_optimize", "Photo Optimize", lambda *a, **k: PhotoOptimizeTabFrame(*a, **k)),
    ("movie_clips", "Movie Clips", lambda *a, **k: MovieClipsTabFrameV2(*a, **k)),
    (
        "character_training",
        "Character Training",
        lambda *a, **k: CharacterTrainingFrame(*a, **k),
    ),
    ("svd", "SVD Img2Vid", lambda *a, **k: SVDTabFrameV2(*a, **k)),
)


class LazyTab:
    """The window attribute of a tab built on first use; once built, the instance attribute replaces it."""

    def __init__(self, tab_id: str) -> None:
        self.tab_id = tab_id

    def __get__(self, window: Any, owner: type | None = None) -> Any:
        if window is None:
            return self
        frame = build_tab(window, self.tab_id)
        if frame is None:
            raise AttributeError(f"{self.tab_id}_tab")
        return frame


#: Tabs registered after the notebook's historic ones (appended, so saved tab indices keep their meaning).
_TRAILING_TABS: tuple[tuple[str, str, Callable[..., tk.Widget]], ...] = (
    ("analytics", "Analytics", lambda *a, **k: AnalyticsTabFrameV2(*a, **k)),
)


def add_trailing_lazy_tabs(window: Any) -> None:
    """ANALYTICS-1: register the Analytics tab after Recipes, built on first open."""

    for tab_id, title, constructor in _TRAILING_TABS:
        if not hasattr(type(window), f"{tab_id}_tab"):
            setattr(type(window), f"{tab_id}_tab", LazyTab(tab_id))
        holder = window.add_tab(tab_id, title, ttk.Frame(window.center_notebook))
        window._deferred_tabs[tab_id] = (holder, title, constructor)


def add_lazy_tabs(window: Any) -> None:
    """Register the four tabs under their titles without building them."""

    window._deferred_tabs = {}
    for tab_id, default_title, constructor in _TABS:
        # Character Training says in the tab itself which of its steps are not available yet.
        title = (
            default_title
            if tab_id == "character_training"
            else window._support_tab_title(tab_id, default_title)
        )
        holder = window.add_tab(tab_id, title, ttk.Frame(window.center_notebook))
        window._deferred_tabs[tab_id] = (holder, title, constructor)


def build_tab(window: Any, tab_id: str | None) -> tk.Widget | None:
    """Build ``tab_id`` if it is still waiting; None when there is nothing to build."""

    deferred = vars(window).get("_deferred_tabs", {})
    pending = deferred.get(tab_id)
    if pending is None:
        return None
    holder, title, constructor = pending
    # The key stays while building: the tab still counts as deferred, and a re-entrant read does not build twice.
    deferred[tab_id] = None

    def factory(parent: tk.Misc) -> tk.Widget:
        # A controller connected after construction wins, as it does for the tabs already built.
        controller = getattr(window, "controller", None) or window.app_controller
        return cast(
            "tk.Widget", constructor(parent, app_controller=controller, app_state=window.app_state)
        )

    frame = cast("tk.Widget", window._build_tab_frame(tab_id, title, factory))
    notebook = window.center_notebook
    selected = str(notebook.select()) == str(holder)
    notebook.insert(holder, frame, text=title, state=str(notebook.tab(holder, "state")))
    if selected:
        notebook.select(frame)
    notebook.forget(holder)
    holder.destroy()
    window._tab_registry[tab_id] = frame
    setattr(window, f"{tab_id}_tab", frame)
    del deferred[tab_id]
    restore = getattr(window, f"_restore_{tab_id}_tab_state", None)
    if callable(restore):
        restore()
    return frame
