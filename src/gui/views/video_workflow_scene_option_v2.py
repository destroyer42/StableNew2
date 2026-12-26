"""The optional setting picture of the Driving video card (COMPOSE-SCENE-FORM).

Shown on the Follow a driving video task. With a setting picture, Queue first makes a still of the start picture's person in
that place, and the clip starts from the still; without one the job is what it always was. The two jobs, and what happens
when the still fails, are ``src/controller/scene_clip_service.py``. A choice lasts while the task does.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Mapping
from pathlib import Path
from tkinter import filedialog, ttk
from typing import Any

from src.controller.scene_clip_service import SCENE_LINES, queue_scene_clip, scene_clip_request
from src.gui.ui_dispatcher import tk_dispatcher_for
from src.gui.view_contracts.background_work import pooled_spawn
from src.gui.view_contracts.video_experiment_contract import BackgroundWorkRunner, WorkOutcome
from src.gui.view_contracts.video_motion_prep_contract import PREPARED_FIELD
from src.gui.widgets.responsive_wrap_v2 import bind_wraplength
from src.video.motion_alignment_preparation import is_aligned_record
from src.video.video_workflow_njr_builder import MOTION_SOURCE_BLOCKED_FIELD
from src.video.workflow_tasks import TASK_FOLLOW_CLIP

_PICTURES = [("Pictures", "*.png *.jpg *.jpeg *.webp"), ("All files", "*.*")]
HELP_ID = "motion.setting"


class SceneOption(ttk.Frame):
    """Setting picture: its name, Choose and Clear."""

    def __init__(self, master: tk.Misc, tab: Any) -> None:
        super().__init__(master, style="Panel.TFrame")
        self._tab = tab
        self.columnconfigure(1, weight=1)
        self.path_var = tk.StringVar(tab, value="")
        self.name_var = tk.StringVar(tab, value="None")
        #: Test seam: the runner that checks and queues the still off the Tk thread.
        self.runner: BackgroundWorkRunner | None = None
        self.queueing = False
        label = ttk.Label(self, text="Setting picture (optional)", style="Dark.TLabel")
        label.grid(row=0, column=0, sticky="w", padx=(0, 6))
        name = ttk.Label(self, textvariable=self.name_var, style="Muted.TLabel")
        name.grid(row=0, column=1, sticky="ew")
        self.choose_button = ttk.Button(self, text="Choose…", command=self._on_choose)
        self.choose_button.grid(row=0, column=2, padx=(6, 0))
        self.clear_button = ttk.Button(self, text="Clear", command=self.reset)
        self.clear_button.grid(row=0, column=3, padx=(6, 0))
        self.note = ttk.Label(
            self, text=" ".join(SCENE_LINES), style="Muted.TLabel", justify="left"
        )
        self.note.grid(row=1, column=0, columnspan=4, sticky="ew", pady=(4, 0))
        bind_wraplength(self.note)
        tab._attach_setting_help("scene_picture", HELP_ID, label, self.choose_button)
        self.refresh()

    @property
    def offered(self) -> bool:
        tab = self._tab
        return bool(
            getattr(tab, "_task", "") == TASK_FOLLOW_CLIP
            and not tab._several_images()
            and tab._experiment_controller() is not None
        )

    @property
    def active(self) -> bool:
        return self.offered and bool(self.path_var.get())

    def refresh(self) -> None:
        chosen = self.path_var.get()
        self.name_var.set(Path(chosen).name if chosen else "None")
        self.clear_button.state(["!disabled" if chosen else "disabled"])
        if chosen:
            self.note.grid()
        else:
            self.note.grid_remove()
        if self.offered:
            self.grid()
        else:
            self.grid_remove()

    def set_picture(self, path: str) -> None:
        self.path_var.set(str(path or ""))
        self.refresh()
        self._tab.submission_notice.clear()
        self._tab._refresh_queue_gate()

    def reset(self) -> None:
        if self.path_var.get():
            self.set_picture("")
        self.refresh()

    def _on_choose(self) -> None:
        chosen = filedialog.askopenfilename(title="Choose the setting picture", filetypes=_PICTURES)
        if chosen:
            self.set_picture(chosen)

    # ------------------------------------------------------------------ what the tab asks

    def summary(self) -> list[str]:
        """The Run summary's part for it (read on every change of the form, so the field follows the task too)."""

        self.refresh()
        return [f"first a picture in the setting {self.name_var.get()}"] if self.active else []

    def block_reason(self) -> str:
        if self.queueing:
            return "Checking the clip and its setting picture..."
        if not self.active:
            return ""
        if self._tab._two_shot().active:
            return "A setting picture works with one clip. Turn the prompt-only shot off, or clear the setting."
        if self._tab._variants_on():
            return (
                "A setting picture works with one clip. Set Vary to Nothing, or clear the setting."
            )
        return ""

    def _request(self) -> dict[str, Any]:
        """The clip the form asks for now, for the still to carry. Raises ``ValueError`` with why it cannot."""

        tab = self._tab
        form = tab.get_video_workflow_state(for_submission=True)
        if blocked := str(form.get(MOTION_SOURCE_BLOCKED_FIELD) or ""):
            raise ValueError(blocked)
        if is_aligned_record(form.get(PREPARED_FIELD)):
            # A line-up made for the start picture: the movement as recorded is what the still falls back to.
            form.pop(PREPARED_FIELD)
            form.update(tab._motion_prep_session.submission_fields())
        view = tab._whole_driver()
        if not view.active:
            asked = tab.alignment_host.session.queue_request()
            return scene_clip_request(form, window=None if asked is None else asked[1])
        policy = tab._length_policy()
        source = None if policy is None else tab._driver_host.whole_driver_source(policy.fps)
        if source is None:
            raise ValueError("The driving video has not been read yet.")
        option = tab.driver_card.whole_driver
        form.setdefault("interpolation", {"enabled": False})
        whole: Mapping[str, Any] = {
            "driver_frames": source.frames,
            "start": source.start,
            "convert": source.convert,
            "cover": None if source.cover is None else list(source.cover),
            "join_blend_frames": option.join_blend_frames,
            "use_cache": option.cache_wanted,
            "engine": list(option.chosen_engine()),
        }
        return scene_clip_request(form, whole=whole)

    def queue_instead(self, start_picture: str) -> bool:
        """Queue the still first when a setting is chosen; ``False`` leaves the clip to the tab."""

        if not self.active:
            return False
        self._queue(start_picture)
        return True

    def _queue(self, start_picture: str) -> None:
        """Queue the still, which carries the clip; nothing here is lined up, the still does not exist yet."""

        tab = self._tab
        setting = self.path_var.get()
        try:
            request = self._request()
        except ValueError as error:
            tab._fail(f"Not queued: {error}")
            return
        controller, video = tab.app_controller, tab._experiment_controller()

        def work() -> WorkOutcome:
            return WorkOutcome(
                value=queue_scene_clip(
                    controller, video, Path(start_picture), Path(setting), request
                )
            )

        def done(outcome: WorkOutcome) -> None:
            self.queueing = False
            if outcome.error:
                tab._fail(f"Not queued: {outcome.error}")
                tab._refresh_queue_gate()
                return
            sync = getattr(controller, "sync_queue_state_after_direct_submission", None)
            if callable(sync):
                sync()
            message = (
                f"Queued the picture in the setting as job {outcome.value}. The clip is queued when it is ready; "
                "if it fails or is cancelled, no clip is made."
            )
            tab.status_var.set(message)
            tab._refresh_queue_gate()
            tab.submission_notice.show_queued(message, on_view_queue=tab._on_view_queue)

        self.queueing = True
        tab.status_var.set("Checking the clip and its setting picture...")
        tab._refresh_queue_gate()
        self._work_runner().start("video-scene-clip-queue", work, done)

    def _work_runner(self) -> BackgroundWorkRunner:
        if self.runner is None:
            self.runner = BackgroundWorkRunner(
                spawn=pooled_spawn("Check and queue a clip's setting still without blocking Tk"),
                dispatch=tk_dispatcher_for(self).invoke,
            )
        return self.runner


__all__ = ["HELP_ID", "SceneOption"]
