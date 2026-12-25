"""The Driving video card of the Video Workflow tab (VIDEO-UX VUX-7, design section 4.5).

Presentation only.  The card shows the driver (an inline preview, its name, tags and facts), chooses one ("Pick from
Library..." or "Use a file..."), and offers what a driver shorter than the clip does, with the timeline of the VUX-6
frame plan under it.  The rules live elsewhere: ``DriverClipHost`` plans and prepares, ``video_driver_card_contract``
says what to draw, the picker is the library's own Use in Video.  The old Prepare Motion Source panel is the card's
Advanced part.  Nothing here builds a job, queues or talks to a backend.

VUX-9f: ``DriverCard.two_shot_slot`` holds the "prompt-only shot after" option (:class:`TwoShotOption`), offered only
for the engine pairings that passed Stage A.  Only "driven, then prompt" is offered; why is in
``src/video/two_shot_plan.py``.  The choice lasts while the task does; it is not saved with the form.

ANIM-LONG: ``DriverCard.whole_driver`` (``video_workflow_whole_driver_option_v2``) sits under it: follow the whole
driving video, the join blend and the pose cache.
"""

from __future__ import annotations

import os
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import ttk
from typing import Any

from src.gui.theme_v2 import (
    ACCENT_GOLD,
    BACKGROUND_DARK,
    BACKGROUND_ELEVATED,
    BORDER_SUBTLE,
    TEXT_PRIMARY,
)
from src.gui.ui_dispatcher import tk_dispatcher_for
from src.gui.view_contracts.background_work import pooled_spawn
from src.gui.view_contracts.motion_library_contract import visibility_subject
from src.gui.view_contracts.video_driver_card_contract import (
    CLAMP_RESTORE,
    CLAMP_TO_CAP,
    DEFAULT_LEAD_IN_S,
    SEGMENT_AGAIN,
    SEGMENT_DRIVER,
    SEGMENT_HELD,
    SEGMENT_LABELS,
    SEGMENT_PROMPT,
    SEGMENT_STILL,
    TWO_SHOT_SIZE_NOTE,
    DriverLengthView,
    DriverTimeline,
    TwoShotView,
    two_shot_length_decision,
    two_shot_view,
)
from src.gui.view_contracts.video_experiment_contract import BackgroundWorkRunner, WorkOutcome
from src.gui.views.video_workflow_driver_library_picker_v2 import DriverLibraryPicker
from src.gui.views.video_workflow_motion_library_panel_v2 import subject_line
from src.gui.views.video_workflow_motion_prep_panel_v2 import WorkflowMotionPreparationPanel
from src.gui.views.video_workflow_scene_option_v2 import SceneOption
from src.gui.views.video_workflow_whole_driver_option_v2 import WholeDriverOption
from src.gui.widgets.disclosure_section_v2 import DisclosureSection
from src.gui.widgets.media_inspector import MediaInspector
from src.gui.widgets.responsive_wrap_v2 import bind_wraplength
from src.utils.picker_order import in_picker_order
from src.video.motion_intent import choice_for_frames, duration_options
from src.video.motion_library.handoff import binding_for_submission
from src.video.motion_presets import INTENT_FOLLOW_DRIVER, preset_by_id
from src.video.motion_source_plan import (
    LENGTH_FIT_DRIVER,
    LENGTH_HOLD,
    LENGTH_LEAD_IN,
    LENGTH_LOOP,
    LENGTH_MODE_LABELS,
    LENGTH_PING_PONG,
    LENGTH_SLOW,
)
from src.video.two_shot_plan import (
    OfferedPairing,
    ShotEngine,
    TwoShotRefused,
    plan_driven_then_prompt,
)

