"""MODEL-PAGE: draws one :class:`ModelPage` as five headed blocks that scroll. Wording lives in ``model_page_view``."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from src.gui.widgets.scrollable_frame_v2 import ScrollableFrame
from src.gui_v2.model_page_view import BEST, FAILS, HEADINGS, NEXT, SPEED, WORTH, Block, ModelPage

_MARGIN = 48


class _BlockView(ttk.Frame):
    def __init__(self, parent: tk.Misc, key: str) -> None:
        super().__init__(parent, style="Panel.TFrame", padding=(8, 4))
        self.columnconfigure(0, weight=1)
        self.text, self.more_text = tk.StringVar(), tk.StringVar()
        ttk.Label(self, text=HEADINGS[key], style="Heading.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        self.more_button = ttk.Button(self, command=lambda: self.show_more(not self.expanded))
        self.labels = [
            ttk.Label(self, textvariable=variable, justify="left", style="Dark.TLabel")
            for variable in (self.text, self.more_text)
        ]
        self.labels[0].grid(row=1, column=0, columnspan=2, sticky="ew")
        self.expanded = False

    def draw(self, block: Block) -> None:
        self.text.set("\n".join(block.lines))
        self.more_text.set("\n".join(block.more))
        if block.more:
            self.more_button.grid(row=0, column=1, sticky="e")
        else:
            self.more_button.grid_remove()
        self.show_more(self.expanded and bool(block.more))

    def show_more(self, expanded: bool) -> None:
        self.expanded = expanded
        self.more_button.configure(text="Less" if expanded else "More")
        if expanded:
            self.labels[1].grid(row=2, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        else:
            self.labels[1].grid_remove()


class ModelPagePanel(ttk.Frame):
    """``next_button`` opens What Should I Test Next?; the window that owns the panel sets its state."""

    def __init__(self, parent: tk.Misc, *, on_next: Callable[[], object]) -> None:
        super().__init__(parent)
        self.page: ModelPage | None = None
        self._scroll = ScrollableFrame(self)
        self._scroll.pack(fill="both", expand=True)
        body = self._scroll.inner
        body.columnconfigure(0, weight=1)
        self.title, self.note = tk.StringVar(), tk.StringVar()
        ttk.Label(body, textvariable=self.title, style="Heading.TLabel", padding=(8, 4)).grid(
            row=0, column=0, sticky="w"
        )
        self._note = ttk.Label(
            body, textvariable=self.note, justify="left", style="Muted.TLabel", padding=(8, 0)
        )
        self._note.grid(row=1, column=0, sticky="ew")
        self.blocks = {key: _BlockView(body, key) for key in (WORTH, BEST, SPEED, FAILS, NEXT)}
        for row, view in enumerate(self.blocks.values(), start=2):
            view.grid(row=row, column=0, sticky="ew")
        self.next_button = ttk.Button(
            self.blocks[NEXT], text="What Should I Test Next?", command=on_next, state="disabled"
        )
        self.next_button.grid(row=3, column=0, sticky="w", pady=(4, 0))
        self.bind("<Configure>", self._wrap)

    def _wrap(self, event: tk.Event[tk.Misc]) -> None:
        width = max(200, event.width - _MARGIN)
        self._note.configure(wraplength=width)
        for view in self.blocks.values():
            for label in view.labels:
                label.configure(wraplength=width)

    def draw(self, page: ModelPage) -> None:
        """Show the page; a block it does not have is hidden. Expanded blocks stay open for the same model."""

        same = self.page is not None and self.page.title == page.title
        self.page = page
        self.title.set(page.title)
        self.note.set(page.note)
        (self._note.grid if page.note else self._note.grid_remove)()
        given = {block.key: block for block in page.blocks}
        for key, view in self.blocks.items():
            if key not in given:
                view.grid_remove()
                continue
            if not same:
                view.expanded = False
            view.draw(given[key])
            view.grid()

    def shown_text(self) -> str:
        """What the page says now, block by block, for tests and for copying."""

        parts = [self.title.get(), self.note.get()]
        for block in self.page.blocks if self.page else ():
            view = self.blocks[block.key]
            parts.extend((block.heading, view.text.get()))
            if view.expanded:
                parts.append(view.more_text.get())
        return "\n".join(filter(None, parts))
