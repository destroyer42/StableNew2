"""Clip recipes on one row: a Storyboard Continue row or a Multi-shot shot (RECIPES-3 RC-3).

The row-level bar is the same :class:`~src.gui.views.video_workflow_recipe_host.ClipRecipeBar` the Video Workflow
header uses (compact), and every decision is the same pure planner, ``src/video/clip_recipe_apply.py``: **set what the
recipe holds and the row can use, leave everything else, and say what was not applied.** A row has no engine, Movement
chip, helpers or hand-off of its own, and smoothing is the take's (the sequence's), so those are *named* as not applied;
the recipe's motion words are added to the row's prompt as ``compose_prompt`` does. There is no second planner and no
second write path: recipes are read and saved only through ``src.app.clip_recipe_library``, on workers.

Applying fills **only that row** and nothing else: it never queues, never records consent, never touches the other rows
or the form, and the values are copies, never links. A row's recipe is not recorded on the job (provenance is the
Video Workflow form's own).

These classes are the *hosts* the bar needs (what the row is, how to write a plan into it, what it holds for a save).
They hold no rule.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from src.app.clip_recipe_library import library_of
from src.gui.view_contracts.storyboard_tree_contract import SEED_FIXED, SEED_RANDOM
from src.gui.views.video_workflow_recipe_host import (
    ClipRecipeBar,
    recipe_visible,
    write_plan,
)
from src.video.clip_recipe_apply import (
    MODE_ROW,
    MODE_SHOT,
    ApplyContext,
    ApplyPlan,
    FormFacts,
    SaveFacts,
    Write,
    plan,
    save_target,
)
from src.video.motion_prompt_ideas import recipe_name

SAVE_ROW_TEXT = "Save row..."
SAVE_SHOT_TEXT = "Save shot..."


class _RowRecipeHost:
    """What a row is, as the bar needs it (see the module docstring). Subclasses write and read their own widgets."""

    mode = MODE_ROW

    def __init__(self, content_mode: Callable[[], str]) -> None:
        self._content_mode = content_mode

    # -- what the row is ----------------------------------------------------------------------------------------

    def target(self) -> str:
        """The recipe form this row saves as and lists first: Continue clip for a Storyboard row, else Make a clip."""

        return save_target(self.mode, False)

    def forget(self) -> None:
        """Nothing is remembered about a row (no provenance is recorded for one)."""

    def show_form_for(self, recipe: Any) -> str:
        """A row is already on screen: there is no other form to show (Use in Video is the header bar's)."""

        return ""

    def facts(self) -> FormFacts:
        return FormFacts(mode=self.mode)

    def context(self) -> ApplyContext:
        return ApplyContext(records={})

    def plan_for(self, recipe: Any) -> ApplyPlan:
        return plan(recipe, self.facts(), self.context())

    def is_visible(self, recipe: Any) -> bool:
        return recipe_visible(self._content_mode(), recipe)

    # -- writing a plan -------------------------------------------------------------------------------------------

    def apply(self, applying: ApplyPlan) -> ApplyPlan:
        """Write the plan into this row only. A write the row could not make moves to the skipped list."""

        return write_plan(self, applying)

    # -- reading the row -----------------------------------------------------------------------------------------

    def save_facts(self) -> SaveFacts:
        raise NotImplementedError

    def default_name(self) -> str:
        words = " ".join(self.save_facts().prompt.split())
        return recipe_name(words) if words else ""


class StoryboardRowRecipeHost(_RowRecipeHost):
    """One Continue row of the Storyboard tab: its prompt, negative prompt and seed (Random or Fixed)."""

    mode = MODE_ROW

    def __init__(self, row: Any, content_mode: Callable[[], str]) -> None:
        super().__init__(content_mode)
        self._row = row

    def _write_prompt(self, write: Write) -> str:
        self._row.prompt_var.set(str(write.value))
        return ""

    def _write_negative(self, write: Write) -> str:
        self._row.negative_var.set(str(write.value))
        return ""

    def _write_seed(self, write: Write) -> str:
        row = self._row
        if write.value == "":  # the recipe says "new": a seed is drawn when the row is queued
            row.seed_mode_var.set(SEED_RANDOM)
            row.seed_var.set("")
        else:
            row.seed_mode_var.set(SEED_FIXED)
            row.seed_var.set(str(write.value))
        return ""

    def save_facts(self) -> SaveFacts:
        row = self._row
        return SaveFacts(
            mode=MODE_ROW,
            prompt=row.prompt_var.get(),
            negative=row.negative_var.get(),
            seed=row.seed_var.get() if row.seed_mode == SEED_FIXED else "",
        )


@dataclass(frozen=True)
class ShotRecipeSupport:
    """What the Multi-shot panel needs of the Video Workflow tab to give every shot a recipe bar."""

    library_provider: Callable[[], Any]
    content_mode: Callable[[], str]
    #: The form's engine (a shot's length is the nearest one that engine offers) and the PC's installed engines.
    engine_id: Callable[[], str]
    context: Callable[[], ApplyContext]
    #: The seconds a frame count is on the form's engine, or ``None`` when it has none.
    seconds_for: Callable[[int | None], float | None]
    on_manage: Callable[[str], None] = lambda _recipe_id: None


class ShotRecipeHost(_RowRecipeHost):
    """One shot of the Multi-shot panel: its prompt, length and seed. The keyframe is never part of a recipe."""

    mode = MODE_SHOT

    def __init__(self, panel: Any, row: Any, support: ShotRecipeSupport) -> None:
        super().__init__(support.content_mode)
        self._panel = panel
        self._row = row
        self._support = support

    def facts(self) -> FormFacts:
        return FormFacts(mode=MODE_SHOT, engine_id=self._support.engine_id())

    def context(self) -> ApplyContext:
        return self._support.context()

    def _write_prompt(self, write: Write) -> str:
        self._row.prompt_var.set(str(write.value))
        return ""

    def _write_seed(self, write: Write) -> str:
        self._row.seed_var.set(str(write.value))
        return ""

    def _write_length(self, write: Write) -> str:
        frames = int(write.value)
        if frames not in self._panel._frame_counts().values():
            return "this engine does not offer that length"
        self._panel._select_length(self._row, frames)
        return ""

    def save_facts(self) -> SaveFacts:
        panel, row = self._panel, self._row
        shot = panel.shots()[panel._rows.index(row)]
        return SaveFacts(
            mode=MODE_SHOT,
            prompt=shot.prompt,
            seed=shot.seed,
            length_seconds=self._support.seconds_for(shot.frame_count),
            unsaved=("Keyframe",) if shot.keyframe_path else (),
        )


def storyboard_row_bar(
    parent: Any,
    row: Any,
    *,
    app_controller: Any,
    content_mode: Callable[[], str],
    on_manage: Callable[[str], None],
    **bar_options: Any,
) -> ClipRecipeBar:
    """The recipe bar of one Storyboard Continue row."""

    return ClipRecipeBar(
        parent,
        host=StoryboardRowRecipeHost(row, content_mode),
        library_provider=lambda: library_of(app_controller),
        on_manage=on_manage,
        compact=True,
        save_text=SAVE_ROW_TEXT,
        **bar_options,
    )


def shot_bar(
    parent: Any, panel: Any, row: Any, support: ShotRecipeSupport, **bar_options: Any
) -> ClipRecipeBar:
    """The recipe bar of one Multi-shot shot."""

    return ClipRecipeBar(
        parent,
        host=ShotRecipeHost(panel, row, support),
        library_provider=support.library_provider,
        on_manage=support.on_manage,
        compact=True,
        save_text=SAVE_SHOT_TEXT,
        **bar_options,
    )


__all__ = [
    "SAVE_ROW_TEXT",
    "SAVE_SHOT_TEXT",
    "ShotRecipeHost",
    "ShotRecipeSupport",
    "StoryboardRowRecipeHost",
    "shot_bar",
    "storyboard_row_bar",
]