MOTION_LIBRARY_TAB_ID = "motion_library"
_PREVIEW_EDGE = 200
_BAR_HEIGHT = 22
_SEGMENT_FILLS = {
    SEGMENT_DRIVER: ACCENT_GOLD,
    SEGMENT_AGAIN: "#8a7a45",
    SEGMENT_HELD: BORDER_SUBTLE,
    SEGMENT_STILL: BACKGROUND_ELEVATED,
    SEGMENT_PROMPT: "#4f6d8a",
}
_SEGMENT_TEXT = {
    SEGMENT_DRIVER: BACKGROUND_DARK,
    SEGMENT_AGAIN: TEXT_PRIMARY,
    SEGMENT_HELD: TEXT_PRIMARY,
    SEGMENT_STILL: TEXT_PRIMARY,
    SEGMENT_PROMPT: TEXT_PRIMARY,
}
#: Where each choice sits (row, column), as in the design's wireframe; the lead-in row holds its time box.
_CHOICE_CELLS = {
    LENGTH_FIT_DRIVER: (0, 0),
    LENGTH_HOLD: (1, 0),
    LENGTH_LOOP: (2, 0),
    LENGTH_PING_PONG: (2, 1),
    LENGTH_SLOW: (3, 0),
    LENGTH_LEAD_IN: (4, 0),
}


def draw_timeline_bar(canvas: tk.Canvas, timeline: DriverTimeline | None) -> str:
    """Draw ``timeline`` on ``canvas``; returns its legend (empty when there is nothing to draw)."""

    canvas.delete("all")
    if timeline is None or not timeline.frames:
        return ""
    width = max(canvas.winfo_width(), int(canvas.cget("width")))
    done = 0
    for segment in timeline.segments:
        left = width * done // timeline.frames
        done += segment.frames
        right = width * done // timeline.frames
        canvas.create_rectangle(
            left,
            0,
            max(left + 1, right - 1),
            _BAR_HEIGHT,
            fill=_SEGMENT_FILLS[segment.kind],
            outline="",
            tags=("segment", segment.kind),
        )
        label = SEGMENT_LABELS[segment.kind]
        if right - left >= 8 * len(label):
            canvas.create_text(
                (left + right) // 2,
                _BAR_HEIGHT // 2,
                text=label,
                fill=_SEGMENT_TEXT[segment.kind],
                font=("Segoe UI", 8),
            )
    kinds = dict.fromkeys(segment.kind for segment in timeline.segments)
    legend = ", then ".join(SEGMENT_LABELS[kind] for kind in kinds)
    return f"0 s to {timeline.seconds:.1f} s: {legend}"


