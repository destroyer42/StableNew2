"""Compact job history renderer for the Pipeline tab."""

from __future__ import annotations

import os
import subprocess
import sys
import time
import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

from src.controller.content_visibility_resolver import ContentVisibilityResolver
from src.controller.pipeline_controller_services.history_handoff_service import (
    HistoryHandoffService,
)
from src.gui import theme_v2 as theme_mod
from src.gui.controllers.history_compare_service import (
    has_recorded_parent,
    resolve_history_repository,
)
from src.gui.controllers.history_iterate_service import HistoryIterateRefused, HistoryIterateService
from src.gui.controllers.video_workspace_handoff import (
    route_job_to_storyboard,
    route_job_to_video_continue,
    route_job_to_video_rerun,
    route_video_to_motion_harvest,
)
from src.gui.history_compare_dialog import HistoryCompareDialog
from src.gui.history_iterate_dialog import CHOICE_REVIEW, HistoryIterateDialog
from src.gui.view_contracts.history_artifact_contract import resolve_recorded_artifact
from src.gui.view_contracts.history_sequence_contract import (
    ACTION_REPLAY,
    ACTION_RESUME,
    run_sequence_action,
)
from src.gui.view_contracts.job_summary_contract import (
    HISTORY_COLUMN_WIDTHS,
    HISTORY_COLUMNS,
    HISTORY_HEADINGS,
    JobSummary,
    format_completed,
    or_dash,
    status_mark,
    summarize_job,
)
from src.gui.view_contracts.media_inspector_contract import ViewerNavigator
from src.gui.view_contracts.movie_clips_contract import extract_source_paths_from_bundle
from src.gui.widgets.flow_row_v2 import FlowRow
from src.gui.widgets.media_inspector import MediaInspector as ThumbnailWidget
from src.gui.widgets.media_inspector import MediaInspector as VideoPreviewWidget
from src.gui.widgets.table_column_widths import TableColumnWidths
from src.pipeline.artifact_contract import extract_artifact_paths
from src.queue.job_history_store import (
    INTERRUPTED_RESTART_ACTION_REQUIRED,
    JobHistoryEntry,
)
from src.utils.os_shell import open_file, reveal_in_file_manager
from src.video.after_clip import outcome_lines
from src.video.motion_library.harvest_service import HarvestSourceRef
from src.video.sequence_history import SequenceHistoryInfo, sequence_history_info
from src.video.video_artifact_helpers import extract_source_image_for_handoff
from src.video.video_review_group import snapshot_is_experiment_arm

_IMAGE_OUTPUT_SUFFIXES = {
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".bmp",
    ".tiff",
    ".tif",
}
_MOVIE_CLIPS_SOURCE_SUFFIXES = _IMAGE_OUTPUT_SUFFIXES | {
    ".mp4",
    ".mov",
    ".mkv",
    ".avi",
    ".webm",
}


@dataclass(frozen=True)
class HistoryActionState:
    """The currently legal, callable actions for one history entry."""

    open_folder: bool
    replay: bool
    svd: bool
    video_workflow: bool
    movie_clips: bool
    explain: bool
    video_review: bool = False
    sequence_resume: bool = False
    sequence_replay: bool = False
    iterate: bool = False
    compare: bool = False
    harvest: bool = False
    storyboard: bool = False
    rerun: bool = False


