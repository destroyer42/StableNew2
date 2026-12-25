"""The set-up step of one character: create it, or edit it as a new revision (CHAR-TRAIN-2A)."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import filedialog, ttk
from typing import Any

from src.generation_profiles.characters import (
    CLASS_WORDS,
    CONTENT_RATINGS,
    MAX_REFERENCES,
    Character,
)
from src.generation_profiles.contract import ProfileError
from src.generation_profiles.store import ProfileStoreError
from src.gui.theme_v2 import apply_toplevel_theme
from src.gui.widgets.responsive_wrap_v2 import bind_wraplength
from src.utils.picker_order import in_picker_order

#: Called with the record fields and the new pictures; raises when the save is refused.
SaveCharacter = Callable[[dict[str, Any], list[str]], None]

PICTURE_TYPES = (("Pictures", "*.png *.jpg *.jpeg *.webp"),)


class CharacterDialog(tk.Toplevel):
    def __init__(
        self, parent: tk.Misc, character: Character | None, *, on_save: SaveCharacter
    ) -> None:
        super().__init__(parent)
        self.title("Edit character" if character else "New character")
        self.transient(parent.winfo_toplevel())
        apply_toplevel_theme(self)
        self._on_save = on_save
        #: What the list shows: kept references of the record, then paths of new pictures.
        self._kept = list(character.references) if character else []
        self._new: list[str] = []

        def text(value: str) -> tk.StringVar:
            return tk.StringVar(self, value)

        self.name_var = text(character.name if character else "")
        self.trigger_var = text(character.trigger if character else "")
        self.class_word_var = text(character.class_word if character else "")
        self.content_var = text(character.content if character else CONTENT_RATINGS[0])
        self.traits_var = text(", ".join(character.traits) if character else "")
        self.build_phrase_var = text(character.build_phrase if character else "")
        self.notes_var = text(character.notes if character else "")
        self.adult_var = tk.BooleanVar(self, bool(character and character.confirmed_adult))
        self.ai_var = tk.BooleanVar(self, bool(character and character.confirmed_ai_generated))
        self.message_var = text("")

        body = ttk.Frame(self, padding=12)
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        rows: tuple[tuple[str, tk.StringVar, tuple[str, ...]], ...] = (
            ("Name", self.name_var, ()),
            ("Trigger word", self.trigger_var, ()),
            ("Class word", self.class_word_var, CLASS_WORDS),
            ("Content", self.content_var, CONTENT_RATINGS),
            ("Traits, with commas between", self.traits_var, ()),
            ("Build phrase (neutral)", self.build_phrase_var, ()),
            ("Notes", self.notes_var, ()),
        )
        for row, (label, variable, choices) in enumerate(rows):
            ttk.Label(body, text=label).grid(row=row, column=0, sticky="w", padx=(0, 8), pady=3)
            field: ttk.Widget = (
                ttk.Combobox(
                    body, textvariable=variable, values=in_picker_order(choices), state="readonly"
                )
                if choices
                else ttk.Entry(body, textvariable=variable, width=48)
            )
            field.grid(row=row, column=1, sticky="ew", pady=3)

        row = len(rows)
        ttk.Checkbutton(
            body, text="I confirm this character is an adult", variable=self.adult_var
        ).grid(row=row, column=1, sticky="w")
        ttk.Checkbutton(
            body,
            text="I confirm this character is AI-generated, not a real person",
            variable=self.ai_var,
        ).grid(row=row + 1, column=1, sticky="w")

        ttk.Label(body, text=f"Reference pictures\n(up to {MAX_REFERENCES})").grid(
            row=row + 2, column=0, sticky="nw", pady=(8, 0)
        )
        pictures = ttk.Frame(body)
        pictures.grid(row=row + 2, column=1, sticky="nsew", pady=(8, 0))
        pictures.columnconfigure(0, weight=1)
        body.rowconfigure(row + 2, weight=1)
        self.picture_list = tk.Listbox(pictures, height=MAX_REFERENCES, exportselection=False)
        self.picture_list.grid(row=0, column=0, rowspan=3, sticky="nsew")
        self.add_button = ttk.Button(pictures, text="Add...", command=self._add_pictures)
        self.add_button.grid(row=0, column=1, sticky="ew", padx=(8, 0))
        self.remove_button = ttk.Button(pictures, text="Take off", command=self._take_off)
        self.remove_button.grid(row=1, column=1, sticky="new", padx=(8, 0))
        self.start_button = ttk.Button(
            pictures, text="Make start picture", command=self._make_start
        )
        self.start_button.grid(row=2, column=1, sticky="new", padx=(8, 0))

        message = ttk.Label(body, textvariable=self.message_var, justify="left")
        message.grid(row=row + 3, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        bind_wraplength(message)
        actions = ttk.Frame(body)
        actions.grid(row=row + 4, column=0, columnspan=2, sticky="e", pady=(8, 0))
        self.save_button = ttk.Button(
            actions, text="Save", command=self._save, style="Primary.TButton"
        )
        self.save_button.pack(side="right")
        ttk.Button(actions, text="Cancel", command=self.destroy).pack(side="right", padx=8)
        self._show_pictures()

    def _show_pictures(self) -> None:
        self.picture_list.delete(0, "end")
        for reference in self._kept:
            self.picture_list.insert("end", reference.note or reference.file)
        for path in self._new:
            self.picture_list.insert("end", f"{Path(path).name} (new)")
        if self.picture_list.size():
            first = self.picture_list.get(0)
            self.picture_list.delete(0)
            self.picture_list.insert(0, f"{first} (start picture)")

    def _add_pictures(self) -> None:
        chosen = filedialog.askopenfilenames(
            parent=self, title="Pictures made in StableNew", filetypes=PICTURE_TYPES
        )
        self.add_pictures(list(chosen))

    def add_pictures(self, paths: list[str]) -> None:
        new = self._new + [path for path in paths if path not in self._new]
        if len(self._kept) + len(new) > MAX_REFERENCES:
            self.message_var.set(f"A character keeps at most {MAX_REFERENCES} reference pictures.")
            return
        self._new = new
        self.message_var.set("")
        self._show_pictures()

    def _make_start(self) -> None:
        """The first picture is the one a clip of this character starts from: put the selected one first."""

        selected = self.picture_list.curselection()  # type: ignore[no-untyped-call]
        if not selected:
            return
        index = int(selected[0])
        if index < len(self._kept):
            self._kept.insert(0, self._kept.pop(index))
        elif not self._kept:
            self._new.insert(0, self._new.pop(index))
        else:
            self.message_var.set("Save the character with this new picture first.")
            return
        self.message_var.set("")
        self._show_pictures()

    def _take_off(self) -> None:
        """Take the selected picture off the record; a copy already kept stays in the character's folder."""

        selected = self.picture_list.curselection()  # type: ignore[no-untyped-call]
        if not selected:
            return
        index = int(selected[0])
        if index < len(self._kept):
            del self._kept[index]
        else:
            del self._new[index - len(self._kept)]
        self._show_pictures()

    def _save(self) -> None:
        values: dict[str, Any] = {
            "name": self.name_var.get(),
            "trigger": self.trigger_var.get(),
            "class_word": self.class_word_var.get(),
            "content": self.content_var.get(),
            "traits": tuple(self.traits_var.get().split(",")),
            "build_phrase": self.build_phrase_var.get(),
            "notes": self.notes_var.get(),
            "confirmed_adult": bool(self.adult_var.get()),
            "confirmed_ai_generated": bool(self.ai_var.get()),
            "references": tuple(self._kept),
        }
        try:
            self._on_save(values, list(self._new))
        except (ProfileError, ProfileStoreError) as exc:
            self.message_var.set(f"Not saved: {exc}")
            return
        self.destroy()


__all__ = ["CharacterDialog"]