class TwoShotOption(ttk.Frame):
    """ "Add a prompt-only shot after" (VUX-9f): that shot's words, engine and length, and the 9a plan's timeline.

    Hidden unless the selected engine has an offered pairing.  It plans with the pure VUX-9a planner; the tab queues."""

    def __init__(self, master: tk.Misc, tab: Any) -> None:
        super().__init__(master, style="Panel.TFrame")
        self._tab = tab
        self.columnconfigure(0, weight=1)
        self.view = TwoShotView()
        self._engines: dict[OfferedPairing, tuple[ShotEngine, ShotEngine]] = {}
        #: The driven shot's length was set by this option (ANIM-LONG: the default is clamped to the pairing's cap).
        self._clamped = False
        self.enabled_var = tk.BooleanVar(tab, value=False)
        self.engine_var = tk.StringVar(tab, value="")
        self.length_var = tk.StringVar(tab, value="")
        self.prompt_var = tk.StringVar(tab, value="")
        self.line_var = tk.StringVar(tab, value="")
        self.toggle = ttk.Checkbutton(
            self,
            text="Add a prompt-only shot after the driven shot",
            variable=self.enabled_var,
            command=self._on_changed,
            style="Dark.TCheckbutton",
        )
        self.toggle.grid(row=0, column=0, sticky="w")
        self.body = body = ttk.Frame(self, style="Panel.TFrame")
        body.grid(row=1, column=0, sticky="ew", padx=(20, 0))
        body.columnconfigure(1, weight=1)
        ttk.Label(body, text="What happens next", style="Dark.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 6)
        )
        self.prompt_entry = ttk.Entry(body, textvariable=self.prompt_var, style="Dark.TEntry")
        self.prompt_entry.grid(row=0, column=1, sticky="ew")
        hint = ttk.Label(body, text="Empty: the clip's own words are used.", style="Muted.TLabel")
        hint.grid(row=1, column=1, sticky="w")
        row = ttk.Frame(body, style="Panel.TFrame")
        row.grid(row=2, column=0, columnspan=2, sticky="w", pady=(4, 0))
        ttk.Label(row, text="Engine", style="Dark.TLabel").pack(side="left", padx=(0, 6))
        self.engine_combo = ttk.Combobox(
            row, textvariable=self.engine_var, state="readonly", width=12, style="Dark.TCombobox"
        )
        self.engine_combo.pack(side="left")
        ttk.Label(row, text="Length", style="Dark.TLabel").pack(side="left", padx=(12, 6))
        self.length_combo = ttk.Combobox(
            row, textvariable=self.length_var, state="readonly", width=16, style="Dark.TCombobox"
        )
        self.length_combo.pack(side="left")
        for combo in (self.engine_combo, self.length_combo):
            combo.bind("<<ComboboxSelected>>", self._on_changed, add="+")
        self.canvas = tk.Canvas(
            body, height=_BAR_HEIGHT, width=200, highlightthickness=0, background=BACKGROUND_DARK
        )
        self.canvas.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        self.canvas.bind(
            "<Configure>", lambda _e: draw_timeline_bar(self.canvas, self.view.timeline), add="+"
        )
        line = ttk.Label(body, textvariable=self.line_var, style="Muted.TLabel", justify="left")
        line.grid(row=4, column=0, columnspan=2, sticky="ew")
        bind_wraplength(line)
        self.body.grid_remove()

    @property
    def words(self) -> str | None:
        """The prompt shot's own words; ``None`` for none (the clip's words are then used)."""

        return self.prompt_var.get().strip() or None

    def reset(self) -> None:
        """Leaving the task, a restore or a re-run: nothing becomes two shots by itself."""

        self.enabled_var.set(False)
        self.prompt_var.set("")
        self.length_var.set("")
        self._clamped = False  # the form's own length is restored by whoever restored the form
        self.refresh()

    def operator_chose_length(self) -> None:
        """The operator typed a duration or chose a preset: that length is theirs, never clamped by the option."""

        self._clamped = False

    def _fit_default_length(self, pairing: OfferedPairing | None) -> None:
        """ANIM-LONG: with no length chosen, the driven shot is the pairing's cap, not the engine's longest clip."""

        host = getattr(self._tab, "_driver_host", None)
        policy = self._tab._length_policy()
        if host is None:
            return
        decision = two_shot_length_decision(
            enabled=bool(self.enabled_var.get()) and pairing is not None,
            cap_frames=None if pairing is None else pairing.driven_max_frames,
            fps=0 if policy is None else policy.fps,
            driven_frames=self._tab._current_frames(),
            operator_chose_length=host.requested_seconds is not None and not self._clamped,
            clamped_by_option=self._clamped,
        )
        if decision.action == CLAMP_TO_CAP:
            self._clamped = True
            host.set_duration(decision.seconds)
        elif decision.action == CLAMP_RESTORE:
            self._clamped = False
            host.set_duration(None)

    def _on_changed(self, _event: Any = None) -> None:
        self._tab._on_two_shot_changed()

    def refresh(self) -> TwoShotView:
        """Read the form's driven shot, plan the option and show it (cheap: no file is read)."""

        pairings: tuple[OfferedPairing, ...] = self._tab._two_shot_pairings()
        pairing = next(
            (p for p in pairings if p.prompt_label == self.engine_var.get()),
            pairings[0] if pairings else None,
        )
        plan, refusal = None, ""
        self._fit_default_length(pairing)
        if pairing is not None:
            self.engine_combo["values"] = in_picker_order(p.prompt_label for p in pairings)
            self.engine_var.set(pairing.prompt_label)
            try:
                driven, prompt = self._engines_of(pairing)
                prompt_frames = self._prompt_frames(prompt)
                driven_frames = self._tab._current_frames()
                if self.enabled_var.get() and driven_frames is None:
                    refusal = "Choose the driven shot's length first."
                elif self.enabled_var.get():
                    plan = plan_driven_then_prompt(
                        driven, prompt, driven_frames=driven_frames, prompt_frames=prompt_frames
                    )
            except TwoShotRefused as exc:
                refusal = str(exc)
            except (KeyError, ValueError) as exc:  # an engine the catalog cannot offer
                refusal = f"The prompt shot is not available: {exc}"
        self.view = two_shot_view(
            pairing, enabled=bool(self.enabled_var.get()), plan=plan, refusal=refusal
        )
        self._show()
        return self.view

    def _engines_of(self, pairing: OfferedPairing) -> tuple[ShotEngine, ShotEngine]:
        if pairing not in self._engines:
            self._engines[pairing] = self._tab._experiment_controller().two_shot_engines(pairing)
        return self._engines[pairing]

    def _prompt_frames(self, engine: ShotEngine) -> int:
        """Fill the Length list for ``engine`` and return the chosen length in frames (its default at first)."""

        options = {option.label: option.frames for option in duration_options(engine.policy)}
        self.length_combo["values"] = list(options)
        if self.length_var.get() not in options:
            default = choice_for_frames(engine.policy.default, engine.policy).frames
            self.length_var.set(
                next((label for label, n in options.items() if n == default), next(iter(options)))
            )
        return options[self.length_var.get()]

    def _show(self) -> None:
        view = self.view
        if view.offered:
            self.grid()
        else:
            self.grid_remove()
        if view.active:
            self.body.grid()
        else:
            self.body.grid_remove()
        draw_timeline_bar(self.canvas, view.timeline)
        self.line_var.set(" ".join(p for p in (view.line, view.refusal, TWO_SHOT_SIZE_NOTE) if p))


