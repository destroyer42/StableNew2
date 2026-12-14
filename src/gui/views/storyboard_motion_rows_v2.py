"""The Storyboard tab's motion-driven Continue rows (STORY-MIX-2): the lengths that fit the cut, the driving clip from
the Motion Library or a file, and whether the rows need the experimental opt-in.

Widgets are ``storyboard_motion_row_v2``; the rules are ``storyboard_motion_contract``. Nothing is queued here.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from typing import Any

from src.controller.storyboard_submission_service import ContinueRequest
from src.gui.view_contracts.motion_library_contract import motion_library_ports
from src.gui.view_contracts.storyboard_motion_contract import DrivingClip, clip_name
from src.gui.views.video_workflow_driver_card_v2 import MOTION_LIBRARY_TAB_ID
from src.gui.views.video_workflow_driver_library_picker_v2 import DriverLibraryPicker
from src.gui.widgets.storyboard_motion_row_v2 import MotionRowFields
from src.video.motion_library.handoff import HandoffPlan
from src.video.sequence_plan import ROOT_PARENT
from src.video.storyboard_motion import (
    MotionTake,
    default_length_on_cut,
    lengths_on_cut,
    new_take_workflow,
)
from src.video.storyboard_tree import StoryboardTree
from src.video.workflow_catalog_wan_animate2 import (
    WAN_ANIMATE2_CONTINUE_ID,
    WAN_ANIMATE2_CONTINUE_VERSION,
)

_VIDEO_TYPES = [("Video", "*.mp4 *.mov *.mkv *.webm *.avi"), ("All files", "*.*")]


class StoryboardMotionRows:
    """One tab's motion rows. ``tab`` is the Storyboard tab: its tree, service, work runner and file browser."""

    def __init__(self, tab: Any) -> None:
        self._tab = tab
        self.picker: DriverLibraryPicker | None = None

    def build(self, parent: tk.Misc, on_kind: Callable[[], None]) -> MotionRowFields:
        fields = MotionRowFields(
            parent, on_kind=on_kind, on_library=self.pick_from_library, on_file=self.pick_file
        )
        fields.workflow = self._workflow()
        fields.set_lengths(*self._lengths())
        return fields

    # ------------------------------------------------------------------ what the tree allows

    def refresh(self) -> None:
        """Offer each row the lengths that end on a frame of this Storyboard's cut."""

        lengths, workflow = self._lengths(), self._workflow()
        for row in self._tab.rows_widget.rows:
            if row.motion is not None:
                row.motion.workflow = workflow
                row.motion.set_lengths(*lengths)

    def _workflow(self) -> tuple[str, str]:
        """What a motion row runs now: the same answer the phone gets."""

        registry = getattr(self._tab._service(), "registry", None)
        if registry is None:
            return WAN_ANIMATE2_CONTINUE_ID, WAN_ANIMATE2_CONTINUE_VERSION
        return new_take_workflow(registry)

    def _lengths(self) -> tuple[tuple[int, ...], int | None]:
        tree = self._tab.tree
        registry = None if tree is None else getattr(self._tab._service(), "registry", None)
        if tree is None or registry is None:
            return (), None
        try:
            spec = registry.get(*self._workflow())
        except KeyError:
            return (), None
        cut_fps = int(tree.root.fps)
        return lengths_on_cut(spec, cut_fps), default_length_on_cut(spec, cut_fps)

    def engine_line(self, inherited: str) -> str:
        """The tree's engine line, naming the engine its motion-driven rows run instead."""

        if not any(r.motion is not None and r.motion.is_motion for r in self._tab._row_widgets):
            return inherited
        engine = " ".join(self._workflow())
        return f"{inherited}\nMotion-driven rows use {engine} instead."

    def needs_opt_in(self, tree: StoryboardTree) -> bool:
        """Whether what the rows hold now runs an experimental engine (the service says which)."""

        service = self._tab._service()
        check = getattr(service, "opt_in_needed", None)
        if check is not None:
            rows, _problems = self._tab._continue_rows()
            owner, handoff = self._tab.target or (ROOT_PARENT, None)
            request = ContinueRequest(
                storyboard_id=tree.storyboard_id,
                expected_revision=tree.revision,
                parent_id=owner,
                handoff_index=handoff,
                mode="sequential" if self._tab.mode_var.get() == "sequential" else "parallel",
                rows=rows,
            )
            try:
                return bool(check(request))
            except (KeyError, ValueError, OSError):
                pass  # the Storyboard cannot be read just now; its root's engine still says
        return bool(getattr(service, "needs_experimental_opt_in", lambda _tree: False)(tree))

    # ------------------------------------------------------------------ the driving clip

    def pick_file(self, fields: MotionRowFields) -> None:
        """A file from the native browser; its hash is read on a worker, so a long clip never stalls the window."""

        path = self._tab.ask_open_file(
            parent=self._tab, title="Choose the driving video", filetypes=_VIDEO_TYPES
        )
        if not path:
            return
        pending = DrivingClip(str(path))
        fields.set_clip(pending)

        def read(take: MotionTake) -> None:
            if fields.alive and fields.clip is pending:  # not replaced by a later choice
                fields.set_clip(DrivingClip(take.driver_path, take.driver_sha256))

        def failed(exc: Exception) -> None:
            if fields.alive and fields.clip is pending:
                fields.set_clip(None)
                self._tab._say(str(exc))

        self._tab.runner.submit(
            f"driving-clip-{id(fields)}",
            lambda: MotionTake.for_clip(pending.path),
            on_result=read,
            on_error=failed,
        )

    def pick_from_library(self, fields: MotionRowFields) -> None:
        """The driver card's library picker, for this row: it re-hashes and checks the clip against the engine."""

        if self.picker is not None and self.picker.winfo_exists():
            self.picker.destroy()  # it was choosing for another row, or for this one again
        app = self._tab.app_controller
        select: Any = getattr(getattr(app, "main_window", None), "select_tab", None)

        def open_library() -> None:
            select(MOTION_LIBRARY_TAB_ID)

        def use(plan: HandoffPlan) -> None:
            if fields.alive and plan.ok:
                fields.set_clip(DrivingClip(plan.path, plan.sha256, plan.binding))
                self._tab._say(f"Driving clip: {clip_name(plan.path)}.")

        self.picker = DriverLibraryPicker(
            self._tab,
            ports=motion_library_ports(app.get_video_workflow_controller),
            selected_workflow=self._workflow,
            on_handoff=use,
            mode_provider=lambda: str(
                getattr(self._tab.app_state, "content_visibility_mode", "nsfw") or "nsfw"
            ),
            on_open_library=open_library if callable(select) else None,
        )


__all__ = ["StoryboardMotionRows"]
