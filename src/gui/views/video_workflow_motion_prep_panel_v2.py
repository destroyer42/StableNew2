"""Tk rendering of "Prepare Motion Source" (PR-VID-MOTION-210), folded into the Driving video card (VUX-7).

It is the card's Advanced part: the window inside the driver's own video, Motion timing, the Prepare buttons and
what was prepared.  It also holds the driver length choice the card makes (VUX-6), so the preparation, the
submission and a re-run all read one value.

Presentation only: every rule (what a result means, what the form carries, staleness, blocking)
lives in ``MotionPreparationSession``.  Preparing decodes video with FFmpeg, so it runs on a worker
owned by the existing ``ThreadRegistry``; every widget is read before the worker starts and every
update is marshalled back to the Tk thread through ``TkUiDispatcher``.  Closing the panel cancels a
running preparation.  The panel is optional by design: with nothing prepared the driving video is
used exactly as it always was.
"""

from __future__ import annotations

import base64
import tkinter as tk
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from tkinter import ttk
from typing import Any

from src.gui.ui_dispatcher import tk_dispatcher_for
from src.gui.view_contracts.video_experiment_contract import BackgroundWorkRunner, WorkOutcome
from src.gui.view_contracts.video_motion_prep_contract import (
    PREPARED_FIELD,
    STATE_IDLE,
    MotionPreparationSession,
    MotionPrepView,
    PreparationWork,
    PrepInputs,
)
from src.gui.widgets.responsive_wrap_v2 import bind_wraplength
from src.utils.thread_registry import get_thread_registry
from src.video.motion_source_preparation import PreparationOutcome

# What reading the tab's form can raise (a destroyed widget, a malformed snapshot).
_FORM_READ_ERRORS = (tk.TclError, AttributeError, KeyError, TypeError, ValueError)
_THUMB_CELL_WIDTH = 176  # a 160 px preview plus its gutter
_INTRO = (
    "Where the used part of the driving video starts and stops, in the video's own time. The result is a "
    "lossless copy that is frozen into the job; the original is never changed."
)
#: Motion timing: each label, and what the preparation's ``convert`` option is for it.
MOTION_TIMING = (("Real speed (recommended)", True), ("Frame for frame", False))
_DEFAULT_LENGTH = "fit_driver"


