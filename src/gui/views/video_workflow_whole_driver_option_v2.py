"""The "follow the whole driving video" option of the Driving video card (ANIM-LONG).

Presentation only.  Shown on the Follow a driving video task for an engine that has a longer-clip form (Animate-2 1.4.0):

* "Follow the whole driving video" (off): the driver's length up to about 20 s is followed as parts of at most 121
  frames, each started from the last frame of the one before and re-anchored on the picture;
* "Blend across joins": a few frames of dissolve at each join (0 = hard cut);
* "Use the pose cache" (on where the PC has 64 GB, ``pose_cache_default``): the same engine with the
  WanAnimate2Cache node, for a single clip or every part.

The planner is ``src/video/whole_driver_plan.py``; the tab queues (``_queue_whole_driver``) and swaps the engine
version for the cache.  Nothing here builds a job or talks to a backend.  A choice lasts while the task does.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any

from src.gui.ui_dispatcher import tk_dispatcher_for
from src.gui.view_contracts.background_work import pooled_spawn
from src.gui.view_contracts.video_driver_card_contract import (
    POSE_CACHE_NOTE,
    WHOLE_DRIVER_NOTE,
    WholeDriverView,
    whole_driver_view,
)
from src.gui.view_contracts.video_experiment_contract import BackgroundWorkRunner
from src.gui.widgets.responsive_wrap_v2 import bind_wraplength
from src.video.motion_alignment_lineup import ALIGNED_MAX_PART_FRAMES
from src.video.pose_cache_default import pose_cache_default
from src.video.whole_driver_plan import MAX_JOIN_BLEND_FRAMES
from src.video.workflow_catalog_wan_animate2 import cache_variant, is_cache_version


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
        self.cache_default = pose_cache_default()
        self.cache_var = tk.BooleanVar(tab, value=self.cache_default)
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
        """Leaving the task, a restore or a re-run: nothing becomes a long clip by itself, and the pose cache
        goes back to this PC's default."""

        self.enabled_var.set(False)
        self.cache_var.set(self.cache_default)
        self.blend_var.set("0")
        self.refresh()

    # ------------------------------------------------------------------ the pose cache's engine version

    def adopt_recorded(self, snapshot: object) -> None:
        """A re-run keeps the choice its job recorded as its engine version; an engine that never offered the
        cache recorded none, so the default stands."""

        workflow_id = str(getattr(snapshot, "workflow_id", ""))
        workflow_version = str(getattr(snapshot, "workflow_version", ""))
        cached = is_cache_version(workflow_id, workflow_version)
        if cached or cache_variant(workflow_id, workflow_version) is not None:
            self.cache_var.set(cached)
            self.apply_cache_variant()

    def _two_shot_on(self) -> bool:
        """Two shots are chosen and offered: that clip runs without the cache (its version has no pairing)."""

        card = getattr(self._tab, "driver_card", None)
        return bool(
            card is not None and card.two_shot.enabled_var.get() and self._tab._two_shot_pairings()
        )

    def apply_cache_variant(self) -> None:
        """Show the selected engine's pose-cache version in the form while the cache is wanted (and its own otherwise).

        The cache runs the same graph with the WanAnimate2Cache node in a version the picker never lists; the form's
        engine is swapped for it, so the driver is prepared for it and the single clip is queued as it.  A
        whole-driver clip runs its own cache versions and does not need the swap, but the swap is harmless to it."""

        tab = self._tab
        controller = tab._experiment_controller()
        if controller is None:
            return
        current = tab.workflow_var.get().strip()
        offered = tab._whole_driver_offers()[1]
        wanted = offered and self.cache_wanted and not self._two_shot_on()
        changed = False
        for workflow_id in list(tab._cache_base):
            if workflow_id != current or not wanted:
                tab._workflow_map[workflow_id] = tab._cache_base.pop(workflow_id)
                changed = True
        if wanted and current not in tab._cache_base:
            base = tab._workflow_map.get(current)
            target = (
                None
                if base is None
                else cache_variant(str(base.get("workflow_id")), str(base.get("workflow_version")))
            )
            if base is not None and target is not None:
                tab._cache_base[current] = base
                tab._workflow_map[current] = controller.workflow_record(*target)
                changed = True
        if not changed:
            return
        # The form takes the new engine's choices now: taken later, they would reset a driver's planned length.
        with tab._pins.applying():  # a swap is not an engine choice: it never brings a task with it
            tab._refresh_workspace_summary()
        if tab._driver_host is not None:
            tab._driver_host.replan()  # the driver is prepared for the new engine

    def work_runner(self) -> BackgroundWorkRunner:
        if self.runner is None:
            dispatcher = tk_dispatcher_for(self)
            self.runner = BackgroundWorkRunner(
                spawn=pooled_spawn(
                    "Prepare the parts of a whole-driver clip with FFmpeg without blocking Tk"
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
            cache_offered=cache_offered and not self._two_shot_on(),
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
                engine=self._chosen_engine(),
            )
        except (KeyError, ValueError) as exc:
            return None, str(exc)
        return plan, ""

    def _chosen_engine(self) -> tuple[str, str]:
        """The form's engine as ``(id, version)``, the one the pose cache was swapped in for if it was."""

        tab = self._tab
        name = tab.workflow_var.get().strip()
        meta = tab._cache_base.get(name) or tab._workflow_map.get(name, {})
        return str(meta.get("workflow_id") or ""), str(meta.get("workflow_version") or "")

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