class DriverCard:
    """One card per tab; :meth:`build_clip` and :meth:`build_tools` place it, :meth:`refresh` redraws it."""

    def __init__(self, tab: Any) -> None:
        self._tab = tab
        #: Test seam: the runner that looks up a library clip's name and tags.
        self.runner: BackgroundWorkRunner | None = None
        self.picker: DriverLibraryPicker | None = None
        self._asset: Any = None
        self._asset_wanted = ""
        self._previewed: tuple[str, str] = ("", "")
        self._lead_in_shown: float | None = None
        self.timeline: DriverTimeline | None = None
        self.view = DriverLengthView()

    # ------------------------------------------------------------------ the clip

    def build_clip(self, parent: tk.Misc) -> None:
        tab = self._tab
        head = ttk.Frame(parent, style="Panel.TFrame")
        head.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        head.columnconfigure(1, weight=1)
        self.preview = MediaInspector(
            head,
            edge=_PREVIEW_EDGE,
            height=_PREVIEW_EDGE,
            responsive=False,
            allow_original=False,
            show_control=False,
            shown_var=tab.show_media_var,
            placeholder_text="No driving video",
        )
        self.preview.grid(row=0, column=0, rowspan=3, sticky="nw", padx=(0, 10))
        self.name_var = tk.StringVar(tab, value="")
        self.facts_var = tk.StringVar(tab, value="")
        for row, variable, style in (
            (0, self.name_var, "Dark.TLabel"),
            (1, self.facts_var, "Muted.TLabel"),
        ):
            label = ttk.Label(head, textvariable=variable, style=style, justify="left")
            label.grid(row=row, column=1, sticky="new")
            bind_wraplength(label)
        buttons = ttk.Frame(head, style="Panel.TFrame")
        buttons.grid(row=2, column=1, sticky="nw", pady=(6, 0))
        self.pick_button = ttk.Button(
            buttons, text="Pick from Library...", style="Dark.TButton", command=self.open_picker
        )
        self.pick_button.pack(side="left")
        self.file_button = ttk.Button(
            buttons, text="Use a file...", style="Dark.TButton", command=tab._on_browse_pose_video
        )
        self.file_button.pack(side="left", padx=(6, 0))
        self.library_button = ttk.Button(
            buttons, text="Open in Motion Library", style="Dark.TButton", command=self.open_library
        )
        self.library_button.pack(side="left", padx=(6, 0))
        tab.pose_video_var.trace_add("write", lambda *_args: self._refresh_clip())

    # ------------------------------------------------------------------ when the driver runs out

    def build_length(self, parent: tk.Misc) -> ttk.Frame:
        tab = self._tab
        section = ttk.Frame(parent, style="Panel.TFrame")
        section.columnconfigure(0, weight=1)
        self.limit_var = tk.StringVar(tab, value="")
        self.headline_var = tk.StringVar(tab, value="")
        self.note_var = tk.StringVar(tab, value="")
        limit = ttk.Label(section, textvariable=self.limit_var, style="Muted.TLabel")
        limit.grid(row=0, column=0, sticky="ew")
        bind_wraplength(limit)

        self.choices_frame = ttk.Frame(section, style="Panel.TFrame")
        self.choices_frame.grid(row=1, column=0, sticky="ew", pady=(4, 0))
        self.choices_frame.columnconfigure(1, weight=1)
        headline = ttk.Label(
            self.choices_frame, textvariable=self.headline_var, style="Dark.TLabel"
        )
        headline.grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(self.choices_frame, text="When the driver runs out:", style="Dark.TLabel").grid(
            row=1, column=0, columnspan=2, sticky="w"
        )
        radios = ttk.Frame(self.choices_frame, style="Panel.TFrame")
        radios.grid(row=2, column=0, columnspan=2, sticky="w")
        self.mode_var = tk.StringVar(tab, value=LENGTH_FIT_DRIVER)
        self.lead_in_var = tk.StringVar(tab, value=f"{DEFAULT_LEAD_IN_S:g}")
        self.choice_buttons: dict[str, ttk.Radiobutton] = {}
        for mode, (row, column) in _CHOICE_CELLS.items():
            holder = ttk.Frame(radios, style="Panel.TFrame")
            holder.grid(row=row, column=column, sticky="w", padx=(0, 16), pady=1)
            button = ttk.Radiobutton(
                holder,
                text=LENGTH_MODE_LABELS[mode],
                value=mode,
                variable=self.mode_var,
                command=self._on_choice,
                style="Dark.TRadiobutton",
            )
            button.pack(side="left")
            self.choice_buttons[mode] = button
            if mode == LENGTH_LEAD_IN:
                ttk.Label(holder, text="at", style="Dark.TLabel").pack(side="left", padx=(4, 4))
                self.lead_in_entry = ttk.Entry(
                    holder, textvariable=self.lead_in_var, style="Dark.TEntry", width=6
                )
                self.lead_in_entry.pack(side="left")
                ttk.Label(holder, text="s", style="Dark.TLabel").pack(side="left", padx=(4, 0))
                for sequence in ("<Return>", "<FocusOut>"):
                    self.lead_in_entry.bind(sequence, self._on_lead_in_entered, add="+")
        self.timeline_canvas = tk.Canvas(
            self.choices_frame,
            height=_BAR_HEIGHT,
            width=200,
            highlightthickness=0,
            background=BACKGROUND_DARK,
        )
        self.timeline_canvas.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        self.timeline_canvas.bind("<Configure>", lambda _e: self._draw_timeline(), add="+")
        self.timeline_var = tk.StringVar(tab, value="")
        legend = ttk.Label(self.choices_frame, textvariable=self.timeline_var, style="Muted.TLabel")
        legend.grid(row=4, column=0, columnspan=2, sticky="ew")
        bind_wraplength(legend)
        #: VUX-9f: the "prompt-only shot after" option, outside the choices so a long enough driver shows it too.
        self.two_shot_slot = ttk.Frame(section, style="Panel.TFrame")
        self.two_shot_slot.grid(row=3, column=0, sticky="ew")
        self.two_shot_slot.columnconfigure(0, weight=1)
        # A permanent empty row keeps the slot shrinking when the option is hidden.
        ttk.Frame(self.two_shot_slot, style="Panel.TFrame", height=0).grid(row=1, column=0)
        self.two_shot = TwoShotOption(self.two_shot_slot, tab)
        self.two_shot.grid(row=0, column=0, sticky="ew", pady=(6, 0))
        self.two_shot.grid_remove()
        #: ANIM-LONG: "follow the whole driving video" and the pose cache, under the two-shot option.
        self.whole_driver = WholeDriverOption(self.two_shot_slot, tab)
        self.whole_driver.grid(row=2, column=0, sticky="ew", pady=(6, 0))
        self.whole_driver.grid_remove()
        #: COMPOSE-SCENE-FORM: the optional setting picture, the start picture's person put there first.
        self.scene = SceneOption(self.two_shot_slot, tab)
        self.scene.grid(row=3, column=0, sticky="ew", pady=(6, 0))

        note = ttk.Label(section, textvariable=self.note_var, style="Muted.TLabel", justify="left")
        note.grid(row=2, column=0, sticky="ew")
        bind_wraplength(note)
        self.choices_frame.grid_remove()
        return section

    def reset_options(self) -> None:
        """One clip of this movement again: no second shot, not the whole movement, no pose cache, no setting."""

        self.two_shot.reset()
        self.whole_driver.reset()
        self.scene.reset()

    def _on_choice(self) -> None:
        host = getattr(self._tab, "_driver_host", None)
        if host is None:
            return
        mode = self.mode_var.get()
        host.set_length(mode, self._lead_in() if mode == LENGTH_LEAD_IN else None)
        self.refresh()

    def _on_lead_in_entered(self, _event: Any = None) -> None:
        if self.mode_var.get() == LENGTH_LEAD_IN:
            self._on_choice()

    def _lead_in(self) -> float | None:
        """The typed lead-in; ``None`` for text that is not a number (the plan then says what it needs)."""

        try:
            return float(self.lead_in_var.get().strip().replace(",", "."))
        except ValueError:
            return None

    # ------------------------------------------------------------------ redraw

    def refresh(self) -> None:
        """Adopt what the host and the form hold now (cheap: no video is read here)."""

        if not hasattr(self, "choices_frame"):
            return
        try:
            self._refresh_length()
            self._refresh_clip()
        except tk.TclError:
            pass  # the tab is going away

    def _refresh_length(self) -> None:
        host = getattr(self._tab, "_driver_host", None)
        view = DriverLengthView() if host is None else host.length_view()
        self.view = view
        self.limit_var.set(view.limit_message or view.limit_line)
        self.note_var.set(view.note)
        self.headline_var.set(view.headline)
        self.mode_var.set(view.selected)
        for choice in view.choices:
            self.choice_buttons[choice.mode].configure(text=choice.label)
        if host is not None:
            clip = self._tab.pose_video_var.get().strip()
            _mode, lead_in_s = self._tab.motion_prep_panel.length_choice(clip)
            # Written only when the kept value changes, so a redraw never overwrites typing.
            if lead_in_s is not None and lead_in_s != self._lead_in_shown:
                self.lead_in_var.set(f"{lead_in_s:g}")
            self._lead_in_shown = lead_in_s
        self.timeline = view.timeline
        if view.show_choices:
            self.choices_frame.grid()
        else:
            self.choices_frame.grid_remove()
        self._draw_timeline()

    def _draw_timeline(self) -> None:
        self.timeline_var.set(draw_timeline_bar(self.timeline_canvas, self.timeline))

    # ------------------------------------------------------------------ the clip's header

    def _bound_asset_id(self, clip: str) -> str:
        tab = self._tab
        binding = binding_for_submission(
            getattr(tab, "_library_binding", None),
            current_path=clip,
            bound_path=getattr(tab, "_library_bound_path", ""),
        )
        return "" if binding is None else str(binding.get("asset_id") or "")

    def _refresh_clip(self) -> None:
        if not hasattr(self, "preview"):
            return
        clip = self._tab.pose_video_var.get().strip()
        asset_id = self._bound_asset_id(clip)
        if asset_id != self._asset_wanted:
            self._asset_wanted, self._asset = asset_id, None
            if asset_id:
                self._look_up(asset_id)
        asset = self._asset
        path = Path(clip) if clip else None
        if path is None:
            self.name_var.set("No driving video yet")
            self.facts_var.set("Pick one from the Motion Library, or use a file.")
        else:
            name = path.stem if asset is None else asset.display_name
            tags = () if asset is None else asset.tags[:6]
            self.name_var.set("  ".join([name, *(f"[{tag}]" for tag in tags)]))
            self.facts_var.set(" · ".join(self._facts(asset_id, asset)))
        key = (clip, "" if asset is None else asset.asset_id)
        if key != self._previewed:  # the file is looked at only when the driver changes
            self._previewed = key
            shown = clip if clip and os.path.isfile(clip) else ""
            subject = None
            if shown:
                subject = {"name": Path(shown).name} if asset is None else visibility_subject(asset)
            self.preview.set_media(shown or None, "video" if shown else None, subject=subject)
        opener = getattr(getattr(self._tab.app_controller, "main_window", None), "select_tab", None)
        self.library_button.configure(state="normal" if callable(opener) else "disabled")

    def _facts(self, asset_id: str, asset: Any) -> list[str]:
        parts = ["From the Motion Library" if asset_id else "A file"]
        host = getattr(self._tab, "_driver_host", None)
        facts = None if host is None else host.facts
        if facts is not None and host is not None and host.engaged:
            if facts.duration_seconds:
                parts.append(f"{facts.duration_seconds:.1f} s")
            if facts.reported_fps:
                parts.append(f"{facts.reported_fps:g} fps")
        if asset is not None:
            who = subject_line(asset)
            if who:
                parts.append(who)
        return parts

    def _look_up(self, asset_id: str) -> None:
        """The library clip's name and tags, read on a worker through the library's own snapshot."""

        ports = self._tab._motion_library_ports()

        def work() -> WorkOutcome:
            snapshot = ports.snapshot()
            return WorkOutcome(
                value=next((a for a in snapshot.assets if a.asset_id == asset_id), None)
            )

        def done(outcome: WorkOutcome) -> None:
            if asset_id != self._asset_wanted or outcome.value is None:
                return
            self._asset = outcome.value
            try:
                self._refresh_clip()
            except tk.TclError:
                pass

        self._work_runner().start("video-driver-library-facts", work, done)

    def _work_runner(self) -> BackgroundWorkRunner:
        if self.runner is None:
            dispatcher = tk_dispatcher_for(self._tab)
            self.runner = BackgroundWorkRunner(
                spawn=pooled_spawn(
                    "Look up a Motion Library clip for the driving video card without blocking Tk"
                ),
                dispatch=dispatcher.invoke,
            )
        return self.runner

    # ------------------------------------------------------------------ choosing

    def movement_tags(self) -> tuple[str, ...]:
        """The Movement chip's ``library_tags`` (empty when no chip, or a chip without them, is chosen)."""

        preset = preset_by_id(getattr(self._tab, "_preset_id", ""))
        return () if preset is None else preset.side(INTENT_FOLLOW_DRIVER).library_tags

    def open_picker(
        self, *, runner: BackgroundWorkRunner | None = None
    ) -> DriverLibraryPicker | None:
        picker = self.picker
        if picker is not None and picker.winfo_exists():
            picker.lift()
            return picker
        tab = self._tab
        try:
            ports = tab._motion_library_ports()
        except RuntimeError as exc:
            tab.status_var.set(str(exc))
            return None
        main_window = getattr(tab.app_controller, "main_window", None)
        opener: Callable[[], None] | None = None
        if callable(getattr(main_window, "select_tab", None)):
            opener = self.open_library
        self.picker = DriverLibraryPicker(
            tab,
            ports=ports,
            selected_workflow=tab.driving_workflow_identity,
            on_handoff=tab._apply_library_handoff,  # exactly the library tab's Use in Video
            tags=self.movement_tags(),
            mode_provider=tab._content_mode,
            on_open_library=opener,
            runner=runner,
        )
        return self.picker

    def open_library(self) -> None:
        """Show the Motion Library tab, on this driver's clip when it came from there."""

        tab = self._tab
        select = getattr(getattr(tab.app_controller, "main_window", None), "select_tab", None)
        if not callable(select):
            return
        asset_id = self._bound_asset_id(tab.pose_video_var.get().strip())
        select(MOTION_LIBRARY_TAB_ID)
        if asset_id:
            tab._focus_library_asset(asset_id)


