"""CHAR-TRAIN-3B1: the picture plan, its batches and the keep-or-reject window of the Character Training tab.

It draws ``TrainingPictures.view``, the same the phone's Characters page draws, and hands every press back to the tab.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from tkinter import ttk
from typing import Any

from PIL import Image, ImageTk

from src.characters.picture_rows import REASONS
from src.characters.training_pictures import KEEP, RATE_TEXT, REJECT
from src.gui.theme_v2 import PRIMARY_BUTTON_STYLE
from src.gui.widgets.responsive_wrap_v2 import bind_wraplength

COLUMNS = (
    ("label", "Framing"),
    ("planned", "Planned"),
    ("front", "Front"),
    ("three_quarter", "Three-quarter"),
    ("side", "Side"),
    ("made", "Made"),
    ("kept", "Kept"),
    ("rejected", "Rejected"),
)
GAPS = (("label", "Framing"), ("kept", "Kept"), ("wanted", "Wanted"), ("missing", "Missing"))
_SIZE = (620, 620)


class CharacterPicturesPanel(ttk.LabelFrame):
    """``act(name, values)``: ``plan`` (made, outfits, settings), ``off`` / ``on`` / ``queue`` / ``retry`` /
    ``missing`` (rows), ``export`` and ``open`` (nothing)."""

    def __init__(
        self, master: tk.Misc, view: Mapping[str, Any], act: Callable[[str, dict[str, Any]], None]
    ) -> None:
        super().__init__(master, text="Training pictures", padding=8)
        self._act = act
        self.buttons: dict[str, ttk.Button] = {}
        self.lists: dict[str, tk.Listbox] = {}
        self.texts: dict[str, tk.Text] = {}
        for line in view["lines"]:
            self._line(line)
        if view["table"]:
            self.table = self._draw_table(view["table"], COLUMNS)
        if view["next"]:
            ids = [row["id"] for row in view["next"]]
            self._button("queue", f"Make the next {len(ids)}", lambda: act("queue", {"rows": ids}))
            self._draw_rows("off", "Next pictures", view["next"], "Leave out the chosen rows")
        if view["failed"]:
            failed = [
                {"id": row["id"], "text": f"{row['text']}. {row['reason']}"}
                for row in view["failed"]
            ]
            ids = [row["id"] for row in failed]
            self._draw_rows("off_failed", "Not made", failed, "Leave out the chosen rows")
            self._button("retry", f"Retry {len(ids)}", lambda: act("retry", {"rows": ids}))
        if view["off"]:
            self._draw_rows("on", "Left out", view["off"], "Take the chosen rows back in")
        if view["editable"]:
            self._draw_lists(view)
        if view.get("set"):
            self._draw_set(view["set"])

    def _line(self, text: str) -> None:
        label = ttk.Label(self, text=text, justify="left")
        label.pack(fill="x", anchor="w", pady=1)
        bind_wraplength(label)

    def _draw_set(self, shown: Mapping[str, Any]) -> None:
        """What the kept pictures lack, and the training folder; the phone draws the same."""

        ttk.Label(self, text="The kept set").pack(anchor="w", pady=(8, 0))
        for line in shown["lines"]:
            self._line(line)
        self.gaps = self._draw_table(shown["gaps"], GAPS)
        if shown["missing"]:
            rows = [row["id"] for row in shown["missing"]]
            self._line(shown["missing_text"])
            text = f"Make the missing ones ({len(rows)})"
            self._button("missing", text, lambda: self._act("missing", {"rows": rows}))
        ttk.Label(self, text="Training folder").pack(anchor="w", pady=(8, 0))
        if shown["export_text"]:
            self._line(shown["export_text"])
        if shown["export"]:
            self._button("export", "Make the training folder", lambda: self._act("export", {}))
        for one in shown["exports"]:
            self._line(one["text"])
        if any(one["state"] == "ready" for one in shown["exports"]):
            self._button("open", "Open the newest checked folder", lambda: self._act("open", {}))

    def _button(self, name: str, text: str, command: Callable[[], None]) -> None:
        style = PRIMARY_BUTTON_STYLE if name in ("queue", "retry", "missing") else "TButton"
        button = ttk.Button(self, text=text, command=command, style=style)
        button.pack(anchor="w", pady=(4, 4))
        self.buttons[name] = button

    def _draw_table(
        self, lines: Sequence[Mapping[str, Any]], columns: Sequence[tuple[str, str]]
    ) -> ttk.Treeview:
        table = ttk.Treeview(
            self, columns=[key for key, _text in columns], show="headings", height=len(lines)
        )
        for key, text in columns:
            table.heading(key, text=text)
            table.column(key, width=90, anchor="w" if key == "label" else "center")
        for line in lines:
            table.insert("", "end", values=[line[key] for key, _text in columns])
        table.pack(anchor="w", pady=4)
        return table

    def _draw_rows(
        self, name: str, title: str, rows: Sequence[Mapping[str, Any]], button: str
    ) -> None:
        ttk.Label(self, text=title).pack(anchor="w", pady=(4, 0))
        box = ttk.Frame(self)
        box.pack(fill="x")
        shown = tk.Listbox(
            box, selectmode="extended", height=min(6, len(rows)), exportselection=False
        )
        scroll = ttk.Scrollbar(box, orient="vertical", command=shown.yview)
        shown.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        shown.pack(side="left", fill="x", expand=True)
        for row in rows:
            shown.insert("end", row["text"])
        self.lists[name] = shown

        def switch() -> None:
            chosen = [rows[index]["id"] for index in shown.curselection()]  # type: ignore[no-untyped-call]
            if chosen:
                self._act("on" if name == "on" else "off", {"rows": chosen})

        self._button(name, button, switch)

    def _draw_lists(self, view: Mapping[str, Any]) -> None:
        self.made_var = tk.StringVar(self, str(view["made"]))
        ttk.Label(self, text="How many pictures to make (about half are kept)").pack(anchor="w")
        choices = [str(number) for number in view["made_choices"]]
        ttk.Combobox(
            self, textvariable=self.made_var, values=choices, state="readonly", width=6
        ).pack(anchor="w")
        for key, title in (("outfits", "Outfits"), ("settings", "Settings (places)")):
            ttk.Label(self, text=f"{title}, one on each line").pack(anchor="w", pady=(4, 0))
            text = tk.Text(self, height=5, wrap="word")
            text.insert("1.0", "\n".join(view[key]))
            text.pack(fill="x")
            self.texts[key] = text

        def plan() -> None:
            values = {key: text.get("1.0", "end").splitlines() for key, text in self.texts.items()}
            self._act("plan", {"made": int(self.made_var.get()), **values})

        self._button(
            "plan", "Make the plan again" if view["run"] else "Make the picture plan", plan
        )


class PictureRatingDialog(tk.Toplevel):
    """One sitting, picture by picture. Nothing is saved before every picture has an answer and Save is pressed."""

    def __init__(
        self, master: tk.Misc, sitting: Any, save: Callable[[dict[str, tuple[str, str]]], str]
    ) -> None:
        super().__init__(master)
        self.title(sitting.data["title"])
        self._items = list(sitting.items)
        self._save = save
        self.answers: dict[str, tuple[str, str]] = {}
        self.at = 0
        self._photo: ImageTk.PhotoImage | None = None
        advice = ttk.Label(
            self, text=sitting.data.get("instructions") or RATE_TEXT, justify="left", padding=8
        )
        advice.pack(fill="x")
        bind_wraplength(advice)
        self.title_var, self.message_var = tk.StringVar(self), tk.StringVar(self)
        ttk.Label(self, textvariable=self.title_var, padding=(8, 0)).pack(anchor="w")
        self.picture = ttk.Label(self, anchor="center")
        self.picture.pack(fill="both", expand=True, padx=8, pady=8)
        self.reason_var = tk.StringVar(self)
        reasons = ttk.Frame(self, padding=(8, 0))
        reasons.pack(anchor="w")
        ttk.Label(reasons, text="Why reject? (you may skip this)").pack(side="left")
        for value, text in (("", "No reason"), *REASONS.items()):
            ttk.Radiobutton(reasons, text=text, value=value, variable=self.reason_var).pack(
                side="left"
            )
        row = ttk.Frame(self, padding=8)
        row.pack(fill="x")
        ttk.Button(row, text="Back", command=lambda: self.show(self.at - 1)).pack(side="left")
        self.keep_button = ttk.Button(row, text="Keep", command=lambda: self.answer(KEEP))
        self.keep_button.pack(side="left", padx=8)
        self.reject_button = ttk.Button(row, text="Reject", command=lambda: self.answer(REJECT))
        self.reject_button.pack(side="left")
        ttk.Button(row, text="Next", command=lambda: self.show(self.at + 1)).pack(
            side="left", padx=8
        )
        self.save_button = ttk.Button(
            row, text="Save", command=self._on_save, style=PRIMARY_BUTTON_STYLE
        )
        self.save_button.pack(side="right")
        ttk.Label(self, textvariable=self.message_var, padding=8).pack(anchor="w")
        self.show(0)

    def show(self, at: int) -> None:
        self.at = max(0, min(at, len(self._items) - 1))
        item = self._items[self.at]
        verdict, reason = self.answers.get(item["item_id"], ("", ""))
        said = {KEEP: ": keep", REJECT: ": reject"}.get(verdict, "")
        self.title_var.set(f"{self.at + 1} of {len(self._items)}. {item['title']}{said}")
        self.reason_var.set(reason)
        try:
            with Image.open(Path(item["clips"][0]["path"])) as opened:
                shown = opened.convert("RGB")
            shown.thumbnail(_SIZE)
            self._photo = ImageTk.PhotoImage(shown, master=self)
            self.picture.configure(image=self._photo, text="")
        except (OSError, ValueError):
            self.picture.configure(image="", text="This picture cannot be shown.")
        self.save_button.state(
            ["!disabled" if len(self.answers) == len(self._items) else "disabled"]
        )

    def answer(self, verdict: str) -> None:
        reason = self.reason_var.get() if verdict == REJECT else ""
        self.answers[self._items[self.at]["item_id"]] = (verdict, reason)
        self.show(self.at + 1)
        left = len(self._items) - len(self.answers)
        self.message_var.set(
            f"{left} left." if left else "Every picture has an answer. Press Save."
        )

    def _on_save(self) -> None:
        problem = self._save(dict(self.answers))
        if problem:
            self.message_var.set(problem)
        else:
            self.destroy()


__all__ = ["CharacterPicturesPanel", "PictureRatingDialog"]
