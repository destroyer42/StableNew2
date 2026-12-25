"""Review's "Use this picture" dialog: pick a tool, say what the new picture shows, check, queue.

The phone's steps in one window, on the phone's own logic (``use_picture_service``). Everything that reads disk runs on
the worker runner; the UI thread only reads the model list it already holds.
"""

from __future__ import annotations

import threading
import tkinter as tk
from collections.abc import Callable, Mapping
from functools import partial
from pathlib import Path
from tkinter import ttk
from typing import Any

from src.app.phone_control.plan import ActionRefused
from src.controller.use_picture_service import (
    LARGER,
    PART,
    Card,
    PictureSource,
    cards,
    model_entries,
    queue,
    refusal_words,
    wording,
)
from src.gui.theme_v2 import apply_toplevel_theme, style_text_widget
from src.gui.ui_dispatcher import tk_dispatcher_for
from src.gui.view_contracts.background_work import BackgroundWorkRunner, WorkOutcome, pooled_spawn
from src.gui.widgets.disclosure_section_v2 import DisclosureSection
from src.utils.picker_order import in_picker_order

#: Behind "More": everything but the tool, the words and the model.
_MORE = ("strength", "start", "end", "steps", "cfg", "seed")


def parse_value(entry: Mapping[str, Any], text: str) -> Any:
    """``text`` as the handler takes it; ``ValueError`` when it is not that kind of value."""

    text = text.strip()
    kind = entry["kind"]
    if kind == "seed" and text.lower() in ("", "random"):
        return "random"
    if kind in ("integer", "seed"):
        return int(text)
    return float(text)


