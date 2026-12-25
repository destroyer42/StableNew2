"""The Review tab's two extra controls of a Klein edit: "Made with" and "Second reference picture" (KLEIN-EDIT-LEFT)."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Iterable
from pathlib import Path
from tkinter import filedialog, ttk
from typing import Any

from src.gui.help_tooltip import attach_help
from src.gui.theme_v2 import SURFACE_FRAME_STYLE
from src.gui.widgets.responsive_wrap_v2 import bind_wraplength
from src.image_backends.image_backend_types import COMFY_IMAGE_BACKEND_ID, FORGE_IMAGE_BACKEND_ID
from src.review.klein_edit_engine import (
    ENGINES,
    MADE_WITH,
    SECOND_PICTURE,
    comfy_problem,
    edit_request,
)

NO_SECOND = "None"
FROM_FILE = "Choose a file…"
_FILE_TYPES = [("Pictures", "*.png *.jpg *.jpeg *.webp")]
_LABELS = dict(ENGINES)


class KleinEngineChoice(ttk.Frame):
    """Shown under the Klein check box while it is checked.

    ``pictures`` gives the pictures the tab lists, for the second reference picture. The engine can be chosen only when
    ComfyUI can make the edit; else the line under it says why not. Hiding the controls puts them back to Forge.
    """

    def __init__(
        self, master: Any, *, pictures: Callable[[], Iterable[Path]], changed: Callable[[], None]
    ) -> None:
        super().__init__(master, style=SURFACE_FRAME_STYLE)
        self._pictures = pictures
        self._changed = changed
        self._listed: dict[str, Path] = {}
        self.second: Path | None = None
        self.engine_var = tk.StringVar(value=_LABELS[FORGE_IMAGE_BACKEND_ID])
        self.second_var = tk.StringVar(value=NO_SECOND)
        self.reason_var = tk.StringVar(value="")
        self.columnconfigure(1, weight=1)
        ttk.Label(self, text=MADE_WITH, style="Dark.TLabel").grid(row=0, column=0, sticky="w")
        self.engine_box = ttk.Combobox(
            self,
            textvariable=self.engine_var,
            values=[label for _, label in ENGINES],
            state="readonly",
            style="Dark.TCombobox",
        )
        self.engine_box.grid(row=0, column=1, sticky="ew", padx=(8, 0))
        self.engine_box.bind("<<ComboboxSelected>>", lambda _event: self._engine_chosen())
        attach_help(self.engine_box, "image.edit.klein_engine")
        self._reason = ttk.Label(self, textvariable=self.reason_var, style="Dark.TLabel")
        self._reason.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        bind_wraplength(self._reason)
        self._second_label = ttk.Label(self, text=SECOND_PICTURE, style="Dark.TLabel")
        self._second_label.grid(row=2, column=0, sticky="w", pady=(4, 0))
        self.second_box = ttk.Combobox(
            self,
            textvariable=self.second_var,
            values=[NO_SECOND, FROM_FILE],
            state="readonly",
            style="Dark.TCombobox",
            postcommand=self.list_pictures,
        )
        self.second_box.grid(row=2, column=1, sticky="ew", padx=(8, 0), pady=(4, 0))
        self.second_box.bind("<<ComboboxSelected>>", lambda _event: self._second_chosen())
        attach_help(self.second_box, "image.edit.klein_second")
        self._draw()

    @property
    def engine(self) -> str:
        return next(name for name, label in ENGINES if label == self.engine_var.get())

    @property
    def on_comfy(self) -> bool:
        return self.engine == COMFY_IMAGE_BACKEND_ID

    def request(self) -> bool | dict[str, Any]:
        return edit_request(self.engine, self.second if self.on_comfy else None)

    def show(self, wanted: bool) -> None:
        """Shown: ask again whether ComfyUI can make the edit. Hidden: Forge and no second picture."""

        self.engine_var.set(_LABELS[FORGE_IMAGE_BACKEND_ID])
        self._set_second(None)
        if not wanted:
            self.grid_remove()
            return
        problem = comfy_problem()
        self.reason_var.set(f"ComfyUI cannot be chosen: {problem}" if problem else "")
        self.engine_box.configure(state="disabled" if problem else "readonly")
        self._draw()
        self.grid()

    def list_pictures(self) -> None:
        """The names of the listed pictures; a name that comes twice also says its folder."""

        self._listed = {}
        for path in self._pictures():
            name = path.name
            if name in self._listed:
                name = f"{path.name} ({path.parent.name})"
            self._listed.setdefault(name, path)
        self.second_box.configure(values=[NO_SECOND, FROM_FILE, *self._listed])

    def _set_second(self, path: Path | None) -> None:
        self.second = path
        self.second_var.set(path.name if path else NO_SECOND)

    def _engine_chosen(self) -> None:
        if not self.on_comfy:
            self._set_second(None)
        self._draw()
        self._changed()

    def _second_chosen(self) -> None:
        chosen = self.second_var.get()
        if chosen == FROM_FILE:
            found = filedialog.askopenfilename(
                parent=self, title=SECOND_PICTURE, filetypes=_FILE_TYPES
            )
            self._set_second(Path(found) if found else self.second)
        else:
            self._set_second(self._listed.get(chosen))
        self._changed()

    def _draw(self) -> None:
        for widget in (self._second_label, self.second_box):
            if self.on_comfy:
                widget.grid()
            else:
                widget.grid_remove()
        if self.reason_var.get():
            self._reason.grid()
        else:
            self._reason.grid_remove()


__all__ = ["FROM_FILE", "NO_SECOND", "KleinEngineChoice"]
