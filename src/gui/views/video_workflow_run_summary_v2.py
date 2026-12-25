"""The Run summary bar of the Video Workflow tab: what will run, and the one Queue (VIDEO-UX, VUX-2).

``docs/work_packages/VIDEO-UX_video_workflow_redesign.md`` section 4.9.  The bar sticks to the bottom of the Create
view.  Its first line says what Queue will submit and holds the only **Preview plan** and **Queue** buttons, the
ComfyUI chip (runtime readiness, which opens today's panel), the source readiness chip and **Why?**; the second line is the
block or warning that applies, then the status; the third names the source; under them is the inline "Queued … View
in queue" notice.

:func:`queue_route` is the precedence the one Queue follows.  Each route is one of today's submissions and nothing
else: the tab calls ``submit_video_workflow_job``, the batch session, the Continue facade, the sequence panel or the
experiment submission, exactly as the four old Queue buttons did.  Presentation only; nothing here builds a job.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk
from typing import Any, Final

from src.gui.tooltip import attach_tooltip
from src.gui.view_contracts.video_driver_card_contract import (
    SEGMENT_AGAIN,
    SEGMENT_DRIVER,
    SEGMENT_STILL,
    DriverLengthView,
    TwoShotView,
)
from src.gui.view_contracts.video_runtime_readiness_contract import (
    STATE_ERROR,
    STATE_IDLE,
    STATE_LOADING,
    RuntimeReadinessView,
)
from src.gui.widgets.responsive_wrap_v2 import bind_wraplength
from src.gui.widgets.submission_notice_v2 import SubmissionNotice
from src.video.motion_source_plan import (
    LENGTH_FIT_DRIVER,
    LENGTH_HOLD,
    LENGTH_LEAD_IN,
    LENGTH_LOOP,
    LENGTH_PING_PONG,
    LENGTH_SLOW,
)
from src.video.workflow_tasks import TASK_CONTINUE, TASK_SEQUENCE

#: Prompt-only, Follow a driving video, Start & end image: ``submit_video_workflow_job``.
ROUTE_SINGLE: Final = "single"
#: Several images: the batch session's submission (the old "Queue Batch" / "Queue N Videos").
ROUTE_BATCH: Final = "batch"
#: Continue a clip: the Continue facade (``continue_host.queue``).
ROUTE_CONTINUE: Final = "continue"
#: Multi-shot: the sequence panel's submission (the old "Queue Sequence").
ROUTE_SEQUENCE: Final = "sequence"
#: Try variants on: the experiment submission (the old "Queue Experiment").
ROUTE_VARIANTS: Final = "variants"

QUEUE_LABEL: Final = "Queue"
PREVIEW_LABEL: Final = "Preview plan"
#: The status of a bar with nothing else to say while Queue is on; only the bar writes or clears it (UXM-01).
READY_STATUS: Final = "Ready to queue a workflow-driven video job."
QUEUE_TOOLTIP: Final = (
    "Queue what the line beside this button describes. Nothing runs until you press it, and the queue runs it "
    "after the work already queued."
)
PREVIEW_TOOLTIP: Final = "Freeze and show the plan Queue would submit (prepared pictures and the seed); nothing is queued."
RUNTIME_CHIP_TOOLTIP: Final = (
    "ComfyUI readiness for the selected engine. Click to show or hide the details."
)


def queue_route(task_id: str, *, several_images: bool, variants: bool = False) -> str:
    """Which of today's submissions the one Queue calls: continue frame > sequence > image list > variants > image."""

    if task_id == TASK_CONTINUE:
        return ROUTE_CONTINUE
    if task_id == TASK_SEQUENCE:
        return ROUTE_SEQUENCE
    if several_images:
        return ROUTE_BATCH
    if variants:
        return ROUTE_VARIANTS
    return ROUTE_SINGLE


def two_shot_summary(
    view: TwoShotView, *, driver_name: str, driven_experimental: bool
) -> tuple[str, str, str]:
    """The engine, length and driver parts of a two-shot clip (VUX-9f), for example ``Animate-2 → TI2V-5B``,
    ``6.7 s`` and ``driver 'dance' then prompt 3.4 s``.  Without a plan (refused) the lengths are left out."""

    assert view.pairing is not None
    mark = " ⚠" if driven_experimental else ""
    engines = f"{view.pairing.driven_label}{mark} → {view.pairing.prompt_label}"
    driver = f"driver '{driver_name}'" if driver_name else "no driving video"
    if view.plan is None:
        return engines, "", driver
    return (
        engines,
        f"{view.plan.total_seconds:.1f} s",
        f"{driver} then prompt {view.prompt_seconds:.1f} s",
    )


