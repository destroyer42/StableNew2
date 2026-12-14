"""One Continue row's kind control and, when Motion-driven, its driving clip, start, length and Advanced values
(STORY-MIX-2). Presentation only: the tab's glue chooses the clip and offers the lengths.

The kind control sits on the row's second grid line, beside its recipe bar, so the prompt fields keep their height; the
motion controls sit under it and are shown only for a motion-driven row.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from src.gui.tooltip import attach_tooltip
from src.gui.view_contracts.storyboard_motion_contract import (
    ADVANCED_FIELDS,
    KIND_MOTION,
    KIND_PROMPT,
    KIND_TIP,
    KINDS,
    NO_CLIP,
    DrivingClip,
    clip_text,
    length_label,
    motion_take,
)
from src.gui.widgets.scrollable_frame_v2 import forward_wheel
from src.video.storyboard_motion import DEFAULT_MOTION_CONTROLS, MotionTake

_WHEEL = ("<MouseWheel>", "<Button-4>", "<Button-5>")


class MotionRowFields:
    """The kind control of one row and the panel a motion-driven row shows."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        on_kind: Callable[[], None],
        on_library: Callable[[MotionRowFields], None],
        on_file: Callable[[MotionRowFields], None],
    ) -> None:
        #: ``False`` once the row is removed, so a late picker or file check is dropped.
        self.alive = True
        self.clip: DrivingClip | None = None
        #: The workflow a take from this row runs; ``None`` keeps ``MotionTake``'s own.
        self.workflow: tuple[str, str] | None = None
        self.kind_var = tk.StringVar(parent, value=KIND_PROMPT)
        self.start_var = tk.StringVar(parent, value="0")
        self.length_var = tk.StringVar(parent, value="")
        self.control_vars = {
            key: tk.StringVar(parent, value=str(DEFAULT_MOTION_CONTROLS[key]))
            for key, _label in ADVANCED_FIELDS
        }
        self._lengths: tuple[int, ...] = ()
        self._default_length: int | None = None
        self._chosen_length: int | None = None
        self.kind_box = self._combobox(parent, self.kind_var, KINDS, 13)
        attach_tooltip(self.kind_box, KIND_TIP)
        self.panel = ttk.Frame(parent, style="Panel.TFrame")
        self.panel.columnconfigure(0, weight=1)
        self._build_clip_line(on_library, on_file)
        self._build_window_line()
        self._build_advanced()
        self.kind_var.trace_add("write", lambda *_: on_kind())

    # ------------------------------------------------------------------ building

    def _combobox(
        self, parent: tk.Misc, variable: tk.StringVar, values: tuple[str, ...], width: int
    ) -> ttk.Combobox:
        """A read-only combobox the wheel never flips (scrolling the panel must not change a row)."""

        box = ttk.Combobox(
            parent, textvariable=variable, values=values, state="readonly", width=width
        )
        for sequence in _WHEEL:
            box.bind(sequence, lambda event: forward_wheel(box, event, consume=True))
        return box

    def _build_clip_line(
        self,
        on_library: Callable[[MotionRowFields], None],
        on_file: Callable[[MotionRowFields], None],
    ) -> None:
        line = ttk.Frame(self.panel, style="Panel.TFrame")
        line.grid(row=0, column=0, sticky="w")
        ttk.Label(line, text="Driving clip", style="Dark.TLabel").pack(side="left")
        self.library_button = ttk.Button(
            line, text="Library…", style="Dark.TButton", command=lambda: on_library(self)
        )
        self.library_button.pack(side="left", padx=(6, 2))
        self.file_button = ttk.Button(
            line, text="File…", style="Dark.TButton", command=lambda: on_file(self)
        )
        self.file_button.pack(side="left", padx=2)
        # Last, so a narrow window or wide text cuts the clip's name (its tip has it whole) and never a button.
        self.clip_label = ttk.Label(line, text=NO_CLIP, style="Dark.TLabel")
        self.clip_label.pack(side="left", padx=6)
        self.clip_tip = attach_tooltip(self.clip_label, "The clip this row's motion follows.")

    def _build_window_line(self) -> None:
        line = ttk.Frame(self.panel, style="Panel.TFrame")
        line.grid(row=1, column=0, sticky="w", pady=(2, 0))
        ttk.Label(line, text="Start (s)", style="Dark.TLabel").pack(side="left")
        self.start_entry = ttk.Entry(
            line, textvariable=self.start_var, width=6, style="Dark.TEntry"
        )
        self.start_entry.pack(side="left", padx=(4, 10))
        attach_tooltip(self.start_entry, "Where in the driving clip to start, in seconds.")
        ttk.Label(line, text="Length", style="Dark.TLabel").pack(side="left")
        self.length_box = self._combobox(line, self.length_var, (), 19)
        self.length_box.pack(side="left", padx=4)
        self.length_box.bind("<<ComboboxSelected>>", lambda _event: self._remember_length())

    def _build_advanced(self) -> None:
        # On a line of its own, so wide text in a narrow window never pushes it out of view.
        self.advanced_button = ttk.Button(
            self.panel, text="Advanced ▸", style="Dark.TButton", command=self.toggle_advanced
        )
        self.advanced_button.grid(row=2, column=0, sticky="w", pady=(2, 0))
        self.advanced = ttk.Frame(self.panel, style="Panel.TFrame")
        self.control_entries: dict[str, ttk.Entry] = {}
        for index, (key, label) in enumerate(ADVANCED_FIELDS):
            row, column = divmod(index, 2)
            ttk.Label(self.advanced, text=label, style="Dark.TLabel").grid(
                row=row, column=column * 2, sticky="e", padx=(0 if column == 0 else 10, 4)
            )
            entry = ttk.Entry(
                self.advanced, textvariable=self.control_vars[key], width=6, style="Dark.TEntry"
            )
            entry.grid(row=row, column=column * 2 + 1, pady=1)
            self.control_entries[key] = entry
        self.advanced_open = False

    # ------------------------------------------------------------------ state

    @property
    def is_motion(self) -> bool:
        return self.kind_var.get() == KIND_MOTION

    @property
    def frames(self) -> int | None:
        """The chosen length, else the default for this cut; ``None`` while none can be offered."""

        return self._chosen_length if self._chosen_length in self._lengths else self._default_length

    def set_lengths(self, lengths: tuple[int, ...], default: int | None) -> None:
        self._lengths, self._default_length = lengths, default
        self.length_box.configure(values=[length_label(frames) for frames in lengths])
        frames = self.frames
        self.length_var.set("" if frames is None else length_label(frames))

    def _remember_length(self) -> None:
        index = self.length_box.current()
        if 0 <= index < len(self._lengths):
            self._chosen_length = self._lengths[index]

    def set_clip(self, clip: DrivingClip | None) -> None:
        self.clip = clip
        self.clip_label.configure(text=clip_text(clip))
        self.clip_tip.text = "The clip this row's motion follows." if clip is None else clip.path

    def toggle_advanced(self) -> None:
        self.advanced_open = not self.advanced_open
        if self.advanced_open:
            self.advanced.grid(row=3, column=0, sticky="w", pady=(2, 0))
        else:
            self.advanced.grid_remove()
        self.advanced_button.configure(text="Advanced ▾" if self.advanced_open else "Advanced ▸")

    def choice(self, number: int) -> tuple[MotionTake | None, list[str]]:
        """``None`` for a prompt-driven row, else its motion block and what stops it being sent."""

        if not self.is_motion:
            return None, []
        return motion_take(
            number,
            self.clip,
            start=self.start_var.get(),
            frames=self.frames,
            controls={key: var.get() for key, var in self.control_vars.items()},
            workflow=self.workflow,
        )

    # ------------------------------------------------------------------ layout

    def place(self, grid_row: int) -> None:
        """``grid_row`` is the row's first grid line."""

        self.kind_box.grid(
            row=grid_row + 1, column=3, columnspan=2, sticky="w", padx=2, pady=(0, 4)
        )
        if self.is_motion:
            self.panel.grid(
                row=grid_row + 2, column=1, columnspan=4, sticky="ew", padx=2, pady=(0, 6)
            )
        else:
            self.panel.grid_remove()

    def destroy(self) -> None:
        self.alive = False
        self.kind_box.destroy()
        self.panel.destroy()


__all__ = ["MotionRowFields"]
