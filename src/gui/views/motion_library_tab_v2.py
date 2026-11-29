"""The Motion Library tab (VUX-4, decision D3): a Motion-group tab beside Video Workflow, SVD Img2Vid and Movie Clips.

It hosts the one ``WorkflowMotionLibraryPanel`` and owns no store, index, controller or dialog of its own.  The library
calls, the Harvest Motion workspace, Convert Motion, Batch Convert, Preview Conditioning and the Use as Driving Video
handoff all stay where they were, on the Video Workflow tab; this tab only lays the browser out on a page of its own
and asks that tab to do the work.

* **Use in Video** goes through the Video Workflow tab's ``_apply_library_handoff`` -- the same re-hash, engine check
  and auto-prepare as today's Use as Driving Video -- then brings that tab to the front.  The clip is checked against
  the engine Follow a driving video would use, so it works while the Video tab is in another mode.
* **From History...** lists finished clips (read on a worker) and adds the chosen one with the same "Add to Motion
  Library" details and controller call as the Video tab's Recent outputs.

Nothing here builds a job, submits or queues: ``Intent -> Compiler -> NJR -> JobService`` is untouched.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Mapping, Sequence
from tkinter import ttk
from typing import Any

from src.gui.ui_dispatcher import tk_dispatcher_for
from src.gui.view_contracts.video_experiment_contract import BackgroundWorkRunner, WorkOutcome
from src.gui.views.video_workflow_motion_library_panel_v2 import (
    ImportOptionsAsker,
    WorkflowMotionLibraryPanel,
    prompt_add_details,
)
from src.gui.widgets.scrollable_frame_v2 import ScrollableFrame
from src.utils.thread_registry import get_thread_registry
from src.video.motion_library.handoff import HandoffPlan
from src.video.motion_library.harvest_service import HarvestSourceRef

TAB_ID = "motion_library"
VIDEO_TAB_ID = "video_workflow"

DetailsAsker = Callable[[tk.Misc, str], Mapping[str, Any] | None]


def add_outcome_text(file_name: str, outcome: WorkOutcome) -> str:
    """The same words as Recent outputs' Add to Motion Library."""

    result = outcome.value
    if outcome.error:
        return f"Could not add to the Motion Library: {outcome.error}"
    status = getattr(result, "status", "")
    if status == "failed":
        return f"Not added: {getattr(result, 'reason', '')}"
    if status == "duplicate":
        return str(getattr(result, "reason", "") or "Already in the Motion Library.")
    return f"Added {file_name} to the Motion Library."