class WorkflowMotionPreparationPanel(ttk.Frame):
    """Prepare / preview / use a driving-video window; hidden when the workflow takes no clip."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        session: MotionPreparationSession,
        read_form: Callable[[], Mapping[str, Any]],
        on_change: Callable[[], None] | None = None,
        runner: BackgroundWorkRunner | None = None,
    ) -> None:
        super().__init__(master, style="Panel.TFrame", padding=(0, 4))
        self._session = session
        self._read_form = read_form
        self._on_change = on_change
        self._runner = runner
        self._closed = False
        self._photos: list[tk.PhotoImage] = []
        self._thumb_labels: list[ttk.Label] = []
        self._last_view: MotionPrepView | None = None
        #: V1-3: the frame a large driver is scaled down to cover, set by the driver panel.
        self.cover: tuple[int, int] | None = None
        #: VUX-6: the driver length mode of one clip (the card's choice, or a re-run's), by that clip's path.
        self._length: tuple[str, Mapping[str, Any]] | None = None
        #: V1-3: told when the operator (not the driver panel) edits the window, prepares or drops it.
        self.on_operator_edit: Callable[[], None] | None = None
        self._automatic_writes = 0
        self.bind("<Destroy>", self._on_destroy, add="+")
        self.columnconfigure(0, weight=1)

        self.intro_label = ttk.Label(
            self, text=_INTRO, style="Muted.TLabel", justify="left", wraplength=640
        )
        self.intro_label.grid(row=0, column=0, sticky="ew")
        bind_wraplength(self.intro_label)

        options = ttk.Frame(self, style="Panel.TFrame")
        options.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        self.start_var = tk.StringVar(value="0")
        self.end_var = tk.StringVar(value="")
        self.convert_var = tk.BooleanVar(value=False)
        ttk.Label(options, text="Start the driver from (s)", style="Dark.TLabel").pack(
            side="left", padx=(0, 4)
        )
        self.start_entry = ttk.Entry(
            options, textvariable=self.start_var, style="Dark.TEntry", width=8
        )
        self.start_entry.pack(side="left", padx=(0, 12))
        ttk.Label(options, text="Stop at (s, optional)", style="Dark.TLabel").pack(
            side="left", padx=(0, 4)
        )
        self.end_entry = ttk.Entry(options, textvariable=self.end_var, style="Dark.TEntry", width=8)
        self.end_entry.pack(side="left")
        timing = ttk.Frame(self, style="Panel.TFrame")
        timing.grid(row=2, column=0, sticky="w", pady=(6, 0))
        ttk.Label(timing, text="Motion timing", style="Dark.TLabel").pack(side="left", padx=(0, 6))
        self.timing_buttons: list[ttk.Radiobutton] = []
        for timing_label, convert in MOTION_TIMING:
            button = ttk.Radiobutton(
                timing,
                text=timing_label,
                value=convert,
                variable=self.convert_var,
                style="Dark.TRadiobutton",
            )
            button.pack(side="left", padx=(0, 8))
            self.timing_buttons.append(button)
        self.timing_var = tk.StringVar(value="")
        ttk.Label(timing, textvariable=self.timing_var, style="Muted.TLabel").pack(side="left")
        for variable in (self.start_var, self.end_var, self.convert_var):
            variable.trace_add("write", lambda *_args: self._on_edit())

        buttons = ttk.Frame(self, style="Panel.TFrame")
        buttons.grid(row=3, column=0, sticky="w", pady=(6, 0))
        self.prepare_button = ttk.Button(
            buttons, text="Prepare Motion Source", style="Dark.TButton", command=self._on_prepare
        )
        self.prepare_button.pack(side="left")
        self.cancel_button = ttk.Button(
            buttons, text="Cancel", style="Dark.TButton", command=self._on_cancel
        )
        self.cancel_button.pack(side="left", padx=(8, 0))
        self.clear_button = ttk.Button(
            buttons, text="Use original video", style="Dark.TButton", command=self._on_clear
        )
        self.clear_button.pack(side="left", padx=(8, 0))

        self.status_var = tk.StringVar(value="")
        self.using_var = tk.StringVar(value="")
        self.detail_var = tk.StringVar(value="")
        for row, variable, style in (
            (4, self.status_var, "Dark.TLabel"),
            (5, self.using_var, "Muted.TLabel"),
            (6, self.detail_var, "Dark.TLabel"),
        ):
            label = ttk.Label(self, textvariable=variable, style=style, justify="left")
            label.grid(row=row, column=0, sticky="ew", pady=(6, 0))
            bind_wraplength(label)
        self.frames_frame = ttk.Frame(self, style="Panel.TFrame")
        self.frames_frame.grid(row=7, column=0, sticky="ew", pady=(6, 0))
        self.frames_frame.bind("<Configure>", lambda _e: self._layout_frames(), add="+")
        self.refresh()

    # ------------------------------------------------------------------ requests (Tk thread)

    def _inputs(self) -> PrepInputs:
        form = dict(self._read_form())
        length = self._length_of(str(form.get("clip_path") or ""))
        return PrepInputs(
            available=bool(form.get("available")),
            unavailable_reason=str(form.get("unavailable_reason") or ""),
            workflow_id=str(form.get("workflow_id") or ""),
            workflow_version=str(form.get("workflow_version") or ""),
            frame_count=form.get("frame_count"),
            output_fps=form.get("output_fps"),
            clip_path=str(form.get("clip_path") or ""),
            start_text=self.start_var.get(),
            end_text=self.end_var.get(),
            convert=bool(self.convert_var.get()),
            cover=self.cover,
            length_mode=str(length.get("driver_length_mode") or _DEFAULT_LENGTH),
            driver_lead_in_s=length.get("driver_lead_in_s"),
        )

    # ------------------------------------------------------------------ driver length (VUX-6, chosen on the card)

    def _length_of(self, clip: str) -> Mapping[str, Any]:
        return self._length[1] if self._length is not None and self._length[0] == clip else {}

    def length_choice(self, clip: str) -> tuple[str, float | None]:
        """The length mode (and lead-in) that applies to ``clip``; the default for any other clip."""

        length = self._length_of(str(clip or ""))
        return (
            str(length.get("driver_length_mode") or _DEFAULT_LENGTH),
            length.get("driver_lead_in_s"),
        )

    def set_length_choice(self, clip: str, mode: str, lead_in_s: float | None = None) -> None:
        """Keep the card's choice for ``clip``.  Preparing it is the driver host's step."""

        if mode == _DEFAULT_LENGTH or not clip:
            self._length = None
        else:
            length: dict[str, Any] = {"driver_length_mode": mode}
            if lead_in_s is not None:
                length["driver_lead_in_s"] = lead_in_s
            self._length = (str(clip), length)
        self.refresh()

    def prepared_plan(self) -> Mapping[str, Any] | None:
        """The frame plan of a current (not stale) preparation, from its record; no file is read."""

        record = self._session.submission_fields().get(PREPARED_FIELD)
        plan = record.get("plan") if isinstance(record, Mapping) else None
        return plan if isinstance(plan, Mapping) else None

    @property
    def holds_a_window(self) -> bool:
        """Whether a preparation (or an attempt) exists whose window fields should be kept."""

        return self._session.state != STATE_IDLE

    def _adopt_form(self) -> bool:
        """Hand the session the current form; False when it could not be read."""

        try:
            self._session.refresh(self._inputs())
        except _FORM_READ_ERRORS:
            return False
        return True

    def refresh(self) -> None:
        """Adopt the current form (cheap: no file is read) and redraw."""

        if self._closed or not self._adopt_form():
            return  # an unreadable form leaves what is displayed as it is
        self.render()

    def _on_edit(self) -> None:
        """An option changed here: what the form carries may have changed (a result may be stale)."""

        self._operator_edited()
        self.refresh()
        if self._on_change is not None and not self._closed:
            self._on_change()

    @contextmanager
    def _automatic(self) -> Iterator[None]:
        self._automatic_writes += 1
        try:
            yield
        finally:
            self._automatic_writes -= 1

    def _operator_edited(self) -> None:
        if not self._automatic_writes and self.on_operator_edit is not None:
            self.on_operator_edit()

    def prepare_automatically(
        self, *, convert: bool = True, start: str | None = None, keep_window: bool = False
    ) -> None:
        """V1-3: prepare from the start time shown, to the planned length, at the workflow's rate (``convert``),
        replacing any run for older inputs.  The driver panel calls this; it is not an operator edit.
        ``keep_window`` leaves start, stop and Motion timing as they are (VUX-7: a length choice)."""

        if self._closed:
            return
        with self._automatic():
            if not keep_window:
                if start is not None:
                    self.start_var.set(start)
                self.end_var.set("")
                self.convert_var.set(convert)
            self._session.clear()
            self._start_preparation()
        if self._on_change is not None:
            self._on_change()

    def drop(self) -> None:
        """V1-3: forget any preparation (the driver panel could not read the new clip); not an operator edit."""

        if self._closed:
            return
        self._session.clear()
        self.render()

    def submission_fields(self) -> dict[str, Any]:
        """The extra form keys a submission must carry (the record, a blocker, or nothing)."""

        self._adopt_form()
        return self._session.submission_fields()

    def set_window(
        self,
        *,
        start: float,
        end: float | None,
        convert: bool,
        length: Mapping[str, Any] | None = None,
    ) -> None:
        """Fill in the window a re-run reproduces (V1-2); the operator can still change it.

        ``length`` holds the driver length fields the job ran with (empty for the default)."""

        self._length = None
        if length:
            self._length = (str(dict(self._read_form()).get("clip_path") or ""), dict(length))
        with self._automatic():
            self.start_var.set(f"{start:g}")
            self.end_var.set("" if end is None else f"{end:g}")
            self.convert_var.set(bool(convert))
            self.refresh()

    def adopt_record(self, record: Mapping[str, Any], message: str) -> None:
        """Show and use a frozen, verified prepared record as if it had just been prepared (V1-2)."""

        outcome = PreparationOutcome(status="prepared", message=message, record=dict(record))
        self._session.adopt(self._inputs(), outcome)
        self.render()

    def prepare(self) -> None:
        """Start preparing now, exactly as the Prepare button does (a worker; never on the Tk thread)."""

        self._on_prepare()

    def _on_prepare(self) -> None:
        if self._closed:
            return
        self._operator_edited()
        self._start_preparation()

    def _start_preparation(self) -> None:
        work = self._session.begin(self._inputs())  # every Tk read happens before the worker starts
        self.render()
        if work is not None:
            self._start(work)

    def _on_cancel(self) -> None:
        self._operator_edited()
        self._session.cancel()
        self.render()

    def _on_clear(self) -> None:
        self._operator_edited()
        self._length = None  # "Use original video" drops the length mode with the prepared clip
        self._session.clear()
        self.render()
        if self._on_change is not None:
            self._on_change()

    # ------------------------------------------------------------------ off-thread work

    def _work_runner(self) -> BackgroundWorkRunner:
        if self._runner is None:
            dispatcher = tk_dispatcher_for(self)
            self._runner = BackgroundWorkRunner(
                spawn=lambda name, target: get_thread_registry().spawn(
                    target=target,
                    name=name,
                    daemon=False,
                    purpose="Prepare a driving video with FFmpeg without blocking Tk",
                ),
                dispatch=dispatcher.invoke,
            )
        return self._runner

    def _start(self, work: PreparationWork) -> None:
        self._work_runner().start(
            f"VideoMotionPreparation-{id(self)}",
            lambda: self._session.run(work),
            lambda outcome: self._deliver(lambda: self._finish(work, outcome)),
        )

    def _deliver(self, finish: Callable[[], None]) -> None:
        """Run ``finish`` on the Tk thread unless the panel was torn down meanwhile."""

        if self._closed:
            return
        try:
            if not self.winfo_exists():
                return
            finish()
        except tk.TclError:
            pass  # the widget tree is going away; there is nothing left to update

    def _finish(self, work: PreparationWork, outcome: WorkOutcome) -> None:
        self._session.finish(work, outcome)
        self.render()
        if self._on_change is not None:
            self._on_change()

    def _on_destroy(self, event: Any = None) -> None:
        if event is None or event.widget is self:
            self._closed = True
            self._session.close()  # cancels a running preparation and drops its late result

    # ------------------------------------------------------------------ rendering (Tk thread)

    def render(self) -> None:
        view = self._session.view()
        self._last_view = view
        if not view.visible:
            self.grid_remove()  # the selected workflow takes no driving video: nothing to offer
            return
        self.grid()
        self.status_var.set(view.status)
        self.using_var.set(view.using)
        detail = [*view.identity_lines]
        if view.explanation_lines:
            detail.append("")
            detail.extend(view.explanation_lines)
        self.detail_var.set("\n".join(detail))
        self.timing_var.set(view.fps_label)
        self.prepare_button.configure(state="normal" if view.can_prepare else "disabled")
        self.cancel_button.configure(state="normal" if view.can_cancel else "disabled")
        self.clear_button.configure(state="normal" if view.can_clear else "disabled")
        entry_state = "normal" if view.available and view.state != "running" else "disabled"
        for entry in (self.start_entry, self.end_entry):
            entry.configure(state=entry_state)
        for button in self.timing_buttons:
            button.configure(state=entry_state)
        self._render_frames(view)

    def _photo(self, png: bytes | None) -> tk.PhotoImage | None:
        if not png:
            return None
        try:
            photo = tk.PhotoImage(data=base64.b64encode(png).decode("ascii"))
        except tk.TclError:
            return None
        self._photos.append(photo)  # a PhotoImage with no Python reference is garbage collected
        return photo

    def _render_frames(self, view: MotionPrepView) -> None:
        for label in self._thumb_labels:
            label.destroy()
        self._thumb_labels = []
        self._photos = []
        for frame in view.frames:
            photo = self._photo(frame.png_bytes)
            if photo is None:
                continue
            self._thumb_labels.append(
                ttk.Label(
                    self.frames_frame,
                    image=photo,
                    text=frame.caption,
                    compound="top",
                    style="Dark.TLabel",
                    wraplength=_THUMB_CELL_WIDTH,
                )
            )
        if self._thumb_labels:
            self.frames_frame.grid()
        else:
            self.frames_frame.grid_remove()
        self._layout_frames()

    def _layout_frames(self) -> None:
        """Wrap the thumbnails to the width the panel is actually given."""

        if not self._thumb_labels:
            return
        width = max(self.frames_frame.winfo_width(), _THUMB_CELL_WIDTH)
        columns = max(1, width // _THUMB_CELL_WIDTH)
        for index, label in enumerate(self._thumb_labels):
            label.grid(row=index // columns, column=index % columns, sticky="nw", padx=(0, 8))

    @property
    def last_view(self) -> MotionPrepView | None:
        return self._last_view


__all__ = ["MOTION_TIMING", "WorkflowMotionPreparationPanel"]
