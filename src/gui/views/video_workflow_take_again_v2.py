"""Re-run with tweaks on a Storyboard take (PHONE-AGAIN-TAKES-3): the small tweak dialog and its off-Tk work.

A single clip's *Re-run with tweaks* fills the Video Workflow form.  A Storyboard take is not a single clip: its remake is
one more take of the same shot from the same start frame, queued through the same Tk-free core the phone uses
(``src.controller.take_again``).  :class:`TakeAgainHost` reads the take on a worker owned by the ``ThreadRegistry``; a
clip that is no take goes to the ``fallback`` (the single-clip Re-run) untouched.  The owner then chooses between the
original and the new take in the Storyboard compare window.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Mapping
from tkinter import ttk
from typing import Any

from src.controller.continue_clip import ClipContinuation, ContinueRefused, branched_take
from src.controller.take_again import (
    TakeAgainRefused,
    remake_of,
    remake_take,
    prune_remakes,
    remember_remake,
    take_change,
)
from src.gui.ui_dispatcher import tk_dispatcher_for
from src.gui.view_contracts.background_work import pooled_spawn
from src.gui.view_contracts.video_experiment_contract import BackgroundWorkRunner, WorkOutcome
from src.video.motion_intent import compose_prompt
from src.video.scene_prompt_clean import typed_video_words
from src.video.sequence_plan import ROOT_PARENT
from src.video.storyboard import StoryboardError

TITLE = "Again with changes on this take"


def _typed(entered: str, own: str | None) -> tuple[str, bool]:
    """A field as it will be read, and whether picture-prompt syntax was removed. The take's own text stays as it is."""

    box = " ".join(entered.split())
    if box == " ".join((own or "").split()):
        return box, False
    words = " ".join(typed_video_words(box).split())
    return words, words != box


def sent_words(clip: ClipContinuation, entered: Mapping[str, str]) -> str:
    """What is sent instead of the boxes' text, one line each; empty when the words go as written."""

    prompt, prompt_cleaned = _typed(entered.get("prompt", ""), clip.prompt)
    motion, motion_cleaned = _typed(entered.get("motion", ""), clip.motion_phrase)
    negative, negative_cleaned = _typed(entered.get("negative", ""), clip.negative_prompt)
    lines = []
    if prompt_cleaned or motion_cleaned:
        lines.append(f"Sends: {compose_prompt(prompt or clip.prompt, motion)}")
    if negative_cleaned:
        lines.append(f"Avoid sends: {negative or clip.negative_prompt or 'the engine default'}")
    return "\n".join(lines)


def dialog_values(
    clip: ClipContinuation, entered: Mapping[str, str], take_motion: bool
) -> tuple[dict[str, Any], str | None]:
    """The tweaks the dialog's text fields ask for (only what differs from the take) and the seed text (``None``: new).

    Raises :class:`TakeAgainRefused` for a length that is not a number.
    """

    values: dict[str, Any] = {}
    prompt = _typed(str(entered.get("prompt", "")), clip.prompt)[0]
    if prompt and prompt != " ".join((clip.prompt or "").split()):
        values["prompt"] = prompt
    motion = _typed(str(entered.get("motion", "")), clip.motion_phrase)[0]
    if motion != " ".join((clip.motion_phrase or "").split()):
        values["motion"] = motion
    negative = _typed(str(entered.get("negative", "")), clip.negative_prompt)[0]
    if negative and negative != " ".join((clip.negative_prompt or "").split()):
        values["negative"] = negative
    length = str(entered.get("seconds", "")).strip()
    if length and not take_motion and clip.seconds is not None:
        try:
            wanted = float(length)
        except ValueError as error:
            raise TakeAgainRefused("The length is a number of seconds.") from error
        if wanted <= 0:
            raise TakeAgainRefused("The length is a number of seconds.")
        if round(wanted, 1) != round(clip.seconds, 1):
            values["duration_seconds"] = wanted
    seed = str(entered.get("seed", "")).strip()
    return values, (seed or None)


