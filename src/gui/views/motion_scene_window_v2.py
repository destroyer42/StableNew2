"""The experimental Motion scene window (MOTION-SCENE-1): make, keep and run a row of movements. Presentation only.

Everything is asked of ``MotionSceneService`` on the work runner, because it may hash, probe or cut video files. The
consent box covers one job: it is cleared again once that job is in the queue.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import filedialog, ttk
from typing import Any

from src.controller.motion_scene_service import MotionSceneService, SceneDraft
from src.gui.view_contracts.edit_work_runner import build_edit_work_runner
from src.gui.widgets.scrollable_frame_v2 import ScrollableFrame

RUN_TEXT = "Put the person back in"
SAVE_TEXT = "Save as motion scene"
_PICTURES = [("Pictures", "*.png *.jpg *.jpeg *.webp"), ("All files", "*.*")]


class MotionSceneWindowV2(tk.Toplevel):
    def __init__(
        self,
        parent: tk.Misc,
        service: Any,
        *,
        take: tuple[str, str] | None = None,
        on_made: Callable[[str], None] | None = None,
        runner: Any = None,
    ) -> None:
        super().__init__(parent)
        self.title("Motion scene (experimental)")
        self.geometry("640x760")
        self.service = service
        self._on_made = on_made
        self._runner = runner or build_edit_work_runner(self)
        self.draft: SceneDraft | None = None
        self._scenes: tuple[Any, ...] = ()
        self._assets: tuple[tuple[str, str], ...] = ()
        self.chosen_assets: list[str] = []
        self.picture_var = tk.StringVar(self)
        self.title_var = tk.StringVar(self, value="Motion scene")
        self.name_var = tk.StringVar(self)
        self.scene_var = tk.StringVar(self)
        self.row_var = tk.StringVar(self, value="Reading the finished row…")
        self.plan_var = tk.StringVar(self)
        self.order_var = tk.StringVar(self, value="No clip added yet.")
        self.library_name_var = tk.StringVar(self)
        self.library_words_var = tk.StringVar(self)
        self.consent_var = tk.BooleanVar(self, value=False)
        self.status_var = tk.StringVar(self)
        self._build(take is not None)
        self.reload()
        if take is not None:
            self._work("draft", lambda: self._read_row(*take), self._show_row)

    # ------------------------------------------------------------------ build

    def _build(self, with_row: bool) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        page = ScrollableFrame(self)
        page.grid(row=0, column=0, sticky="nsew")
        body = page.inner

        box = self._box(
            body, "Picture", "Who the scene is about. Every part starts from this picture."
        )
        self._entry(box, self.picture_var)
        self._button(box, "Choose…", self._ask_picture)

        if with_row:
            box = self._box(body, "This finished row", "The row that ends at the take you picked.")
            ttk.Label(box, textvariable=self.row_var, wraplength=560).pack(anchor="w")
            self.run_row_button = self._button(box, RUN_TEXT, self.run_row)
            self._hint(box, "Makes every clip again from the picture, with the same movements.")
            self._entry(box, self.name_var, "Name")
            self.save_row_button = self._button(box, SAVE_TEXT, self.save_row)
            self._hint(box, "Keeps the movements, so you can use them with another picture.")
            self.run_row_button.state(["disabled"])
            self.save_row_button.state(["disabled"])

        box = self._box(body, "Run a saved scene", "The same movements with the picture above.")
        self.scene_combo = ttk.Combobox(box, textvariable=self.scene_var, state="readonly")
        self.scene_combo.pack(fill="x", pady=2)
        self.scene_combo.bind("<<ComboboxSelected>>", lambda _e: self.show_plan())
        ttk.Label(box, textvariable=self.plan_var, wraplength=560).pack(anchor="w")
        self.run_scene_button = self._button(box, "Run with this picture", self.run_scene)

        box = self._box(
            body, "Make a scene from words", "One line for each clip, about five seconds each."
        )
        self._entry(box, self.title_var, "Title")
        self.lines_text = tk.Text(box, height=5, wrap="word")
        self.lines_text.pack(fill="x", pady=2)
        self.make_button = self._button(box, "Make the scene", self.make_scene)
        self._hint(box, "When it is done, pick its last take and press “Put the person back in”.")

        box = self._box(
            body, "Save clips you already have", "Add Motion Library clips in playing order."
        )
        self.asset_list = tk.Listbox(box, height=5, exportselection=False)
        self.asset_list.pack(fill="x", pady=2)
        self._button(box, "Add clip", self.add_asset)
        self._button(box, "Clear", self.clear_assets)
        ttk.Label(box, textvariable=self.order_var, wraplength=560).pack(anchor="w")
        self._entry(box, self.library_words_var, "Words")
        self._entry(box, self.library_name_var, "Name")
        self.save_library_button = self._button(box, SAVE_TEXT, self.save_library)

        foot = ttk.Frame(self, padding=8)
        foot.grid(row=1, column=0, sticky="ew")
        ttk.Checkbutton(
            foot,
            text="This is experimental. Allow it for the next job.",
            variable=self.consent_var,
        ).pack(anchor="w")
        ttk.Label(foot, textvariable=self.status_var, wraplength=600).pack(anchor="w")

    def _box(self, parent: tk.Misc, title: str, hint: str) -> ttk.LabelFrame:
        box = ttk.LabelFrame(parent, text=title, padding=8)
        box.pack(fill="x", padx=8, pady=4)
        self._hint(box, hint)
        return box

    @staticmethod
    def _hint(parent: tk.Misc, text: str) -> None:
        ttk.Label(parent, text=text, wraplength=560).pack(anchor="w")

    @staticmethod
    def _entry(parent: tk.Misc, variable: tk.StringVar, label: str = "") -> None:
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=2)
        if label:
            ttk.Label(row, text=label, width=8).pack(side="left")
        ttk.Entry(row, textvariable=variable).pack(side="left", fill="x", expand=True)

    @staticmethod
    def _button(parent: tk.Misc, text: str, command: Callable[[], None]) -> ttk.Button:
        button = ttk.Button(parent, text=text, style="Dark.TButton", command=command)
        button.pack(anchor="w", pady=2)
        return button

    # ------------------------------------------------------------------ work

    def _work(self, key: str, work: Callable[[], Any], on_result: Callable[[Any], None]) -> None:
        self._runner.submit(key, work, on_result=on_result, on_error=self._fail)

    def _fail(self, error: Exception) -> None:
        self.status_var.set(str(error) or type(error).__name__)

    def _queue(self, work: Callable[[bool], Any], on_result: Callable[[Any], None]) -> None:
        """Run a submission; one at a time, and its consent is used up when it is queued."""

        allowed = bool(self.consent_var.get())
        self.status_var.set("Preparing the job…")
        self._set_queueing(True)

        def done(result: Any) -> None:
            self.consent_var.set(False)
            self._set_queueing(False)
            on_result(result)

        def failed(error: Exception) -> None:
            self._set_queueing(False)
            self._fail(error)

        self._runner.submit("queue", lambda: work(allowed), on_result=done, on_error=failed)

    def _set_queueing(self, busy: bool) -> None:
        state = ["disabled"] if busy else ["!disabled"]
        self.make_button.state(state)
        self.run_scene_button.state(state)
        if self.draft is not None:
            self.run_row_button.state(state)

    # ------------------------------------------------------------------ actions

    def reload(self) -> None:
        self._work(
            "lists", lambda: (self.service.scenes(), self.service.library_clips()), self._show_lists
        )

    def _show_lists(self, found: tuple[Any, Any]) -> None:
        self._scenes, self._assets = found
        self.scene_combo.configure(
            values=[f"{scene.name} ({len(scene.parts)} parts)" for scene in self._scenes]
        )
        self.asset_list.delete(0, "end")
        for _asset_id, label in self._assets:
            self.asset_list.insert("end", label)

    def _ask_picture(self) -> None:
        path = filedialog.askopenfilename(parent=self, filetypes=_PICTURES)
        if path:
            self.picture_var.set(path)

    def _read_row(self, storyboard_id: str, take_id: str) -> tuple[SceneDraft, str]:
        draft = self.service.draft_from_take(storyboard_id, take_id)
        try:
            return draft, self.service.plan(draft.parts).summary()
        except ValueError as exc:  # too long to run in one job, but it can still be kept
            return draft, str(exc)

    def _show_row(self, found: tuple[SceneDraft, str]) -> None:
        self.draft, summary = found
        self.row_var.set(summary)
        if not self.picture_var.get():
            self.picture_var.set(self.draft.picture)
        self.run_row_button.state(["!disabled"])
        self.save_row_button.state(["!disabled"])

    def run_row(self) -> None:
        draft, picture = self.draft, self.picture_var.get().strip()
        if draft is not None:
            self._queue(
                lambda allowed: self.service.submit(draft, picture, experimental_opt_in=allowed),
                self._queued,
            )

    def save_row(self) -> None:
        draft, name = self.draft, self.name_var.get()
        if draft is not None:
            self._work("save", lambda: self.service.save_draft(name, draft), self._saved)

    def _chosen_scene(self) -> Any:
        index = self.scene_combo.current()
        return self._scenes[index] if 0 <= index < len(self._scenes) else None

    def show_plan(self) -> None:
        scene = self._chosen_scene()
        if scene is not None:
            self.plan_var.set("")
            self._runner.submit(
                "plan",
                lambda: self.service.plan(scene.parts).summary(),
                on_result=self.plan_var.set,
                on_error=lambda error: self.plan_var.set(str(error)),
            )

    def run_scene(self) -> None:
        scene, picture = self._chosen_scene(), self.picture_var.get().strip()
        if scene is None:
            self.status_var.set("Pick a saved scene first.")
            return
        self._queue(
            lambda allowed: self.service.submit_scene(
                scene.scene_id, picture, experimental_opt_in=allowed
            ),
            self._queued,
        )

    def make_scene(self) -> None:
        lines = self.lines_text.get("1.0", "end").splitlines()
        picture, title = self.picture_var.get().strip(), self.title_var.get().strip()
        self._queue(
            lambda allowed: self.service.make_scene(
                picture, lines, title=title or "Motion scene", experimental_opt_in=allowed
            ),
            self._made,
        )

    def _made(self, result: Any) -> None:
        self.status_var.set(
            "Queued: one job makes the whole row. It is open in the Storyboard tab."
        )
        if self._on_made is not None:
            self._on_made(result.tree.storyboard_id)

    def _queued(self, _job_id: str) -> None:
        self.status_var.set("Queued as one job.")

    def _saved(self, scene: Any) -> None:
        self.status_var.set(f"Saved “{scene.name}”.")
        self.reload()

    def add_asset(self) -> None:
        for index in self.asset_list.curselection():  # type: ignore[no-untyped-call]
            self.chosen_assets.append(self._assets[index][0])
        self._show_order()

    def clear_assets(self) -> None:
        self.chosen_assets.clear()
        self._show_order()

    def _show_order(self) -> None:
        labels = dict(self._assets)
        self.order_var.set(
            "  →  ".join(labels.get(asset_id, "?") for asset_id in self.chosen_assets)
            or "No clip added yet."
        )

    def save_library(self) -> None:
        name, words = self.library_name_var.get(), self.library_words_var.get()
        chosen = tuple(self.chosen_assets)
        self._work(
            "save", lambda: self.service.save_library_clips(name, chosen, words), self._saved
        )


def open_motion_scene(tab: Any, take_id: str | None = None) -> MotionSceneWindowV2 | None:
    """Open the window for the Storyboard ``tab``, on the row that ends at ``take_id`` when one is given."""

    getter = getattr(tab.app_controller, "get_video_workflow_controller", None)
    if not callable(getter):
        tab._say("The video workflow controller is not available.")
        return None
    take = None if take_id is None or tab.tree is None else (tab.tree.storyboard_id, take_id)
    return MotionSceneWindowV2(
        tab, MotionSceneService(getter()), take=take, on_made=tab.open_storyboard
    )


def motion_scene_button(bar: tk.Misc, tab: Any) -> ttk.Button:
    return ttk.Button(
        bar, text="Motion scene…", style="Dark.TButton", command=lambda: open_motion_scene(tab)
    )


__all__ = [
    "RUN_TEXT",
    "SAVE_TEXT",
    "MotionSceneWindowV2",
    "motion_scene_button",
    "open_motion_scene",
]
