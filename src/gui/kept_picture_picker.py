"""CTW-2: choose reference pictures from the ones kept in Review. Files are read on a worker, never on the Tk thread."""

from __future__ import annotations

import logging
import queue
import tkinter as tk
from collections.abc import Callable, Sequence
from pathlib import Path
from tkinter import ttk
from typing import Any

from PIL import Image, ImageTk

from src.characters.kept_pictures import kept_pictures
from src.gui.theme_v2 import PRIMARY_BUTTON_STYLE, apply_toplevel_theme
from src.gui.widgets.scrollable_frame_v2 import ScrollableFrame
from src.utils.thread_registry import get_thread_registry

log = logging.getLogger(__name__)

PAGE = 24
COLUMNS = 6
EDGE = 140
_POLL_MS = 60


def thumbnail(path: Path, edge: int = EDGE) -> Image.Image | None:
    """A small copy, or ``None`` for a file that cannot be read."""

    try:
        with Image.open(path) as source:
            source.draft("RGB", (edge * 2, edge * 2))
            source.thumbnail((edge, edge))
            return source.convert("RGB")
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return None


class KeptPicturePicker(tk.Toplevel):
    """``use(paths)`` gets the chosen pictures. It returns why they were refused, or ``""`` and the window closes."""

    def __init__(
        self,
        parent: tk.Misc,
        records_path: Path,
        *,
        room: int,
        use: Callable[[list[str]], str],
    ) -> None:
        super().__init__(parent)
        self.title("Choose from kept pictures")
        self.geometry("980x640")
        self.transient(parent.winfo_toplevel())
        apply_toplevel_theme(self)
        self._records_path, self._room, self._use = records_path, room, use
        self._paths: list[Path] | None = None
        self._shown = 0
        self._photos: list[ImageTk.PhotoImage] = []
        self._results: queue.SimpleQueue[Any] = queue.SimpleQueue()
        self._poll_id: str | None = None
        self.chosen: list[str] = []
        self.tiles: dict[str, tk.Button] = {}
        self.message_var = tk.StringVar(self, "Looking for your kept pictures...")
        ttk.Label(self, textvariable=self.message_var, padding=8).pack(fill="x")
        actions = ttk.Frame(self, padding=8)
        actions.pack(side="bottom", fill="x")
        self.use_button = ttk.Button(
            actions, text="Use these", command=self._use_chosen, style=PRIMARY_BUTTON_STYLE
        )
        self.use_button.pack(side="right")
        ttk.Button(actions, text="Cancel", command=self.destroy).pack(side="right", padx=8)
        self.older_button = ttk.Button(actions, text="Show older", command=self._load)
        self.older_button.pack(side="left")
        self._scroll = ScrollableFrame(self)
        self._scroll.pack(fill="both", expand=True)
        self.bind("<Destroy>", self._on_destroy, add="+")
        self._load()

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self and self._poll_id is not None:
            self.after_cancel(self._poll_id)
            self._poll_id = None

    def _load(self) -> None:
        """The next page: the list on the first call, then the small pictures."""

        self.older_button.state(["disabled"])
        self.use_button.state(["disabled"])
        known, start, results = self._paths, self._shown, self._results

        def work() -> None:
            found = None
            try:
                paths = kept_pictures(self._records_path) if known is None else known
                found = (paths, [(path, thumbnail(path)) for path in paths[start : start + PAGE]])
            except (OSError, ValueError):
                log.warning("The kept pictures could not be read", exc_info=True)
            finally:
                results.put(found)  # whatever went wrong, the window says it and does not wait on

        get_thread_registry().spawn(
            target=work, name="kept-pictures", purpose="kept pictures to choose from"
        )
        self._poll_id = self.after(_POLL_MS, self._poll)

    def _poll(self) -> None:
        self._poll_id = None
        try:
            result = self._results.get_nowait()
        except queue.Empty:
            self._poll_id = self.after(_POLL_MS, self._poll)
            return
        if result is None:
            self.message_var.set("The kept pictures could not be read.")
            return
        self._paths, page = result
        self._show(page)

    def _show(self, page: Sequence[tuple[Path, Image.Image | None]]) -> None:
        for path, image in page:
            row, column = divmod(self._shown, COLUMNS)
            self._shown += 1
            key = str(path)
            tile = tk.Button(
                self._scroll.inner,
                text="Cannot be shown",
                relief="flat",
                borderwidth=4,
                command=lambda name=key: self.toggle(name),  # type: ignore[misc]
            )
            if image is not None:
                photo = ImageTk.PhotoImage(image, master=self)
                self._photos.append(photo)
                tile.configure(image=photo)
            tile.grid(row=row, column=column, padx=3, pady=3)
            self.tiles[key] = tile
        if self._shown < len(self._paths or []):
            self.older_button.state(["!disabled"])
        self._say()

    def toggle(self, name: str) -> None:
        if name in self.chosen:
            self.chosen.remove(name)
        elif len(self.chosen) >= self._room:
            self.message_var.set(f"There is room for {self._room} more. Take one off first.")
            return
        else:
            self.chosen.append(name)
        on = name in self.chosen
        self.tiles[name].configure(relief="solid" if on else "flat")
        self._say()

    def _say(self) -> None:
        self.use_button.state(["!disabled" if self.chosen else "disabled"])
        if not self.tiles:
            self.message_var.set("No kept pictures yet. Keep some in Review first.")
        else:
            self.message_var.set(f"{len(self.chosen)} chosen. There is room for {self._room}.")

    def _use_chosen(self) -> None:
        refused = self._use(list(self.chosen))
        if refused:
            self.message_var.set(refused)
        else:
            self.destroy()


__all__ = ["KeptPicturePicker", "thumbnail"]