class HistoryClipPicker(tk.Toplevel):
    """Finished clips from History, newest first; Add keeps one as a motion reference, Cut opens Harvest on it."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        runner: BackgroundWorkRunner,
        list_outputs: Callable[[], Sequence[Any]],
        on_add: Callable[[Any], None],
        on_cut: Callable[[Any], None] | None = None,
    ) -> None:
        super().__init__(master)
        self.title("Add a finished clip from History")
        self.transient(master.winfo_toplevel())
        self._runner = runner
        self._list_outputs = list_outputs
        self._on_add = on_add
        self._on_cut = on_cut
        self._closed = False
        self.outputs: list[Any] = []
        self.status_var = tk.StringVar(self, value="Reading History...")
        body = ttk.Frame(self, padding=10)
        body.grid(row=0, column=0, sticky="nsew")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(1, weight=1)
        ttk.Label(body, textvariable=self.status_var, justify="left").grid(
            row=0, column=0, sticky="ew", pady=(0, 6)
        )
        self.tree = ttk.Treeview(
            body, columns=("name", "when", "length", "engine"), show="headings", height=12,
            selectmode="browse",
        )  # fmt: skip
        for column, heading, width in (
            ("name", "Clip", 220), ("when", "Finished", 130), ("length", "Length", 140), ("engine", "Engine", 140),
        ):  # fmt: skip
            self.tree.heading(column, text=heading)
            self.tree.column(column, width=width, stretch=column == "name")
        self.tree.grid(row=1, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(body, orient="vertical", command=self.tree.yview)
        scroll.grid(row=1, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scroll.set)
        buttons = ttk.Frame(body)
        buttons.grid(row=2, column=0, columnspan=2, sticky="e", pady=(6, 0))
        self.add_button = ttk.Button(buttons, text="Add to library...", command=self._add)
        self.add_button.grid(row=0, column=0, padx=(0, 6))
        self.cut_button = ttk.Button(buttons, text="Cut a clip from it...", command=self._cut)
        self.cut_button.grid(row=0, column=1, padx=(0, 6))
        ttk.Button(buttons, text="Close", command=self.destroy).grid(row=0, column=2)
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._sync_buttons(), add="+")
        self.tree.bind("<Double-Button-1>", lambda _e: self._add(), add="+")
        self.bind("<Escape>", lambda _e: self.destroy())
        self.bind("<Destroy>", self._on_destroy, add="+")
        self._sync_buttons()
        self.reload()

    def reload(self) -> None:
        self.status_var.set("Reading History...")

        def work() -> WorkOutcome:
            return WorkOutcome(value=list(self._list_outputs()))

        self._runner.start("MotionLibraryHistoryList", work, self._show)

    def _show(self, outcome: WorkOutcome) -> None:
        if self._closed:
            return
        if outcome.error:
            self.status_var.set(f"Could not read History: {outcome.error}")
            return
        self.outputs = list(outcome.value or [])
        self.tree.delete(*self.tree.get_children())
        for index, output in enumerate(self.outputs):
            when = output.completed_at.strftime("%Y-%m-%d %H:%M") if output.completed_at else "-"
            self.tree.insert(
                "", "end", iid=str(index),
                values=(output.file_name, when, output.length_text, output.workflow_label or output.backend_id),
            )  # fmt: skip
        self.status_var.set(
            "Choose a finished clip. Adding it keeps a reference in the library; nothing is queued."
            if self.outputs
            else "History has no finished video clips yet."
        )
        self._sync_buttons()

    def selected(self) -> Any:
        chosen = self.tree.selection()
        if not chosen:
            return None
        index = int(chosen[0])
        return self.outputs[index] if 0 <= index < len(self.outputs) else None

    def select_index(self, index: int) -> None:
        self.tree.selection_set(str(index))
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        chosen = "normal" if self.selected() is not None else "disabled"
        self.add_button.configure(state=chosen)
        self.cut_button.configure(state=chosen if self._on_cut is not None else "disabled")

    def _add(self) -> None:
        output = self.selected()
        if output is not None:
            self._on_add(output)

    def _cut(self) -> None:
        output = self.selected()
        if output is not None and self._on_cut is not None:
            self._on_cut(output)

    def _on_destroy(self, event: Any) -> None:
        if event.widget is self:
            self._closed = True


class MotionLibraryTabFrameV2(ttk.Frame):
    """The Motion Library page.  ``video_tab`` is the Video Workflow tab that keeps the library's controller calls."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        video_tab: Any,
        select_tab: Callable[[str], bool],
        app_state: Any = None,
        ask_details: DetailsAsker = prompt_add_details,
        ask_import_options: ImportOptionsAsker | None = None,
        runner: BackgroundWorkRunner | None = None,
        decode: Any = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(master, style="Panel.TFrame", **kwargs)
        self.video_tab = video_tab
        self.app_state = app_state
        self._select_tab = select_tab
        self._ask_details = ask_details
        self._runner = runner
        self._closed = False
        self._refreshed_once = False
        self.history_picker: HistoryClipPicker | None = None
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.page = ScrollableFrame(self, style="Panel.TFrame")
        self.page.grid(row=0, column=0, sticky="nsew")
        self.page.inner.columnconfigure(0, weight=1)
        self.panel = WorkflowMotionLibraryPanel(
            self.page.inner,
            ports=video_tab._motion_library_ports(),
            mode_provider=self._visibility_mode,
            selected_workflow=video_tab.driving_workflow_identity,
            on_handoff=self.use_in_video,
            on_convert=video_tab._open_motion_conversion,
            on_batch_convert=video_tab._open_motion_batch,
            on_preview_conditioning=video_tab._open_conditioning_preview,
            on_harvest=video_tab.open_motion_harvest,
            on_from_history=self.open_from_history,
            ask_import_options=ask_import_options,
            decode=decode,
        )
        self.panel.grid(row=0, column=0, sticky="nsew", padx=8, pady=8)
        # The Video tab's refreshes (a harvest saved, a conversion accepted, a clip added from Recent outputs)
        # reach this panel through the attribute they always used.
        video_tab.motion_library_panel = self.panel
        self.bind("<Map>", self._on_map, add="+")
        self.bind("<Destroy>", self._on_destroy, add="+")

    # ------------------------------------------------------------------ host

    def _visibility_mode(self) -> str:
        state = (
            self.app_state
            if self.app_state is not None
            else getattr(self.video_tab, "app_state", None)
        )
        return str(getattr(state, "content_visibility_mode", "nsfw") or "nsfw")

    def _work_runner(self) -> BackgroundWorkRunner:
        if self._runner is None:
            dispatcher = tk_dispatcher_for(self)
            self._runner = BackgroundWorkRunner(
                spawn=lambda name, target: get_thread_registry().spawn(
                    target=target,
                    name=name,
                    daemon=False,
                    purpose="Read History or add a clip to the Motion Library without blocking Tk",
                ),
                dispatch=lambda fn: dispatcher.invoke(lambda: self._deliver(fn)),
            )
        return self._runner

    def _deliver(self, finish: Callable[[], None]) -> None:
        if self._closed:
            return
        try:
            if self.winfo_exists():
                finish()
        except tk.TclError:
            pass

    def _on_map(self, event: Any) -> None:
        """The library is read the first time the page is shown, not at startup."""

        if event.widget is self and not self._refreshed_once:
            self._refreshed_once = True
            self.panel.request_refresh()

    def on_content_visibility_mode_changed(self, mode: str | None = None) -> None:
        if not self._closed:
            self.panel.on_content_visibility_mode_changed(mode)

    # ------------------------------------------------------------------ Use in Video

    def use_in_video(self, plan: HandoffPlan) -> None:
        """Today's Use as Driving Video on the Video Workflow tab, then show that tab."""

        self.video_tab._apply_library_handoff(plan)
        if plan.form_fields:
            self._select_tab(VIDEO_TAB_ID)

    # ------------------------------------------------------------------ From History

    def open_from_history(self) -> None:
        picker = self.history_picker
        try:
            if picker is not None and picker.winfo_exists():
                picker.lift()
                picker.reload()
                return
        except tk.TclError:
            pass
        self.history_picker = HistoryClipPicker(
            self,
            runner=self._work_runner(),
            list_outputs=self.video_tab._list_recent_outputs,
            on_add=self._add_from_history,
            on_cut=self._cut_from_history,
        )

    def _add_from_history(self, output: Any) -> None:
        details = self._ask_details(self, output.file_name.rsplit(".", 1)[0])
        if details is None:
            return
        name = output.file_name
        self.panel.say(f"Adding {name} to the Motion Library...")

        def work() -> WorkOutcome:
            return WorkOutcome(value=self.video_tab._add_output_to_library(output, dict(details)))

        def done(outcome: WorkOutcome) -> None:
            text = add_outcome_text(name, outcome)
            asset_id = str(getattr(outcome.value, "asset_id", "") or "")
            if asset_id and not outcome.error:
                self.panel.focus_asset(asset_id)
            else:
                self.panel.request_refresh()
            self.panel.say(text)
            picker = self.history_picker
            if picker is not None:
                try:
                    picker.status_var.set(text)
                except tk.TclError:
                    pass

        self._work_runner().start("MotionLibraryAddFromHistory", work, done)

    def _cut_from_history(self, output: Any) -> None:
        self.video_tab.open_motion_harvest(
            HarvestSourceRef(
                path=output.video_path,
                label=output.file_name,
                job_id=output.job_id,
                surface="motion_library",
                subject=output.visibility_subject or {"name": output.file_name},
            )
        )

    def _on_destroy(self, event: Any) -> None:
        if event.widget is self:
            self._closed = True
            if getattr(self.video_tab, "motion_library_panel", None) is self.panel:
                try:
                    self.video_tab.motion_library_panel = None
                except (AttributeError, tk.TclError):
                    pass


__all__ = ["TAB_ID", "HistoryClipPicker", "MotionLibraryTabFrameV2", "add_outcome_text"]
