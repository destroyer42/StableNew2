"""CTW-2: step 2 of the Character Training tab: the reference pictures with what was checked, and the ways to add one.

The checks are ``src.characters.reference_checks``'s, the same the phone shows. The tab does the writing: every press is
handed back as ``act(name, values)``.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Sequence
from pathlib import Path
from tkinter import ttk
from typing import Any

from PIL import ImageTk

from src.characters.reference_checks import NOT_CHECKED, PictureCheck, check_files
from src.generation_profiles.characters import MAX_REFERENCES, Character, CharacterShelf
from src.gui.kept_picture_picker import thumbnail
from src.gui.theme_v2 import MUTED_LABEL_STYLE
from src.gui.widgets.responsive_wrap_v2 import bind_wraplength

MAKE_ONE = (
    "Make one: run a pack of about 8 pictures in Generate, keep the good ones in Review, "
    "then choose them here."
)


def added_text(before: Character, after: Character, chosen: Sequence[str]) -> str:
    """What was added, and what was there already."""

    added = len(after.references) - len(before.references)
    text = f"{added} reference picture{'' if added == 1 else 's'} added."
    again = len(chosen) - added
    return f"{text} {again} already there." if again > 0 else text


class CharacterReferencePanel(ttk.LabelFrame):
    """``act``: ``choose``, ``files``, ``make`` (nothing) and ``remove`` (``sha256``)."""

    def __init__(
        self,
        master: tk.Misc,
        shelf: CharacterShelf,
        character: Character,
        act: Callable[[str, dict[str, Any]], None],
        *,
        editable: bool,
    ) -> None:
        super().__init__(master, text="Reference pictures", padding=8)
        self.buttons: dict[str, ttk.Button] = {}
        self._photos: list[ImageTk.PhotoImage] = []
        paths = [
            shelf.reference_path(character.character_id, item) for item in character.references
        ]
        self.checks = check_files(paths)
        for number, (path, check) in enumerate(zip(paths, self.checks, strict=True), start=1):
            sha256 = character.references[number - 1].sha256
            self._draw(number, path, check, sha256, act, editable)
        self._line(NOT_CHECKED if paths else "No reference picture yet.")
        if not editable:
            return
        row = ttk.Frame(self)
        row.pack(fill="x", pady=(6, 0))
        full = len(paths) >= MAX_REFERENCES
        for name, text in (
            ("choose", "Choose from kept pictures"),
            ("files", "Add from files..."),
            ("make", "Make one"),
        ):
            button = ttk.Button(row, text=text, command=lambda act_name=name: act(act_name, {}))  # type: ignore[misc]
            button.pack(side="left", padx=(0, 8))
            if full and name != "make":
                button.state(["disabled"])
            self.buttons[name] = button
        self._line(f"All {MAX_REFERENCES} places are used." if full else MAKE_ONE)

    def _line(self, text: str) -> None:
        label = ttk.Label(self, text=text, justify="left", style=MUTED_LABEL_STYLE)
        label.pack(fill="x", anchor="w", pady=1)
        bind_wraplength(label)

    def _draw(
        self,
        number: int,
        path: Path,
        check: PictureCheck,
        sha256: str,
        act: Callable[[str, dict[str, Any]], None],
        editable: bool,
    ) -> None:
        row = ttk.Frame(self)
        row.pack(fill="x", pady=2)
        image = thumbnail(path, 96)
        if image is not None:
            photo = ImageTk.PhotoImage(image, master=self)
            self._photos.append(photo)
            ttk.Label(row, image=photo).pack(side="left", padx=(0, 8))
        if editable:
            button = ttk.Button(
                row, text="Remove", command=lambda: act("remove", {"sha256": sha256})
            )
            button.pack(side="right")
            self.buttons[f"remove:{sha256}"] = button
        words = ttk.Frame(row)
        words.pack(side="left", fill="x", expand=True)
        start = " (start picture)" if number == 1 else ""
        ttk.Label(words, text=f"Picture {number}{start}").pack(anchor="w")
        for line in check.lines:
            text = f"{'✓' if line.ok else '!'} {line.text}"
            label = ttk.Label(words, text=text, justify="left")
            label.pack(fill="x", anchor="w")
            bind_wraplength(label)


__all__ = ["CharacterReferencePanel", "added_text"]
