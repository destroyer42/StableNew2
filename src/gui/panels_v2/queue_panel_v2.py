"""V2 Queue Panel (PR-CORE1-A3: NJR-only display).

Displays ordered job list with manipulation controls.
All display data comes from UnifiedJobSummary (derived from NJR snapshots).
Panel consumers must only invoke its API from the Tk main thread (e.g., via `AppController._run_in_gui_thread` or a similar dispatcher).
"""

from __future__ import annotations

import logging
import threading
import time
import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass
from tkinter import ttk
from typing import Any

from src.gui.panels_v2.batch_rows_v2 import BatchRowsSection
from src.gui.theme_v2 import (
    SECONDARY_BUTTON_STYLE,
    STATUS_LABEL_STYLE,
    STATUS_STRONG_LABEL_STYLE,
    SURFACE_FRAME_STYLE,
)
from src.gui.tooltip import attach_tooltip
from src.gui.ui_tokens import TOKENS
from src.gui.view_contracts.queue_status_contract import (
    resolve_queue_status_display,
    resolve_queue_status_from_label,
)
from src.gui.widgets.action_explainer_panel_v2 import ActionExplainerContent, ActionExplainerPanel
from src.pipeline.job_models_v2 import (
    JobQueueItemDTO,
    NormalizedJobRecord,
    UnifiedJobSummary,
)

logger = logging.getLogger(__name__)


REMOVE_LABEL = "Remove"
REMOVE_BUTTON_WIDTH = 18


@dataclass(frozen=True)
class QueueActionState:
    """The currently legal, callable actions for this queue projection."""

    auto_run: bool
    pause_resume: bool
    send: bool
    move_to_front: bool
    move_up: bool
    move_down: bool
    move_to_back: bool
    remove: bool
    clear: bool