# ---------------------------------------------------------------- builders (called by the card container)


def build_driver_row(tab: Any, parent: tk.Misc, *, row: int) -> None:
    """The driver, its preview and how to choose one; shown for the follow-a-driver task only."""

    clip = ttk.Frame(parent, style="Panel.TFrame")
    clip.grid(row=row, column=0, columnspan=4, sticky="ew")
    clip.columnconfigure(0, weight=1)
    clip.grid_remove()
    tab.follow_clip_frame = clip
    tab.driver_card = DriverCard(tab)
    tab.driver_card.build_clip(clip)
    tab.pose_video_frame = ttk.Frame(clip, style="Panel.TFrame")
    tab.pose_video_frame.grid(row=1, column=0, sticky="ew", pady=(0, 6))
    label = ttk.Label(tab.pose_video_frame, text="Driving video file", style="Dark.TLabel")
    label.pack(side="left", padx=(0, 6))
    tab.pose_video_entry = ttk.Entry(
        tab.pose_video_frame, textvariable=tab.pose_video_var, style="Dark.TEntry", width=34
    )
    tab.pose_video_entry.pack(side="left", fill="x", expand=True)
    tab.pose_video_entry.bind("<KeyRelease>", tab._on_driver_typed, add="+")
    tab.pose_video_entry.bind("<<Paste>>", tab._on_driver_typed, add="+")
    for sequence in ("<Return>", "<FocusOut>"):
        tab.pose_video_entry.bind(sequence, tab._on_driver_entered, add="+")
    tab._attach_setting_help("pose_video", "video.workflow.pose_video", label, tab.pose_video_entry)