class UsePictureDialog(tk.Toplevel):
    def __init__(
        self,
        master: tk.Misc,
        *,
        source_path: Path,
        controller: Any,
        open_larger: Callable[[Path], None],
        open_part: Callable[[Path], None],
        runner: BackgroundWorkRunner | None = None,
        source: PictureSource | None = None,
    ) -> None:
        super().__init__(master)
        apply_toplevel_theme(self)
        self.geometry("620x640")
        self.minsize(520, 520)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        self.source_path = Path(source_path)
        self._controller = controller
        self._open_larger = open_larger
        self._open_part = open_part
        self._source = source or PictureSource(
            controller, self.source_path, model_entries(controller)
        )
        self._runner = runner or BackgroundWorkRunner(
            spawn=pooled_spawn("Review use this picture"),
            dispatch=tk_dispatcher_for(self).invoke,
        )
        self._words: dict[str, Any] = {}
        self._tool = ""
        self._form: dict[str, Any] = {}
        self._compiled: Any = None
        self._cancel = threading.Event()
        self._version = 0
        self._closed = False
        self.card_buttons: dict[str, ttk.Button] = {}
        self.fields: dict[str, tk.StringVar] = {}
        self.words_box: tk.Text | None = None
        self.model_box: ttk.Combobox | None = None
        self.queue_button: ttk.Button | None = None

        self.heading = ttk.Label(self, text="", style="Dark.TLabel", padding=(12, 12, 12, 4))
        self.heading.grid(row=0, column=0, sticky="w")
        self.body = ttk.Frame(self, style="Panel.TFrame", padding=12)
        self.body.grid(row=1, column=0, sticky="nsew")
        self.body.columnconfigure(0, weight=1)
        self.status = tk.StringVar(value="Loading…")
        ttk.Label(
            self, textvariable=self.status, style="Dark.TLabel", wraplength=580, padding=12
        ).grid(row=2, column=0, sticky="ew")
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Destroy>", self._on_destroy)
        self._runner.start("UsePictureCards", self._load_cards, self._show_cards)

    # ------------------------------------------------------------------ plumbing

    def close(self) -> None:
        self.destroy()

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self:
            self._closed = True
            self._cancel.set()

    def _run(self, name: str, work: Callable[[], Any], done: Callable[[Any], None]) -> None:
        """``work`` off the UI thread; ``done`` gets its value unless the screen has moved on."""

        self._version += 1
        version = self._version

        def worker() -> WorkOutcome:
            try:
                return WorkOutcome(work())
            except ActionRefused as refused:
                return WorkOutcome(error=refusal_words(refused, self._words))

        def finished(outcome: WorkOutcome) -> None:
            if self._closed or version != self._version:
                return
            if outcome.error:
                self.status.set(outcome.error)
            else:
                done(outcome.value)

        self._runner.start(name, worker, finished)

    def _clear(self, title: str) -> None:
        for child in self.body.winfo_children():
            child.destroy()
        self.title(title)
        self.heading.configure(text=title)
        self.words_box = self.model_box = self.queue_button = None

    # ------------------------------------------------------------------ step 1: the tool

    def _load_cards(self) -> WorkOutcome:
        words = wording()
        return WorkOutcome((words, cards(words)))

    def _show_cards(self, outcome: WorkOutcome) -> None:
        if self._closed:
            return
        if outcome.error:
            self.status.set(f"Use this picture is not available: {outcome.error}")
            return
        self._words, found = outcome.value
        self.cards: tuple[Card, ...] = found
        self.show_tools()

    def show_tools(self) -> None:
        self._version += 1
        self._clear(str(self._words["title"]))
        self.status.set("")
        ttk.Label(self.body, text=str(self._words["intro"]), style="Dark.TLabel").grid(
            row=0, column=0, sticky="w", pady=(0, 8)
        )
        self.card_buttons = {}
        for row, card in enumerate(self.cards):
            box = ttk.Frame(self.body, style="Panel.TFrame")
            box.grid(row=row + 1, column=0, sticky="ew", pady=4)
            box.columnconfigure(0, weight=1)
            button = ttk.Button(
                box,
                text=card.title,
                style="Dark.TButton",
                command=partial(self.choose, card.key),
            )
            button.grid(row=0, column=0, sticky="ew")
            if card.why:
                button.state(["disabled"])
            self.card_buttons[card.key] = button
            ttk.Label(box, text=card.why or card.summary, style="Dark.TLabel", wraplength=560).grid(
                row=1, column=0, sticky="w"
            )

    def choose(self, key: str) -> None:
        editor = {PART: self._open_part, LARGER: self._open_larger}.get(key)
        if editor is not None:  # the PC has its own editor for these two
            path = self.source_path
            self.close()
            editor(path)
            return
        self._tool = key
        self.status.set(str(self._words["loading"]))
        self._run("UsePictureForm", lambda: self._source.form(key), self.show_form)

    # ------------------------------------------------------------------ step 2: the words

    def show_form(self, form: Mapping[str, Any], kept: Mapping[str, str] | None = None) -> None:
        self._form = dict(form)
        entries = {item["key"]: item for item in self._form["settings"]}
        kept = kept or {}
        self._compiled = None
        title = next(card.title for card in self.cards if card.key == self._tool)
        self._clear(title)
        self.status.set("")
        ttk.Label(self.body, text=str(self._words["words"]), style="Dark.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        words = tk.Text(self.body, height=5, wrap="word")
        style_text_widget(words, elevated=True)
        words.insert("1.0", kept.get("positive", entries["positive"].get("value", "")))
        words.grid(row=1, column=0, sticky="ew")
        words.edit_modified(False)
        words.bind("<<Modified>>", self._on_words)
        self.words_box = words

        ttk.Label(self.body, text=str(self._words["model"]), style="Dark.TLabel").grid(
            row=2, column=0, sticky="w", pady=(8, 0)
        )
        choices = in_picker_order(
            entries["checkpoint"]["choices"], key=lambda choice: choice["label"]
        )
        self._choice_ids = [choice["id"] for choice in choices]
        model = ttk.Combobox(
            self.body,
            values=[choice["label"] for choice in choices],
            state="readonly",
            style="Dark.TCombobox",
        )
        model.current(self._choice_ids.index(entries["checkpoint"]["default"]))
        model.grid(row=3, column=0, sticky="ew")
        model.bind("<<ComboboxSelected>>", self._on_model)
        self.model_box = model

        more = DisclosureSection(self.body, title="More")
        more.grid(row=4, column=0, sticky="ew", pady=8)
        more.body.columnconfigure(1, weight=1)
        self.fields = {}
        for row, key in enumerate(_MORE):
            item = entries[key]
            variable = tk.StringVar(self, value=kept.get(key, str(item["default"])))
            variable.trace_add("write", lambda *_: self._changed())
            self.fields[key] = variable
            ttk.Label(more.body, text=item["label"], style="Dark.TLabel").grid(
                row=row, column=0, sticky="w", padx=(0, 8)
            )
            ttk.Entry(more.body, textvariable=variable, style="Dark.TEntry").grid(
                row=row, column=1, sticky="ew", pady=2
            )

        self.details = ttk.Label(self.body, text="", style="Dark.TLabel", wraplength=560)
        self.details.grid(row=5, column=0, sticky="w")
        actions = ttk.Frame(self.body, style="Panel.TFrame")
        actions.grid(row=6, column=0, sticky="w", pady=(8, 0))
        ttk.Button(actions, text="Back", style="Dark.TButton", command=self.show_tools).pack(
            side="left"
        )
        ttk.Button(actions, text="Check", style="Dark.TButton", command=self.check).pack(
            side="left", padx=8
        )
        self.queue_button = ttk.Button(
            actions, text="Queue", style="Dark.TButton", command=self.queue_job
        )
        self.queue_button.pack(side="left")
        self.queue_button.state(["disabled"])

    def _on_words(self, _event: tk.Event) -> None:
        if self.words_box is not None and self.words_box.edit_modified():
            self.words_box.edit_modified(False)
            self._changed()

    def _changed(self) -> None:
        """An edit after a check: what was checked is no longer what would be queued."""

        self._compiled = None
        self._version += 1
        if self.queue_button is not None:
            self.queue_button.state(["disabled"])
            self.details.configure(text="")
            self.status.set("")

    def _checkpoint(self) -> str:
        assert self.model_box is not None
        return str(self._choice_ids[self.model_box.current()])

    def _edited(self) -> dict[str, str]:
        """The More fields the owner changed from what the form filled in."""

        defaults = {item["key"]: str(item.get("default")) for item in self._form["settings"]}
        return {k: v.get() for k, v in self.fields.items() if v.get().strip() != defaults[k]}

    def _on_model(self, _event: Any = None) -> None:
        """Another checkpoint has other numbers: ask for its form, keeping what was typed."""

        assert self.words_box is not None
        self._changed()
        tool, checkpoint = self._tool, self._checkpoint()
        kept = self._edited() | {"positive": self.words_box.get("1.0", "end-1c")}
        self.status.set(str(self._words["loading"]))
        self._run(
            "UsePictureForm",
            lambda: self._source.form(tool, checkpoint),
            lambda form: self.show_form(form, kept),
        )

    def settings(self) -> dict[str, Any]:
        """What the phone would send: the tool, the words, the model and the numbers changed."""

        assert self.words_box is not None
        entries = {item["key"]: item for item in self._form["settings"]}
        changed = {k: parse_value(entries[k], v) for k, v in self._edited().items()}
        return {
            "tool": self._tool,
            "positive": self.words_box.get("1.0", "end-1c"),
            "checkpoint": self._checkpoint(),
            **changed,
        }

    # ------------------------------------------------------------------ step 3: check and queue

    def check(self) -> None:
        try:
            settings = self.settings()
        except ValueError:
            self.status.set("A setting under More is not a number.")
            return
        self._compiled = None
        self.queue_button.state(["disabled"])  # type: ignore[union-attr]
        self.status.set(str(self._words["making"]))
        cancel = self._cancel
        self._run(
            "UsePictureCheck",
            lambda: self._source.compile(settings, cancel),
            self._show_checked,
        )

    def _show_checked(self, compiled: Any) -> None:
        self._compiled = compiled
        notes = [f"{warning.title}: {warning.why}" for warning in compiled.warnings]
        self.details.configure(text="\n".join([*compiled.lines, *notes]))
        self.status.set("")
        self.queue_button.state(["!disabled"])  # type: ignore[union-attr]

    def queue_job(self) -> None:
        compiled = self._compiled
        if compiled is None:
            return
        self._compiled = None  # once only
        self.queue_button.state(["disabled"])  # type: ignore[union-attr]
        jobs = getattr(self._controller, "job_service", None)

        def work() -> WorkOutcome:
            try:
                return WorkOutcome(queue(compiled, jobs))
            except ActionRefused as refused:
                return WorkOutcome(error=refusal_words(refused, self._words))

        def done(outcome: WorkOutcome) -> None:
            # Not tied to the screen's version: an edit made meanwhile must not hide that a job was queued.
            if self._closed:
                return
            if outcome.error or outcome.value != 1:
                self.status.set(f"Not queued. {outcome.error} Check again before retrying.")
                return
            self.status.set(str(self._words["queued"]))

        self.status.set("Queuing…")
        self._runner.start("UsePictureQueue", work, done)


__all__ = ["UsePictureDialog", "parse_value"]
