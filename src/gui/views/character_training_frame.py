"""The Character Training tab: the characters, and the walkthrough of the open one (CHAR-TRAIN-2A, CTW-1).

The tab reads and writes characters through ``CharacterShelf`` and shows the state ``StepRunStore`` works out from job
history. The steps, the coach's words, the checks and the next action are ``src.characters.coaching``'s, which the
phone reads too. The training pictures are planned, queued and rated here through ``TrainingPictures`` (CHAR-TRAIN-3B1), the
angle pictures through ``AnglePictures`` (CTW-3).
A step the app cannot do yet says so, with the reason, and has no button.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Mapping, Sequence
from tkinter import ttk
from typing import Any

from src.app.character_pictures import connected, submitter, take_results
from src.characters.angle_rows import STEP as ANGLES_STEP
from src.characters.coaching import (
    ANGLES,
    EDIT,
    FILL,
    FOCUS,
    MAKE,
    PLAN,
    RATE,
    RETRY,
    TYPES,
    USES,
    Walk,
    WalkStep,
    plan_line,
    walkthrough,
)
from src.characters.picture_step import PictureStep
from src.characters.step_runs import DONE, RUNNING, WAITING, JobLookup, StepRunStore
from src.characters.training_pictures import TrainingPictures
from src.generation_profiles.characters import (
    HIDDEN_NAME,
    Character,
    CharacterShelf,
    hidden_in_sfw,
)
from src.generation_profiles.contract import ProfileError
from src.generation_profiles.store import ProfileStoreError
from src.gui.character_angles_panel import AngleActions, CharacterAnglesPanel
from src.gui.character_dialog import CharacterDialog
from src.gui.character_pictures_panel import CharacterPicturesPanel, PictureRatingDialog
from src.gui.character_reference_actions import ReferenceActions
from src.gui.character_reference_panel import CharacterReferencePanel
from src.gui.theme_v2 import MUTED_LABEL_STYLE, PRIMARY_BUTTON_STYLE, SUBHEADING_LABEL_STYLE
from src.gui.widgets.responsive_wrap_v2 import bind_wraplength
from src.gui.widgets.scrollable_frame_v2 import ScrollableFrame
from src.pipeline.policy_warnings import SURFACE_DESKTOP

NONE_YET = "No characters yet. Choose New character to make the first one."
CHOOSE_ONE = "Choose a character to see its steps."
ERRORS = (ProfileError, ProfileStoreError, OSError)
#: How often the open tab looks whether a batch has ended or was rated on the phone.
LOOK_MS = 5000


def bar_text(step: WalkStep, shown: bool) -> str:
    """A step on the bar: its number and word, a tick when it is done, brackets when it is the one shown."""

    text = f"{step.number} {step.step.short}"
    if step.state == DONE:
        text = f"✓ {text}"
    return f"[{text}]" if shown else text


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
        #: The step picked on the bar; ``None`` follows the character's current step.
        self._picked: int | None = None
        #: What is drawn now, so a refresh that changes nothing keeps ticks that are not saved yet.
        self._drawn: Any = None
        self.walk: Walk | None = None
        self.dialog: CharacterDialog | None = None
        self.pictures_panel: CharacterPicturesPanel | None = None
        self.reference_panel: CharacterReferencePanel | None = None
        self.angles_panel: CharacterAnglesPanel | None = None
        self.angle_actions = AngleActions(self, self._shelf)
        self.reference_actions = ReferenceActions(self, self._shelf, self._reference_saved)
        self.rating_dialog: PictureRatingDialog | None = None
        self._look: str | None = None

        self.show_archived_var = tk.BooleanVar(self, False)
        self.title_var = tk.StringVar(self)
        self.summary_var = tk.StringVar(self)
        self.status_var = tk.StringVar(self)
        self._build_layout()
        self.refresh()
        # Opening the tab works the states out again: jobs may have ended since it was last shown.
        self.bind("<Map>", lambda event: self.refresh() if event.widget is self else None, add="+")
        self.bind("<Destroy>", self._on_destroy, add="+")
        if hasattr(app_state, "subscribe"):
            app_state.subscribe("content_visibility_mode", self.refresh)

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is not self:
            return
        if self._look is not None:
            self.after_cancel(self._look)
            self._look = None
        if hasattr(self.app_state, "unsubscribe"):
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
        right.rowconfigure(2, weight=1)
        self.steps_scroll = ScrollableFrame(right, style="Panel.TFrame")
        self.steps_scroll.grid(row=2, column=0, sticky="nsew")
        self.steps_frame = self.steps_scroll.inner
        actions = ttk.Frame(right, style="Panel.TFrame")
        actions.grid(row=3, column=0, sticky="w", pady=(12, 0))
        self.edit_button = ttk.Button(actions, text="Edit character", command=self._on_edit)
        self.archive_button = ttk.Button(actions, text="Archive", command=self._on_archive)
        self.restore_button = ttk.Button(actions, text="Restore", command=self._on_restore)
        status = ttk.Label(right, textvariable=self.status_var, justify="left")
        status.grid(row=4, column=0, sticky="ew", pady=(8, 0))
        bind_wraplength(status)
        self.next_button: ttk.Button | None = None
        self.save_choice_button: ttk.Button | None = None
        self.step_buttons: list[ttk.Button] = []
        self.focus_vars: dict[str, tk.BooleanVar] = {}
        self.type_var = tk.StringVar(self, "character")
        self.use_var = tk.StringVar(self, "stills")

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
        return hidden_in_sfw(character, getattr(self.app_state, "content_visibility_mode", None))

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
                views = self._runs.overview(character, lookup)
                progress = walkthrough(self._shelf, character, views).place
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
            self._picked = None
            self._show_selected()

    def open_character(self, row_id: str) -> None:
        """Show one character of the list at the step it is on."""

        self._picked = None
        self._selected = row_id
        self.refresh()

    def _show_selected(self) -> None:
        for button in (self.edit_button, self.archive_button, self.restore_button):
            button.pack_forget()
        character, entry_id = self._rows.get(self._selected, (None, ""))
        if entry_id:
            self.restore_button.pack(side="left")
        if character is None:
            self._clear_steps()
            self.title_var.set("Characters" if not entry_id else "Unreadable character")
            unreadable = "None of its revisions can be read. Nothing was deleted."
            self.summary_var.set(unreadable if entry_id else CHOOSE_ONE if self._rows else NONE_YET)
            return
        self.title_var.set(self._shown_name(character))
        if self._hidden(character):
            self._clear_steps()
            self.summary_var.set("Turn SFW mode off to open this character.")
            return
        parts = [
            f"Trigger word: {character.trigger or 'none yet'}",
            plan_line(character),
            f"revision {character.revision}",
        ]
        if entry_id:
            parts.append("archived: restore it to change it")
        else:
            self.edit_button.pack(side="left", padx=(0, 8))
            self.archive_button.pack(side="left")
        self.summary_var.set("   |   ".join(parts))
        views = self._runs.overview(character, self._job_lookup())
        walk = walkthrough(self._shelf, character, views)
        view = None
        shown = walk.steps[(self._picked or walk.current) - 1].step.step_id
        if not entry_id:
            pictures = self._pictures()
            run = next(v.run for v in views if v.step.step_id == "training_stills")
            if shown in ("pictures", "rate"):
                view = {**pictures.view(run), "set": pictures.set_view(run)}
            if pictures.needs_sync(run):
                take_results(pictures, [character.character_id])
            angles = next(v.run for v in views if v.step.step_id == ANGLES_STEP)
            if shown == "angles" and walk.steps[1].state == DONE:
                view = self.angle_actions.look(angles, character)
            self.angle_actions.take_in(angles)
            if any(one is not None and one.state in (RUNNING, WAITING) for one in (run, angles)):
                self._look_again()
        drawn = (character, walk, self._picked, entry_id, view)
        if drawn != self._drawn:
            self._clear_steps()
            self._drawn, self.walk = drawn, walk
            self._draw_walk(character, walk, editable=not entry_id, view=view)

    def _clear_steps(self) -> None:
        for child in self.steps_frame.winfo_children():
            child.destroy()
        self._drawn = self.walk = self.next_button = self.save_choice_button = None
        self.pictures_panel = self.reference_panel = self.angles_panel = None
        self.step_buttons = []

    @staticmethod
    def _line(parent: tk.Misc, text: str, style: str = "TLabel") -> None:
        label = ttk.Label(parent, text=text, justify="left", style=style)
        label.pack(fill="x", anchor="w", pady=1)
        bind_wraplength(label)

    def _group(self, title: str) -> ttk.LabelFrame:
        frame = ttk.LabelFrame(self.steps_frame, text=title, padding=8)
        frame.pack(fill="x", pady=(4, 8))
        return frame

    def _draw_walk(
        self,
        character: Character,
        walk: Walk,
        *,
        editable: bool,
        view: Mapping[str, Any] | None = None,
    ) -> None:
        """The step bar, then the shown step: the coach's card, the checklist and the next action."""

        shown = walk.steps[(self._picked or walk.current) - 1]
        bar = ttk.Frame(self.steps_frame, style="Panel.TFrame")
        bar.pack(fill="x", pady=(0, 8))
        for column, step in enumerate(walk.steps):
            bar.columnconfigure(column, weight=1)
            button = ttk.Button(
                bar,
                text=bar_text(step, step is shown),
                width=11,
                command=lambda number=step.number: self.show_step(number),  # type: ignore[misc]
            )
            button.grid(row=0, column=column, sticky="ew", padx=1)
            self.step_buttons.append(button)
        heading = f"Step {shown.number} of {len(walk.steps)}: {shown.step.title}"
        self._line(self.steps_frame, heading, SUBHEADING_LABEL_STYLE)
        state = f"{shown.label}. {shown.note}" if shown.note else shown.label
        self._line(self.steps_frame, state, MUTED_LABEL_STYLE)
        card = self._group("Coach")
        for text in shown.step.coach:
            self._line(card, text)
        if shown.step.advice:
            self._line(card, f"AI advice: {shown.step.advice}")
        if shown.step.step_id == "type":
            self._draw_choices(character, editable=editable)
        if shown.step.step_id == "reference":
            self.reference_panel = CharacterReferencePanel(
                self.steps_frame,
                self._shelf,
                character,
                lambda act, values: self.reference_actions.run(act, character, values),
                editable=editable,
            )
            self.reference_panel.pack(fill="x", pady=(4, 8))
        if shown.gate:
            checks = self._group("Checklist")
            for line in shown.gate:
                needed = " (needed to go on)" if line.blocks and not line.ok else ""
                self._line(checks, f"{'✓' if line.ok else '○'} {line.text}{needed}")
        if editable:
            self._draw_next(walk)
        if view is not None and shown.step.step_id == "angles":
            run_id = view["run"]
            self.angles_panel = CharacterAnglesPanel(
                self.steps_frame,
                view,
                lambda action: self.angle_actions.press(character.character_id, run_id, action),
            )
            self.angles_panel.pack(fill="x", pady=(8, 0))
        elif view is not None and walk.steps[1].state == DONE:
            self.pictures_panel = CharacterPicturesPanel(self.steps_frame, view, self._on_pictures)
            self.pictures_panel.pack(fill="x", pady=(8, 0))

    def _draw_next(self, walk: Walk) -> None:
        action = walk.next
        if not action.button:
            text = f"{action.label}. {action.text}" if action.text else action.label
            self._line(self.steps_frame, text)
            return
        self.next_button = ttk.Button(
            self.steps_frame, text=action.label, command=self._on_next, style=PRIMARY_BUTTON_STYLE
        )
        self.next_button.pack(anchor="w")
        self._line(self.steps_frame, action.text, MUTED_LABEL_STYLE)

    def _draw_choices(self, character: Character, *, editable: bool) -> None:
        """Step 1: the type, the focus and the use. The types that come later are shown and cannot be chosen."""

        def show(widget: ttk.Checkbutton | ttk.Radiobutton, usable: bool) -> None:
            widget.pack(anchor="w")
            widget.state(["!disabled" if usable and editable else "disabled"])

        self.type_var.set(character.lora_type)
        self.use_var.set(character.use)
        box = self._group("Type")
        for item in TYPES:
            text = f"{item.label}: {item.about}" + (" Later." if item.later else "")
            radio = ttk.Radiobutton(box, text=text, value=item.choice_id, variable=self.type_var)
            show(radio, not item.later)
        box = self._group("Focus")
        self.focus_vars = {}
        for item in FOCUS:
            var = tk.BooleanVar(self, item.choice_id in character.focus)
            self.focus_vars[item.choice_id] = var
            tick = ttk.Checkbutton(box, text=f"{item.label}: {item.about}", variable=var)
            show(tick, not item.fixed)
        box = self._group("Use")
        for item in USES:
            text = f"{item.label}: {item.about}"
            radio = ttk.Radiobutton(box, text=text, value=item.choice_id, variable=self.use_var)
            show(radio, True)
        if editable:
            self.save_choice_button = ttk.Button(
                self.steps_frame, text="Save these choices", command=self._on_save_choices
            )
            self.save_choice_button.pack(anchor="w", pady=(0, 8))

    def show_step(self, number: int) -> None:
        """Show one step of the bar; the character stays where it is."""

        self._picked = number
        self._show_selected()

    def shown_texts(self) -> list[str]:
        """Every line of the shown step."""

        found: list[str] = []

        def read(parent: tk.Misc) -> None:
            for child in parent.winfo_children():
                if isinstance(child, ttk.Label):
                    found.append(str(child.cget("text")))
                read(child)

        read(self.steps_frame)
        return found

    # ------------------------------------------------------------------ actions

    def _on_new(self) -> None:
        def save(values: dict[str, Any], pictures: list[str]) -> None:
            created = self._shelf.create(pictures=pictures, **values)
            self._saved(created, "Character created.")

        self.dialog = CharacterDialog(self, None, on_save=save)

    def _on_next(self) -> None:
        action = self.walk.next.action_id if self.walk is not None else ""
        if action == EDIT and self.walk and self.walk.steps[1].state == DONE:
            self.show_step(2)  # the set-up is done, so it is about the pictures
        elif action == EDIT:
            self._on_edit()
        elif action == ANGLES and self.walk is not None:
            if self.angles_panel is None:
                self.show_step(self.walk.current)
            elif self.angles_panel.buttons:
                self.angles_panel.buttons[0].invoke()
        elif action in (PLAN, MAKE, RETRY, FILL) and self.walk is not None:
            if self.pictures_panel is None:
                self.show_step(self.walk.current)
            elif action != PLAN or "plan" in self.pictures_panel.buttons:
                self.pictures_panel.buttons[
                    {PLAN: "plan", MAKE: "queue", RETRY: "retry", FILL: "missing"}[action]
                ].invoke()
        elif action == RATE and self.walk is not None:
            on_angles = self.walk.current == 3
            if self.rate_step(self.angle_actions.service() if on_angles else self._pictures()):
                return
            window = getattr(self.app_controller, "main_window", None)
            if window is None or not window.select_tab("review"):
                self.status_var.set("Open Review, or To Rate on the phone, to rate the results.")

    # ------------------------------------------------------------------ the training pictures

    def _pictures(self) -> TrainingPictures:
        return connected(self._shelf, self.app_controller)

    def _look_again(self) -> None:
        def look() -> None:
            self._look = None
            if self.winfo_ismapped():
                self.refresh()

        if self._look is None and self.winfo_ismapped():
            self._look = self.after(LOOK_MS, look)

    def _on_pictures(self, act: str, values: dict[str, Any]) -> None:
        """A press in the panel. The rows are the ones shown, so a panel that is out of date is refused."""

        character_id, pictures = self._selected, self._pictures()
        run = str(self._drawn[4]["run"]) if self._drawn else ""
        try:
            if act == "plan":
                pictures.make_plan(character_id, seen=run, **values)
                message = "The plan is made. Nothing is queued."
            elif act in ("off", "on"):
                pictures.switch(character_id, run, values["rows"], act == "off")
                message = "Saved."
            elif act == "export":
                pictures.export(character_id, run)
                message = "The training folder is being made and checked. The result shows here."
            elif act == "open":
                self._open_folder(pictures, character_id)
                return
            else:
                batch = pictures.prepare(character_id, run, values["rows"], act)
                pictures.queue(batch, submitter(self.app_controller, surface=SURFACE_DESKTOP))
                message = f"{len(batch.records)} pictures are in the queue."
        except (*ERRORS, RuntimeError, ValueError) as exc:
            message = f"Not done: {exc}"
        self.refresh()
        self.status_var.set(message)

    def _open_folder(self, pictures: TrainingPictures, character_id: str) -> None:
        run = pictures.newest(character_id)
        folder = pictures.export_folder(run) if run is not None else None
        if folder is None or not folder.is_dir():
            self.status_var.set("The training folder is gone from the disk. Make it again.")
        else:
            self.app_controller.open_path_in_file_browser(folder)

    def rate_step(self, pictures: PictureStep) -> bool:
        """Open the oldest sitting of these pictures; ``False`` when it is another step that waits."""

        character_id = self._selected
        run = pictures.newest(character_id)
        tasks = pictures.open_tasks(run) if run is not None else []
        if run is None or not tasks:
            return False

        def save(answers: dict[str, tuple[str, str]]) -> str:
            try:
                pictures.answer(character_id, tasks[0], answers)
            except (*ERRORS, ValueError) as exc:
                return f"Not saved: {exc}"
            self.refresh()
            self.status_var.set("Your answers are saved.")
            return ""

        try:
            self.rating_dialog = PictureRatingDialog(self, pictures.sitting(run, tasks[0]), save)
        except ERRORS as exc:
            self.status_var.set(str(exc))
        return True

    def _on_save_choices(self) -> None:
        character, entry_id = self._rows.get(self._selected, (None, ""))
        if character is None or entry_id:
            return
        values: dict[str, Any] = {
            "lora_type": self.type_var.get(),
            "focus": tuple(part for part, var in self.focus_vars.items() if var.get()),
            "use": self.use_var.get(),
        }
        if all(getattr(character, name) == value for name, value in values.items()):
            self.status_var.set("Nothing to save: these are the saved choices.")
            return
        try:
            saved = self._shelf.save(
                character.character_id, expected_revision=character.revision, **values
            )
        except ERRORS as exc:
            self.status_var.set(f"Not saved: {exc}")
            return
        self.status_var.set(f"Saved as revision {saved.revision}.")
        self.refresh()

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

    def _reference_saved(self, character: Character, message: str) -> None:
        self._saved(character, message)
        self.show_step(2)  # the tab stays where the pictures are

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


__all__ = ["CharacterTrainingFrame", "bar_text"]