def build_driver_tools(tab: Any, parent: tk.Misc, *, row: int) -> None:
    """ "When the driver runs out" with its timeline, and Advanced (the preparation window and Motion timing)."""

    inputs = ttk.Frame(parent, style="Panel.TFrame")
    inputs.grid(row=row, column=0, columnspan=4, sticky="ew")
    inputs.columnconfigure(0, weight=1)
    # A permanent empty row keeps the stack shrinking when everything else in it is hidden.
    ttk.Frame(inputs, style="Panel.TFrame", height=0).grid(row=3, column=0, sticky="ew")
    tools = ttk.Frame(inputs, style="Panel.TFrame")
    tools.grid(row=2, column=0, sticky="ew")
    tools.columnconfigure(0, weight=1)
    tools.grid_remove()
    tab.follow_clip_tools = tools
    tab.driver_card.build_length(tools).grid(row=0, column=0, sticky="ew", pady=(0, 6))
    # V1-3: preparation happens by itself; the window editor is folded away (alignment has its own card).
    tab.driver_tools_section = DisclosureSection(tools, title="Advanced")
    tab.driver_tools_section.grid(row=1, column=0, sticky="ew", pady=(0, 6))
    adjust = tab.driver_tools_section.body
    adjust.columnconfigure(0, weight=1)
    # PR-VID-MOTION-210: exact preparation of the driving clip for this workflow.
    tab.motion_prep_panel = WorkflowMotionPreparationPanel(
        adjust,
        session=tab._motion_prep_session,
        read_form=tab._read_motion_prep_form,
        on_change=tab._on_motion_prep_changed,
    )
    tab.motion_prep_panel.grid(row=0, column=0, sticky="ew", pady=(0, 6))
    tab.motion_prep_panel.grid_remove()
    # VUX-4: the Motion Library moved to its own tab (motion_library_tab_v2.py); the controller its calls use, and
    # Recent outputs', is still resolved here, when the driver card is built.
    tab._recent_controller = tab._experiment_controller()


__all__ = [
    "DriverCard",
    "TwoShotOption",
    "build_driver_row",
    "build_driver_tools",
    "draw_timeline_bar",
]