class TakeAgainDialog(tk.Toplevel):
    """The take's own prompt, motion words, negative prompt, length and seed, to adjust; OK queues the remake."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        clip: ClipContinuation,
        take_motion: bool,
        on_ok: Callable[[Mapping[str, str]], None],
    ) -> None:
        super().__init__(parent)
        self.title(TITLE)
        self._on_ok = on_ok
        self.vars: dict[str, tk.StringVar] = {
            "prompt": tk.StringVar(value=clip.prompt or ""),
            "motion": tk.StringVar(value=clip.motion_phrase or ""),
            "negative": tk.StringVar(value=clip.negative_prompt or ""),
            "seconds": tk.StringVar(value="" if clip.seconds is None else f"{clip.seconds:g}"),
            "seed": tk.StringVar(value=""),
        }
        self.message = tk.StringVar(
            value="The new take is made beside this one; you then choose which to keep."
        )
        frame = ttk.Frame(self, padding=10)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)
        rows = [
            ("prompt", "Scene prompt"),
            ("motion", "Motion words"),
            ("negative", "Avoid"),
            ("seconds", "Length (seconds)"),
            ("seed", "Seed (blank: a new one)"),
        ]
        self.entries: dict[str, ttk.Entry] = {}
        for row, (key, label) in enumerate(rows):
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", padx=(0, 8), pady=2)
            entry = ttk.Entry(frame, textvariable=self.vars[key], width=60)
            entry.grid(row=row, column=1, sticky="ew", pady=2)
            self.entries[key] = entry
        if take_motion or clip.seconds is None:
            self.entries["seconds"].configure(state="disabled")
        self.sent = tk.StringVar(value="")
        ttk.Label(frame, textvariable=self.sent, wraplength=460).grid(
            row=len(rows), column=0, columnspan=2, sticky="w", pady=(6, 0)
        )
        for key in ("prompt", "motion", "negative"):
            self.vars[key].trace_add(
                "write", lambda *_: self.sent.set(sent_words(clip, self.entered()))
            )
        ttk.Label(frame, textvariable=self.message, wraplength=460).grid(
            row=len(rows) + 1, column=0, columnspan=2, sticky="w", pady=(6, 0)
        )
        buttons = ttk.Frame(frame)
        buttons.grid(row=len(rows) + 2, column=0, columnspan=2, sticky="e", pady=(8, 0))
        self.ok_button = ttk.Button(buttons, text="Make again", command=self.accept)
        self.ok_button.pack(side="left", padx=2)
        self.cancel_button = ttk.Button(buttons, text="Cancel", command=self.destroy)
        self.cancel_button.pack(side="left", padx=2)

    def entered(self) -> dict[str, str]:
        return {key: var.get() for key, var in self.vars.items()}

    def accept(self) -> None:
        self._on_ok(self.entered())


class TakeAgainHost:
    """One take at a time: a newer request supersedes an unfinished read."""

    def __init__(
        self,
        widget: tk.Misc,
        *,
        service: Callable[[], Any],
        on_queued: Callable[[Any], None],
        on_refused: Callable[[str], None],
        on_status: Callable[[str], None],
        ask: Callable[..., Any] | None = None,
        runner: BackgroundWorkRunner | None = None,
    ) -> None:
        self._widget = widget
        self._service = service
        self._on_queued = on_queued
        self._on_refused = on_refused
        self._on_status = on_status
        self._ask = ask or TakeAgainDialog
        self._runner = runner
        self._token = 0
        self.queueing = False
        self.dialog: Any = None

    def _work_runner(self) -> BackgroundWorkRunner:
        if self._runner is None:
            dispatcher = tk_dispatcher_for(self._widget)
            self._runner = BackgroundWorkRunner(
                spawn=pooled_spawn("Read or queue a Storyboard take's remake without blocking Tk"),
                dispatch=lambda fn: dispatcher.invoke(lambda: self._deliver(fn)),
            )
        return self._runner

    def _deliver(self, finish: Callable[[], None]) -> None:
        try:
            if self._widget.winfo_exists():
                finish()
        except tk.TclError:
            pass  # the tab is going away

    def open(self, job_id: str, fallback: Callable[[str], None]) -> None:
        """Open the tweak dialog when ``job_id`` is a Storyboard take; otherwise hand it to ``fallback``."""

        self._token += 1
        token = self._token
        try:
            service = self._service()
        except (AttributeError, RuntimeError):
            fallback(job_id)  # no Storyboard service: nothing here can be a take
            return

        def work() -> WorkOutcome:
            return WorkOutcome(value=remake_of(service, job_id))

        def finish(outcome: WorkOutcome) -> None:
            if token != self._token:
                return
            clip = outcome.value
            if outcome.error or not isinstance(clip, ClipContinuation):
                fallback(
                    job_id
                )  # no take (or unreadable here): the single clip's own Re-run answers
                return
            self._show(service, clip)

        self._work_runner().start("video-take-again-open", work, finish)

    def _show(self, service: Any, clip: ClipContinuation) -> None:
        try:
            _tree, take = branched_take(service, clip)
        except (
            ContinueRefused,
            StoryboardError,
            OSError,
            ValueError,
        ) as error:  # a vanished take is told to the operator, never a crash
            self._on_refused(f"Again with changes is not available: {error}")
            return
        self.dialog = self._ask(
            self._widget,
            clip=clip,
            take_motion=take.motion is not None,
            on_ok=lambda entered: self.queue(service, clip, take, entered),
        )

    def queue(
        self, service: Any, clip: ClipContinuation, take: Any, entered: Mapping[str, str]
    ) -> None:
        if self.queueing:
            return
        try:
            values, seed = dialog_values(clip, entered, take.motion is not None)
            change = take_change(clip, take, values, seed=seed)
        except TakeAgainRefused as refusal:
            self._on_refused(str(refusal))
            return
        self.queueing = True
        self._on_status("Queueing the new take...")

        def work() -> WorkOutcome:
            prune_remakes(service)  # on the worker: it reads Storyboards and jobs
            return WorkOutcome(value=remake_take(service, clip, change))

        def finish(outcome: WorkOutcome) -> None:
            self.queueing = False
            if outcome.error or outcome.value is None:
                self._on_refused(f"Not queued: {outcome.error or 'nothing was queued'}")
                return
            result = outcome.value
            if clip.parent_id != ROOT_PARENT and result.take_ids:
                remember_remake(clip.storyboard_id, clip.parent_id, result.take_ids[0])
            dialog, self.dialog = self.dialog, None
            if dialog is not None and hasattr(dialog, "destroy"):
                dialog.destroy()
            self._on_queued(result)

        self._work_runner().start("video-take-again-queue", work, finish)


def announce_queued(tab: Any, result: Any) -> None:
    """Tell the Video Workflow tab's operator where the new take went and how to choose."""

    message = (
        f"Queued new take {', '.join(result.job_ids)} in Storyboard '{result.tree.title}'. "
        "When it finishes, open the Storyboard tab and choose Compare remake to keep the original, "
        "the new take, both or neither."
    )
    tab.status_var.set(message)
    tab.submission_notice.show_queued(message, on_view_queue=tab._on_view_queue)


__all__ = ["announce_queued", "TITLE", "TakeAgainDialog", "TakeAgainHost", "dialog_values"]