_ASPECTS: Final = ((1, 1), (3, 4), (4, 3), (2, 3), (3, 2), (4, 5), (5, 4), (9, 16), (16, 9))


def seconds_text(seconds: float) -> str:
    """``5 s`` or ``3.4 s``, as the summary line writes a length."""

    return f"{round(seconds, 1):g} s"


def aspect_label(width: int, height: int) -> str:
    """``3:4`` for a size within 3 % of a common shape, else ``W×H``."""

    if width <= 0 or height <= 0:
        return ""
    for across, down in _ASPECTS:
        if abs((width / height) / (across / down) - 1) <= 0.03:
            return f"{across}:{down}"
    return f"{width}×{height}"


def driver_summary(name: str, view: DriverLengthView | None, *, mirrored: bool) -> list[str]:
    """The driving video's parts: ``driver 'walk' looped ×2`` and ``mirrored``."""

    if not name:
        return []
    text = f"driver '{name}'"
    mode = view.selected if view is not None else LENGTH_FIT_DRIVER
    timeline = view.timeline if view is not None else None
    segments = timeline.segments if timeline is not None else ()
    if mode == LENGTH_LOOP:
        passes = sum(1 for part in segments if part.kind in (SEGMENT_DRIVER, SEGMENT_AGAIN))
        text += f" looped ×{passes}" if passes > 1 else " looped"
    elif mode == LENGTH_PING_PONG:
        text += " back and forth"
    elif mode == LENGTH_HOLD:
        text += " held"
    elif mode == LENGTH_SLOW:
        text += " slowed"
    elif mode == LENGTH_LEAD_IN and timeline is not None and timeline.fps:
        still = sum(part.frames for part in segments if part.kind == SEGMENT_STILL)
        text += f" starts at {seconds_text(still / timeline.fps)}"
    return [text, "mirrored"] if mirrored else [text]


def runtime_chip_text(view: RuntimeReadinessView | None) -> str:
    """The ComfyUI chip's words for a readiness view; empty while nothing is selected (the chip then hides)."""

    if view is None or view.state == STATE_IDLE:
        return ""
    if view.state == STATE_LOADING or (view.busy and not view.rows):
        return "Checking ComfyUI…"
    if view.state == STATE_ERROR:
        return "ComfyUI not checked · Details"
    if view.block_reason:
        return "ComfyUI not set up · Fix" if view.repair_available else "ComfyUI blocked · Details"
    return "ComfyUI ready"


