"""A scrolling grid of clip tiles for the Motion Library tab (VUX-4). Presentation only.

Each tile shows a thumbnail (or a placeholder while the thumbnail decodes on a worker), the clip's length and its
name.  A click selects a clip, a double click or Return uses it, and the arrow keys move the selection.  The grid owns
no clip data: the panel hands it rows and pictures, and it reports the operator's choices back through callbacks.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from tkinter import ttk
from typing import Any

from src.gui import theme_v2
from src.gui.widgets.scrollable_frame_v2 import ScrollableFrame

TILE_WIDTH = 132
TILE_GAP = 6
_IMAGE_HEIGHT = 74
_RELAYOUT_MS = 40


@dataclass(frozen=True)
class ClipTile:
    asset_id: str
    name: str
    length_text: str


class _Tile(tk.Frame):
    def __init__(self, master: tk.Misc, tile: ClipTile, grid: ClipGrid) -> None:
        super().__init__(
            master,
            bg=theme_v2.BACKGROUND_ELEVATED,
            highlightthickness=2,
            highlightbackground=theme_v2.BORDER_SUBTLE,
            highlightcolor=theme_v2.BORDER_SUBTLE,
            width=TILE_WIDTH,
            cursor="hand2",
        )
        self.asset_id = tile.asset_id
        self.name = tile.name
        self.photo: Any = None
        self.picture = tk.Label(
            self,
            text="▶",
            bg=theme_v2.SURFACE_TERTIARY,
            fg=theme_v2.TEXT_PRIMARY,
            compound="center",
            width=TILE_WIDTH - 8,
            height=_IMAGE_HEIGHT,
        )
        # A label sized in pixels needs an image; a 1x1 placeholder keeps the tile the same size before the thumb.
        self._blank = tk.PhotoImage(master=self, width=1, height=1)
        self.picture.configure(image=self._blank)
        self.picture.grid(row=0, column=0, sticky="ew", padx=2, pady=(2, 0))
        self.length_label = tk.Label(
            self,
            text=tile.length_text,
            bg=theme_v2.BACKGROUND_ELEVATED,
            fg=theme_v2.TEXT_MUTED,
            anchor="w",
        )
        self.length_label.grid(row=1, column=0, sticky="ew", padx=4)
        self.name_label = tk.Label(
            self,
            text=tile.name,
            bg=theme_v2.BACKGROUND_ELEVATED,
            fg=theme_v2.TEXT_PRIMARY,
            anchor="w",
            justify="left",
            wraplength=TILE_WIDTH - 12,
        )
        self.name_label.grid(row=2, column=0, sticky="ew", padx=4, pady=(0, 4))
        self.columnconfigure(0, weight=1)
        for widget in (self, self.picture, self.length_label, self.name_label):
            widget.bind("<Button-1>", lambda _e: grid.select(self.asset_id), add="+")
            widget.bind("<Double-Button-1>", lambda _e: grid.activate(self.asset_id), add="+")

    def set_photo(self, photo: Any) -> None:
        self.photo = photo
        self.picture.configure(image=photo or self._blank, text="" if photo else "▶")

    def set_selected(self, selected: bool) -> None:
        colour = theme_v2.ACCENT_GOLD if selected else theme_v2.BORDER_SUBTLE
        self.configure(highlightbackground=colour, highlightcolor=colour)


class ClipGrid(ttk.Frame):
    """Tiles in as many columns as the width allows, in a vertical scroll box."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        on_select: Callable[[str], None],
        on_activate: Callable[[str], None],
        height: int = 320,
        empty_text: str = "No clips to show.",
        **kwargs: Any,
    ) -> None:
        super().__init__(master, style="Panel.TFrame", takefocus=True, **kwargs)
        self._on_select = on_select
        self._on_activate = on_activate
        self._tiles: dict[str, _Tile] = {}
        self._order: tuple[str, ...] = ()
        self._selected = ""
        self._columns = 0
        self._job: str | None = None
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.scroll = ScrollableFrame(self, style="Panel.TFrame")
        self.scroll.grid(row=0, column=0, sticky="nsew")
        self.scroll.configure(height=height)
        self.empty_label = ttk.Label(self.scroll.inner, text=empty_text, style="Muted.TLabel")
        self.scroll.bind("<Configure>", self._schedule_layout, add="+")
        steps: tuple[tuple[str, int | str], ...] = (
            ("<Left>", -1),
            ("<Right>", 1),
            ("<Up>", "up"),
            ("<Down>", "down"),
        )
        for sequence, step in steps:
            self.bind(sequence, self._mover(step), add="+")
        self.bind("<Return>", self._on_return, add="+")
        self.bind("<Destroy>", self._on_destroy, add="+")
        self._layout()

    # ------------------------------------------------------------------ public

    def set_rows(self, rows: Sequence[ClipTile]) -> None:
        """Show exactly ``rows`` in order; tiles for clips that stay keep their picture."""

        wanted = tuple(row.asset_id for row in rows)
        if wanted == self._order:
            return
        keep = set(wanted)
        for asset_id in [a for a in self._tiles if a not in keep]:
            self._tiles.pop(asset_id).destroy()
        for row in rows:
            if row.asset_id not in self._tiles:
                self._tiles[row.asset_id] = _Tile(self.scroll.inner, row, self)
        self._order = wanted
        if self._selected not in keep:
            self._selected = ""
        self._columns = 0  # force a re-grid
        self._layout()

    def ids(self) -> tuple[str, ...]:
        return self._order

    def selection(self) -> str:
        return self._selected

    def select(self, asset_id: str, *, notify: bool = True) -> None:
        if asset_id not in self._tiles:
            return
        changed = asset_id != self._selected
        self._show_selected(asset_id)
        if not notify:
            return  # the panel showing its own state: never take focus from, say, the search box
        try:
            self.focus_set()  # so the arrow keys and Return act on the grid
        except tk.TclError:
            pass
        if changed:
            self._on_select(asset_id)

    def activate(self, asset_id: str) -> None:
        if asset_id in self._tiles:
            self.select(asset_id)
            self._on_activate(asset_id)

    def set_image(self, asset_id: str, photo: Any) -> None:
        tile = self._tiles.get(asset_id)
        if tile is not None:
            tile.set_photo(photo)

    def image_of(self, asset_id: str) -> Any:
        tile = self._tiles.get(asset_id)
        return None if tile is None else tile.photo

    def name_of(self, asset_id: str) -> str:
        tile = self._tiles.get(asset_id)
        return "" if tile is None else tile.name

    def tile(self, asset_id: str) -> tk.Frame | None:
        return self._tiles.get(asset_id)

    def column_count(self) -> int:
        return self._columns

    # ------------------------------------------------------------------ internals

    def _show_selected(self, asset_id: str) -> None:
        previous = self._tiles.get(self._selected)
        if previous is not None:
            previous.set_selected(False)
        self._selected = asset_id
        tile = self._tiles.get(asset_id)
        if tile is not None:
            tile.set_selected(True)
            self.scroll.reveal(tile)

    def _mover(self, step: int | str) -> Callable[[Any], str]:
        return lambda _event: self._move(step)

    def _move(self, step: int | str) -> str:
        if not self._order:
            return "break"
        columns = max(1, self._columns)
        index = self._order.index(self._selected) if self._selected in self._order else -1
        if step == "up":
            target = index - columns if index >= 0 else 0
        elif step == "down":
            target = index + columns if index >= 0 else 0
        else:
            target = index + int(step) if index >= 0 else 0
        if 0 <= target < len(self._order):
            self.select(self._order[target])
        return "break"

    def _on_return(self, _event: Any = None) -> str:
        if self._selected:
            self._on_activate(self._selected)
        return "break"

    def _schedule_layout(self, _event: Any = None) -> None:
        if self._job is None:
            try:
                self._job = self.after(_RELAYOUT_MS, self._layout)
            except tk.TclError:
                self._job = None

    def _layout(self) -> None:
        self._job = None
        try:
            width = int(self.scroll.viewport_width())
        except tk.TclError:
            return
        if width <= 1:
            width = int(self.winfo_width()) or TILE_WIDTH
        columns = max(1, (width - TILE_GAP) // (TILE_WIDTH + TILE_GAP + 4))
        if columns == self._columns:
            return
        self._columns = columns
        if not self._order:
            self.empty_label.grid(row=0, column=0, sticky="w", padx=TILE_GAP, pady=TILE_GAP)
            return
        self.empty_label.grid_remove()
        for index, asset_id in enumerate(self._order):
            self._tiles[asset_id].grid(
                row=index // columns,
                column=index % columns,
                padx=(TILE_GAP, 0),
                pady=(TILE_GAP, 0),
                sticky="n",
            )

    def _on_destroy(self, event: Any) -> None:
        if event.widget is self and self._job is not None:
            try:
                self.after_cancel(self._job)
            except tk.TclError:
                pass
            self._job = None


__all__ = ["TILE_WIDTH", "ClipGrid", "ClipTile"]
