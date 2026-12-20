"""The Character Training tab: the characters, and the six steps of the open one (CHAR-TRAIN-2A).

The tab reads and writes characters through ``CharacterShelf`` and shows the state ``StepRunStore`` works out from job
history. It starts no jobs: a step the app cannot do yet says so, with the reason, and has no button.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Mapping, Sequence
from tkinter import ttk
from typing import Any

from src.characters.step_runs import (
    CANCELLED,
    DONE,
    FAILED,
    NOT_STARTED,
    RUNNING,
    SET_UP,
    WAITING,
    JobLookup,
    StepRunStore,
    StepView,
)
from src.generation_profiles.characters import Character, CharacterShelf
from src.generation_profiles.contract import ProfileError
from src.generation_profiles.store import ProfileStoreError
from src.gui.character_dialog import CharacterDialog
from src.gui.theme_v2 import PRIMARY_BUTTON_STYLE
from src.gui.widgets.responsive_wrap_v2 import bind_wraplength
from src.state.content_visibility import ContentVisibilityMode, normalize_content_visibility_mode

STATE_WORDS = {
    NOT_STARTED: "not started",
    RUNNING: "running",
    WAITING: "waiting for you",
    DONE: "done",
    FAILED: "failed",
    CANCELLED: "cancelled",
}
NONE_YET = "No characters yet. Choose New character to make the first one."
CHOOSE_ONE = "Choose a character to see its steps."
HIDDEN_NAME = "Hidden (adult content)"
ERRORS = (ProfileError, ProfileStoreError, OSError)


def step_text(view: StepView) -> str:
    """The state of one step in words."""

    if view.state == NOT_STARTED and view.step.unavailable:
        return f"not available yet: {view.step.unavailable}"
    word = STATE_WORDS[view.state]
    return f"{word}: {view.detail}" if view.detail else word


def progress_text(views: Sequence[StepView]) -> str:
    """Where a character is, for the list: its first step that is not done."""

    for number, view in enumerate(views, start=1):
        if view.state != DONE:
            return f"step {number} of {len(views)}"
    return "all steps done"


class CharacterTrainingFrame(ttk.Frame):
    def __init__(
        self,
        master: tk.Misc,
        *,
        app_controller: Any = None,
        app_state: Any = None,
        shelf: CharacterShelf | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(master, **kwargs)
        self.app_controller = app_controller
        self.app_state = app_state
        self._shelf = shelf if shelf is not None else CharacterShelf()
        self._runs = StepRunStore(self._shelf)
        #: What each list row stands for: the newest revision, and its archive entry when it is archived.
        self._rows: dict[str, tuple[Character | None, str]] = {}
        self._selected = ""
        self.dialog: CharacterDialog | None = None

        self.show_archived_var = tk.BooleanVar(self, False)
        self.title_var = tk.StringVar(self)
        self.summary_var = tk.StringVar(self)
        self.status_var = tk.StringVar(self)
        self._build_layout()
        self.refresh()
        # Opening the tab works the states out again: jobs may have ended since it was last shown.
        self.bind("<Map>", lambda event: self.refresh() if event.widget is self else None, add="+")
        if hasattr(app_state, "subscribe"):
            app_state.subscribe("content_visibility_mode", self.refresh)
            self.bind("<Destroy>", self._on_destroy, add="+")

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self:
            self.app_state.unsubscribe("content_visibility_mode", self.refresh)

    def apply_controller_defaults(self) -> None:
        """The window connected a controller after the tab was built: read job history through it."""

        self.refresh()

    # ------------------------------------------------------------------ layout

    def _build_layout(self) -> None:
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)
        left = ttk.Frame(self, style="Panel.TFrame", padding=12)
        left.grid(row=0, column=0, sticky="nsew")
        left.rowconfigure(1, weight=1)
        self.new_button = ttk.Button(
            left, text="New character", command=self._on_new, style=PRIMARY_BUTTON_STYLE
        )
        self.new_button.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        self.character_list = ttk.Treeview(
            left, columns=("name", "step"), show="headings", selectmode="browse"
        )
        for column, heading, width in (("name", "Character", 190), ("step", "Progress", 110)):
            self.character_list.heading(column, text=heading)
            self.character_list.column(column, width=width)
        self.character_list.grid(row=1, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(left, orient="vertical", command=self.character_list.yview)
        scroll.grid(row=1, column=1, sticky="ns")
        self.character_list.configure(yscrollcommand=scroll.set)
        self.character_list.bind("<<TreeviewSelect>>", self._on_select)
        ttk.Checkbutton(
            left, text="Show archived", variable=self.show_archived_var, command=self.refresh
        ).grid(row=2, column=0, sticky="w", pady=(8, 0))

        right = ttk.Frame(self, style="Panel.TFrame", padding=12)
        right.grid(row=0, column=1, sticky="nsew")
        right.columnconfigure(0, weight=1)
        ttk.Label(right, textvariable=self.title_var, style="Heading.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        summary = ttk.Label(right, textvariable=self.summary_var, justify="left")
        summary.grid(row=1, column=0, sticky="ew", pady=(4, 8))
        bind_wraplength(summary)
        self.steps_frame = ttk.Frame(right, style="Panel.TFrame")
        self.steps_frame.grid(row=2, column=0, sticky="ew")
        self.steps_frame.columnconfigure(1, weight=1)
        actions = ttk.Frame(right, style="Panel.TFrame")
        actions.grid(row=3, column=0, sticky="w", pady=(12, 0))
        self.archive_button = ttk.Button(actions, text="Archive", command=self._on_archive)
        self.restore_button = ttk.Button(actions, text="Restore", command=self._on_restore)
        status = ttk.Label(right, textvariable=self.status_var, justify="left")
        status.grid(row=4, column=0, sticky="ew", pady=(8, 0))
        bind_wraplength(status)
        self.edit_button: ttk.Button | None = None

    # ------------------------------------------------------------------ reading

    def _job_lookup(self) -> JobLookup | None:
        """Job history as the step runs read it; ``None`` while no history is connected."""

        history = getattr(getattr(self.app_controller, "job_service", None), "history_store", None)
        read = getattr(history, "get_job_entries", None)
        if not callable(read):
            return None

        def lookup(job_ids: Sequence[str]) -> Mapping[str, str]:
            return {job_id: entry.status.value for job_id, entry in read(list(job_ids)).items()}

        return lookup

    def _hidden(self, character: Character) -> bool:
        mode = getattr(self.app_state, "content_visibility_mode", None)
        sfw = normalize_content_visibility_mode(mode) is ContentVisibilityMode.SFW
        return sfw and character.content != "sfw"

    def _shown_name(self, character: Character) -> str:
        return HIDDEN_NAME if self._hidden(character) else character.name

    def refresh(self) -> None:
        """Read the characters again and show the selected one; the selection stays when it still exists."""

        rows: dict[str, tuple[Character | None, str]] = {}
        shown: list[tuple[str, str, str]] = []
        lookup = self._job_lookup()
        try:
            for character in self._shelf.list_latest():
                rows[character.character_id] = (character, "")
                progress = progress_text(self._runs.overview(character, lookup))
                shown.append((character.character_id, self._shown_name(character), progress))
            if self.show_archived_var.get():
                for entry in self._shelf.archived():
                    rows[entry.entry_id] = (entry.latest, entry.entry_id)
                    name = (
                        self._shown_name(entry.latest) if entry.latest else "Unreadable character"
                    )
                    shown.append((entry.entry_id, name, "archived"))
        except ERRORS as exc:
            self.status_var.set(f"The characters could not be read: {exc}")
            return
        self._rows = rows
        self.character_list.delete(*self.character_list.get_children())
        for row_id, name, progress in shown:
            self.character_list.insert("", "end", iid=row_id, values=(name, progress))
        if self._selected not in rows:
            self._selected = ""
        if self._selected:
            self.character_list.selection_set(self._selected)
        self._show_selected()

    def _on_select(self, _event: tk.Event | None = None) -> None:
        selection = self.character_list.selection()
        if selection and selection[0] != self._selected:
            self.status_var.set("")
            self._selected = selection[0]
            self._show_selected()

    def open_character(self, row_id: str) -> None:
        """Show one character of the list and its steps."""

        self._selected = row_id
        self.refresh()

    def _show_selected(self) -> None:
        for child in self.steps_frame.winfo_children():
            child.destroy()
        self.edit_button = None
        self.archive_button.pack_forget()
        self.restore_button.pack_forget()
        character, entry_id = self._rows.get(self._selected, (None, ""))
        if entry_id:
            self.restore_button.pack(side="left")
        if character is None:
            self.title_var.set("Characters" if not entry_id else "Unreadable character")
            unreadable = "None of its revisions can be read. Nothing was deleted."
            self.summary_var.set(unreadable if entry_id else CHOOSE_ONE if self._rows else NONE_YET)
            return
        self.title_var.set(self._shown_name(character))
        if self._hidden(character):
            self.summary_var.set("Turn SFW mode off to open this character.")
            return
        parts = [
            f"Trigger word: {character.trigger or 'none yet'}",
            f"{len(character.references)} reference picture(s)",
            f"revision {character.revision}",
        ]
        if entry_id:
            parts.append("archived: restore it to change it")
        else:
            self.archive_button.pack(side="left")
        self.summary_var.set("   |   ".join(parts))
        views = self._runs.overview(character, self._job_lookup())
        for row, view in enumerate(views):
            self._add_step(row, view, editable=not entry_id)

    def _add_step(self, row: int, view: StepView, *, editable: bool) -> None:
        ttk.Label(self.steps_frame, text=f"{row + 1}  {view.step.title}").grid(
            row=row, column=0, sticky="nw", padx=(0, 16), pady=5
        )
        state = ttk.Label(self.steps_frame, text=step_text(view), justify="left")
        state.grid(row=row, column=1, sticky="ew", pady=5)
        bind_wraplength(state)
        if view.step.step_id == SET_UP and editable:
            self.edit_button = ttk.Button(self.steps_frame, text="Edit", command=self._on_edit)
            self.edit_button.grid(row=row, column=2, sticky="ne", padx=(8, 0))

    def step_texts(self) -> list[str]:
        """The shown steps, one line each."""

        labels = [w for w in self.steps_frame.winfo_children() if isinstance(w, ttk.Label)]
        texts = [str(label.cget("text")) for label in labels]
        return [f"{title}: {state}" for title, state in zip(texts[::2], texts[1::2], strict=True)]

    # ------------------------------------------------------------------ actions

    def _on_new(self) -> None:
        def save(values: dict[str, Any], pictures: list[str]) -> None:
            created = self._shelf.create(pictures=pictures, **values)
            self._saved(created, "Character created.")

        self.dialog = CharacterDialog(self, None, on_save=save)

    def _on_edit(self) -> None:
        character, entry_id = self._rows.get(self._selected, (None, ""))
        if character is None or entry_id:
            return

        def save(values: dict[str, Any], pictures: list[str]) -> None:
            saved = self._shelf.save(
                character.character_id,
                expected_revision=character.revision,
                pictures=pictures,
                **values,
            )
            self._saved(saved, f"Saved as revision {saved.revision}.")

        self.dialog = CharacterDialog(self, character, on_save=save)

    def _saved(self, character: Character, message: str) -> None:
        self.status_var.set(message)
        self.open_character(character.character_id)

    def _on_archive(self) -> None:
        character, entry_id = self._rows.get(self._selected, (None, ""))
        if character is None or entry_id:
            return
        try:
            self._shelf.archive(
                character.character_id, expected_revision=character.revision, surface="desktop"
            )
        except ERRORS as exc:
            message = f"Not archived: {exc}"
        else:
            message = "Archived. Nothing was deleted; Show archived brings it back."
        self.refresh()
        self.status_var.set(message)

    def _on_restore(self) -> None:
        _character, entry_id = self._rows.get(self._selected, (None, ""))
        if not entry_id:
            return
        try:
            restored = self._shelf.restore(entry_id)
        except ERRORS as exc:
            self.refresh()
            self.status_var.set(f"Not restored: {exc}")
            return
        self.status_var.set("Restored.")
        self._selected = restored.character_id if restored else ""
        self.refresh()


__all__ = ["CharacterTrainingFrame", "progress_text", "step_text"]
