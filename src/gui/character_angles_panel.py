"""CTW-3: step 3 of the Character Training tab, the angle pictures: the table, the buttons and what they do.

It draws ``AnglePictures.view``, the same the phone's Characters page draws. A press sends the button as it was shown, so
one that is out of date is refused and nothing is queued twice.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Mapping
from tkinter import ttk
from typing import Any

from src.app.character_pictures import connected_angles, submitter, take_results
from src.characters.angle_pictures import AnglePictures
from src.characters.angle_rows import RATE, REFERENCE
from src.characters.step_runs import StepRun
from src.generation_profiles.characters import Character, CharacterShelf
from src.generation_profiles.contract import ProfileError
from src.generation_profiles.store import ProfileStoreError
from src.gui.theme_v2 import PRIMARY_BUTTON_STYLE
from src.gui.widgets.responsive_wrap_v2 import bind_wraplength
from src.pipeline.policy_warnings import SURFACE_DESKTOP

COLUMNS = (("label", "Angle"), ("made", "Made"), ("kept", "Kept"), ("rejected", "Rejected"))


class CharacterAnglesPanel(ttk.LabelFrame):
    """``press(action)`` gets the entry of the view's ``actions`` whose button was pressed."""

    def __init__(
        self,
        master: tk.Misc,
        view: Mapping[str, Any],
        press: Callable[[Mapping[str, Any]], None],
    ) -> None:
        super().__init__(master, text="Angle pictures", padding=8)
        self.buttons: list[ttk.Button] = []
        for line in view["lines"]:
            self._line(line)
        if view["table"]:
            self._draw_table(view["table"])
        for index, action in enumerate(view["actions"]):
            button = ttk.Button(
                self,
                text=action["label"],
                command=lambda one=action: press(one),  # type: ignore[misc]
                style="TButton" if index else PRIMARY_BUTTON_STYLE,
            )
            button.pack(anchor="w", pady=(6, 0))
            self.buttons.append(button)
            self._line(action["text"])

    def _line(self, text: str) -> None:
        label = ttk.Label(self, text=text, justify="left")
        label.pack(fill="x", anchor="w", pady=1)
        bind_wraplength(label)

    def _draw_table(self, lines: list[dict[str, Any]]) -> None:
        self.table = ttk.Treeview(
            self, columns=[key for key, _text in COLUMNS], show="headings", height=len(lines)
        )
        for key, text in COLUMNS:
            self.table.heading(key, text=text)
            self.table.column(
                key, width=150 if key == "label" else 90, anchor="w" if key == "label" else "center"
            )
        for line in lines:
            self.table.insert("", "end", values=[line[key] for key, _text in COLUMNS])
        self.table.pack(anchor="w", pady=4)


class AngleActions:
    """``frame`` is the tab: its controller, status line and steps."""

    def __init__(self, frame: Any, shelf: CharacterShelf) -> None:
        self._frame, self._shelf = frame, shelf

    def service(self) -> AnglePictures:
        return connected_angles(self._shelf, self._frame.app_controller)

    def look(self, run: StepRun | None, character: Character) -> dict[str, Any]:
        """What the step shows now."""

        return self.service().view(run, character)

    def take_in(self, run: StepRun | None) -> None:
        """Take in ended jobs and answers in the background when there are any."""

        angles = self.service()
        if run is not None and angles.needs_sync(run):
            take_results(angles, [run.character_id])

    def press(self, character_id: str, run_id: str, action: Mapping[str, Any]) -> None:
        if action["act"] == REFERENCE:
            self._frame.show_step(2)
            return
        if action["act"] == RATE:
            self._frame.rate_step(self.service())
            return
        try:
            angles = self.service()
            batch = angles.prepare(
                character_id,
                run_id,
                action["act"],
                action["rows"],
                angle=action["angle"],
                editor=action["editor"],
            )
            angles.queue(batch, submitter(self._frame.app_controller, surface=SURFACE_DESKTOP))
            message = f"{len(batch.records)} pictures are in the queue."
        except (ProfileError, ProfileStoreError, OSError, RuntimeError, ValueError) as exc:
            message = f"Not done: {exc}"
        self._frame.refresh()
        self._frame.status_var.set(message)


__all__ = ["AngleActions", "CharacterAnglesPanel"]
