"""Motion ideas beside the Video Workflow tab's Motion field (MOTION-PROMPTS). Presentation glue only.

**Motion ideas ▾** opens a small window with three lists from the shared source (``src.app.motion_prompts``):
Saved, Suggested (asked of AI Assist for the source picture) and From kept clips. **Use** writes the chosen words
into the Motion field, as the operator's own edit; nothing is queued. **☆** saves the field's words as a motion
prompt (a clip recipe, PHONE-CONTROL P5's store). Reading the lists, saving, reducing the picture and the AI's answer
all run on ``ThreadRegistry`` workers and come back through the Tk dispatcher; a result for a window that has gone is
dropped.
"""

from __future__ import annotations

import tkinter as tk
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from tkinter import ttk
from typing import Any, cast

from src.ai_assist.contracts import AssistOutcome, OutcomeCode
from src.ai_assist.remote_preview import VISION_MODELS
from src.gui.theme_v2 import BACKGROUND_DARK, style_listbox_widget
from src.gui.ui_dispatcher import tk_dispatcher_for
from src.gui.view_contracts.background_work import pooled_spawn
from src.gui.view_contracts.video_experiment_contract import BackgroundWorkRunner, WorkOutcome
from src.gui.views.video_workflow_motion_ai_host import NEEDS_REMOTE
from src.gui.widgets.responsive_wrap_v2 import bind_wraplength
from src.gui_v2.ai_suggestion_view import provider_outcome_text
from src.video.motion_prompt_ideas import (
    MotionIdea,
    MotionIdeaError,
    MotionPromptSource,
    ideas_request,
    picture_of,
    suggested_ideas,
)

IDEAS_HELP = (
    "Motion words to pick from: ones you saved (in the order of Create > Recipes), ones the AI suggests for the "
    "source picture, and the motion of clips you kept or rated 4 or 5. Use fills the Motion field; nothing is queued."
)
STAR_HELP = "Save the Motion field's words to your motion prompts (also on the phone)."
TABS = (("saved", "Saved"), ("suggested", "Suggested"), ("kept", "From kept clips"))
EMPTY = {
    "saved": "Nothing saved yet. Press ☆ beside the Motion field to save its words.",
    "suggested": "Press Suggest to ask the AI for motion words for the source picture.",
    "kept": "No kept or highly rated clip has recorded motion words yet.",
}


@dataclass(frozen=True)
class _Lists:
    saved: tuple[MotionIdea, ...]
    kept: tuple[MotionIdea, ...]
    can_save: bool


