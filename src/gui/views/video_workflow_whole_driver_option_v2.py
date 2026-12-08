"""The "follow the whole driving video" option of the Driving video card (ANIM-LONG).

Presentation only.  Shown on the Follow a driving video task for an engine that has a longer-clip form (Animate-2 1.4.0):

* "Follow the whole driving video" (off): the driver's length up to about 20 s is followed as parts of at most 121
  frames, each started from the last frame of the one before and re-anchored on the picture;
* "Blend across joins": a few frames of dissolve at each join (0 = hard cut);
* "Use the pose cache" (off): the same engine with the WanAnimate2Cache node, for a single clip or every part.

The planner is ``src/video/whole_driver_plan.py``; the tab queues (``_queue_whole_driver``) and swaps the engine
version for the cache.  Nothing here builds a job or talks to a backend.  The choice lasts while the task does.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any

from src.gui.ui_dispatcher import tk_dispatcher_for
from src.gui.view_contracts.video_driver_card_contract import (
    POSE_CACHE_NOTE,
    WHOLE_DRIVER_NOTE,
    WholeDriverView,
    whole_driver_view,
)
from src.gui.view_contracts.video_experiment_contract import BackgroundWorkRunner
from src.gui.widgets.responsive_wrap_v2 import bind_wraplength
from src.utils.thread_registry import get_thread_registry
from src.video.motion_alignment_lineup import ALIGNED_MAX_PART_FRAMES
from src.video.whole_driver_plan import MAX_JOIN_BLEND_FRAMES


class WholeDriverOption(ttk.Frame):
    """Follow the whole driver, the join blend and the pose cache, hidden unless the engine offers them."""

    def __init__(self, master: tk.Misc, tab: Any) -> None:
        super().__init__(master, style="Panel.TFrame")
        self._tab = tab
        self.columnconfigure(0, weight=1)
        self.view = WholeDriverView()
        #: Test seam: the runner that prepares the parts and queues the job off the Tk thread.
        self.runner: BackgroundWorkRunner | None = None
        self.enabled_var = tk.BooleanVar(tab, value=False)
        self.cache_var = tk.BooleanVar(tab, value=False)
        self.blend_var = tk.StringVar(tab, value="0")
        self.line_var = tk.StringVar(tab, value="")
        self.advisory_var = tk.StringVar(tab, value="")
        self.toggle = ttk.Checkbutton(
            self,
            text="Follow the whole driving video (up to about 20 s)",
            variable=self.enabled_var,
            command=self._on_changed,
            style="Dark.TCheckbutton",
        )
        self.toggle.grid(row=0, column=0, sticky="w")
        self.body = body = ttk.Frame(self, style="Panel.TFrame")
        body.grid(row=1, column=0, sticky="ew", padx=(20, 0))
        body.columnconfigure(0, weight=1)
        row = ttk.Frame(body, style="Panel.TFrame")
        row.grid(row=0, column=0, sticky="w")
        ttk.Label(
            row, text="Blend across joins (frames, 0 = a hard cut)", style="Dark.TLabel"
        ).pack(side="left", padx=(0, 6))
        self.blend_spin = ttk.Spinbox(
            row,
            from_=0,
            to=MAX_JOIN_BLEND_FRAMES,
            width=4,
            textvariable=self.blend_var,
            command=self._on_changed,
            style="Dark.TSpinbox",
        )
        self.blend_spin.pack(side="left")
        for sequence in ("<Return>", "<FocusOut>"):
            self.blend_spin.bind(sequence, self._on_changed, add="+")
        line = ttk.Label(body, textvariable=self.line_var, style="Muted.TLabel", justify="left")
        line.grid(row=1, column=0, sticky="ew", pady=(4, 0))
        bind_wraplength(line)
        advisory = ttk.Label(
            body, textvariable=self.advisory_var, style="Muted.TLabel", justify="left"
        )
        advisory.grid(row=2, column=0, sticky="ew")
        bind_wraplength(advisory)
        self.cache_toggle = ttk.Checkbutton(
            self,
            text="Use the pose cache (about 32 GB of RAM)",
            variable=self.cache_var,
            command=self._on_changed,
            style="Dark.TCheckbutton",
        )
        self.cache_toggle.grid(row=2, column=0, sticky="w", pady=(4, 0))
        note = ttk.Label(self, text=POSE_CACHE_NOTE, style="Muted.TLabel", justify="left")
        note.grid(row=3, column=0, sticky="ew", padx=(20, 0))
        bind_wraplength(note)
        self.cache_note = note
        self.body.grid_remove()

    # ------------------------------------------------------------------ what the operator chose

    @property
    def cache_wanted(self) -> bool:
        return bool(self.cache_var.get())

    @property
    def join_blend_frames(self) -> int:
        """The blend as typed (a bad entry reads as ``-1`` so the planner refuses it with its own words)."""

        text = self.blend_var.get().strip() or "0"
        try:
            return int(text)
        except ValueError:
            return -1

    def reset(self) -> None:
        """Leaving the task, a restore or a re-run: nothing becomes a long clip or a cache run by itself."""

        self.enabled_var.set(False)
        self.cache_var.set(False)
        self.blend_var.set("0")
        self.refresh()

    def work_runner(self) -> BackgroundWorkRunner:
        if self.runner is None:
            dispatcher = tk_dispatcher_for(self)
            self.runner = BackgroundWorkRunner(
                spawn=lambda name, target: get_thread_registry().spawn(
                    target=target,
                    name=name,
                    daemon=False,
                    purpose="Prepare the parts of a whole-driver clip with FFmpeg without blocking Tk",
                ),
                dispatch=dispatcher.invoke,
            )
        return self.runner

    def _on_changed(self, _event: Any = None) -> None:
        self._tab._on_whole_driver_changed()

    # ------------------------------------------------------------------ planning (Tk thread)

    def refresh(self) -> WholeDriverView:
        """Read the driver and the form, plan the option and show it (cheap: no file is read)."""

        offered, cache_offered = self._tab._whole_driver_offers()
        enabled = bool(self.enabled_var.get()) and offered
        plan, refusal = None, ""
        if enabled:
            plan, refusal = self._plan()
        self.view = whole_driver_view(
            offered=offered,
            cache_offered=cache_offered,
            enabled=enabled,
            cache=bool(self.cache_var.get()),
            blend_frames=self.join_blend_frames,
            plan=plan,
            refusal=refusal,
        )
        self._show()
        return self.view

    def _plan(self) -> tuple[Any, str]:
        tab = self._tab
        host = getattr(tab, "_driver_host", None)
        policy = tab._length_policy()
        controller = tab._experiment_controller()
        if host is None or policy is None or controller is None:
            return None, ""
        if not tab.pose_video_var.get().strip():
            return None, "Choose a driving video: the clip follows its whole movement."
        source = host.whole_driver_source(policy.fps)
        if source is None:
            return None, "Reading the driving video..."
        # ALIGN-DEFAULT: while Queue will line the parts up, a part is no longer than one lined-up clip can be.
        session = getattr(getattr(tab, "alignment_host", None), "session", None)
        lines_up = (
            session is not None and session.inputs.available is True and not session.queue_unaligned
        )
        try:
            plan = controller.whole_driver_plan(
                source.frames,
                join_blend_frames=self.join_blend_frames,
                use_cache=bool(self.cache_var.get()),
                max_part_frames=ALIGNED_MAX_PART_FRAMES if lines_up else None,
            )
        except (KeyError, ValueError) as exc:
            return None, str(exc)
        return plan, ""

    def _show(self) -> None:
        view = self.view
        if view.offered or view.cache_offered:
            self.grid()
        else:
            self.grid_remove()
        if view.offered:
            self.toggle.grid()
        else:
            self.toggle.grid_remove()
        if view.cache_offered:
            self.cache_toggle.grid()
            self.cache_note.grid()
        else:
            self.cache_toggle.grid_remove()
            self.cache_note.grid_remove()
        if view.offered and view.enabled:
            self.body.grid()
        else:
            self.body.grid_remove()
        timeline = (
            "" if view.plan is None or view.plan.single_clip else "  ".join(view.plan.timeline())
        )
        self.line_var.set(
            " ".join(
                part for part in (view.line, view.refusal, timeline, WHOLE_DRIVER_NOTE) if part
            )
        )
        self.advisory_var.set(view.advisory)


__all__ = ["WholeDriverOption"]