class JobHistoryPanelV2(ttk.Frame):
    """Show recent job history entries (completion timestamps, packs, duration, output)."""

    SLOW_REFRESH_THRESHOLD_MS = 20.0

    def __init__(
        self,
        master: tk.Misc,
        *,
        controller: Any | None = None,
        app_state: Any | None = None,
        theme: Any | None = None,
        folder_opener: Callable[[str], None] | None = None,
        manage_app_state_subscriptions: bool = True,
        **kwargs,
    ) -> None:
        style_name = theme_mod.SURFACE_FRAME_STYLE
        super().__init__(master, style=style_name, padding=theme_mod.PADDING_MD, **kwargs)
        self.controller = controller
        self.app_state = app_state
        self._manage_app_state_subscriptions = bool(manage_app_state_subscriptions)
        self._folder_opener = folder_opener or self._default_open_folder
        self._entries: dict[str, JobHistoryEntry] = {}
        self._item_to_job: dict[str, str] = {}
        self._selected_job_id: str | None = None
        self._tooltip: tk.Toplevel | None = None
        self._last_history_signature: tuple[tuple[str, tuple[str, ...]], ...] = ()
        self._refresh_metrics: dict[str, dict[str, float | int]] = {}

        header_style = theme_mod.STATUS_STRONG_LABEL_STYLE
        ttk.Label(self, text="Job History", style=header_style).pack(anchor=tk.W, pady=(0, 4))

        # GUI-COMPLETE-760: the actions wrap onto further rows instead of being cut off by the column width.
        action_bar = FlowRow(self, style=style_name)
        action_bar.pack(fill=tk.X, pady=(0, 4))
        self._action_bar = action_bar
        self.open_btn = ttk.Button(
            action_bar,
            text="Open Output Folder",
            command=self._on_open_folder,
            state=tk.DISABLED,
        )
        action_bar.add(self.open_btn)
        self.replay_btn = ttk.Button(
            action_bar,
            text="Replay Job",
            command=self._on_replay_job,
            state=tk.DISABLED,
        )
        action_bar.add(self.replay_btn)
        self.iterate_btn = ttk.Button(
            action_bar,
            text="Iterate...",
            command=self._on_iterate,
            state=tk.DISABLED,
        )
        action_bar.add(self.iterate_btn)
        self.compare_btn = ttk.Button(
            action_bar,
            text="Compare with Parent",
            command=self._on_compare,
            state=tk.DISABLED,
        )
        action_bar.add(self.compare_btn)
        self._compare_window: Any = None
        self.svd_btn = ttk.Button(
            action_bar,
            text="Animate with SVD",
            command=self._on_send_to_svd,
            state=tk.DISABLED,
        )
        action_bar.add(self.svd_btn)
        self.video_workflow_btn = ttk.Button(
            action_bar,
            text="Make Video",
            command=self._on_send_to_video_workflow,
            state=tk.DISABLED,
        )
        action_bar.add(self.video_workflow_btn)
        self.movie_clips_btn = ttk.Button(
            action_bar,
            text="Movie Clips",
            command=self._on_send_to_movie_clips,
            state=tk.DISABLED,
        )
        action_bar.add(self.movie_clips_btn)
        self.harvest_btn = ttk.Button(
            action_bar,
            text="Harvest Motion",
            command=self._on_harvest_motion,
            state=tk.DISABLED,
        )
        action_bar.add(self.harvest_btn)
        self.continue_btn = ttk.Button(
            action_bar,
            text="Continue this clip",
            command=self._on_continue_clip,
            state=tk.DISABLED,
        )
        action_bar.add(self.continue_btn)
        self.storyboard_btn = ttk.Button(
            action_bar,
            text="Continue in Storyboard",
            command=self._on_continue_in_storyboard,
            state=tk.DISABLED,
        )
        action_bar.add(self.storyboard_btn)
        self.rerun_btn = ttk.Button(
            action_bar,
            text="Re-run with tweaks...",
            command=self._on_rerun_with_tweaks,
            state=tk.DISABLED,
        )
        action_bar.add(self.rerun_btn)
        self.explain_btn = ttk.Button(
            action_bar,
            text="Explain Job",
            command=self._on_explain_job,
            state=tk.DISABLED,
        )
        action_bar.add(self.explain_btn)
        self.review_btn = ttk.Button(
            action_bar,
            text="Review Experiment",
            command=self._on_review_video_experiment,
            state=tk.DISABLED,
        )
        action_bar.add(self.review_btn)
        self.browse_btn = ttk.Button(action_bar, text="Browse All...", command=self._on_browse_all)
        action_bar.add(self.browse_btn)
        # PR-VID-SEQ-331A: shown only while a multi-segment sequence job is selected.
        self.resume_sequence_btn = ttk.Button(
            action_bar,
            text="Resume Sequence",
            command=lambda: self._on_sequence_action(ACTION_RESUME),
            state=tk.DISABLED,
        )
        self.replay_sequence_btn = ttk.Button(
            action_bar,
            text="Replay Sequence",
            command=lambda: self._on_sequence_action(ACTION_REPLAY),
            state=tk.DISABLED,
        )
        action_bar.add(self.resume_sequence_btn, shown=False)
        action_bar.add(self.replay_sequence_btn, shown=False)
        self.storyboard_sequence_btn = ttk.Button(
            self,
            text="Create Storyboard from Sequence",
            style="Dark.TButton",
            command=self._on_storyboard_sequence,
        )
        action_bar.add(self.storyboard_sequence_btn, shown=False)
        self.refresh_btn = ttk.Button(action_bar, text="Refresh History", command=self._on_refresh)
        action_bar.add(self.refresh_btn)
        self._browser_window: tk.Toplevel | None = None

        self.show_artifact_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            self,
            text="Show media",
            style="Dark.TCheckbutton",
            variable=self.show_artifact_var,
            command=self._refresh_selected_artifact,
        ).pack(anchor=tk.W)

        # The shared action status line: replay outcomes and handoff failures (never swallowed) appear here.
        self.replay_status_var = tk.StringVar(value="")
        ttk.Label(
            self, textvariable=self.replay_status_var, wraplength=560, style="Dark.TLabel"
        ).pack(fill=tk.X, pady=(0, 4))
        self.sequence_status_var = tk.StringVar(value="")
        ttk.Label(
            self, textvariable=self.sequence_status_var, wraplength=560, style="Dark.TLabel"
        ).pack(fill=tk.X, pady=(0, 4))

        columns = HISTORY_COLUMNS
        headings = HISTORY_HEADINGS

        # D-GUI-003: Add container frame with scrollbar
        tree_frame = ttk.Frame(self, style=style_name)
        tree_frame.pack(fill=tk.BOTH, expand=True)

        scrollbar = ttk.Scrollbar(tree_frame, orient="vertical")

        # Create treeview with scrollbar
        self.history_tree = ttk.Treeview(
            tree_frame, columns=columns, show="headings", height=6, yscrollcommand=scrollbar.set
        )
        scrollbar.configure(command=self.history_tree.yview)

        for col in columns:
            self.history_tree.heading(col, text=headings[col])
            self.history_tree.column(col, anchor=tk.W)

        # Layout treeview and scrollbar
        self.history_tree.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.artifact_frame = ttk.LabelFrame(tree_frame, text="Recorded artifact")
        self.artifact_frame.columnconfigure(0, weight=1)
        self.artifact_thumbnail = ThumbnailWidget(
            self.artifact_frame,
            width=144,
            height=144,
            show_control=False,
            shown_var=self.show_artifact_var,
        )
        self.artifact_thumbnail.grid(row=0, column=0, sticky="n")
        self._artifact_navigator = ViewerNavigator(
            position=self._viewer_position, select=self._viewer_select
        )
        self.artifact_thumbnail.set_viewer_host(navigator=self._artifact_navigator)
        self._shown_artifact_widget: Any = None
        # Decode video only on demand; reuse the existing bounded, cancellable player.
        self.artifact_video_preview: VideoPreviewWidget | None = None
        self.artifact_actions = ttk.Frame(self.artifact_frame)
        self.artifact_actions.grid(row=1, column=0, sticky="ew")
        self.artifact_open_btn = ttk.Button(
            self.artifact_actions, text="Open", command=self._on_open_artifact, state=tk.DISABLED
        )
        self.artifact_open_btn.pack(side=tk.LEFT, padx=(0, 4))
        self.artifact_reveal_btn = ttk.Button(
            self.artifact_actions,
            text="Reveal",
            command=self._on_reveal_artifact,
            state=tk.DISABLED,
        )
        self.artifact_reveal_btn.pack(side=tk.LEFT)
        self.artifact_status_var = tk.StringVar(value="")
        ttk.Label(
            self.artifact_frame,
            textvariable=self.artifact_status_var,
            style=theme_mod.MUTED_LABEL_STYLE,
            wraplength=170,
            justify="left",
        ).grid(row=2, column=0, sticky="ew", pady=(4, 0))
        self._shown_artifact_path: str | None = None
        self._shown_artifact_kind: str = "none"
        self.details_var = tk.StringVar(value="Select a job to see its details.")
        ttk.Label(
            tree_frame,
            textvariable=self.details_var,
            wraplength=640,
            justify=tk.LEFT,
            style="Dark.TLabel",
        ).grid(row=3, column=0, columnspan=3, sticky="ew", pady=(4, 0))
        tree_frame.grid_rowconfigure(0, weight=1)
        tree_frame.grid_columnconfigure(0, weight=1)
        self.history_tree.bind("<<TreeviewSelect>>", self._on_select)
        self.history_tree.bind("<Motion>", self._on_tree_motion)
        self.history_tree.bind("<Leave>", self._hide_tooltip)
        self.column_widths = TableColumnWidths(  # after the binds above: it adds to them
            self.history_tree, "job_history", HISTORY_COLUMN_WIDTHS, scroll_row=1, controls_row=2
        )
        self._history_menu = tk.Menu(self, tearoff=0)
        self._history_menu.add_command(label="Iterate from History...", command=self._on_iterate)
        self._history_menu.add_command(label="Compare with Parent", command=self._on_compare)
        self._history_menu.add_command(label="Animate with SVD", command=self._on_send_to_svd)
        self._history_menu.add_command(label="Make Video", command=self._on_send_to_video_workflow)
        self._history_menu.add_command(
            label="Send to Movie Clips", command=self._on_send_to_movie_clips
        )
        self._history_menu.add_command(label="Harvest Motion...", command=self._on_harvest_motion)
        self._history_menu.add_command(label="Continue this clip", command=self._on_continue_clip)
        self._history_menu.add_command(
            label="Continue in Storyboard", command=self._on_continue_in_storyboard
        )
        self._history_menu.add_command(
            label="Re-run with tweaks...", command=self._on_rerun_with_tweaks
        )
        self._history_menu.add_command(label="Explain This Job", command=self._on_explain_job)
        self._history_menu.add_command(
            label="Review Video Experiment", command=self._on_review_video_experiment
        )
        self._history_menu.add_command(
            label="Resume Sequence", command=lambda: self._on_sequence_action(ACTION_RESUME)
        )
        self._history_menu.add_command(
            label="Replay Sequence", command=lambda: self._on_sequence_action(ACTION_REPLAY)
        )
        self.history_tree.bind("<Button-3>", self._on_context_menu)
        self.empty_state_var = tk.StringVar(
            value="No recent jobs yet. Queue an image or video job to populate history."
        )
        ttk.Label(self, textvariable=self.empty_state_var, style=theme_mod.MUTED_LABEL_STYLE).pack(
            anchor=tk.W, pady=(4, 0)
        )

        if self._manage_app_state_subscriptions and app_state and hasattr(app_state, "subscribe"):
            app_state.subscribe("history_items", self._on_history_items_changed)
            try:
                self._on_history_items_changed()
            except Exception:
                pass
        self._artifact_state = app_state or getattr(controller, "app_state", None)
        if self._artifact_state is not None and hasattr(self._artifact_state, "subscribe"):
            self._artifact_state.subscribe(
                "content_visibility_mode", self._refresh_selected_artifact
            )

    def destroy(self) -> None:
        state = getattr(self, "_artifact_state", None)  # unset on a half-built panel
        if state is not None and hasattr(state, "unsubscribe"):
            state.unsubscribe("content_visibility_mode", self._refresh_selected_artifact)
        super().destroy()

    def _on_refresh(self) -> None:
        ctrl = self.controller
        refresh = getattr(ctrl, "refresh_job_history", None)
        if callable(refresh):
            try:
                refresh()
                return
            except Exception:
                pass
        self._on_history_items_changed()

    def update_from_app_state(self, app_state: Any | None = None) -> None:
        if app_state is not None:
            self.app_state = app_state
        self._on_history_items_changed()

    def _on_history_items_changed(self) -> None:
        start = time.perf_counter()
        items = []
        if self.app_state:
            items = list(self.app_state.history_items or [])
        self._populate_history(items)
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        self._record_refresh_metric("_on_history_items_changed", elapsed_ms)

    def _populate_history(self, entries: list[JobHistoryEntry]) -> None:
        start = time.perf_counter()
        selected_job_id = self._selected_job_id
        rows = [(entry, self._entry_values(entry)) for entry in entries]
        signature = tuple((entry.job_id, values) for entry, values in rows)
        if signature == self._last_history_signature:
            self._entries = {entry.job_id: entry for entry in entries}
            self._refresh_selected_artifact()
            self.empty_state_var.set(
                "No recent jobs yet. Queue an image or video job to populate history."
                if not entries
                else ""
            )
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            self._record_refresh_metric("_populate_history", elapsed_ms)
            return

        for item in self.history_tree.get_children():
            self.history_tree.delete(item)
        self._entries.clear()
        self._item_to_job.clear()
        restored_item_id: str | None = None
        for entry, values in rows:
            item_id = self.history_tree.insert("", "end", values=values)
            self._entries[entry.job_id] = entry
            self._item_to_job[item_id] = entry.job_id
            if selected_job_id and entry.job_id == selected_job_id:
                restored_item_id = item_id
        self._last_history_signature = signature
        self.empty_state_var.set(
            "No recent jobs yet. Queue an image or video job to populate history."
            if not entries
            else ""
        )
        if restored_item_id and selected_job_id in self._entries:
            self.history_tree.selection_set(restored_item_id)
            self._selected_job_id = selected_job_id
            self._update_action_buttons(self._entries[selected_job_id])
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            self._record_refresh_metric("_populate_history", elapsed_ms)
            return
        self._selected_job_id = None
        self._update_action_buttons(None)
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        self._record_refresh_metric("_populate_history", elapsed_ms)

    def _record_refresh_metric(self, name: str, elapsed_ms: float) -> None:
        metrics = self._refresh_metrics.setdefault(
            name,
            {
                "count": 0,
                "total_ms": 0.0,
                "max_ms": 0.0,
                "last_ms": 0.0,
                "slow_count": 0,
            },
        )
        metrics["count"] = int(metrics["count"]) + 1
        metrics["total_ms"] = float(metrics["total_ms"]) + float(elapsed_ms)
        metrics["last_ms"] = float(elapsed_ms)
        metrics["max_ms"] = max(float(metrics["max_ms"]), float(elapsed_ms))
        if elapsed_ms >= float(self.SLOW_REFRESH_THRESHOLD_MS):
            metrics["slow_count"] = int(metrics["slow_count"]) + 1

    def get_diagnostics_snapshot(self) -> dict[str, Any]:
        refresh_metrics: dict[str, dict[str, float | int]] = {}
        for name, metrics in sorted(self._refresh_metrics.items()):
            count = int(metrics.get("count", 0) or 0)
            total_ms = float(metrics.get("total_ms", 0.0) or 0.0)
            refresh_metrics[name] = {
                "count": count,
                "avg_ms": round(total_ms / count, 3) if count else 0.0,
                "max_ms": round(float(metrics.get("max_ms", 0.0) or 0.0), 3),
                "last_ms": round(float(metrics.get("last_ms", 0.0) or 0.0), 3),
                "slow_count": int(metrics.get("slow_count", 0) or 0),
            }
        return {
            "slow_threshold_ms": float(self.SLOW_REFRESH_THRESHOLD_MS),
            "refresh_metrics": refresh_metrics,
        }

    def _entry_summary(self, entry: JobHistoryEntry) -> JobSummary:
        count = self._extract_image_count(entry)
        return summarize_job(
            entry.snapshot,
            entry.result,
            job_id=entry.job_id,
            output_count=int(count) if count.isdigit() else None,
        )

    def _entry_values(self, entry: JobHistoryEntry) -> tuple[str, ...]:
        """One row: Completed, Type, Model, Size, Output, Duration, Status, Name."""
        summary = self._entry_summary(entry)
        return (
            format_completed(entry.completed_at or entry.started_at or entry.created_at),
            summary.type_label,
            or_dash(summary.model),
            or_dash(summary.size),
            or_dash(summary.output),
            self._ensure_duration(entry),
            status_mark(self._get_display_status(entry)),
            summary.name,
        )

    def _details_text(self, entry: JobHistoryEntry | None) -> str:
        if entry is None:
            return "Select a job to see its details."
        summary = self._entry_summary(entry)
        status = self._get_display_status(entry)
        lines = [f"{summary.name} \u2014 {summary.type_label}, {status}"]
        lines.extend(summary.details_lines())
        if not summary.seed:
            seed = self._extract_seed(entry)
            if seed != "-":
                lines.append(f"Seed {seed}")
        folder = self._usable_output_folder(entry) or self._extract_output_folder(entry)
        lines.append(f"Folder: {folder}")
        lines.append(f"Job id: {entry.job_id}")
        lines.extend(outcome_lines(self._extract_failure_reason(entry), entry.result))
        return "\n".join(lines)

    def _on_select(self, event=None) -> None:
        selection = self.history_tree.selection()
        if not selection:
            self._selected_job_id = None
            self._update_action_buttons(None)
            return
        item_id = selection[0]
        job_id = self._item_to_job.get(item_id)
        self._selected_job_id = job_id
        entry = self._entries.get(job_id) if job_id else None
        if not entry:
            self._selected_job_id = None
            self._update_action_buttons(None)
            return
        self._update_action_buttons(entry)

    def _on_open_folder(self) -> None:
        entry = self._selected_entry()
        if not entry or not self._history_action_state(entry).open_folder:
            return
        folder = self._usable_output_folder(entry)
        if not folder:
            return
        try:
            self._folder_opener(folder)
        except Exception:
            pass

    def _on_replay_job(self) -> None:
        entry = self._selected_entry()
        if not entry or not self._history_action_state(entry).replay:
            return
        handler = getattr(self.controller, "on_replay_history_job_v2", None)
        if not callable(handler):
            return
        try:
            accepted = handler(self._selected_job_id)
        except Exception:
            self.replay_status_var.set(
                "Replay failed. Check the application log; no success was confirmed."
            )
            return
        if accepted:
            self.replay_status_var.set(
                "Replay queued as a new job. Queue holds still apply. Pipeline Preview is unchanged."
            )
        else:
            self.replay_status_var.set(
                "Replay was not queued. Check the application log and queue admission state."
            )

    def _confirm_replace(self, title: str, message: str) -> bool:
        hook = getattr(self, "_confirm_replace_hook", None)
        if callable(hook):
            return bool(hook(title, message))
        return bool(messagebox.askyesno(title, message, parent=self))

    def _on_iterate(self) -> None:
        """Offer Edit Image / Regenerate for the selected job; the record is re-read, never trusted from the table."""

        entry = self._selected_entry()
        if not entry or not self._history_action_state(entry).iterate:
            return
        job_id = entry.job_id
        service = HistoryIterateService(self.controller)
        assessment = service.assess(job_id)

        def choose(key: str) -> None:
            try:
                outcome = (
                    service.edit_in_review(job_id, self._confirm_replace)
                    if key == CHOICE_REVIEW
                    else service.regenerate_in_pipeline(job_id, self._confirm_replace)
                )
            except HistoryIterateRefused as exc:
                self.replay_status_var.set(f"Not loaded: {exc}")
                return
            except Exception:  # noqa: BLE001 - never leave the table silent about a failed hand-off
                self.replay_status_var.set(
                    "Iterate failed. Check the application log; nothing was loaded."
                )
                return
            self.replay_status_var.set(outcome.message)

        HistoryIterateDialog(self, assessment, on_choose=choose)

    def _on_compare(self) -> None:
        """Open the read-only parent/child viewer; it re-reads both records itself on a worker."""

        entry = self._selected_entry()
        if not entry or not self._history_action_state(entry).compare:
            return
        repository = resolve_history_repository(self.controller)
        if repository is None:
            return
        window = self._compare_window
        if window is not None and window.winfo_exists():
            window.load(entry.job_id)
            window.lift()
            return
        self._compare_window = HistoryCompareDialog(
            self,
            repository=repository,
            child_id=entry.job_id,
            app_state=self.app_state or getattr(self.controller, "app_state", None),
        )

    def _compare_offered(self, entry: JobHistoryEntry) -> bool:
        """Cheap gate from the cached row (no repository reads while rendering the table)."""

        return resolve_history_repository(self.controller) is not None and has_recorded_parent(
            entry
        )

    def _on_browse_all(self) -> None:
        """Open (or raise) the searchable browser over the whole history in its own window."""

        from src.gui.history_browser_panel_v2 import HistoryBrowserPanelV2, resolve_history_search

        window = self._browser_window
        if window is not None and window.winfo_exists():
            window.lift()
            return
        search = resolve_history_search(self.controller)
        if search is None:
            self.empty_state_var.set("History search is unavailable: no job repository.")
            return
        window = tk.Toplevel(self)
        window.title("Job History")
        window.geometry("1100x520")
        HistoryBrowserPanelV2(
            window,
            search=search,
            controller=self.controller,
            folder_opener=self._folder_opener,
        ).pack(fill=tk.BOTH, expand=True)
        self._browser_window = window

    def _on_explain_job(self) -> None:
        entry = self._selected_entry()
        if not entry or not self._history_action_state(entry).explain:
            return
        handler = getattr(self.controller, "explain_job", None)
        if callable(handler):
            try:
                handler(self._selected_job_id)
            except Exception:
                pass

    def _on_review_video_experiment(self) -> None:
        """Reopen the compare-and-rate window for the experiment the selected job belongs to."""

        entry = self._selected_entry()
        if not entry or not self._history_action_state(entry).video_review:
            return
        from src.gui.views.video_experiment_review_window import open_video_experiment_review

        open_video_experiment_review(self, self.controller, entry.job_id)

    def _run_handoff(self, method: str, label: str) -> None:
        """Run one controller handoff for the selected job; a failure is shown, never swallowed."""

        handler = getattr(self.controller, method, None)
        if not callable(handler):
            self.replay_status_var.set(f"{label} is not available.")
            return
        try:
            handler(self._selected_job_id)
        except Exception as exc:
            self.replay_status_var.set(f"{label} failed: {exc}")
            return
        self.replay_status_var.set("")

    def _on_send_to_svd(self) -> None:
        entry = self._selected_entry()
        if entry and self._history_action_state(entry).svd:
            self._run_handoff("send_history_job_image_to_svd", "Animate with SVD")

    def _on_send_to_video_workflow(self) -> None:
        entry = self._selected_entry()
        if entry and self._history_action_state(entry).video_workflow:
            self._run_handoff("send_history_job_image_to_video_workflow", "Make Video")

    def _recorded_video_path(self, entry: JobHistoryEntry) -> str | None:
        """The one video file History recorded for a completed job (never an image stand-in); ``None`` otherwise."""

        if str(getattr(entry.status, "value", entry.status)) != "completed":
            return None
        projection = resolve_recorded_artifact(entry.result)
        return projection.path if projection.kind == "video" and projection.path else None

    def _on_harvest_motion(self) -> None:
        """Open Harvest Motion on the selected job's recorded video.  The job id is a claim the workspace verifies
        against History and the file's SHA-256; nothing is queued, copied or replayed."""

        entry = self._selected_entry()
        if not entry:
            return
        path = self._recorded_video_path(entry)
        if path is None:
            self.replay_status_var.set(
                "Harvest Motion needs a completed job with a recorded video file."
            )
            return
        subject, visible = self._entry_visibility(entry)
        if not visible:
            self.replay_status_var.set(
                "Harvest Motion is not available while this video is hidden by the content filter."
            )
            return
        main_window = getattr(self.controller, "main_window", None)
        if main_window is None:
            self.replay_status_var.set(
                "Harvest Motion is not available: the main window is missing."
            )
            return
        try:
            route_video_to_motion_harvest(
                main_window=main_window,
                source=HarvestSourceRef(
                    path=path,
                    label=Path(path).name,
                    job_id=entry.job_id,
                    surface="job_history",
                    subject=subject,
                ),
            )
        except (RuntimeError, OSError, ValueError) as exc:
            self.replay_status_var.set(f"Harvest Motion failed: {exc}")
            return
        self.replay_status_var.set("")

    def _on_continue_in_storyboard(self) -> None:
        """Open the selected completed video job in the Storyboard tab (intent only; the tab shows any refusal)."""

        entry = self._selected_entry()
        if not entry:
            return
        if not self._history_action_state(entry).storyboard:
            self.replay_status_var.set("Continue in Storyboard needs a completed video job.")
            return
        main_window = getattr(self.controller, "main_window", None)
        if main_window is None:
            self.replay_status_var.set(
                "Continue in Storyboard is not available: the main window is missing."
            )
            return
        try:
            route_job_to_storyboard(main_window=main_window, job_id=entry.job_id)
        except (RuntimeError, OSError, ValueError) as exc:
            self.replay_status_var.set(f"Continue in Storyboard failed: {exc}")
            return
        self.replay_status_var.set("")

    def _on_continue_clip(self) -> None:
        """Continue the selected finished clip from its last frame in Video Workflow (V1-6; intent only)."""

        entry = self._selected_entry()
        if not entry:
            return
        if not self._history_action_state(entry).storyboard:
            self.replay_status_var.set("Continue this clip needs a completed video job.")
            return
        main_window = getattr(self.controller, "main_window", None)
        if main_window is None:
            self.replay_status_var.set(
                "Continue this clip is not available: the main window is missing."
            )
            return
        try:
            route_job_to_video_continue(main_window=main_window, job_id=entry.job_id)
        except (RuntimeError, OSError, ValueError) as exc:
            self.replay_status_var.set(f"Continue this clip failed: {exc}")
            return
        self.replay_status_var.set("")

    def _on_rerun_with_tweaks(self) -> None:
        """Open the selected finished clip in the Video Workflow tab to change and queue again (V1-2; intent only)."""

        entry = self._selected_entry()
        if not entry:
            return
        if not self._history_action_state(entry).rerun:
            self.replay_status_var.set("Re-run with tweaks needs a completed video job.")
            return
        main_window = getattr(self.controller, "main_window", None)
        if main_window is None:
            self.replay_status_var.set(
                "Re-run with tweaks is not available: the main window is missing."
            )
            return
        try:
            route_job_to_video_rerun(main_window=main_window, job_id=entry.job_id)
        except (RuntimeError, OSError, ValueError) as exc:
            self.replay_status_var.set(f"Re-run with tweaks failed: {exc}")
            return
        self.replay_status_var.set("")

    def _on_send_to_movie_clips(self) -> None:
        entry = self._selected_entry()
        if entry and self._history_action_state(entry).movie_clips:
            self._run_handoff("send_history_job_to_movie_clips", "Send to Movie Clips")

    def _on_context_menu(self, event: tk.Event) -> None:
        item = self.history_tree.identify_row(event.y)
        if not item:
            return
        self.history_tree.selection_set(item)
        self.history_tree.focus(item)
        job_id = self._item_to_job.get(item)
        if not job_id:
            return
        self._selected_job_id = job_id
        entry = self._entries.get(job_id)
        if entry:
            self._update_action_buttons(entry)
        self._history_menu.tk_popup(event.x_root, event.y_root)

    def _update_action_buttons(self, entry: JobHistoryEntry | None) -> None:
        self.details_var.set(self._details_text(entry))
        self._refresh_selected_artifact(entry)
        actions = self._history_action_state(entry)
        self.open_btn.configure(state=tk.NORMAL if actions.open_folder else tk.DISABLED)
        self.replay_btn.configure(state=tk.NORMAL if actions.replay else tk.DISABLED)
        self.iterate_btn.configure(state=tk.NORMAL if actions.iterate else tk.DISABLED)
        self._history_menu.entryconfigure(
            "Iterate from History...", state=tk.NORMAL if actions.iterate else tk.DISABLED
        )
        self.compare_btn.configure(state=tk.NORMAL if actions.compare else tk.DISABLED)
        self._history_menu.entryconfigure(
            "Compare with Parent", state=tk.NORMAL if actions.compare else tk.DISABLED
        )
        self.svd_btn.configure(state=tk.NORMAL if actions.svd else tk.DISABLED)
        self.video_workflow_btn.configure(
            state=tk.NORMAL if actions.video_workflow else tk.DISABLED
        )
        self.movie_clips_btn.configure(state=tk.NORMAL if actions.movie_clips else tk.DISABLED)
        self.harvest_btn.configure(state=tk.NORMAL if actions.harvest else tk.DISABLED)
        self.continue_btn.configure(state=tk.NORMAL if actions.storyboard else tk.DISABLED)
        self._history_menu.entryconfigure(
            "Continue this clip", state=tk.NORMAL if actions.storyboard else tk.DISABLED
        )
        self.storyboard_btn.configure(state=tk.NORMAL if actions.storyboard else tk.DISABLED)
        self._history_menu.entryconfigure(
            "Continue in Storyboard", state=tk.NORMAL if actions.storyboard else tk.DISABLED
        )
        self.rerun_btn.configure(state=tk.NORMAL if actions.rerun else tk.DISABLED)
        self._history_menu.entryconfigure(
            "Re-run with tweaks...", state=tk.NORMAL if actions.rerun else tk.DISABLED
        )
        self._history_menu.entryconfigure(
            "Harvest Motion...", state=tk.NORMAL if actions.harvest else tk.DISABLED
        )
        self.explain_btn.configure(state=tk.NORMAL if actions.explain else tk.DISABLED)
        self.review_btn.configure(state=tk.NORMAL if actions.video_review else tk.DISABLED)
        self._update_sequence_controls(entry, actions)
        self._history_menu.entryconfigure(
            "Review Video Experiment", state=tk.NORMAL if actions.video_review else tk.DISABLED
        )
        self._history_menu.entryconfigure(
            "Resume Sequence", state=tk.NORMAL if actions.sequence_resume else tk.DISABLED
        )
        self._history_menu.entryconfigure(
            "Replay Sequence", state=tk.NORMAL if actions.sequence_replay else tk.DISABLED
        )
        self._history_menu.entryconfigure(
            "Animate with SVD", state=tk.NORMAL if actions.svd else tk.DISABLED
        )
        self._history_menu.entryconfigure(
            "Make Video", state=tk.NORMAL if actions.video_workflow else tk.DISABLED
        )
        self._history_menu.entryconfigure(
            "Send to Movie Clips", state=tk.NORMAL if actions.movie_clips else tk.DISABLED
        )
        self._history_menu.entryconfigure(
            "Explain This Job", state=tk.NORMAL if actions.explain else tk.DISABLED
        )

    @staticmethod
    def _sequence_info(entry: JobHistoryEntry | None) -> SequenceHistoryInfo | None:
        if entry is None:
            return None
        return sequence_history_info(entry.snapshot, entry.result, entry.status)

    def _update_sequence_controls(
        self, entry: JobHistoryEntry | None, actions: HistoryActionState
    ) -> None:
        info = self._sequence_info(entry)
        self.sequence_status_var.set(info.label if info is not None else "")
        self._action_bar.set_shown(self.storyboard_sequence_btn, info is not None)
        self.storyboard_sequence_btn.configure(state=tk.NORMAL if info is not None else tk.DISABLED)
        for button, allowed in (
            (self.resume_sequence_btn, actions.sequence_resume),
            (self.replay_sequence_btn, actions.sequence_replay),
        ):
            self._action_bar.set_shown(button, info is not None)  # order stays Resume, then Replay
            if info is None:
                continue
            button.configure(state=tk.NORMAL if allowed else tk.DISABLED)

    def _on_storyboard_sequence(self) -> None:
        from src.gui.view_contracts.edit_work_runner import build_edit_work_runner
        from src.video.storyboard_history import from_history

        entry = self._selected_entry()
        if entry is None:
            return
        runner = getattr(self, "_storyboard_runner", None)
        if runner is None:
            runner = self._storyboard_runner = build_edit_work_runner(self)
            self.bind(
                "<Destroy>", lambda event: runner.close() if event.widget is self else None, add="+"
            )
        repository = getattr(getattr(self.controller, "job_service", None), "history_store", None)
        job_id = entry.job_id

        def show(draft: Any) -> None:
            window = getattr(self.controller, "main_window", None)
            tab = getattr(window, "video_workflow_tab", None)
            panel = getattr(tab, "sequence_panel", None)
            if panel is None:
                self.replay_status_var.set("Video Workflow Storyboard editor is unavailable.")
                return
            if panel.load_storyboard(draft):
                notebook = getattr(window, "center_notebook", None)
                if notebook is not None:
                    notebook.select(tab)
                self.replay_status_var.set(
                    "Created a new editable Storyboard; nothing queued or saved."
                )

        runner.submit(
            "history-storyboard",
            lambda: from_history(repository, job_id),
            on_result=show,
            on_error=lambda exc: self.replay_status_var.set(f"Create Storyboard refused: {exc}"),
        )

    def _pick_sequence_ledger(self) -> str | None:
        chosen = filedialog.askopenfilename(
            parent=self,
            title="Choose the job's sequence_state.json",
            filetypes=[("Sequence checkpoint", "sequence_state.json"), ("JSON", "*.json")],
        )
        return chosen or None

    def _on_sequence_action(self, action: str) -> None:
        entry = self._selected_entry()
        actions = self._history_action_state(entry)
        if entry is None or not (
            actions.sequence_resume if action == ACTION_RESUME else actions.sequence_replay
        ):
            return
        self.replay_status_var.set(
            run_sequence_action(
                self.controller, entry.job_id, action, pick_ledger=self._pick_sequence_ledger
            )
        )

    def _selected_entry(self) -> JobHistoryEntry | None:
        if not self._selected_job_id:
            return None
        return self._entries.get(self._selected_job_id)

    def _controller_supports(self, name: str) -> bool:
        return callable(getattr(self.controller, name, None))

    def _refresh_selected_artifact(self, entry: JobHistoryEntry | None = None) -> None:
        """Show the recorded image or play the recorded clip, never the video poster PNG."""
        if not hasattr(self, "artifact_thumbnail"):
            return
        entry = entry if isinstance(entry, JobHistoryEntry) else self._selected_entry()
        visible = bool(entry and self.show_artifact_var.get())
        if visible and entry is not None:
            subject, visible = self._entry_visibility(entry)
            self._media_visibility_subject = subject

        projection = resolve_recorded_artifact(entry.result) if visible and entry else None
        kind = projection.kind if projection else "none"
        path = projection.path if projection else None
        if not visible:
            self.artifact_frame.grid_remove()
            self.artifact_status_var.set("")
        else:
            self.artifact_frame.grid(row=0, column=2, sticky="n", padx=(8, 0))
            self.artifact_status_var.set(projection.message if projection else "")
        state = tk.NORMAL if path else tk.DISABLED
        self.artifact_open_btn.configure(state=state)
        self.artifact_reveal_btn.configure(state=state)

        detached = self._detached_artifact_viewer()
        target: Any = None
        if detached is not None and visible:
            target = detached
            self._show_in_detached_viewer(detached, kind, path)
        elif kind == "video" and path:
            self.artifact_thumbnail.grid_remove()
            if self.artifact_video_preview is None:
                self.artifact_video_preview = VideoPreviewWidget(
                    self.artifact_frame,
                    edge=144,
                    show_control=False,
                    shown_var=self.show_artifact_var,
                )
                attach = getattr(self.artifact_video_preview, "set_viewer_host", None)
                if callable(attach):
                    attach(navigator=self._artifact_navigator)
            target = self.artifact_video_preview
            target.grid(row=0, column=0, sticky="n")
            if self._artifact_changed(target, kind, path):
                target.show(path)
        else:
            if self.artifact_video_preview is not None:
                self.artifact_video_preview.stop()
                self.artifact_video_preview.grid_remove()
            if kind == "image" and path:
                target = self.artifact_thumbnail
                target.grid(row=0, column=0, sticky="n")
                if self._artifact_changed(target, kind, path):
                    target.set_image_from_path(path)
            else:
                self.artifact_thumbnail.clear()
                self.artifact_thumbnail.grid_remove()
        if kind in ("image", "video") and target is not None:
            target.set_visibility(visible)
        elif kind == "image":
            self.artifact_thumbnail.set_visibility(visible)
        elif kind == "video" and self.artifact_video_preview is not None:
            self.artifact_video_preview.set_visibility(visible)
        self._shown_artifact_widget = target
        self._shown_artifact_kind = kind if visible else "none"
        self._shown_artifact_path = path if visible else None

    def _artifact_changed(self, widget: Any, kind: str, path: str) -> bool:
        return (
            path != self._shown_artifact_path
            or kind != self._shown_artifact_kind
            or widget is not self._shown_artifact_widget
        )

    def _detached_artifact_viewer(self) -> Any:
        """The inspector whose window is open: it shows every later entry, image or clip (DETACH-VIEWER)."""

        for widget in (self.artifact_thumbnail, self.artifact_video_preview):
            if widget is not None and getattr(widget, "is_detached", False):
                return widget
        return None

    def _show_in_detached_viewer(self, viewer: Any, kind: str, path: str | None) -> None:
        for other in (self.artifact_thumbnail, self.artifact_video_preview):
            if other is not None and other is not viewer:
                other.stop()
                other.grid_remove()
        viewer.grid(row=0, column=0, sticky="n")  # an unmapped inspector would blank its window
        if kind not in ("image", "video") or not path:
            viewer.clear()
        elif self._artifact_changed(viewer, kind, path):
            viewer.set_media(path, kind)

    def _viewer_position(self) -> tuple[int, int]:
        rows = self.history_tree.get_children()
        selection = self.history_tree.selection()
        current = selection[0] if selection else None
        return (rows.index(current) if current in rows else -1), len(rows)

    def _viewer_select(self, index: int) -> None:
        item = self.history_tree.get_children()[index]
        self.history_tree.selection_set(item)  # its select event shows the entry
        self.history_tree.focus(item)
        self.history_tree.see(item)

    def _entry_visibility(self, entry: JobHistoryEntry) -> tuple[dict[str, Any], bool]:
        """What the content filter classifies for this job, and whether its media may be shown right now."""

        state = self.app_state or getattr(self.controller, "app_state", None)
        mode = getattr(state, "content_visibility_mode", "nsfw")
        njr = None
        if mode == "sfw":
            try:
                njr = HistoryHandoffService().hydrate_njr_from_snapshot(entry.snapshot)
            except (TypeError, ValueError, KeyError, AttributeError):
                njr = None
        subject = {
            "name": entry.payload_summary,
            "positive_prompt": njr.positive_prompt if njr else "",
            "negative_prompt": njr.negative_prompt if njr else "",
        }
        visible = (mode != "sfw" or njr is not None) and ContentVisibilityResolver(mode).is_visible(
            subject
        )
        return subject, bool(visible)

    def _current_visibility_subject(self) -> Any:
        return getattr(self, "_media_visibility_subject", {})

    def _on_open_artifact(self) -> None:
        """Open the selected recorded file with the system viewer (not the thumbnail)."""
        path = self._shown_artifact_path
        if not path:
            return
        result = open_file(path)
        self.artifact_status_var.set("" if result.ok else result.message)

    def _on_reveal_artifact(self) -> None:
        path = self._shown_artifact_path
        if not path:
            return
        result = reveal_in_file_manager(path)
        self.artifact_status_var.set("" if result.ok else result.message)

    @staticmethod
    def _is_existing_file(path_value: object, suffixes: set[str]) -> bool:
        try:
            path = Path(str(path_value or "")).expanduser()
            return path.is_file() and path.suffix.lower() in suffixes
        except (OSError, ValueError):
            return False

    def _usable_image_artifact_path(self, entry: JobHistoryEntry) -> str | None:
        artifact = self._extract_primary_artifact(entry)
        if str(artifact.get("artifact_type") or "").strip().lower() != "image":
            return None
        for path in extract_artifact_paths({"artifact": artifact}):
            if self._is_existing_file(path, _IMAGE_OUTPUT_SUFFIXES):
                return str(path)
        return None

    def _usable_video_workflow_source(self, entry: JobHistoryEntry) -> str | None:
        result = entry.result if isinstance(entry.result, dict) else {}
        bundles = [result.get("video_bundle")]
        bundles.extend(self._iter_video_artifact_aggregates(self._extract_result_metadata(entry)))
        for bundle in bundles:
            if not isinstance(bundle, dict):
                continue
            source_path = extract_source_image_for_handoff(bundle)
            if self._is_existing_file(source_path, _IMAGE_OUTPUT_SUFFIXES):
                return str(source_path)
        return self._usable_image_artifact_path(entry)

    def _usable_movie_clips_source(self, entry: JobHistoryEntry) -> str | None:
        result = entry.result if isinstance(entry.result, dict) else {}
        bundles = [result.get("video_bundle")]
        bundles.extend(self._iter_video_artifact_aggregates(self._extract_result_metadata(entry)))
        for bundle in bundles:
            if not isinstance(bundle, dict):
                continue
            for path in extract_source_paths_from_bundle(bundle):
                if self._is_existing_file(path, _MOVIE_CLIPS_SOURCE_SUFFIXES):
                    return str(path)
        return self._usable_image_artifact_path(entry)

    def _entry_has_reconstructable_njr(self, entry: JobHistoryEntry) -> bool:
        snapshot = entry.snapshot if isinstance(entry.snapshot, dict) else None
        try:
            return HistoryHandoffService().hydrate_njr_from_snapshot(snapshot) is not None
        except Exception:
            return False

    def _usable_output_folder(self, entry: JobHistoryEntry) -> str | None:
        artifact = self._extract_primary_artifact(entry)
        for path_value in extract_artifact_paths({"artifact": artifact}) if artifact else []:
            try:
                path = Path(path_value).expanduser()
                folder = path if path.is_dir() else path.parent
                if path.exists() and folder.is_dir():
                    return str(folder)
            except (OSError, ValueError):
                continue
        result = entry.result if isinstance(entry.result, dict) else {}
        output_dir = result.get("output_dir") or result.get("output_folder")
        try:
            path = Path(str(output_dir or "")).expanduser()
            return str(path) if output_dir and path.is_dir() else None
        except (OSError, ValueError):
            return None

    def _history_action_state(self, entry: JobHistoryEntry | None) -> HistoryActionState:
        if entry is None:
            return HistoryActionState(False, False, False, False, False, False)
        sequence = self._sequence_info(entry)
        sequence_ready = sequence is not None and self._controller_supports(
            "get_video_workflow_controller"
        )
        return HistoryActionState(
            open_folder=(
                self._usable_output_folder(entry) is not None
                and callable(getattr(self, "_folder_opener", None))
            ),
            replay=(
                self._controller_supports("on_replay_history_job_v2")
                and self._entry_has_reconstructable_njr(entry)
            ),
            svd=(
                self._controller_supports("send_history_job_image_to_svd")
                and self._usable_image_artifact_path(entry) is not None
            ),
            video_workflow=(
                self._controller_supports("send_history_job_image_to_video_workflow")
                and self._usable_video_workflow_source(entry) is not None
            ),
            movie_clips=(
                self._controller_supports("send_history_job_to_movie_clips")
                and self._usable_movie_clips_source(entry) is not None
            ),
            explain=self._controller_supports("explain_job"),
            video_review=(
                self._review_repository_available() and snapshot_is_experiment_arm(entry.snapshot)
            ),
            sequence_resume=bool(sequence_ready and sequence is not None and sequence.can_resume),
            sequence_replay=bool(sequence_ready and sequence is not None and sequence.can_replay),
            iterate=self._iterate_offered(entry),
            compare=self._compare_offered(entry),
            harvest=self._recorded_video_path(entry) is not None,
            storyboard=self._recorded_video_path(entry) is not None,
            rerun=self._recorded_video_path(entry) is not None,
        )

    def _iterate_offered(self, entry: JobHistoryEntry) -> bool:
        """Cheap gate for the Iterate button; the dialog shows the full, re-read assessment and any reason."""

        return (
            getattr(self.controller, "pipeline_controller", None) is not None
            and str(getattr(entry.status, "value", entry.status)) == "completed"
            and bool(entry.snapshot)
        )

    def _review_repository_available(self) -> bool:
        repository = getattr(getattr(self.controller, "job_service", None), "history_store", None)
        return callable(getattr(repository, "list_experiment_sibling_entries", None))

    def _entry_supports_image_handoff(self, entry: JobHistoryEntry) -> bool:
        """Returns True if the entry has a still-image primary output suitable for SVD."""
        return self._usable_image_artifact_path(entry) is not None

    def _entry_supports_video_workflow_handoff(self, entry: JobHistoryEntry) -> bool:
        """Return True only when the entry has a usable still-image handoff source."""
        return self._usable_video_workflow_source(entry) is not None

    def _entry_supports_movie_clips_handoff(self, entry: JobHistoryEntry) -> bool:
        return self._usable_movie_clips_source(entry) is not None

    def _get_display_status(self, entry: JobHistoryEntry) -> str:
        """D-GUI-003: Determine status: Success, Failed, or Cancelled."""
        if (
            entry.error_envelope is not None
            and entry.error_envelope.error_type == INTERRUPTED_RESTART_ACTION_REQUIRED
        ):
            return "Interrupted"

        # Check for explicit error
        if entry.result and isinstance(entry.result, dict):
            error = entry.result.get("error")
            if error:
                return "Failed"

        # Check snapshot for error
        if entry.snapshot:
            njr = entry.snapshot.get("normalized_job", {})
            if njr.get("error"):
                return "Failed"

        # Check for cancellation
        if entry.status.value.lower() in ("cancelled", "canceled"):
            return "Cancelled"

        # Default: Success if completed without error
        if entry.status.value.lower() == "completed":
            return "Success"

        return entry.status.value.title()

    def _extract_pack_name(self, entry: JobHistoryEntry) -> str:
        """D-GUI-003: Extract pack name, never show full prompt or hash."""
        if entry.snapshot:
            njr = entry.snapshot.get("normalized_job", {})
            if njr:
                # Priority: pack name > job_id
                pack_name = (
                    njr.get("prompt_pack_name") or njr.get("pack_name") or njr.get("prompt_pack_id")
                )
                if pack_name:
                    return str(pack_name)

        # Fall back to truncated job_id
        job_id = entry.job_id or "unknown"
        return job_id[:12] if len(job_id) > 12 else job_id

    def _extract_indices(self, entry: JobHistoryEntry) -> tuple[str, str, str]:
        """D-GUI-003: Extract row, variant, batch indices (1-based for display)."""
        if entry.snapshot:
            njr = entry.snapshot.get("normalized_job", {})
            if njr:
                row = njr.get("prompt_pack_row_index")
                variant = njr.get("variant_index")
                batch = njr.get("batch_index")

                # Convert to 1-based display
                row_str = str(row + 1) if row is not None else "-"
                variant_str = str(variant + 1) if variant is not None else "-"
                batch_str = str(batch + 1) if batch is not None else "-"

                return (row_str, variant_str, batch_str)

        return ("-", "-", "-")

    def _extract_summary(self, entry: JobHistoryEntry) -> str:
        """Extract pack name + prompt preview when available."""
        if entry.snapshot:
            njr = entry.snapshot.get("normalized_job", {})
            if njr:
                pack_name = None
                if njr.get("source") == "pack":
                    pack_name = njr.get("pack_name") or njr.get("prompt_pack_id")
                prompt = njr.get("positive_prompt", "")
                if pack_name:
                    prompt_preview = self._shorten(prompt, width=40)
                    return f"{pack_name}: {prompt_preview}"
                if prompt:
                    return self._shorten(prompt, width=60)
        if entry.payload_summary:
            return self._shorten(entry.payload_summary, width=60)
        job_id = entry.job_id or "unknown"
        return f"Job {job_id[:8]}"

    def _extract_model(self, entry: JobHistoryEntry) -> str:
        """Extract model name from NJR snapshot or result."""
        if entry.snapshot:
            njr = entry.snapshot.get("normalized_job", {})
            model = njr.get("base_model") or njr.get("model")
            if model:
                return Path(str(model)).stem
        metadata = self._extract_result_metadata(entry)
        model = metadata.get("model") or metadata.get("sd_model_checkpoint")
        if not model and entry.result and isinstance(entry.result, dict):
            model = entry.result.get("model") or entry.result.get("sd_model_checkpoint")
        if model:
            return Path(str(model)).stem
        return "-"

    def _extract_seed(self, entry: JobHistoryEntry) -> str:
        """D-GUI-003: Extract actual seed from seeds.final_seed, never show 'Random'."""
        # Try manifest seeds structure first (D-MANIFEST-001)
        metadata = self._extract_result_metadata(entry)
        seeds = metadata.get("seeds")
        if isinstance(seeds, dict):
            final_seed = seeds.get("final_seed")
            if final_seed is not None and final_seed != -1:
                return str(final_seed)

        # Fall back to legacy fields
        seed = metadata.get("actual_seed") or metadata.get("final_seed")
        if seed is not None and seed != -1:
            return str(seed)
        if seed == -1:
            return "Random"
        if entry.result and isinstance(entry.result, dict):
            seed = entry.result.get("actual_seed") or entry.result.get("final_seed")
            if seed is not None and seed != -1:
                return str(seed)
            if seed == -1:
                return "Random"

        # Try NJR snapshot
        if entry.snapshot:
            njr = entry.snapshot.get("normalized_job", {})
            seed = njr.get("actual_seed") or njr.get("resolved_seed")
            if seed is not None and seed != -1:
                return str(seed)
            # Last resort: show requested seed even if -1
            seed = njr.get("seed")
            if seed == -1:
                return "Random"
            if seed is not None and seed != -1:
                return str(seed)

        return "-"

    def _ensure_duration(self, entry: JobHistoryEntry) -> str:
        """Ensure duration is calculated and formatted."""
        # Prefer pre-calculated duration_ms
        if entry.duration_ms is not None and entry.duration_ms > 0:
            return self._format_duration_ms(entry.duration_ms)

        # Calculate from timestamps if available
        if (entry.started_at or entry.created_at) and entry.completed_at:
            try:
                start = entry.started_at or entry.created_at
                end = entry.completed_at

                # Handle string timestamps
                if isinstance(start, str):
                    start = datetime.fromisoformat(start.replace("Z", "+00:00"))
                if isinstance(end, str):
                    end = datetime.fromisoformat(end.replace("Z", "+00:00"))

                delta = end - start
                duration_ms = int(delta.total_seconds() * 1000)
                if duration_ms > 0:
                    return self._format_duration_ms(duration_ms)
            except Exception:
                pass

        return "-"

    def _extract_result_metadata(self, entry: JobHistoryEntry) -> dict[str, Any]:
        """Extract metadata dict from result payload if present."""
        if not entry.result or not isinstance(entry.result, dict):
            return {}
        metadata = entry.result.get("metadata")
        if isinstance(metadata, dict):
            return metadata
        if isinstance(metadata, list) and metadata:
            for item in reversed(metadata):
                if isinstance(item, dict):
                    return item
        return {}

    @staticmethod
    def _iter_video_artifact_aggregates(metadata: dict[str, Any]) -> list[dict[str, Any]]:
        aggregates: list[dict[str, Any]] = []

        primary_artifact = metadata.get("video_primary_artifact")
        if isinstance(primary_artifact, dict):
            aggregates.append(dict(primary_artifact))

        video_artifacts = metadata.get("video_artifacts")
        if isinstance(video_artifacts, dict):
            for aggregate in video_artifacts.values():
                if isinstance(aggregate, dict):
                    aggregates.append(dict(aggregate))

        video_backend_results = metadata.get("video_backend_results")
        if isinstance(video_backend_results, dict):
            for aggregate in video_backend_results.values():
                if isinstance(aggregate, dict):
                    aggregates.append(dict(aggregate))

        for key in ("video_workflow_artifact", "svd_native_artifact", "animatediff_artifact"):
            aggregate = metadata.get(key)
            if isinstance(aggregate, dict):
                aggregates.append(dict(aggregate))

        return aggregates

    def _extract_primary_artifact(self, entry: JobHistoryEntry) -> dict[str, Any]:
        """Extract the best available canonical artifact record from a history result."""
        if not entry.result or not isinstance(entry.result, dict):
            return {}

        direct_artifact = entry.result.get("artifact")
        if isinstance(direct_artifact, dict):
            return dict(direct_artifact)

        metadata = self._extract_result_metadata(entry)
        for aggregate in self._iter_video_artifact_aggregates(metadata):
            artifacts = aggregate.get("artifacts")
            if isinstance(artifacts, list):
                for artifact in artifacts:
                    if isinstance(artifact, dict):
                        return dict(artifact)
            primary_path = aggregate.get("primary_path")
            output_paths = aggregate.get("output_paths") or aggregate.get("video_paths")
            manifest_paths = aggregate.get("manifest_paths")
            manifest_path = (
                manifest_paths[0] if isinstance(manifest_paths, list) and manifest_paths else None
            )
            if primary_path or output_paths:
                return {
                    "artifact_type": "video",
                    "primary_path": primary_path,
                    "output_paths": list(output_paths or []),
                    "manifest_path": manifest_path,
                }

        variants = entry.result.get("variants")
        if isinstance(variants, list):
            for variant in variants:
                if not isinstance(variant, dict):
                    continue
                artifact = variant.get("artifact")
                if isinstance(artifact, dict):
                    return dict(artifact)

        return {}

    def _extract_image_count(self, entry: JobHistoryEntry) -> str:
        """Extract image count from result or NJR snapshot."""
        artifact = self._extract_primary_artifact(entry)
        if artifact:
            output_paths = extract_artifact_paths({"artifact": artifact})
            if output_paths:
                return str(len(output_paths))
        metadata = self._extract_result_metadata(entry)
        for aggregate in self._iter_video_artifact_aggregates(metadata):
            if aggregate.get("count") is not None:
                return str(aggregate["count"])

        # Try result first
        if entry.result and isinstance(entry.result, dict):
            count = entry.result.get("image_count") or entry.result.get("images_generated")
            if count is not None:
                return str(count)

        # Try NJR snapshot
        if entry.snapshot:
            njr = entry.snapshot.get("normalized_job", {})
            if njr:
                variant_total = njr.get("variant_total", 1)
                batch_total = njr.get("batch_total", 1)
                if variant_total and batch_total:
                    return str(variant_total * batch_total)

        return "-"

    def _extract_output_folder(self, entry: JobHistoryEntry) -> str:
        """D-GUI-003: Extract actual output folder name (20251226_HHMMSS_PackName)."""
        artifact = self._extract_primary_artifact(entry)
        primary_paths = extract_artifact_paths({"artifact": artifact}) if artifact else []
        if primary_paths:
            return Path(primary_paths[0]).parent.name or "-"

        # Try result first for actual output path
        if entry.result and isinstance(entry.result, dict):
            output_dir = entry.result.get("output_dir") or entry.result.get("output_folder")
            if output_dir:
                folder_name = Path(output_dir).name
                return folder_name if folder_name else "-"

        # Try to derive from NJR snapshot run_id
        if entry.snapshot:
            njr = entry.snapshot.get("normalized_job", {})
            run_id = njr.get("run_id")
            if run_id:
                return str(run_id)

        # Fall back to job_id (truncated)
        job_id = entry.job_id or "unknown"
        return job_id[:20] if len(job_id) > 20 else job_id

    def _derive_output_folder(self, entry: JobHistoryEntry) -> str:
        """Return only a current folder proven by canonical result/artifact evidence."""
        return self._usable_output_folder(entry) or ""

    def _on_tree_motion(self, event: tk.Event) -> None:
        """Show tooltip with full model name and efficiency metrics (or a failed job's reason) on hover."""
        item = self.history_tree.identify_row(event.y)
        column = self.history_tree.identify_column(event.x)

        if item and column == "#7":  # Status column: the recorded reason of a failed job
            failed = self._entries.get(self._item_to_job.get(item) or "")
            reason = self._extract_failure_reason(failed) if failed else ""
            if reason:
                self._show_tooltip(event.x_root, event.y_root, reason)
            else:
                self._hide_tooltip()
            return

        if not item or column != "#3":  # Model column (0-indexed: #1=time, #2=status, #3=model)
            self._hide_tooltip()
            return

        job_id = self._item_to_job.get(item)
        if not job_id:
            self._hide_tooltip()
            return

        entry = self._entries.get(job_id)
        if not entry:
            self._hide_tooltip()
            return

        # Get full model name
        full_model = self._extract_full_model(entry)
        if not full_model or full_model == "-":
            self._hide_tooltip()
            return

        efficiency_text = self._extract_efficiency_summary(entry)
        tooltip_text = full_model if not efficiency_text else f"{full_model}\n{efficiency_text}"
        self._show_tooltip(event.x_root, event.y_root, tooltip_text)

    def _extract_failure_reason(self, entry: JobHistoryEntry) -> str:
        """The recorded, bounded failure reason of a failed job ("" when it did not fail or none was recorded)."""
        if self._get_display_status(entry) != "Failed":
            return ""
        reason = entry.error_message
        if not reason and isinstance(entry.result, dict):
            reason = entry.result.get("error")
        text = " ".join(str(reason or "").split())
        return text if len(text) <= 400 else text[:399].rstrip() + "…"

    def _extract_full_model(self, entry: JobHistoryEntry) -> str:
        """Extract full model name without truncation."""
        if entry.snapshot:
            njr = entry.snapshot.get("normalized_job", {})
            model = njr.get("base_model") or njr.get("model")
            if model:
                return str(model)

        if entry.result and isinstance(entry.result, dict):
            model = entry.result.get("model") or entry.result.get("sd_model_checkpoint")
            if model:
                return str(model)

        return "-"

    def _extract_efficiency_summary(self, entry: JobHistoryEntry) -> str:
        """Return compact efficiency metrics summary from run result metadata."""
        if not entry.result or not isinstance(entry.result, dict):
            return ""
        metrics = None
        metadata = entry.result.get("metadata")
        if isinstance(metadata, dict):
            candidate = metadata.get("efficiency_metrics")
            if isinstance(candidate, dict):
                metrics = candidate
        if metrics is None:
            candidate = entry.result.get("efficiency_metrics")
            if isinstance(candidate, dict):
                metrics = candidate
        if not metrics:
            return ""

        elapsed = metrics.get("elapsed_seconds")
        ipm = metrics.get("images_per_minute")
        model_switches = metrics.get("model_switches")
        vae_switches = metrics.get("vae_switches")
        parts: list[str] = []
        if elapsed is not None:
            parts.append(f"elapsed={elapsed}s")
        if ipm is not None:
            parts.append(f"img/min={ipm}")
        if model_switches is not None:
            parts.append(f"model_sw={model_switches}")
        if vae_switches is not None:
            parts.append(f"vae_sw={vae_switches}")
        return " | ".join(parts)

    def _show_tooltip(self, x: int, y: int, text: str) -> None:
        """Display tooltip near cursor."""
        self._hide_tooltip()

        self._tooltip = tk.Toplevel(self)
        self._tooltip.wm_overrideredirect(True)
        self._tooltip.wm_geometry(f"+{x + 10}+{y + 10}")

        label = tk.Label(
            self._tooltip,
            text=text,
            background="#ffffe0",
            foreground="#000000",
            relief="solid",
            borderwidth=1,
            font=("Segoe UI", 9),
            padx=4,
            pady=2,
        )
        label.pack()

    def _hide_tooltip(self, event: tk.Event | None = None) -> None:
        """Hide the tooltip."""
        if self._tooltip:
            try:
                self._tooltip.destroy()
            except Exception:
                pass
            self._tooltip = None

    @staticmethod
    def _format_time(value: str | None) -> str:
        if not value:
            return "-"
        try:
            # Parse as UTC datetime, convert to local
            if isinstance(value, str):
                dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            else:
                dt = value
            # Convert to local time if it's a datetime
            if hasattr(dt, "astimezone"):
                dt = dt.astimezone()
            return dt.strftime("%m-%d-%Y %H:%M:%S")
        except Exception:
            return str(value) if value else "-"

    @staticmethod
    def _format_duration(start: str | None, end: str | None) -> str:
        if not start or not end:
            return "-"
        try:
            delta = datetime.fromisoformat(end) - datetime.fromisoformat(start)
            return f"{delta.total_seconds():.1f}s"
        except Exception:
            return "-"

    @staticmethod
    def _format_duration_ms(duration_ms: int) -> str:
        """Format duration in milliseconds to readable format."""
        total_seconds = duration_ms / 1000
        if total_seconds < 60:
            return f"{total_seconds:.0f}s"
        minutes = int(total_seconds // 60)
        seconds = int(total_seconds % 60)
        if minutes < 60:
            return f"{minutes}m {seconds}s"
        hours = minutes // 60
        minutes = minutes % 60
        return f"{hours}h {minutes}m"

    @staticmethod
    def _shorten(text: str, *, width: int = 16) -> str:
        if len(text) <= width:
            return text
        return text[: width - 3] + "..."

    @staticmethod
    def _default_open_folder(path: str) -> None:
        candidate = Path(path)
        if not candidate.exists():
            candidate = candidate.parent
        try:
            if os.name == "nt":
                os.startfile(str(candidate))
            elif sys.platform == "darwin":
                subprocess.run(["open", str(candidate)], check=False)
            else:
                subprocess.run(["xdg-open", str(candidate)], check=False)
        except Exception:
            pass