class MotionIdeasWindow(tk.Toplevel):
    """The three lists and Use. Holds no rule: the host fills it and is told what was chosen."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        on_use: Callable[[str], None],
        on_suggest: Callable[[], None],
        on_close: Callable[[], None],
    ) -> None:
        super().__init__(master)
        self.title("Motion ideas")
        self.configure(background=BACKGROUND_DARK)
        self.transient(master.winfo_toplevel())
        self.minsize(420, 320)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self._on_use = on_use
        self._on_close = on_close
        self._ideas: dict[str, list[MotionIdea]] = {key: [] for key, _label in TABS}
        self.notebook = ttk.Notebook(self)
        self.notebook.grid(row=0, column=0, sticky="nsew", padx=8, pady=(8, 4))
        self.lists: dict[str, tk.Listbox] = {}
        self.empty_vars: dict[str, tk.StringVar] = {}
        self.tab_frames: dict[str, ttk.Frame] = {}
        for key, label in TABS:
            frame = ttk.Frame(self.notebook, style="Panel.TFrame", padding=6)
            frame.columnconfigure(0, weight=1)
            frame.rowconfigure(1, weight=1)
            self.notebook.add(frame, text=label)
            self.tab_frames[key] = frame
            empty = tk.StringVar(
                master=self, value="Loading…" if key != "suggested" else EMPTY[key]
            )
            self.empty_vars[key] = empty
            note = ttk.Label(frame, textvariable=empty, style="Muted.TLabel", justify="left")
            note.grid(row=0, column=0, sticky="ew", pady=(0, 4))
            bind_wraplength(note)
            listbox = tk.Listbox(frame, height=8, activestyle="none", exportselection=False)
            style_listbox_widget(listbox)
            listbox.grid(row=1, column=0, sticky="nsew")
            listbox.bind("<Double-Button-1>", self._on_double(key))
            listbox.bind("<<ListboxSelect>>", self._on_select(key))
            self.lists[key] = listbox
        self.suggest_button = ttk.Button(
            self.tab_frames["suggested"], text="Suggest", style="Dark.TButton", command=on_suggest
        )
        self.suggest_button.grid(row=2, column=0, sticky="w", pady=(6, 0))
        self.detail_var = tk.StringVar(master=self, value="")
        self.status_var = tk.StringVar(master=self, value="")
        bottom = ttk.Frame(self, style="Panel.TFrame")
        bottom.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 8))
        bottom.columnconfigure(0, weight=1)
        detail = ttk.Label(
            bottom, textvariable=self.detail_var, style="Muted.TLabel", justify="left"
        )
        detail.grid(row=0, column=0, sticky="ew")
        bind_wraplength(detail)
        status = ttk.Label(
            bottom, textvariable=self.status_var, style="Dark.TLabel", justify="left"
        )
        status.grid(row=1, column=0, sticky="ew")
        bind_wraplength(status)
        self.use_button = ttk.Button(
            bottom, text="Use", style="Dark.TButton", command=self.use_current
        )
        self.use_button.grid(row=0, column=1, rowspan=2, sticky="e", padx=(8, 0))
        self.protocol("WM_DELETE_WINDOW", self.close)

    # ------------------------------------------------------------------ filled by the host

    def show(self, key: str, ideas: Sequence[MotionIdea], empty: str = "") -> None:
        self._ideas[key] = list(ideas)
        listbox = self.lists[key]
        listbox.delete(0, "end")
        for idea in ideas:
            listbox.insert("end", idea.text)
        self.empty_vars[key].set("" if ideas else (empty or EMPTY[key]))

    def set_status(self, text: str) -> None:
        self.status_var.set(text)

    def _on_double(self, key: str) -> Callable[[Any], None]:
        return lambda _event: self.use_selected(key)

    def _on_select(self, key: str) -> Callable[[Any], None]:
        return lambda _event: self._show_detail(key)

    def _picked(self, key: str) -> int | None:
        found = cast(Any, self.lists[key]).curselection()
        return int(found[0]) if found else None

    def set_suggest_busy(self, busy: bool) -> None:
        self.suggest_button.state(["disabled"] if busy else ["!disabled"])

    def select_tab(self, key: str) -> None:
        cast(Any, self.notebook).select(self.tab_frames[key])

    def ideas(self, key: str) -> list[MotionIdea]:
        return list(self._ideas[key])

    # ------------------------------------------------------------------ operator events

    def current_tab(self) -> str:
        chosen = str(cast(Any, self.notebook).select())
        return next(
            (key for key, frame in self.tab_frames.items() if str(frame) == chosen), "saved"
        )

    def use_current(self) -> None:
        self.use_selected(self.current_tab())

    def use_selected(self, key: str) -> None:
        picked = self._picked(key)
        if picked is None:
            self.set_status("Pick motion words in the list first.")
            return
        self._on_use(self._ideas[key][picked].text)

    def _show_detail(self, key: str) -> None:
        picked = self._picked(key)
        self.detail_var.set(self._ideas[key][picked].detail if picked is not None else "")

    def close(self) -> None:
        self._on_close()
        self.destroy()


class MotionIdeasHost:
    """Owns the window and the workers for the tab; the tab gives it its fields."""

    def __init__(
        self,
        widget: tk.Misc,
        *,
        source: Callable[[], MotionPromptSource | None],
        ai: Callable[[], Any],
        picture: Callable[[], str],
        prompt: Callable[[], str],
        phrase_var: tk.StringVar,
        on_status: Callable[[str], None],
        runner: BackgroundWorkRunner | None = None,
    ) -> None:
        self._widget = widget
        self._source = source
        self._ai = ai
        self._picture = picture
        self._prompt = prompt
        self._phrase_var = phrase_var
        self._on_status = on_status
        self._runner = runner
        self.window: MotionIdeasWindow | None = None
        self._asking: str | None = None

    # ------------------------------------------------------------------ the tab's buttons

    def open(self) -> None:
        if self.window is not None and self.window.winfo_exists():
            self.window.lift()
            self._load()
            return
        self.window = MotionIdeasWindow(
            self._widget, on_use=self.use, on_suggest=self.suggest, on_close=self._closed
        )
        self._load()

    def star(self) -> None:
        source = self._source()
        words = self._phrase_var.get()
        if source is None:
            self._on_status("Motion prompts are not available.")
            return
        if not words.strip():
            self._on_status("Type motion words first, then press ☆ to save them.")
            return

        def work() -> WorkOutcome:
            try:
                return WorkOutcome(value=source.save(words, surface="desktop"))
            except MotionIdeaError as refused:
                return WorkOutcome(error=str(refused))

        self._work_runner().start("video-motion-idea-save", work, self._saved)

    def use(self, text: str) -> None:
        self._phrase_var.set(text)  # the tab pins the Motion field: the operator chose it
        self._on_status("Motion words filled from Motion ideas.")
        if self.window is not None and self.window.winfo_exists():
            self.window.set_status("Filled the Motion field.")

    def suggest(self) -> None:
        window = self.window
        ai = self._ai()
        if ai is None:
            self._tell("AI Assist is unavailable.")
            return
        approval = ai.remote_preview()[0].approval
        if approval is None or approval.model not in VISION_MODELS:
            self._tell(NEEDS_REMOTE)
            return
        code, message = ai.availability()
        if code is not None:
            self._tell(message)
            return
        path = self._picture().strip()
        if not path:
            self._tell("Choose a source image first.")
            return
        prompt = self._prompt()
        if window is not None:
            window.set_suggest_busy(True)
        self._tell("Asking the AI worker for motion ideas…")
        source = self._source()

        def work() -> WorkOutcome:
            examples = source.examples() if source is not None else ()
            return WorkOutcome(value=(picture_of(path), examples))

        self._work_runner().start(
            "video-motion-ideas", work, lambda outcome: self._submit(prompt, outcome)
        )

    # ------------------------------------------------------------------ internals

    def _tell(self, text: str) -> None:
        if self.window is not None and self.window.winfo_exists():
            self.window.set_status(text)
        else:
            self._on_status(text)

    def _closed(self) -> None:
        self.window = None

    def _work_runner(self) -> BackgroundWorkRunner:
        if self._runner is None:
            dispatcher = tk_dispatcher_for(self._widget)
            self._runner = BackgroundWorkRunner(
                spawn=pooled_spawn("Read or save motion ideas without blocking Tk"),
                dispatch=lambda fn: dispatcher.invoke(lambda: self._alive(fn)),
            )
        return self._runner

    def _alive(self, finish: Callable[[], None]) -> None:
        try:
            if self._widget.winfo_exists():
                finish()
        except tk.TclError:
            pass  # the tab is going away

    def _load(self) -> None:
        source = self._source()
        window = self.window
        if source is None or window is None:
            return

        def work() -> WorkOutcome:
            return WorkOutcome(
                value=_Lists(tuple(source.saved()), tuple(source.kept()), source.can_save())
            )

        self._work_runner().start(
            "video-motion-ideas-load", work, lambda outcome: self._loaded(window, outcome)
        )

    def _loaded(self, window: MotionIdeasWindow, outcome: WorkOutcome) -> None:
        if window is not self.window or not window.winfo_exists():
            return
        lists = outcome.value
        if outcome.error or not isinstance(lists, _Lists):
            window.show("saved", (), "Your motion prompts could not be read.")
            window.show("kept", (), "The kept clips could not be read.")
            return
        saved_note = (
            ""
            if lists.can_save
            else (
                "Saving motion prompts needs the recipe store, which this StableNew does not have yet."
            )
        )
        window.show("saved", lists.saved, saved_note)
        window.show("kept", lists.kept)

    def _saved(self, outcome: WorkOutcome) -> None:
        if outcome.error or not isinstance(outcome.value, MotionIdea):
            self._tell(outcome.error or "The motion words could not be saved.")
            return
        self._on_status("Saved to your motion prompts.")
        if self.window is not None and self.window.winfo_exists():
            self.window.set_status("Saved to your motion prompts.")
            self._load()

    def _submit(self, prompt: str, read: WorkOutcome) -> None:
        if read.error or not isinstance(read.value, tuple):
            self._finish("The source image could not be read.")
            return
        picture, examples = read.value
        request_id = f"motion-ideas-{uuid.uuid4().hex}"
        try:
            request = ideas_request(request_id, prompt, picture, examples)
        except ValueError:
            self._finish("The prompt is too long for motion ideas.")
            return
        self._asking = request_id
        submission = self._ai().submit(
            request, lambda outcome: self._alive(lambda: self._answered(request_id, outcome))
        )
        if not submission.accepted:
            self._asking = None
            self._finish(provider_outcome_text(submission.outcome))

    def _answered(self, request_id: str, outcome: AssistOutcome) -> None:
        if request_id != self._asking:
            return
        self._asking = None
        found = suggested_ideas(outcome, request_id)
        if not found:
            # An answer with nothing left held only phrases that were sent as examples.
            self._finish(
                "The AI only offered motion words you already have. Ask again for others."
                if outcome.code is OutcomeCode.SUGGESTION
                else provider_outcome_text(outcome)
            )
            return
        if self.window is not None and self.window.winfo_exists():
            self.window.show("suggested", found)
            self.window.select_tab("suggested")
        self._finish(f"The AI suggested {len(found)}. Pick one and press Use.")

    def _finish(self, status: str) -> None:
        if self.window is not None and self.window.winfo_exists():
            self.window.set_suggest_busy(False)
        self._tell(status)


__all__ = ["IDEAS_HELP", "STAR_HELP", "MotionIdeasHost", "MotionIdeasWindow"]