class QueuePanelV2(ttk.Frame):
    """
    Queue panel displaying ordered list of queued jobs.

    Features:
    - Selectable job list
    - Move Up/Down buttons to reorder
    - Remove selected job
    - Clear all queued jobs
    """

    _removal_in_progress = False  # a batched removal is running on the controller worker

    SLOW_REFRESH_THRESHOLD_MS = 20.0

    def __init__(
        self,
        master: tk.Misc,
        *,
        controller: Any | None = None,
        app_state: Any | None = None,
        manage_app_state_subscriptions: bool = True,
        **kwargs: Any,
    ) -> None:
        super().__init__(master, style=SURFACE_FRAME_STYLE, padding=(8, 8, 8, 8), **kwargs)
        self.controller = controller
        self.app_state = app_state
        self._manage_app_state_subscriptions = bool(manage_app_state_subscriptions)
        self._jobs: list[UnifiedJobSummary] = []
        self._is_queue_paused = False
        self._dispatch_hold = ""
        self._auto_run_enabled = bool(getattr(app_state, "auto_run_queue", True))
        self._running_job_id: str | None = None  # PR-GUI-F2: Track running job for highlighting
        self._summaries: list[UnifiedJobSummary] = []
        self._last_rendered_job_rows: tuple[str, ...] = ()
        self._last_rendered_count_text: str = "(0 jobs)"
        self._last_rendered_queue_eta_text: str = ""
        self._refresh_metrics: dict[str, dict[str, float | int]] = {}

        # Title row
        title_frame = ttk.Frame(self, style=SURFACE_FRAME_STYLE)
        title_frame.pack(fill="x", pady=(0, 4))

        title = ttk.Label(title_frame, text="Queue", style=STATUS_STRONG_LABEL_STYLE)
        title.pack(side="left")

        self.count_label = ttk.Label(title_frame, text="(0 jobs)", style=STATUS_STRONG_LABEL_STYLE)
        self.count_label.pack(side="left", padx=(8, 0))

        # PR-GUI-F1: Queue controls (pause, auto-run, status) live here
        # These were moved from PipelineRunControlsV2 for unified queue management
        controls_frame = ttk.Frame(self, style=SURFACE_FRAME_STYLE)
        controls_frame.pack(fill="x", pady=(0, 4))

        self.auto_run_var = tk.BooleanVar(value=self._auto_run_enabled)
        self.auto_run_check = ttk.Checkbutton(
            controls_frame,
            text="Auto-run queue",
            variable=self.auto_run_var,
            command=self._on_auto_run_changed,
            style="Dark.TCheckbutton",
        )
        self.auto_run_check.pack(side="left")

        self.pause_resume_button = ttk.Button(
            controls_frame,
            text="Pause Queue",
            style=SECONDARY_BUTTON_STYLE,
            command=self._on_pause_resume,
            width=12,
        )
        self.pause_resume_button.pack(side="right")

        # PR-GUI-F3: Send Job button - dispatches top job from queue manually
        self.send_job_button = ttk.Button(
            controls_frame,
            text="Send Job",
            style=SECONDARY_BUTTON_STYLE,
            command=self._on_send_job,
            width=10,
        )
        self.send_job_button.pack(side="right", padx=(0, 4))
        self.queue_action_help_panel = ActionExplainerPanel(
            self,
            content=ActionExplainerContent(
                title="Queue Actions",
                summary="Every job runs through the queue. These controls decide whether queued work starts automatically, is manually dispatched, or is temporarily held in place.",
                bullets=(
                    "Auto-run queue starts the next pending job as soon as the queue is allowed to continue.",
                    "Send Job manually dispatches only the current top queued job when you want deliberate step-by-step control.",
                    "Pause Queue stops new dispatches but does not delete or rewrite queued jobs.",
                    "Reorder, Remove, and Clear All change queue order or membership before execution, so use them before a job starts running.",
                ),
            ),
            app_state=self.app_state,
        )
        self.queue_action_help_panel.pack(fill="x", pady=(0, 4))
        attach_tooltip(
            self.auto_run_check,
            "When enabled, the queue automatically starts the next pending job after the previous one finishes.",
        )
        attach_tooltip(
            self.send_job_button,
            "Manually dispatch the top queued job now. Use this when you want review checkpoints between jobs instead of continuous auto-run.",
        )
        attach_tooltip(
            self.pause_resume_button,
            "Pause prevents new queued jobs from starting. Resume allows normal dispatch again without changing queue contents.",
        )
        # Queue status label with dark-mode styling
        self.queue_status_label = ttk.Label(
            self,
            text="Queue: Idle",
            style=STATUS_LABEL_STYLE,
        )
        self.queue_status_label.pack(anchor="w", pady=(0, 2))
        self.visibility_banner = ttk.Label(
            self,
            text="",
            style=STATUS_LABEL_STYLE,
            foreground=TOKENS.colors.status_info,
        )

        # Queue ETA label (estimated total time)
        self.queue_eta_label = ttk.Label(
            self,
            text="",
            style=STATUS_LABEL_STYLE,
        )
        self.queue_eta_label.pack(anchor="w", pady=(0, 4))

        # Job listbox with scrollbar
        list_frame = ttk.Frame(self, style=SURFACE_FRAME_STYLE)
        list_frame.pack(fill="both", expand=True, pady=(4, 8))

        # IDLE-GPU-100 IG-4: one row per idle batch above the job list; hidden unless the inbox is running.
        self.batch_rows = BatchRowsSection(
            self,
            controller=self.controller,
            anchor=list_frame,
            on_message=lambda message, level="info": self._emit_status_message(message, level),
        )
        self.batch_rows.start()

        self.job_listbox = tk.Listbox(
            list_frame,
            height=6,
            selectmode=tk.EXTENDED,
            exportselection=False,
            bg=TOKENS.colors.surface_secondary,
            fg=TOKENS.colors.text_primary,
            selectbackground=TOKENS.colors.status_info,
            selectforeground=TOKENS.colors.text_primary,
            highlightthickness=1,
            highlightbackground=TOKENS.colors.border_subtle,
            highlightcolor=TOKENS.colors.status_info,
            relief="flat",
            font=("Segoe UI", 9),
        )
        self.job_listbox.pack(side="left", fill="both", expand=True)

        scrollbar = ttk.Scrollbar(list_frame, orient="vertical", command=self.job_listbox.yview)
        scrollbar.pack(side="right", fill="y")
        self.job_listbox.configure(yscrollcommand=scrollbar.set)

        # Bind selection event
        self.job_listbox.bind("<<ListboxSelect>>", self._on_selection_changed)

        # Button row
        button_frame = ttk.Frame(self, style=SURFACE_FRAME_STYLE)
        button_frame.pack(fill="x")
        button_frame.columnconfigure((0, 1, 2, 3, 4, 5), weight=1)

        # Move to front button
        self.move_to_front_button = ttk.Button(
            button_frame,
            text="⇈ Front",
            style=SECONDARY_BUTTON_STYLE,
            command=self._on_move_to_front,
            width=8,
        )
        self.move_to_front_button.grid(row=0, column=0, sticky="ew", padx=(0, 2))

        self.move_up_button = ttk.Button(
            button_frame,
            text="▲ Up",
            style=SECONDARY_BUTTON_STYLE,
            command=self._on_move_up,
            width=8,
        )
        self.move_up_button.grid(row=0, column=1, sticky="ew", padx=(2, 2))

        self.move_down_button = ttk.Button(
            button_frame,
            text="▼ Down",
            style=SECONDARY_BUTTON_STYLE,
            command=self._on_move_down,
            width=8,
        )
        self.move_down_button.grid(row=0, column=2, sticky="ew", padx=(2, 2))

        # Move to back button
        self.move_to_back_button = ttk.Button(
            button_frame,
            text="⇊ Back",
            style=SECONDARY_BUTTON_STYLE,
            command=self._on_move_to_back,
            width=8,
        )
        self.move_to_back_button.grid(row=0, column=3, sticky="ew", padx=(2, 2))

        self.remove_button = ttk.Button(
            button_frame,
            text=REMOVE_LABEL,
            style=SECONDARY_BUTTON_STYLE,
            command=self._on_remove,
            width=REMOVE_BUTTON_WIDTH,
        )
        self.remove_button.grid(row=0, column=4, sticky="ew", padx=(2, 2))

        self.clear_button = ttk.Button(
            button_frame,
            text="Clear All",
            style=SECONDARY_BUTTON_STYLE,
            command=self._on_clear,
            width=8,
        )
        self.clear_button.grid(row=0, column=5, sticky="ew", padx=(2, 0))
        attach_tooltip(
            self.move_to_front_button,
            "Move the selected job to the top so it will dispatch before the other queued jobs.",
        )
        attach_tooltip(
            self.move_up_button, "Move the selected job one position earlier in queue order."
        )
        attach_tooltip(
            self.move_down_button, "Move the selected job one position later in queue order."
        )
        attach_tooltip(self.move_to_back_button, "Move the selected job to the end of the queue.")
        attach_tooltip(
            self.remove_button,
            "Remove the selected queued jobs before they start running (Shift/Ctrl-click or Ctrl+A to select "
            "several). Running jobs are skipped; cancel them instead.",
        )
        attach_tooltip(
            self.clear_button,
            "Remove every pending queued job. Running work is not rewritten, but pending jobs will be dropped.",
        )

        # Initial button state
        self._update_button_states()

        # PR-PIPE-003: Bind keyboard shortcuts
        self._bind_keyboard_shortcuts()

        if (
            self._manage_app_state_subscriptions
            and self.app_state
            and hasattr(self.app_state, "subscribe")
        ):
            try:
                self.app_state.subscribe("queue_job_summaries", self._on_queue_summaries_changed)
            except Exception:
                pass
            try:
                self.app_state.subscribe("running_job_summary", self._on_running_summary_changed)
            except Exception:
                pass
            try:
                self.app_state.subscribe("log_events", self._on_lifecycle_event)
            except Exception:
                pass
            try:
                self.app_state.subscribe("queue_jobs", self._on_queue_jobs_changed)
                self.app_state.subscribe("queue_dispatch_hold", self._on_dispatch_hold_changed)
            except Exception:
                pass
            try:
                self.app_state.subscribe(
                    "content_visibility_mode",
                    self._on_content_visibility_mode_changed,
                )
            except Exception:
                pass
            self._on_queue_summaries_changed()
            self._on_running_summary_changed()
            self._on_content_visibility_mode_changed()

    def _dispatch_to_ui(self, fn: Callable[[], None]) -> bool:
        """Ensure widget mutations occur on the Tk main thread."""
        if threading.current_thread().name != "MainThread" and hasattr(self, "after"):
            try:
                self.after(0, fn)
                return True
            except Exception:
                return False
        return False

    def _on_selection_changed(self, event: tk.Event[tk.Listbox] | None = None) -> None:
        """Handle selection change in the listbox."""
        self._update_button_states()

    def _get_selected_index(self) -> int | None:
        """Get the currently selected index, or None if nothing selected."""
        selection = self.job_listbox.curselection()  # type: ignore[no-untyped-call]
        if selection:
            return int(selection[0])
        return None

    def _get_selected_indices(self) -> list[int]:
        """Every selected row index, ascending (the listbox is multi-select)."""
        listbox = getattr(self, "job_listbox", None)
        if listbox is None:
            idx = self._get_selected_index()
            return [] if idx is None else [idx]
        return sorted(int(i) for i in listbox.curselection())

    def _get_selected_job(self) -> UnifiedJobSummary | None:
        """Get the currently selected job, or None if nothing selected."""
        idx = self._get_selected_index()
        if idx is not None and 0 <= idx < len(self._jobs):
            return self._jobs[idx]
        return None

    def _selected_jobs(self) -> list[UnifiedJobSummary]:
        return [self._jobs[i] for i in self._get_selected_indices() if 0 <= i < len(self._jobs)]

    @staticmethod
    def _job_status_value(job: Any | None) -> str:
        status = getattr(job, "status", "") if job is not None else ""
        if hasattr(status, "value"):
            status = status.value
        return str(status or "").strip().lower()

    def _has_queued_jobs(self) -> bool:
        return any(self._job_status_value(job) == "queued" for job in self._jobs)

    def _queued_job_indices(self) -> list[int]:
        return [
            index for index, job in enumerate(self._jobs) if self._job_status_value(job) == "queued"
        ]

    def _selected_queued_position(self) -> tuple[int, list[int]] | tuple[None, list[int]]:
        idx = self._get_selected_index()
        queued_indices = self._queued_job_indices()
        if idx is None:
            return None, queued_indices
        try:
            return queued_indices.index(idx), queued_indices
        except ValueError:
            return None, queued_indices

    def _controller_supports(self, *names: str) -> bool:
        """Return whether a configured controller exposes an action boundary.

        A panel without a configured controller has no application boundary,
        so no mutating action may present as available.
        """
        controller = getattr(self, "controller", None)
        return controller is not None and any(
            callable(getattr(controller, name, None)) for name in names
        )

    def _select_job_id(self, job_id: str) -> int | None:
        for index, job in enumerate(self._jobs):
            if getattr(job, "job_id", None) == job_id:
                self._select_index(index)
                return index
        return None

    def _format_queue_eta(self, total_seconds: float) -> str:
        """Format total queue ETA to human-readable string."""
        if total_seconds < 60:
            return f"Est. total: {int(total_seconds)}s"
        elif total_seconds < 3600:
            mins = int(total_seconds // 60)
            secs = int(total_seconds % 60)
            return f"Est. total: {mins}m {secs}s"
        else:
            hours = int(total_seconds // 3600)
            mins = int((total_seconds % 3600) // 60)
            return f"Est. total: {hours}h {mins}m"

    def _compute_queue_eta(self) -> tuple[float, str]:
        """Compute queue ETA using duration stats service.

        Returns:
            Tuple of (total_seconds, confidence_indicator)
            confidence_indicator: '~' for history-based, '?' for fallback, '~?' for mixed
        """
        count = len(self._jobs)
        if count == 0:
            return (0.0, "")

        # Try to get stats service from controller
        stats_service = None
        if self.controller:
            stats_service = getattr(self.controller, "duration_stats_service", None)

        if stats_service is None:
            # Fallback to old hardcoded estimate
            return (count * 60.0, "?")

        try:
            total_seconds, jobs_with_estimates = stats_service.get_queue_total_estimate(self._jobs)
        except Exception:
            return (count * 60.0, "?")

        # Determine confidence indicator
        if jobs_with_estimates == count:
            confidence = "~"  # All based on history
        elif jobs_with_estimates > 0:
            confidence = "~?"  # Mixed
        else:
            confidence = "?"  # All fallback

        return (total_seconds, confidence)

    def _queue_action_state(self) -> QueueActionState:
        """Calculate legality and controller capability for every queue action."""
        selected_indices = self._get_selected_indices()
        # Reordering is defined for one row only; a multi-selection can only be removed.
        idx = selected_indices[0] if len(selected_indices) == 1 else None
        selected_job = self._get_selected_job() if idx is not None else None
        selected_queued_count = sum(
            self._job_status_value(job) == "queued" for job in self._selected_jobs()
        )
        has_selection = idx is not None
        has_queued_jobs = self._has_queued_jobs()
        selected_is_queued = self._job_status_value(selected_job) == "queued"
        queued_position, queued_indices = self._selected_queued_position()
        has_selected_queued_position = queued_position is not None
        last_queued_position = len(queued_indices) - 1
        running_job = getattr(self.app_state, "running_job", None) if self.app_state else None
        selected_before_last = (
            has_selection
            and selected_is_queued
            and has_selected_queued_position
            and queued_position < last_queued_position
        )
        selected_after_first = (
            has_selection
            and selected_is_queued
            and has_selected_queued_position
            and queued_position > 0
        )
        return QueueActionState(
            auto_run=self._controller_supports("on_set_auto_run_v2"),
            pause_resume=self._controller_supports(
                "on_resume_queue_v2" if self._is_queue_paused else "on_pause_queue_v2"
            ),
            send=(
                self._can_send_job(
                    has_queued_jobs=has_queued_jobs,
                    running_job=running_job,
                    is_queue_paused=self._is_queue_paused,
                )
                and self._controller_supports("on_queue_send_job_v2")
            ),
            move_to_front=(
                selected_after_first
                and self._controller_supports(
                    "move_queue_job_to_front", "on_queue_move_to_front_v2"
                )
            ),
            move_up=(
                selected_after_first
                and self._controller_supports("move_queue_job_up", "on_queue_move_up_v2")
            ),
            move_down=(
                selected_before_last
                and self._controller_supports("move_queue_job_down", "on_queue_move_down_v2")
            ),
            move_to_back=(
                selected_before_last
                and self._controller_supports("move_queue_job_to_back", "on_queue_move_to_back_v2")
            ),
            remove=(
                selected_queued_count > 0
                and not self._removal_in_progress
                and self._controller_supports("on_queue_remove_job_v2")
            ),
            clear=(
                has_queued_jobs
                and not self._removal_in_progress
                and self._controller_supports("on_queue_clear_v2")
            ),
        )

    def _update_button_states(self) -> None:
        """Render the current queue action state without changing queue state."""
        actions = self._queue_action_state()
        self.auto_run_check.state(["!disabled"] if actions.auto_run else ["disabled"])
        self.pause_resume_button.state(["!disabled"] if actions.pause_resume else ["disabled"])
        self.send_job_button.state(["!disabled"] if actions.send else ["disabled"])
        self.move_to_front_button.state(["!disabled"] if actions.move_to_front else ["disabled"])
        self.move_up_button.state(["!disabled"] if actions.move_up else ["disabled"])
        self.move_down_button.state(["!disabled"] if actions.move_down else ["disabled"])
        self.move_to_back_button.state(["!disabled"] if actions.move_to_back else ["disabled"])
        self.remove_button.state(["!disabled"] if actions.remove else ["disabled"])
        configure = getattr(self.remove_button, "configure", None)
        if callable(configure):
            configure(text=self._remove_button_text())
        self.clear_button.state(["!disabled"] if actions.clear else ["disabled"])

    def _remove_button_text(self) -> str:
        """ "Remove" for one row, "Remove selected (N)" (N = queued rows in it) for a multi-selection."""
        selected = self._selected_jobs()
        if len(selected) <= 1:
            return REMOVE_LABEL
        queued = sum(self._job_status_value(job) == "queued" for job in selected)
        return f"Remove selected ({queued})"

    @staticmethod
    def _can_send_job(
        *,
        has_queued_jobs: bool,
        running_job: Any | None,
        is_queue_paused: bool,
    ) -> bool:
        """Return whether manual dispatch is currently available."""
        return bool(has_queued_jobs) and running_job is None and not bool(is_queue_paused)

    def _on_move_up(self) -> None:
        """Move the selected job up in the queue with visual feedback."""
        if not self._queue_action_state().move_up:
            self._update_button_states()
            return
        job = self._get_selected_job()
        queued_position, _ = self._selected_queued_position()

        if not job or queued_position is None:
            return

        # Check if already at top
        if queued_position == 0:
            # Subtle feedback: item is already at top
            self._show_boundary_feedback("top")
            return

        # Perform the move
        if self.controller:
            move_fn = getattr(self.controller, "move_queue_job_up", None) or getattr(
                self.controller, "on_queue_move_up_v2", None
            )
            if callable(move_fn):
                moved = bool(move_fn(job.job_id))
                if moved:

                    def _apply_feedback() -> None:
                        new_idx = self._select_job_id(job.job_id)
                        if new_idx is not None:
                            self._flash_move(new_idx)
                        self._emit_status_message("Moved job up in queue")

                    self.after(50, _apply_feedback)

    def _on_move_down(self) -> None:
        """Move the selected job down in the queue with visual feedback."""
        if not self._queue_action_state().move_down:
            self._update_button_states()
            return
        job = self._get_selected_job()
        queued_position, queued_indices = self._selected_queued_position()

        if not job or queued_position is None:
            return

        # Check if already at bottom
        if queued_position >= len(queued_indices) - 1:
            self._show_boundary_feedback("bottom")
            return

        # Perform the move
        if self.controller:
            move_fn = getattr(self.controller, "move_queue_job_down", None) or getattr(
                self.controller, "on_queue_move_down_v2", None
            )
            if callable(move_fn):
                moved = bool(move_fn(job.job_id))
                if moved:

                    def _apply_feedback() -> None:
                        new_idx = self._select_job_id(job.job_id)
                        if new_idx is not None:
                            self._flash_move(new_idx)
                        self._emit_status_message("Moved job down in queue")

                    self.after(50, _apply_feedback)

    def _on_move_to_front(self) -> None:
        """Move the selected job to the front of the queue."""
        if not self._queue_action_state().move_to_front:
            self._update_button_states()
            return
        job = self._get_selected_job()
        queued_position, _ = self._selected_queued_position()

        if not job or queued_position is None:
            return

        # Check if already at front
        if queued_position == 0:
            self._show_boundary_feedback("top")
            return

        # Perform the move
        if self.controller:
            move_fn = getattr(self.controller, "move_queue_job_to_front", None) or getattr(
                self.controller, "on_queue_move_to_front_v2", None
            )
            if callable(move_fn):
                moved = bool(move_fn(job.job_id))
                if moved:

                    def _apply_feedback() -> None:
                        new_idx = self._select_job_id(job.job_id)
                        if new_idx is not None:
                            self._flash_move(new_idx)
                        self._emit_status_message("Moved job to front of queue")

                    self.after(50, _apply_feedback)

    def _on_move_to_back(self) -> None:
        """Move the selected job to the back of the queue."""
        if not self._queue_action_state().move_to_back:
            self._update_button_states()
            return
        job = self._get_selected_job()
        queued_position, queued_indices = self._selected_queued_position()

        if not job or queued_position is None:
            return

        # Check if already at back
        if queued_position >= len(queued_indices) - 1:
            self._show_boundary_feedback("bottom")
            return

        # Perform the move
        if self.controller:
            move_fn = getattr(self.controller, "move_queue_job_to_back", None) or getattr(
                self.controller, "on_queue_move_to_back_v2", None
            )
            if callable(move_fn):
                moved = bool(move_fn(job.job_id))
                if moved:

                    def _apply_feedback() -> None:
                        new_idx = self._select_job_id(job.job_id)
                        if new_idx is not None:
                            self._flash_move(new_idx)
                        self._emit_status_message("Moved job to back of queue")

                    self.after(50, _apply_feedback)

    def _on_remove(self) -> None:
        """Remove the selected queued job(s) with feedback; several rows are removed in one batch off Tk."""
        selected = self._selected_jobs()
        if len(selected) > 1:
            self._on_remove_selected(selected)
            return
        job = self._get_selected_job()
        idx = self._get_selected_index()

        if not self._queue_action_state().remove:
            if job and self._job_status_value(job) != "queued":
                self._emit_status_message(
                    "Running jobs must be cancelled, not removed", level="warning"
                )
            self._update_button_states()
            return
        if not job:
            return
        remove_job = getattr(self.controller, "on_queue_remove_job_v2", None)
        if not callable(remove_job):
            self._update_button_states()
            return
        try:
            removed = bool(remove_job(job.job_id))
        except Exception:
            removed = False
        if not removed:
            self._emit_status_message("Queued job was not removed", level="warning")
            self._update_button_states()
            return
        self._emit_status_message(
            f"Removed job from position #{idx + 1}" if idx is not None else "Removed job"
        )
        if self._jobs and idx is not None:
            new_idx = min(idx, len(self._jobs) - 1)
            if new_idx >= 0:
                self.after(50, lambda: self._select_index(new_idx))

    def _on_remove_selected(self, selected: list[UnifiedJobSummary]) -> None:
        queued = [job for job in selected if self._job_status_value(job) == "queued"]
        held_back = len(selected) - len(queued)
        if not queued:
            self._emit_status_message(
                "Running jobs must be cancelled, not removed", level="warning"
            )
            self._update_button_states()
            return
        if not self._queue_action_state().remove:
            self._update_button_states()
            return
        if callable(getattr(self.controller, "on_queue_remove_jobs_v2", None)):
            self._start_removal([job.job_id for job in queued], held_back=held_back)
        else:
            self._remove_selected_synchronously(queued, held_back)

    def _remove_selected_synchronously(
        self, queued: list[UnifiedJobSummary], held_back: int
    ) -> None:
        """Fallback for a controller without the batched worker: remove one by one (never the app's own path)."""
        remove_job: Any = getattr(self.controller, "on_queue_remove_job_v2", None)
        removed = 0
        for job in queued:
            try:
                removed += bool(remove_job(job.job_id))
            except Exception:  # noqa: BLE001 - one refused row must not stop the rest
                logger.warning("Removing queued job %s failed", job.job_id, exc_info=True)
        note = f"; {held_back} running (must be cancelled)" if held_back else ""
        self._emit_status_message(
            f"Removed {removed} job{'s' if removed != 1 else ''}{note}",
            level="info" if removed else "warning",
        )
        self._update_button_states()

    def _start_removal(self, job_ids: list[str] | None, *, held_back: int = 0) -> bool:
        """Run a batched removal on the controller's tracked worker; Tk only shows the progress and the result.

        ``job_ids=None`` removes every queued job. The buttons stay disabled until the controller reports back.
        """
        starter = getattr(self.controller, "on_queue_remove_jobs_v2", None)
        if not callable(starter):
            return False
        count = (
            len(job_ids)
            if job_ids is not None
            else sum(self._job_status_value(job) == "queued" for job in self._jobs)
        )
        self._removal_in_progress = True
        self._emit_status_message(f"Removing {count} job{'s' if count != 1 else ''}…")
        self._update_button_states()

        def done(outcome: Any | None) -> None:
            self._removal_in_progress = False
            try:
                alive = bool(self.winfo_exists())
            except tk.TclError:
                alive = False
            if not alive:
                return
            self.job_listbox.selection_clear(0, tk.END)
            message, level = self._removal_result_message(
                outcome, held_back=held_back, requested=count
            )
            self._emit_status_message(message, level=level)
            self._update_button_states()

        started = False
        try:
            started = bool(starter(job_ids, on_done=done))
        finally:
            if not started and self._removal_in_progress:
                self._removal_in_progress = False
                self._emit_status_message("Queued jobs could not be removed", level="warning")
                self._update_button_states()
        return started

    @staticmethod
    def _removal_result_message(
        outcome: Any | None, *, held_back: int, requested: int
    ) -> tuple[str, str]:
        """(message, level) for a finished batch removal."""
        if outcome is None:
            return "Queued jobs could not be removed", "warning"
        removed = len(getattr(outcome, "removed", ()))
        running_now = len(getattr(outcome, "running", ()))
        errors = len(getattr(outcome, "errors", ()))
        running = running_now + held_back
        parts = [f"Removed {removed} job{'s' if removed != 1 else ''}"]
        if running:
            parts.append(f"{running} running (must be cancelled)")
        gone = requested - removed - running_now - errors
        if gone > 0:
            parts.append(f"{gone} already gone")
        if errors:
            parts.append(f"{errors} failed")
        level = "warning" if (errors or removed == 0) else "info"
        return "; ".join(parts), level

    def _on_clear(self) -> int:
        """Clear queued jobs and report success only when a count is returned."""
        if not self._queue_action_state().clear:
            self._update_button_states()
            return 0
        if callable(getattr(self.controller, "on_queue_remove_jobs_v2", None)):
            # Clearing 1,000+ jobs froze the window; the batch runs on a worker and reports back.
            self._start_removal(None)
            return 0
        clear_queue = getattr(self.controller, "on_queue_clear_v2", None)
        if not callable(clear_queue):
            self._update_button_states()
            return 0
        try:
            result = clear_queue()
        except Exception:
            self._emit_status_message("Queued jobs could not be cleared", level="warning")
            return 0
        if isinstance(result, bool):
            cleared = int(result)
        elif isinstance(result, int):
            cleared = result
        else:
            self._update_button_states()
            return 0
        if cleared <= 0:
            self._emit_status_message("No queued jobs were cleared", level="warning")
            self._update_button_states()
            return 0
        self._emit_status_message(f"Cleared {cleared} queued job(s)")
        self._update_button_states()
        return cleared

    # PR-PIPE-003: Visual feedback methods

    def _flash_item(
        self, index: int, color: str = TOKENS.colors.status_info, duration_ms: int = 300
    ) -> None:
        """Briefly highlight a listbox item to indicate action completion."""
        if index < 0 or index >= self.job_listbox.size():
            return

        # Store original colors
        try:
            original_bg = self.job_listbox.cget("bg")
            original_select_bg = self.job_listbox.cget("selectbackground")
        except Exception:
            return

        # Apply highlight to the specific item
        try:
            self.job_listbox.itemconfig(index, bg=color, selectbackground=color)
        except Exception:
            return

        def _restore() -> None:
            try:
                if self.job_listbox.winfo_exists():
                    self.job_listbox.itemconfig(
                        index, bg=original_bg, selectbackground=original_select_bg
                    )
            except tk.TclError:
                pass  # Widget destroyed

        # Schedule restore
        self.after(duration_ms, _restore)

    def _flash_success(self, index: int) -> None:
        """Flash item green to indicate success."""
        self._flash_item(index, color=TOKENS.colors.status_success, duration_ms=250)

    def _flash_move(self, index: int) -> None:
        """Flash item blue to indicate move completed."""
        self._flash_item(index, color=TOKENS.colors.status_info, duration_ms=300)

    def _show_boundary_feedback(self, boundary: str) -> None:
        """Show subtle feedback when job is at queue boundary."""
        idx = self._get_selected_index()
        if idx is not None:
            # Brief orange flash to indicate "can't go further"
            self._flash_item(idx, color=TOKENS.colors.status_warning, duration_ms=150)

    def _emit_status_message(self, message: str, level: str = "info") -> None:
        """Emit a status message via controller or status bar."""
        # Try controller's append_log
        if self.controller and hasattr(self.controller, "_append_log"):
            prefix = {
                "info": "[queue]",
                "success": "[queue] ✓",
                "warning": "[queue] ⚠",
                "error": "[queue] ✗",
            }
            self.controller._append_log(f"{prefix.get(level, '[queue]')} {message}")

        # Try status bar if available
        if self.app_state and hasattr(self.app_state, "set_status_message"):
            try:
                self.app_state.set_status_message(message)
            except Exception:
                pass

    def _bind_keyboard_shortcuts(self) -> None:
        """Bind keyboard shortcuts for queue operations."""
        # Alt+Up: Move selected job up
        self.job_listbox.bind("<Alt-Up>", lambda e: self._on_move_up())

        # Alt+Down: Move selected job down
        self.job_listbox.bind("<Alt-Down>", lambda e: self._on_move_down())

        # Delete: Remove selected job
        self.job_listbox.bind("<Delete>", lambda e: self._on_remove())

        # Ctrl+A: select every row (Remove selected then clears a whole pack in one batch)
        self.job_listbox.bind("<Control-a>", self._on_select_all)

        # Ctrl+Delete: Clear all (with confirmation)
        self.job_listbox.bind("<Control-Delete>", lambda e: self._on_clear_with_confirm())

    def _on_select_all(self, event: tk.Event[tk.Listbox] | None = None) -> str:
        self.job_listbox.selection_set(0, tk.END)
        self._update_button_states()
        return "break"

    def _on_clear_with_confirm(self) -> None:
        """Clear all with confirmation dialog."""
        if not self._queue_action_state().clear:
            self._update_button_states()
            return
        queued_count = sum(self._job_status_value(job) == "queued" for job in self._jobs)
        from tkinter import messagebox

        if messagebox.askyesno("Clear Queue", f"Remove all {queued_count} queued jobs from queue?"):
            self._on_clear()

    def _select_index(self, index: int) -> None:
        """Select a specific index in the listbox."""
        self.job_listbox.selection_clear(0, tk.END)
        if 0 <= index < len(self._jobs):
            self.job_listbox.selection_set(index)
            self.job_listbox.see(index)
        self._update_button_states()

    def update_jobs(self, jobs: list[UnifiedJobSummary]) -> None:
        """Update the job list display.

        PR-GUI-F2: Displays order numbers and highlights the running job.
        """
        if self._dispatch_to_ui(lambda: self.update_jobs(jobs)):
            return
        start = time.perf_counter()
        # Remember selection
        old_selection = self._get_selected_index()
        old_job_id = (
            self._jobs[old_selection].job_id
            if old_selection is not None and old_selection < len(self._jobs)
            else None
        )
        old_selected_ids = [job.job_id for job in self._selected_jobs()]

        self._jobs = list(jobs)

        # PR-PIPE-002: Get stats service for per-job ETA
        stats_service = None
        if self.controller:
            stats_service = getattr(self.controller, "duration_stats_service", None)

        rendered_rows: list[str] = []
        for i, job in enumerate(self._jobs):
            # PR-GUI-F2: Add 1-based order number prefix
            order_num = i + 1
            base_summary = job.get_display_summary()

            # PR-PIPE-002: Add individual job ETA
            eta_str = ""
            if stats_service:
                estimate = stats_service.get_estimate_for_job(job)
                try:
                    estimate_val = float(estimate) if estimate is not None else None
                except (TypeError, ValueError):
                    estimate_val = None
                if estimate_val:
                    if estimate_val < 60:
                        eta_str = f" ({int(estimate_val)}s)"
                    else:
                        mins = int(estimate_val // 60)
                        eta_str = f" (~{mins}m)"

            # PR-GUI-F2: Mark running job with indicator
            if self._running_job_id and job.job_id == self._running_job_id:
                display_text = f"#{order_num} ▶ {base_summary}{eta_str}"
            else:
                display_text = f"#{order_num}  {base_summary}{eta_str}"

            rendered_rows.append(display_text)

        count = len(self._jobs)
        count_text = f"({count} job{'s' if count != 1 else ''})"

        queue_eta_text = ""
        if count > 0:
            total_seconds, confidence = self._compute_queue_eta()
            queue_eta_text = self._format_queue_eta(total_seconds)
            # Add confidence indicator
            if confidence:
                queue_eta_text = f"{queue_eta_text} {confidence}"

        rendered_signature = tuple(rendered_rows)
        if (
            rendered_signature == self._last_rendered_job_rows
            and count_text == self._last_rendered_count_text
            and queue_eta_text == self._last_rendered_queue_eta_text
        ):
            self._update_button_states()
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            self._record_refresh_metric("update_jobs", elapsed_ms)
            return

        self.job_listbox.delete(0, tk.END)
        for display_text in rendered_rows:
            self.job_listbox.insert(tk.END, display_text)

        self.count_label.configure(text=count_text)
        self.queue_eta_label.configure(text=queue_eta_text)
        self._last_rendered_job_rows = rendered_signature
        self._last_rendered_count_text = count_text
        self._last_rendered_queue_eta_text = queue_eta_text

        # Restore selection if possible
        if len(old_selected_ids) > 1:
            # A multi-selection survives refreshes (the running job's progress re-renders the list) minus the
            # rows that left the queue; it is never collapsed onto a neighbour.
            wanted = set(old_selected_ids)
            for i, job in enumerate(self._jobs):
                if job.job_id in wanted:
                    self.job_listbox.selection_set(i)
        elif old_job_id:
            for i, job in enumerate(self._jobs):
                if job.job_id == old_job_id:
                    self._select_index(i)
                    break
            else:
                # Job was removed, try to keep similar position
                if old_selection is not None and self._jobs:
                    new_idx = min(old_selection, len(self._jobs) - 1)
                    self._select_index(new_idx)

        self._update_button_states()
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        self._record_refresh_metric("update_jobs", elapsed_ms)

    def set_normalized_jobs(self, jobs: list[NormalizedJobRecord]) -> None:
        """Update the job list from NormalizedJobRecord objects.

        Converts each NormalizedJobRecord to UnifiedJobSummary and displays.
        This provides a bridge from JobBuilderV2 output to the queue display.

        Args:
            jobs: List of NormalizedJobRecord instances from JobBuilderV2.
        """
        queue_jobs: list[UnifiedJobSummary] = []
        for record in jobs:
            # Convert NormalizedJobRecord to UnifiedJobSummary
            queue_job = UnifiedJobSummary.from_normalized_record(record)
            queue_jobs.append(queue_job)

        self.update_jobs(queue_jobs)

    def update_from_app_state(self, app_state: Any | None = None) -> None:
        """Update panel from app state."""
        start = time.perf_counter()
        if app_state is None:
            app_state = self.app_state
        if app_state is None:
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            self._record_refresh_metric("update_from_app_state", elapsed_ms)
            return

        # Get queue items from app state
        queue_jobs = getattr(app_state, "queue_jobs", None)
        if queue_jobs is not None:
            # Project the canonical list in both directions, including an
            # empty list so removed jobs cannot remain visually stale.
            self.update_jobs(queue_jobs)
        # Note: queue_items is legacy, we only display UnifiedJobSummary objects now

        # Update queue control states
        is_paused = getattr(app_state, "is_queue_paused", False)
        self._is_queue_paused = is_paused

        auto_run = getattr(app_state, "auto_run_queue", False)
        self._auto_run_enabled = auto_run
        self.auto_run_var.set(auto_run)
        self._dispatch_hold = str(getattr(app_state, "queue_dispatch_hold", "") or "")

        running_job = getattr(app_state, "running_job", None)
        queue_count = len(self._jobs)

        # Update pause/resume button
        self.pause_resume_button.configure(text="Resume Queue" if is_paused else "Pause Queue")

        # Update status label
        self._update_queue_status_display(is_paused, running_job, queue_count)
        self._update_button_states()
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        self._record_refresh_metric("update_from_app_state", elapsed_ms)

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

    # ------------------------------------------------------------------
    # Queue control callbacks (PR-GUI-F1: moved from PipelineRunControlsV2)
    # ------------------------------------------------------------------

    def _on_auto_run_changed(self) -> None:
        """Handle auto-run checkbox change."""
        enabled = self.auto_run_var.get()
        if not self._queue_action_state().auto_run:
            self.auto_run_var.set(self._auto_run_enabled)
            self._update_button_states()
            return
        setter = getattr(self.controller, "on_set_auto_run_v2", None)
        if not callable(setter):
            self.auto_run_var.set(self._auto_run_enabled)
            self._update_button_states()
            return
        try:
            setter(enabled)
        except Exception:
            self.auto_run_var.set(self._auto_run_enabled)
            self._emit_status_message("Auto-run setting could not be updated", level="warning")
            return
        self._auto_run_enabled = enabled

    def _on_pause_resume(self) -> None:
        """Toggle queue pause state."""
        if not self._queue_action_state().pause_resume:
            self._update_button_states()
            return
        name = "on_resume_queue_v2" if self._is_queue_paused else "on_pause_queue_v2"
        handler = getattr(self.controller, name, None)
        if not callable(handler):
            self._update_button_states()
            return
        try:
            handler()
        except Exception:
            self._emit_status_message("Queue state could not be updated", level="warning")

    def _on_send_job(self) -> None:
        """Handle Send Job button click.

        PR-GUI-F3: Dispatches the top job from the queue immediately.
        Respects pause state (JobService handles this).
        """
        if not self._queue_action_state().send:
            self._update_button_states()
            return
        handler = getattr(self.controller, "on_queue_send_job_v2", None)
        if not callable(handler):
            self._update_button_states()
            return
        try:
            started = handler()
        except Exception:
            self._emit_status_message("Queued job could not be sent", level="warning")
            return
        if started is False:
            # A hold is the usual reason nothing was sent; name it instead of a bare refusal.
            self._emit_status_message(
                self._dispatch_hold or "Queued job was not sent", level="warning"
            )

    def _update_queue_status_display(
        self, is_paused: bool, running_job: Any | None, queue_count: int
    ) -> None:
        """Update the queue status label text and color."""
        state = resolve_queue_status_display(
            is_paused=bool(is_paused),
            has_running_job=running_job is not None,
            queue_count=int(queue_count or 0),
            dispatch_hold=self._dispatch_hold,
        )
        self.queue_status_label.configure(
            text=state.text,
            foreground=self._status_color_for_severity(state.severity),
        )

    def update_queue_status(self, status: str | None) -> None:
        """Update the queue status from a status string.

        This provides an API compatible with the old PreviewPanelV2.update_queue_status().
        """
        if self._dispatch_to_ui(lambda: self.update_queue_status(status)):
            return
        state = resolve_queue_status_from_label(status)
        self.queue_status_label.configure(
            text=state.text,
            foreground=self._status_color_for_severity(state.severity),
        )

    def _status_color_for_severity(self, severity: str) -> str:
        severity_to_color = {
            "running": TOKENS.colors.status_warning,
            "paused": TOKENS.colors.status_error,
            "held": TOKENS.colors.status_warning,
            "pending": TOKENS.colors.text_primary,
            "idle": TOKENS.colors.text_primary,
        }
        return severity_to_color.get(
            str(severity or "").strip().lower(), TOKENS.colors.text_primary
        )

    def refresh_states(self) -> None:
        """Refresh control states from current app state."""
        self.update_from_app_state(self.app_state)

    # ------------------------------------------------------------------
    # PR-GUI-F2: Running Job Integration
    # ------------------------------------------------------------------

    def set_running_job(self, job: UnifiedJobSummary | None) -> None:
        """Set the currently running job for highlighting in the queue list.

        PR-GUI-F2: When a job is running, its entry in the queue list
        is visually distinguished with a ▶ indicator.

        Args:
            job: The running UnifiedJobSummary, or None if no job is running.
        """
        if self._dispatch_to_ui(lambda: self.set_running_job(job)):
            return
        new_id = job.job_id if job else None
        if new_id != self._running_job_id:
            self._running_job_id = new_id
            # Refresh the display to show/hide the running indicator
            self.update_jobs(self._jobs)

    def get_running_job_queue_position(self) -> int | None:
        """Get the 1-based queue position of the running job, if present.

        PR-GUI-F2: Returns the order number of the running job in the queue,
        or None if the running job is not in the queue list.
        """
        if not self._running_job_id:
            return None
        for i, job in enumerate(self._jobs):
            if job.job_id == self._running_job_id:
                return i + 1  # 1-based
        return None

    # -------------------------------------------------------------------------
    # PR-D: DTO-based Queue Management
    # -------------------------------------------------------------------------

    def upsert_job(self, dto: JobQueueItemDTO) -> None:
        """Add or update a job in the queue based on DTO.

        PR-D: Core method for queue panel updates via JobService callbacks.

        Args:
            dto: JobQueueItemDTO with current job state
        """
        if self._dispatch_to_ui(lambda: self.upsert_job(dto)):
            return
        # Check if job already exists
        for _i, job in enumerate(self._jobs):
            if job.job_id == dto.job_id:
                # Job already in list - update_jobs will be called by controller
                # We don't modify in place since UnifiedJobSummary is frozen
                return

        # Job not found - this method is deprecated in favor of update_jobs with full list
        # Just trigger a refresh from app state
        logger.warning(
            f"upsert_job called for new job {dto.job_id} - should use update_jobs instead"
        )
        self.update_from_app_state()

    def remove_job(self, job_id: str) -> None:
        """Remove a job from the queue by ID.

        PR-D: Core method for removing completed/cancelled jobs.

        Args:
            job_id: The job ID to remove
        """
        if self._dispatch_to_ui(lambda: self.remove_job(job_id)):
            return
        self._jobs = [job for job in self._jobs if job.job_id != job_id]
        self.update_jobs(self._jobs)

    # -------------------------------------------------------------------------
    # PR-CORE-D: Lifecycle Event Integration
    # -------------------------------------------------------------------------

    def _on_lifecycle_event(self) -> None:
        """Handle lifecycle events from app_state (PR-CORE-D).

        Responds to SUBMITTED, QUEUED, RUNNING, CANCELLED events.
        """
        if not self.app_state:
            return

        log_events = getattr(self.app_state, "log_events", None)
        if not log_events:
            return

        # Process the most recent event
        if log_events:
            latest_event = log_events[-1]
            event_type = getattr(latest_event, "event_type", None)
            job_id = getattr(latest_event, "job_id", None)

            if event_type == "RUNNING" and job_id:
                self._running_job_id = job_id
                self._refresh_display()
            elif event_type in ("COMPLETED", "FAILED", "CANCELLED") and job_id:
                # Remove from queue display if completed/failed/cancelled
                self.remove_job(job_id)
                if self._running_job_id == job_id:
                    self._running_job_id = None
                self._refresh_display()

    def _on_dispatch_hold_changed(self) -> None:
        """A GPU quarantine / WebUI hold appeared or cleared: say why nothing starts (or stop saying it)."""
        if self.app_state is None:
            return
        self._dispatch_hold = str(getattr(self.app_state, "queue_dispatch_hold", "") or "")
        self._update_queue_status_display(
            self._is_queue_paused, getattr(self.app_state, "running_job", None), len(self._jobs)
        )

    def _on_queue_jobs_changed(self) -> None:
        """Handle queue_jobs changes from app_state (PR-CORE-D)."""
        if not self.app_state:
            return

        queue_jobs = getattr(self.app_state, "queue_jobs", None)
        logger.debug(
            f"_on_queue_jobs_changed: Received {len(queue_jobs) if queue_jobs else 0} jobs"
        )
        if queue_jobs is not None:
            self.update_jobs(queue_jobs)

    def _on_queue_summaries_changed(self) -> None:
        """Handle queue summaries changes (legacy compatibility)."""
        # Fallback to queue_jobs if available
        self._on_queue_jobs_changed()

    def _refresh_display(self) -> None:
        """Refresh the queue list using the current app_state snapshot."""
        if not self.app_state:
            return
        queue_jobs = getattr(self.app_state, "queue_jobs", None) or []
        try:
            self.update_jobs(queue_jobs)
        except Exception as exc:
            logger.debug(f"[QueuePanelV2] Failed to refresh display: {exc}")

    def _on_running_summary_changed(self) -> None:
        """Handle running job summary changes (legacy compatibility)."""
        if not self.app_state:
            return

        running_job = getattr(self.app_state, "running_job", None)
        if running_job:
            self._running_job_id = getattr(running_job, "job_id", None)
            self._refresh_display()

    def on_content_visibility_mode_changed(self, mode: str | None = None) -> None:
        self.visibility_banner.configure(text="")

    def _on_content_visibility_mode_changed(self) -> None:
        self.on_content_visibility_mode_changed()

    @staticmethod
    def _format_queue_item_with_pack_metadata(summary: UnifiedJobSummary) -> str:
        """PR-CORE-D: Format queue item with PromptPack metadata.

        Args:
            summary: UnifiedJobSummary with PromptPack provenance

        Returns:
            Formatted string like "Row 3: Angelic Warriors v2/b1 Seed: 12345"
        """
        parts = []

        # Row index FIRST for easy distinction
        row_idx = getattr(summary, "prompt_pack_row_index", None)
        if row_idx is not None:
            parts.append(f"Row {row_idx + 1}:")

        # Pack name
        pack_name = getattr(summary, "prompt_pack_name", None)
        if pack_name:
            parts.append(pack_name)

        # Variant/batch indices
        variant_idx = getattr(summary, "variant_index", None)
        batch_idx = getattr(summary, "batch_index", None)
        if variant_idx is not None or batch_idx is not None:
            v_text = f"v{variant_idx + 1}" if variant_idx is not None else "v?"
            b_text = f"b{batch_idx + 1}" if batch_idx is not None else "b?"
            parts.append(f"[{v_text}/{b_text}]")

        # Seed
        seed = getattr(summary, "seed", None)
        if seed is not None and seed != -1:
            parts.append(f"Seed:{seed}")

        return " ".join(parts) if parts else "Unknown Job"


__all__ = ["QueuePanelV2"]