class RunSummaryBar(ttk.Frame):
    """The sticky bar under the cards: summary, chips, Preview plan and the one Queue, then block and status."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        status_var: tk.StringVar,
        block_var: tk.StringVar,
        source_var: tk.StringVar,
        on_queue: Callable[[], None],
        on_preview: Callable[[], None],
        on_runtime_chip: Callable[[], None],
        on_readiness_chip: Callable[[], None],
        reasons_var: tk.StringVar,
        on_why: Callable[[], None],
        **kwargs: Any,
    ) -> None:
        super().__init__(master, style="Panel.TFrame", padding=8, **kwargs)
        self.columnconfigure(0, weight=1)
        self.summary_var = tk.StringVar(master=self, value="")
        self.summary_label = ttk.Label(
            self, textvariable=self.summary_var, style="Dark.TLabel", justify="left"
        )
        self.summary_label.grid(row=0, column=0, sticky="ew")
        bind_wraplength(self.summary_label)
        actions = ttk.Frame(self, style="Panel.TFrame")
        actions.grid(row=0, column=1, sticky="e", padx=(8, 0))
        self.actions = actions
        # VUX-8: each automatic choice and its reason, from the line that says what will run.
        self.why_button = ttk.Button(actions, text="Why?", style="Dark.TButton", command=on_why)
        self.why_button.pack(side="left", padx=(0, 8))
        attach_tooltip(self.why_button, "Show each automatic choice and why it was made.")
        self.runtime_chip = ttk.Button(
            actions, text="", style="Dark.TButton", command=on_runtime_chip
        )
        self.runtime_chip_tooltip = attach_tooltip(self.runtime_chip, RUNTIME_CHIP_TOOLTIP)
        self.readiness_chip = ttk.Button(
            actions, text="Source: none selected", style="Dark.TButton", command=on_readiness_chip
        )
        self.readiness_chip.pack(side="left", padx=(0, 8))
        self.readiness_chip_tooltip = attach_tooltip(
            self.readiness_chip,
            "Source and motion readiness at a glance. Click to open the details beside the form.",
        )
        self.preview_button = ttk.Button(
            actions, text=PREVIEW_LABEL, style="Dark.TButton", command=on_preview
        )
        self.preview_tooltip = attach_tooltip(self.preview_button, PREVIEW_TOOLTIP)
        self.queue_button = ttk.Button(
            actions, text=QUEUE_LABEL, style="Primary.TButton", command=on_queue
        )
        self.queue_button.pack(side="left")
        self.queue_tooltip = attach_tooltip(self.queue_button, QUEUE_TOOLTIP)
        lines = ttk.Frame(self, style="Panel.TFrame")
        lines.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        lines.columnconfigure(1, weight=1)
        self.block_label = ttk.Label(lines, textvariable=block_var, style="Muted.TLabel")
        self.block_tooltip = attach_tooltip(self.block_label, "")
        self.status_label = ttk.Label(
            lines, textvariable=status_var, style="Dark.TLabel", justify="left"
        )
        self.status_label.grid(row=0, column=1, sticky="ew")
        bind_wraplength(self.status_label)
        self._block_var = block_var
        self._status_var = status_var
        # PR-GUI-110: what the job will read stays in view (VUX-3 replaces it with the Source card's badge).
        self.source_label = ttk.Label(
            self, textvariable=source_var, style="Muted.TLabel", justify="left"
        )
        self.source_label.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(2, 0))
        bind_wraplength(self.source_label)
        # Inline, non-modal feedback for Queue: a failure stays visible until dismissed or the next attempt; an
        # accepted job is acknowledged with a "View in queue" action instead of a blocking dialog.
        self.submission_notice = SubmissionNotice(self)
        self.submission_notice.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        self.reasons_label = ttk.Label(
            self, textvariable=reasons_var, style="Muted.TLabel", justify="left"
        )
        self.reasons_label.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        bind_wraplength(self.reasons_label)
        self.reasons_label.grid_remove()

    def set_summary(self, text: str) -> None:
        self.summary_var.set(text)

    def set_block(self, text: str, detail: str) -> None:
        """The reason Queue is off, or the warning Queue accepts, before the status (hidden when empty)."""

        self._block_var.set(text)
        self.block_tooltip.text = detail or text
        if text:
            self.block_label.grid(row=0, column=0, sticky="w", padx=(0, 12))
        else:
            self.block_label.grid_remove()

    def set_queue_enabled(self, enabled: bool) -> None:
        self.queue_button.configure(state="normal" if enabled else "disabled")
        # Never "ready" beside the reason Queue is off; any other message stays (it answers something just done).
        status = self._status_var.get()
        if enabled and not status:
            self._status_var.set(READY_STATUS)
        elif not enabled and status == READY_STATUS:
            self._status_var.set("")

    def show_preview(self, shown: bool) -> None:
        if shown and not self.preview_button.winfo_manager():
            self.preview_button.pack(side="left", padx=(0, 8), before=self.queue_button)
        elif not shown:
            self.preview_button.pack_forget()

    def set_runtime_chip(self, text: str) -> None:
        if text:
            self.runtime_chip.configure(text=text)
            if not self.runtime_chip.winfo_manager():
                self.runtime_chip.pack(side="left", padx=(0, 8), before=self.readiness_chip)
        else:
            self.runtime_chip.pack_forget()


__all__ = [
    "PREVIEW_LABEL",
    "QUEUE_LABEL",
    "READY_STATUS",
    "ROUTE_BATCH",
    "ROUTE_CONTINUE",
    "ROUTE_SEQUENCE",
    "ROUTE_SINGLE",
    "ROUTE_VARIANTS",
    "RunSummaryBar",
    "aspect_label",
    "driver_summary",
    "queue_route",
    "runtime_chip_text",
    "seconds_text",
    "two_shot_summary",
]
