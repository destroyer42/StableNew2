"""Compose the Learning workspace and guide navigation through Design, Preview, Run, Compare, and Rate."""

from __future__ import annotations

import logging
import tkinter as tk
from collections import Counter
from dataclasses import replace
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, cast

from src.controller.content_visibility_resolver import ContentVisibilityResolver
from src.gui.app_state_v2 import AppStateV2
from src.gui.artifact_metadata_inspector_dialog import ArtifactMetadataInspectorDialog
from src.gui.controllers.learning_controller import LearningController
from src.gui.help_text.workflow_guidance_v2 import (
    build_discovered_review_guidance,
    build_staged_queue_guidance,
    build_staged_review_guidance,
    get_staged_queue_runtime_guidance,
    get_staged_review_runtime_guidance,
)
from src.gui.layout_v2 import configure_grid_columns
from src.gui.learning_state import LearningState
from src.gui.theme_v2 import (
    BODY_LABEL_STYLE,
    CARD_FRAME_STYLE,
    SURFACE_FRAME_STYLE,
    style_text_widget,
)
from src.gui.tooltip import attach_tooltip
from src.gui.ui_tokens import TOKENS
from src.gui.view_contracts.edit_work_runner import build_edit_work_runner
from src.gui.view_contracts.media_inspector_contract import ViewerNavigator
from src.gui.view_contracts.pipeline_layout_contract import (
    get_three_pane_workspace_column_specs,
    get_two_pane_workspace_column_specs,
)
from src.gui.view_contracts.status_banner_contract import update_status_banner
from src.gui.view_contracts.workspace_mode_contract import (
    hidden_study_slugs,
    shows_discovered_outputs,
)
from src.gui.views.discovered_review_inbox_panel import DiscoveredReviewInboxPanel
from src.gui.views.discovered_review_table import DiscoveredReviewTable
from src.gui.views.experiment_design_panel import ExperimentDesignPanel
from src.gui.views.learning_grid_view import LearningGridView
from src.gui.views.learning_plan_table import LearningPlanTable
from src.gui.views.learning_preview_card import LearningPreviewCard
from src.gui.views.learning_review_panel import LearningReviewPanel
from src.gui.views.learning_workflow_bar import LearningWorkflowBar
from src.gui.widgets.action_explainer_panel_v2 import ActionExplainerPanel
from src.gui.widgets.media_inspector import MediaInspector as ImageThumbnail
from src.gui.widgets.media_viewer_controls import ViewerStrip
from src.gui.widgets.scrollable_frame_v2 import ScrollableFrame
from src.gui.widgets.tab_overview_panel_v2 import TabOverviewPanel, get_tab_overview_content
from src.learning.automation_modes import (
    AUTOMATION_MODE_LABELS,
    AUTOMATION_MODES,
    DEFAULT_AUTOMATION_MODE,
    USER_SET_KEY,
    mode_for_label,
    normalize_automation_mode,
    resolve_persisted_mode,
)
from src.learning.experiment_store import LearningExperimentStore
from src.learning.guided_workflow import (
    ACTION_BUILD_PREVIEW,
    ACTION_RATE,
    ACTION_RECOMMENDATIONS,
    ACTION_REVIEW_RESULTS,
    ACTION_RUN,
    ACTION_SAVE_NEXT,
    ACTION_VIEW_PROGRESS,
    STEP_COMPARE,
    STEP_DESIGN,
    STEP_ORDER,
    STEP_PREVIEW,
    STEP_RATE,
    STEP_RUN,
    GuidedWorkflowProjection,
    WorkflowFacts,
    build_rating_progress,
    build_workflow_facts,
    project_guided_workflow,
)
from src.learning.learning_paths import get_learning_experiments_root, get_learning_records_path
from src.learning.learning_record import LearningRecordWriter
from src.learning.model_comparison import study_type as comparison_study_type
from src.learning.preview_summary import build_preview_summary
from src.services.ui_state_store import get_ui_state_store
from src.state.output_routing import get_output_root
from src.utils.config import ConfigManager

_log = logging.getLogger(__name__)


class LearningTabFrame(ttk.Frame):
    """Learning tab: header, then the guided Design -> Preview -> Run -> Compare -> Rate workspace."""

    def __init__(
        self,
        master: tk.Misc,
        app_state: AppStateV2 | None = None,
        pipeline_controller: Any | None = None,
        app_controller: Any | None = None,  # PR-LEARN-002: For LearningExecutionController access
        *args: Any,
        **kwargs: Any,
    ) -> None:
        super().__init__(master, *args, **kwargs)
        self.app_state = app_state
        self._content_visibility_mode = str(
            getattr(getattr(self, "app_state", None), "content_visibility_mode", "nsfw") or "nsfw"
        )
        self._pending_visibility_refresh = False
        self.pipeline_controller = pipeline_controller
        self.app_controller = app_controller  # PR-LEARN-002: Store app_controller reference

        # Initialize learning record writer
        self.learning_record_writer = LearningRecordWriter(get_learning_records_path())
        self.experiment_store = LearningExperimentStore(get_learning_experiments_root())
        self._active_experiment_id: str | None = None
        # Presentation-only guide state: which step page is open. Never persisted, never a lifecycle.
        self._viewed_step: str | None = STEP_DESIGN
        self._guide_key: Any = None
        self._guide_refreshing = False
        self._grid_present = False

        # Initialize learning state and controller
        self.learning_state = LearningState()
        self._custom_discovered_scan_root: str | None = None

        # PR-LEARN-002: Get LearningExecutionController from app_controller if available
        execution_controller = (
            getattr(app_controller, "learning_execution_controller", None)
            if app_controller
            else None
        )
        if (
            execution_controller is not None
            and getattr(execution_controller, "_closed", False) is True
        ):
            execution_controller = None

        # PR-LEARN-012: If execution controller doesn't exist on app_controller, create it
        if not execution_controller and app_controller:
            from src.learning.execution_controller import LearningExecutionController

            job_service = getattr(app_controller, "job_service", None)
            if not job_service and pipeline_controller:
                job_service = getattr(pipeline_controller, "_job_service", None)

            if job_service:
                execution_controller = LearningExecutionController(
                    learning_state=self.learning_state,
                    job_service=job_service,
                )
                # Store on app_controller for future use
                if hasattr(app_controller, "__dict__"):
                    app_controller.learning_execution_controller = execution_controller

        self.learning_controller = LearningController(
            learning_state=self.learning_state,
            prompt_workspace_state=getattr(self.app_state, "prompt_workspace_state", None)
            if self.app_state
            else None,
            pipeline_controller=self.pipeline_controller,
            app_controller=app_controller,  # BUGFIX: Pass app_controller for stage card access
            learning_record_writer=self.learning_record_writer,
            execution_controller=execution_controller,  # PR-LEARN-002: Pass execution controller
        )
        self.bind("<Destroy>", self._on_learning_destroy, add=True)
        self._inbox_runner = build_edit_work_runner(self)
        from src.gui.controllers.model_evidence_proposals import compile_qualification_state
        from src.learning.qualification_batch import QualificationBatchService

        self.qualification_batch = (
            QualificationBatchService(
                self.experiment_store,
                self.learning_controller.execution_controller,
                compile_qualification_state,
            )
            if self.learning_controller.execution_controller is not None
            else None
        )
        if self.qualification_batch is not None:
            from src.utils.thread_registry import get_thread_registry

            get_thread_registry().spawn(
                target=self.qualification_batch.restore,
                name="learning-batch-restore",
                purpose="reconcile saved Learning batch IDs",
            )

        # Configure main layout
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=0)  # Overview
        self.rowconfigure(1, weight=0)  # Header
        self.rowconfigure(2, weight=1)  # Body

        self.overview_panel = TabOverviewPanel(
            self,
            content=get_tab_overview_content("learning"),
            app_state=self.app_state,
        )
        self.overview_panel.grid(row=0, column=0, sticky="ew", padx=4, pady=(4, 2))
        self.bind("<Map>", self._on_map, add="+")

        # Header
        self.header_frame = ttk.Frame(self, padding=8, style=SURFACE_FRAME_STYLE)
        self.header_frame.grid(row=1, column=0, sticky="ew", padx=4, pady=(4, 2))
        self.header_frame.columnconfigure(0, weight=1)

        header_label = ttk.Label(
            self.header_frame,
            text="Learning Experiment Workspace",
            font=("TkDefaultFont", 14, "bold"),
            style=BODY_LABEL_STYLE,
        )
        header_label.grid(row=0, column=0, sticky="w")
        self._visibility_banner = ttk.Label(
            self.header_frame,
            text="",
            style=BODY_LABEL_STYLE,
            foreground=TOKENS.colors.status_info,
        )
        self._learning_enabled_var = tk.BooleanVar(
            value=self.app_state.learning_enabled if self.app_state else False
        )
        self._automation_mode_var = tk.StringVar(value=DEFAULT_AUTOMATION_MODE)
        self._automation_mode_label_var = tk.StringVar(
            value=AUTOMATION_MODE_LABELS[DEFAULT_AUTOMATION_MODE]
        )
        self._automation_mode_user_set = False
        learning_toggle = ttk.Checkbutton(
            self.header_frame,
            text="Learning mode",
            variable=self._learning_enabled_var,
            command=self._on_learning_toggle,
        )
        learning_toggle.grid(row=0, column=4, sticky="e")
        if self.app_state is not None and hasattr(self.app_state, "subscribe"):
            try:
                self.app_state.subscribe(
                    "content_visibility_mode",
                    self._on_content_visibility_mode_changed,
                )
            except Exception:
                pass
        ttk.Button(
            self.header_frame,
            text="New Experiment",
            command=self._on_new_experiment,
        ).grid(row=0, column=5, sticky="e", padx=(4, 0))
        ttk.Button(
            self.header_frame,
            text="Clone as New",
            command=self._on_clone_experiment,
        ).grid(row=0, column=6, sticky="e", padx=(4, 0))
        ttk.Button(
            self.header_frame,
            text="Experiment Library",
            command=self._on_open_experiment_library,
        ).grid(row=0, column=7, sticky="e", padx=(4, 0))
        self.stored_drafts_button = ttk.Button(
            self.header_frame,
            text="Save Stored Drafts...",
            command=self._on_commit_stored_drafts,
        )
        self.stored_drafts_button.grid(
            row=1, column=5, columnspan=3, sticky="e", padx=(4, 0), pady=(6, 0)
        )
        from src.gui.views.keep_rates_window import open_keep_rates
        from src.gui.views.model_evidence_window import open_model_evidence

        evidence_actions = ttk.Frame(self.header_frame)
        evidence_actions.grid(row=2, column=5, columnspan=3, sticky="e", pady=4)
        ttk.Button(
            evidence_actions,
            text="Model Evidence Catalog",
            command=lambda: open_model_evidence(self),
        ).pack(side="right")
        self.test_next_button = ttk.Button(
            evidence_actions, text="What Should I Test Next?", command=self._on_test_next
        )
        self.test_next_button.pack(side="right", padx=(0, 4))
        # LEARN-JOIN: read-only keep and favourite rates; shown in Simple and Advanced.
        self.keep_rates_button = ttk.Button(
            evidence_actions, text="What You Keep", command=lambda: open_keep_rates(self)
        )
        self.keep_rates_button.pack(side="right", padx=(0, 4))
        attach_tooltip(
            self.stored_drafts_button,
            "Save the rated drafts left in other saved experiments as ratings. Shows what it will do first.",
        )
        attach_tooltip(learning_toggle, "Enable learning mode to collect ratings and feedback.")
        attach_tooltip(header_label, "Learning mode: review runs, enable adaptive loops.")
        self._workflow_state_var = tk.StringVar(value="Workflow: idle")
        self.workflow_state_label = ttk.Label(
            self.header_frame,
            textvariable=self._workflow_state_var,
            style=BODY_LABEL_STYLE,
        )
        self.workflow_state_label.grid(row=1, column=0, columnspan=5, sticky="w", pady=(6, 0))
        self._summary_var = tk.StringVar(value="Plan: 0 variants | Images: 0/0")
        self.summary_label = ttk.Label(
            self.header_frame,
            textvariable=self._summary_var,
            style=BODY_LABEL_STYLE,
        )
        self.summary_label.grid(row=2, column=0, columnspan=5, sticky="w", pady=(2, 0))
        # The experiment's derived outcome and the operator's Close / Reopen (the outcome is re-derived every refresh;
        # closing records an operator act in the saved session and nothing else).
        self._closure_cache: tuple[str, int, dict[str, Any] | None] | None = None
        self._last_outcome: Any = None
        self._outcome_var = tk.StringVar(value="")
        outcome_row = ttk.Frame(self.header_frame)
        outcome_row.grid(row=3, column=0, columnspan=8, sticky="w", pady=(2, 0))
        self.outcome_label = ttk.Label(
            outcome_row, textvariable=self._outcome_var, style=BODY_LABEL_STYLE
        )
        self.outcome_label.pack(side="left")
        self.close_experiment_button = ttk.Button(
            outcome_row,
            text="Close Experiment",
            command=self._on_close_current_experiment,
            state="disabled",
        )
        self.close_experiment_button.pack(side="left", padx=(8, 0))
        self.reopen_experiment_button = ttk.Button(
            outcome_row,
            text="Reopen Experiment",
            command=self._on_reopen_current_experiment,
            state="disabled",
        )
        self.reopen_experiment_button.pack(side="left", padx=(4, 0))
        attach_tooltip(
            self.close_experiment_button,
            "Mark this experiment finished even if some images are unrated. It is recorded as insufficient "
            "evidence, closed by operator. Nothing is deleted and you can reopen it.",
        )
        self.learning_controller.add_workflow_state_listener(self._on_workflow_state_changed)
        self.learning_controller.add_resume_state_listener(self._persist_learning_session_state)
        self._on_workflow_state_changed(self.learning_controller.get_workflow_state())
        self._on_automation_mode_changed()
        self._on_learning_toggle()
        self._schedule_summary_refresh()

        # Body: mode notebook (Designed Experiments | Discovered Review Inbox)
        self._mode_notebook = ttk.Notebook(self)
        self._mode_notebook.grid(row=2, column=0, sticky="nsew", padx=4, pady=(2, 4))

        # ---- Tab 1: Designed Experiments (existing 3-column layout) ----
        self.body_frame = ttk.Frame(self._mode_notebook, style=SURFACE_FRAME_STYLE)
        self._mode_notebook.add(self.body_frame, text="Designed Experiments")

        # Designed Experiments shows one task at a time: the step bar on top, and below it the page for the
        # open step. The design form is independently scrollable so large live inventories cannot push its
        # lower controls out of reach.
        self.body_frame.columnconfigure(0, weight=1)
        self.body_frame.rowconfigure(1, weight=1)
        self.workflow_bar = LearningWorkflowBar(
            self.body_frame, on_step=self._on_step_selected, on_primary=self._on_primary_action
        )
        self.workflow_bar.grid(row=0, column=0, sticky="ew", padx=2, pady=(2, 2))
        self.designed_horizontal_panes = ttk.Panedwindow(self.body_frame, orient=tk.HORIZONTAL)
        self.designed_horizontal_panes.grid(row=1, column=0, sticky="nsew")

        design_host = ttk.Frame(self.designed_horizontal_panes, style=SURFACE_FRAME_STYLE)
        design_host.columnconfigure(0, weight=1)
        design_host.rowconfigure(0, weight=1)
        workspace_host = ttk.Panedwindow(self.designed_horizontal_panes, orient=tk.VERTICAL)
        self.workspace_panes = workspace_host
        self.design_host = design_host
        self.workspace_host = workspace_host

        # Left panel: scrollable Experiment Design
        self.experiment_scroll = ScrollableFrame(design_host, style=SURFACE_FRAME_STYLE)
        self.experiment_scroll.grid(row=0, column=0, sticky="nsew")
        self.experiment_panel = ExperimentDesignPanel(
            self.experiment_scroll.inner,
            learning_controller=self.learning_controller,
            prompt_workspace_state=getattr(self.app_state, "prompt_workspace_state", None)
            if self.app_state
            else None,
            packs_dir=getattr(
                getattr(self.pipeline_controller, "_config_manager", None), "packs_dir", None
            ),
            style=CARD_FRAME_STYLE,
        )
        self.experiment_panel.grid(row=0, column=0, sticky="ew", padx=2, pady=4)
        self.experiment_scroll.inner.columnconfigure(0, weight=1)
        self.experiment_panel.set_on_design_changed(self._on_design_changed)
        self.experiment_panel.set_on_preview_built(self._on_preview_built)

        # Preview / Run page header: what the frozen Preview would submit, and how the run is going.
        summary_host = ttk.Frame(workspace_host, style=SURFACE_FRAME_STYLE)
        summary_host.columnconfigure(0, weight=1)
        self.summary_host = summary_host
        self.preview_card = LearningPreviewCard(summary_host)
        self.preview_card.grid(row=0, column=0, sticky="ew", padx=2, pady=(4, 2))
        self.run_progress_var = tk.StringVar(value="")
        self.run_progress_label = ttk.Label(
            summary_host,
            textvariable=self.run_progress_var,
            style=BODY_LABEL_STYLE,
            wraplength=900,
            justify="left",
        )
        self.run_progress_label.grid(row=1, column=0, sticky="w", padx=6, pady=(4, 2))
        self.run_progress_label.grid_remove()

        # Plan table: the detailed per-variant view behind Preview and Run
        plan_host = ttk.Frame(workspace_host, style=SURFACE_FRAME_STYLE)
        self.plan_host = plan_host
        plan_host.columnconfigure(0, weight=1)
        plan_host.rowconfigure(0, weight=1)
        self.plan_table = LearningPlanTable(plan_host, style=CARD_FRAME_STYLE)
        self.plan_table.grid(row=0, column=0, sticky="nsew", padx=2, pady=(4, 2))
        # The comparison grid is a further pane over the same plan, shown only for a Two-Axis Grid experiment.
        self.grid_view = LearningGridView(
            workspace_host,
            learning_controller=self.learning_controller,
            visibility_mode=self._content_visibility_mode,
            on_cell_selected=self.learning_controller.on_variant_selected,
            on_presence_changed=self._on_grid_presence_changed,
        )
        self.learning_controller._grid_view = self.grid_view

        # Connect controller to plan table
        self.learning_controller._plan_table = self.plan_table
        self.plan_table.set_on_variant_selected(self.learning_controller.on_variant_selected)

        # Right panel: Learning Review
        review_host = ttk.Frame(workspace_host, style=SURFACE_FRAME_STYLE)
        self.review_host = review_host
        review_host.columnconfigure(0, weight=1)
        review_host.rowconfigure(0, weight=1)
        self.review_panel = LearningReviewPanel(review_host, style=CARD_FRAME_STYLE)
        self.review_panel.grid(row=0, column=0, sticky="nsew", padx=2, pady=(2, 4))

        self._apply_step_layout(STEP_DESIGN)
        # Recommendations selector: contextual, beside the recommendations it governs.
        ttk.Label(self.review_panel.mode_host, text="When I apply:", style=BODY_LABEL_STYLE).pack(
            side="left"
        )
        self.automation_mode_box = ttk.Combobox(
            self.review_panel.mode_host,
            textvariable=self._automation_mode_label_var,
            values=[AUTOMATION_MODE_LABELS[mode] for mode in AUTOMATION_MODES],
            state="readonly",
            width=44,
        )
        self.automation_mode_box.pack(side="left", padx=(6, 0), fill="x", expand=True)
        self.automation_mode_box.bind("<<ComboboxSelected>>", self._on_automation_mode_selected)
        attach_tooltip(
            self.automation_mode_box,
            "What Apply may do with Learning recommendations. Apply with confirm asks before changing "
            "Pipeline settings; Suggest only never applies; Auto micro-experiment also queues one preview job.",
        )

        # Connect controller to review panel (bidirectional)
        self.learning_controller._review_panel = self.review_panel
        self.review_panel.learning_controller = (
            self.learning_controller
        )  # PR-LEARN-014: Fix rating submission

        # ---- Tab 2: Discovered Review Inbox ----
        self._discovered_tab_frame = ttk.Frame(self._mode_notebook, style=SURFACE_FRAME_STYLE)
        self._mode_notebook.add(self._discovered_tab_frame, text="Discovered Outputs")
        configure_grid_columns(self._discovered_tab_frame, get_two_pane_workspace_column_specs())
        self._discovered_tab_frame.rowconfigure(1, weight=1)

        self.discovered_help_panel = ActionExplainerPanel(
            self._discovered_tab_frame,
            content=build_discovered_review_guidance(),
            app_state=self.app_state,
            wraplength=980,
        )
        self.discovered_help_panel.grid(
            row=0, column=0, columnspan=2, sticky="ew", padx=2, pady=(4, 0)
        )

        self._discovered_split = ttk.Panedwindow(self._discovered_tab_frame, orient=tk.HORIZONTAL)
        self._discovered_split.grid(row=1, column=0, columnspan=2, sticky="nsew", padx=2, pady=4)
        self._discovered_navigation_split = ttk.Panedwindow(
            self._discovered_split, orient=tk.VERTICAL
        )
        self.discovered_inbox_panel = DiscoveredReviewInboxPanel(
            self._discovered_navigation_split,
            on_open_group=self._on_discovered_open_group,
            on_close_group=self._on_discovered_close_group,
            on_ignore_group=self._on_discovered_ignore_group,
            on_reopen_group=self._on_discovered_reopen_group,
            on_rescan=self._on_discovered_rescan,
            on_pick_scan_root=self._on_pick_discovered_scan_root,
            on_reset_scan_root=self._on_reset_discovered_scan_root,
            on_prune_missing=self._on_discovered_prune_missing,
            on_rebuild_scanned=self._on_discovered_rebuild_scanned,
        )
        self._discovered_navigation_split.add(self.discovered_inbox_panel, weight=3)
        self._discovered_item_navigation = ttk.Frame(
            self._discovered_navigation_split, style=SURFACE_FRAME_STYLE
        )
        self._discovered_navigation_split.add(self._discovered_item_navigation, weight=2)
        self._discovered_split.add(self._discovered_navigation_split, weight=35)

        self.discovered_review_table = DiscoveredReviewTable(
            self._discovered_split,
            on_rate_item=self._on_discovered_rate_item,
            navigation_master=self._discovered_item_navigation,
        )
        self._discovered_split.add(self.discovered_review_table, weight=65)

        # ---- Tab 3: Staged Curation ----
        self._staged_tab_frame = ttk.Frame(self._mode_notebook, style=SURFACE_FRAME_STYLE)
        self._mode_notebook.add(self._staged_tab_frame, text="Staged Curation")
        configure_grid_columns(self._staged_tab_frame, get_three_pane_workspace_column_specs())
        self._staged_tab_frame.rowconfigure(0, weight=1)

        self._staged_reason_tag_vars: dict[str, tk.BooleanVar] = {}
        self._staged_candidates_by_id: dict[str, dict[str, Any]] = {}
        self._staged_items_by_id: dict[str, Any] = {}
        self._staged_latest_events: dict[str, Any] = {}
        self._staged_current_group_id: str | None = None
        self._staged_syncing_face_tier = False
        self._staged_face_tier_var = tk.StringVar(value="medium")
        self._staged_job_status_var = tk.StringVar(value="No derived jobs submitted yet")
        self._staged_workflow_summary_var = tk.StringVar(value="Workflow summary: n/a")
        self._staged_replay_summary_var = tk.StringVar(value="Replay chain: n/a")
        self._staged_plan_preview_var = tk.StringVar(value="Derived plan preview: n/a")
        self._staged_suggestion_var = tk.StringVar(value="No Learning suggestions previewed")
        self._staged_suggestion_preview: dict[str, Any] | None = None
        self._staged_applied_suggestion: dict[str, Any] | None = None
        self._staged_effective_settings_var = tk.StringVar(
            value="Effective settings: select a candidate"
        )
        self._staged_prior_review_var = tk.StringVar(value="Prior Review: none")
        self._staged_queue_guidance_var = tk.StringVar(
            value=get_staged_queue_runtime_guidance(0, 0, 0)
        )
        self._staged_review_guidance_var = tk.StringVar(
            value=get_staged_review_runtime_guidance(None)
        )
        self._staged_queue_buttons: dict[str, ttk.Button] = {}
        self._staged_review_buttons: dict[str, ttk.Button] = {}

        self.staged_inbox_panel = DiscoveredReviewInboxPanel(
            self._staged_tab_frame,
            on_open_group=self._on_staged_open_group,
            on_close_group=self._on_staged_close_group,
            on_ignore_group=self._on_staged_ignore_group,
            on_rescan=self._on_staged_rescan,
            on_pick_scan_root=self._on_pick_discovered_scan_root,
            on_reset_scan_root=self._on_reset_discovered_scan_root,
        )
        self.staged_inbox_panel.grid(row=0, column=0, sticky="nsew", padx=(0, 2), pady=4)

        staged_center = ttk.LabelFrame(
            self._staged_tab_frame,
            text="Candidates",
            padding=(6, 4),
        )
        staged_center.grid(row=0, column=1, sticky="nsew", padx=2, pady=4)
        staged_center.columnconfigure(0, weight=1)
        staged_center.rowconfigure(2, weight=1)

        self._staged_group_var = tk.StringVar(
            value="Open a discovered group to start staged curation"
        )
        ttk.Label(
            staged_center,
            textvariable=self._staged_group_var,
            style=BODY_LABEL_STYLE,
            justify="left",
            anchor="w",
        ).grid(row=0, column=0, sticky="ew", pady=(0, 4))
        ttk.Label(
            staged_center,
            textvariable=self._staged_workflow_summary_var,
            style=BODY_LABEL_STYLE,
            justify="left",
            anchor="w",
        ).grid(row=1, column=0, sticky="ew", pady=(0, 4))

        candidate_frame = ttk.Frame(staged_center, style=SURFACE_FRAME_STYLE)
        candidate_frame.grid(row=2, column=0, sticky="nsew")
        candidate_frame.columnconfigure(0, weight=1)
        candidate_frame.rowconfigure(0, weight=1)

        self._staged_candidate_tree = ttk.Treeview(
            candidate_frame,
            columns=("decision", "rating", "stage", "model", "steps", "cfg", "file"),
            show="headings",
            selectmode="browse",
        )
        for column_id, heading, width, anchor in (
            ("decision", "Decision", 130, "center"),
            ("rating", "Rating", 70, "center"),
            ("stage", "Stage", 80, "center"),
            ("model", "Model", 150, "w"),
            ("steps", "Steps", 55, "center"),
            ("cfg", "CFG", 55, "center"),
            ("file", "File", 220, "w"),
        ):
            self._staged_candidate_tree.heading(column_id, text=heading)
            self._staged_candidate_tree.column(column_id, width=width, anchor=anchor)
        self._staged_candidate_tree.grid(row=0, column=0, sticky="nsew")
        self._staged_candidate_scrollbar = ttk.Scrollbar(
            candidate_frame,
            orient="vertical",
            command=self._staged_candidate_tree.yview,
        )
        self._staged_candidate_scrollbar.grid(row=0, column=1, sticky="ns")
        self._staged_candidate_tree.configure(yscrollcommand=self._staged_candidate_scrollbar.set)
        self._staged_candidate_tree.bind("<<TreeviewSelect>>", self._on_staged_candidate_selected)

        staged_right = ttk.LabelFrame(
            self._staged_tab_frame,
            text="Selection Workspace",
            padding=(6, 4),
        )
        staged_right.grid(row=0, column=2, sticky="nsew", padx=(2, 0), pady=4)
        staged_right.columnconfigure(0, weight=1)
        staged_right.rowconfigure(2, weight=1)

        self._staged_preview_meta_var = tk.StringVar(
            value="Select a candidate to preview and record a staged-curation decision"
        )
        ttk.Label(
            staged_right,
            textvariable=self._staged_preview_meta_var,
            style=BODY_LABEL_STYLE,
            justify="left",
            anchor="w",
        ).grid(row=0, column=0, sticky="ew", pady=(0, 4))
        ttk.Label(
            staged_right,
            textvariable=self._staged_replay_summary_var,
            style=BODY_LABEL_STYLE,
            justify="left",
            anchor="w",
        ).grid(row=1, column=0, sticky="ew", pady=(0, 4))

        self._staged_preview_thumbnail = ImageThumbnail(
            staged_right,
            allow_original=False,
            max_width=1400,
            max_height=1400,
        )
        self._staged_preview_thumbnail.grid(row=2, column=0, sticky="nsew")
        self._staged_preview_thumbnail.clear()

        plan_frame = ttk.LabelFrame(staged_right, text="Derived Stage Plan Preview", padding=(6, 4))
        plan_frame.grid(row=3, column=0, sticky="ew", pady=(6, 0))
        plan_frame.columnconfigure(0, weight=1)
        ttk.Label(
            plan_frame,
            textvariable=self._staged_plan_preview_var,
            style=BODY_LABEL_STYLE,
            justify="left",
            anchor="w",
        ).grid(row=0, column=0, sticky="ew")

        effective_frame = ttk.LabelFrame(staged_right, text="Effective Settings", padding=(6, 4))
        effective_frame.grid(row=4, column=0, sticky="ew", pady=(6, 0))
        effective_frame.columnconfigure(0, weight=1)
        ttk.Label(
            effective_frame,
            textvariable=self._staged_effective_settings_var,
            style=BODY_LABEL_STYLE,
            justify="left",
            anchor="w",
        ).grid(row=0, column=0, sticky="ew")

        prompt_frame = ttk.LabelFrame(staged_right, text="Source Prompt", padding=(6, 4))
        prompt_frame.grid(row=5, column=0, sticky="ew", pady=(6, 0))
        prompt_frame.columnconfigure(0, weight=1)
        self._staged_source_prompt_text = tk.Text(
            prompt_frame,
            height=4,
            wrap="word",
            state="disabled",
        )
        style_text_widget(self._staged_source_prompt_text, elevated=True)
        self._staged_source_prompt_text.grid(row=0, column=0, sticky="ew")

        negative_prompt_frame = ttk.LabelFrame(
            staged_right,
            text="Source Negative Prompt",
            padding=(6, 4),
        )
        negative_prompt_frame.grid(row=6, column=0, sticky="ew", pady=(6, 0))
        negative_prompt_frame.columnconfigure(0, weight=1)
        self._staged_source_negative_prompt_text = tk.Text(
            negative_prompt_frame,
            height=3,
            wrap="word",
            state="disabled",
        )
        style_text_widget(self._staged_source_negative_prompt_text, elevated=True)
        self._staged_source_negative_prompt_text.grid(row=0, column=0, sticky="ew")

        prior_review_frame = ttk.LabelFrame(staged_right, text="Prior Review", padding=(6, 4))
        prior_review_frame.grid(row=7, column=0, sticky="ew", pady=(6, 0))
        prior_review_frame.columnconfigure(0, weight=1)
        ttk.Label(
            prior_review_frame,
            textvariable=self._staged_prior_review_var,
            style=BODY_LABEL_STYLE,
            justify="left",
            anchor="w",
        ).grid(row=0, column=0, sticky="ew")
        ttk.Button(
            prior_review_frame,
            text="Inspect Metadata",
            command=self._open_staged_metadata_inspector,
        ).grid(row=1, column=0, sticky="w", pady=(6, 0))

        reason_frame = ttk.LabelFrame(staged_right, text="Reason Tags", padding=(6, 4))
        reason_frame.grid(row=8, column=0, sticky="ew", pady=(6, 0))
        for index, tag in enumerate(
            self.learning_controller.get_staged_curation_reason_tag_options()
        ):
            var = tk.BooleanVar(value=False)
            self._staged_reason_tag_vars[tag] = var
            ttk.Checkbutton(
                reason_frame,
                text=tag.replace("_", " "),
                variable=var,
            ).grid(row=index // 2, column=index % 2, sticky="w", padx=(0, 8), pady=1)

        tier_frame = ttk.LabelFrame(staged_right, text="Face Triage Tier", padding=(6, 4))
        tier_frame.grid(row=9, column=0, sticky="ew", pady=(6, 0))
        tier_frame.columnconfigure(1, weight=1)
        ttk.Label(tier_frame, text="Tier", style=BODY_LABEL_STYLE).grid(
            row=0, column=0, sticky="w", pady=2
        )
        self._staged_face_tier_combo = ttk.Combobox(
            tier_frame,
            textvariable=self._staged_face_tier_var,
            values=self.learning_controller.get_staged_curation_face_triage_tier_options(),
            state="readonly",
            width=18,
        )
        self._staged_face_tier_combo.grid(row=0, column=1, sticky="ew", padx=(8, 0), pady=2)
        self._staged_face_tier_combo.bind(
            "<<ComboboxSelected>>",
            self._on_staged_face_triage_tier_changed,
        )

        notes_frame = ttk.LabelFrame(staged_right, text="Decision Notes", padding=(6, 4))
        notes_frame.grid(row=10, column=0, sticky="ew", pady=(6, 0))
        notes_frame.columnconfigure(0, weight=1)
        self._staged_notes_text = tk.Text(notes_frame, height=4, wrap="word")
        style_text_widget(self._staged_notes_text, elevated=True)
        self._staged_notes_text.grid(row=0, column=0, sticky="ew")

        self._staged_last_decision_var = tk.StringVar(value="Latest decision: none")
        ttk.Label(
            staged_right,
            textvariable=self._staged_last_decision_var,
            style=BODY_LABEL_STYLE,
        ).grid(row=11, column=0, sticky="w", pady=(6, 0))

        action_frame = ttk.Frame(staged_right, style=SURFACE_FRAME_STYLE)
        action_frame.grid(row=12, column=0, sticky="ew", pady=(6, 0))
        self._staged_action_frame = action_frame
        self._staged_decision_buttons: list[ttk.Button] = []
        for label, decision in (
            ("Reject", "rejected_hard"),
            ("Hold", "not_advanced"),
            ("To Refine", "advanced_to_refine"),
            ("To Face", "advanced_to_face_triage"),
            ("To Upscale", "advanced_to_upscale"),
            ("Final Keep", "curated_final"),
        ):
            button = ttk.Button(
                action_frame,
                text=label,
                command=lambda value=decision: self._apply_staged_decision(value),
            )
            button.pack(side="left", padx=(0, 4))
            self._staged_decision_buttons.append(button)
        self._staged_preview_thumbnail.set_viewer_host(
            navigator=ViewerNavigator(
                position=self._staged_viewer_position, select=self._staged_viewer_select
            ),
            rating_controls=self._build_staged_viewer_rating,
        )

        derive_frame = ttk.LabelFrame(staged_right, text="Derived Jobs", padding=(6, 4))
        derive_frame.grid(row=13, column=0, sticky="ew", pady=(6, 0))
        self._staged_derive_frame = derive_frame
        self.staged_queue_help_panel = ActionExplainerPanel(
            derive_frame,
            content=build_staged_queue_guidance(),
            app_state=self.app_state,
            wraplength=520,
        )
        self.staged_queue_help_panel.pack(fill="x", pady=(0, 6))
        suggestion_frame = ttk.LabelFrame(derive_frame, text="Learning Suggestions", padding=(6, 4))
        suggestion_frame.pack(fill="x", pady=(0, 6))
        ttk.Label(
            suggestion_frame,
            textvariable=self._staged_suggestion_var,
            style=BODY_LABEL_STYLE,
            justify="left",
        ).pack(fill="x")
        ttk.Button(
            suggestion_frame,
            text="Preview Suggested Changes",
            command=self._preview_staged_suggestions,
        ).pack(side="left", pady=(4, 0))
        ttk.Button(
            suggestion_frame,
            text="Apply to Derived Job",
            command=self._apply_staged_suggestions,
        ).pack(side="left", padx=(4, 0), pady=(4, 0))
        self._staged_queue_buttons["refine"] = ttk.Button(
            derive_frame,
            text="Queue Refine Now",
            command=lambda: self._submit_staged_jobs("refine"),
        )
        self._staged_queue_buttons["refine"].pack(side="left", padx=(0, 4))
        attach_tooltip(
            self._staged_queue_buttons["refine"],
            "Bulk path. Enqueue every candidate currently marked To Refine. Use this after triage when the whole marked set is ready to run.",
        )
        self._staged_queue_buttons["face_triage"] = ttk.Button(
            derive_frame,
            text="Queue Face Now",
            command=lambda: self._submit_staged_jobs("face_triage"),
        )
        self._staged_queue_buttons["face_triage"].pack(side="left", padx=(0, 4))
        attach_tooltip(
            self._staged_queue_buttons["face_triage"],
            "Bulk path. Enqueue every candidate currently marked To Face. This does not open Review for per-image edits first.",
        )
        self._staged_queue_buttons["upscale"] = ttk.Button(
            derive_frame,
            text="Queue Upscale Now",
            command=lambda: self._submit_staged_jobs("upscale"),
        )
        self._staged_queue_buttons["upscale"].pack(side="left", padx=(0, 4))
        attach_tooltip(
            self._staged_queue_buttons["upscale"],
            "Bulk path. Enqueue every candidate currently marked To Upscale using the staged curation decisions already captured here.",
        )
        ttk.Label(
            derive_frame,
            textvariable=self._staged_queue_guidance_var,
            style=BODY_LABEL_STYLE,
            justify="left",
        ).pack(side="left", padx=(8, 0))
        review_frame = ttk.LabelFrame(staged_right, text="Edit in Review", padding=(6, 4))
        review_frame.grid(row=14, column=0, sticky="ew", pady=(6, 0))
        self._staged_review_frame = review_frame
        self.staged_review_help_panel = ActionExplainerPanel(
            review_frame,
            content=build_staged_review_guidance(),
            app_state=self.app_state,
            wraplength=520,
        )
        self.staged_review_help_panel.pack(fill="x", pady=(0, 6))
        self._staged_review_buttons["refine"] = ttk.Button(
            review_frame,
            text="Edit Refine in Review",
            command=lambda: self._open_staged_in_review("refine"),
        )
        self._staged_review_buttons["refine"].pack(side="left", padx=(0, 4))
        attach_tooltip(
            self._staged_review_buttons["refine"],
            "Deliberate path. Open only the selected candidate in Review when it is marked To Refine, so you can make custom edits before queueing.",
        )
        self._staged_review_buttons["face_triage"] = ttk.Button(
            review_frame,
            text="Edit Face in Review",
            command=lambda: self._open_staged_in_review("face_triage"),
        )
        self._staged_review_buttons["face_triage"].pack(side="left", padx=(0, 4))
        attach_tooltip(
            self._staged_review_buttons["face_triage"],
            "Deliberate path. Open only the selected candidate in Review when it is marked To Face for custom inspection or edits.",
        )
        self._staged_review_buttons["upscale"] = ttk.Button(
            review_frame,
            text="Edit Upscale in Review",
            command=lambda: self._open_staged_in_review("upscale"),
        )
        self._staged_review_buttons["upscale"].pack(side="left", padx=(0, 4))
        attach_tooltip(
            self._staged_review_buttons["upscale"],
            "Deliberate path. Open only the selected candidate in Review when it is marked To Upscale and needs manual adjustment first.",
        )
        ttk.Button(
            review_frame,
            text="Compare Latest Derived",
            command=self._compare_staged_latest_derived,
        ).pack(side="left", padx=(0, 4))
        ttk.Label(
            review_frame,
            textvariable=self._staged_review_guidance_var,
            style=BODY_LABEL_STYLE,
            justify="left",
        ).pack(side="left", padx=(8, 0))
        ttk.Label(
            staged_right,
            textvariable=self._staged_job_status_var,
            style=BODY_LABEL_STYLE,
            justify="left",
        ).grid(row=15, column=0, sticky="w", pady=(6, 0))

        # Refresh inbox when its tab is activated
        self._mode_notebook.bind("<<NotebookTabChanged>>", self._on_notebook_tab_changed)
        self._set_discovered_scan_root(None)
        self._update_staged_action_affordances(None)
        self._refresh_guide(force=True)

    # ------------------------------------------------------------------
    # Guided workflow: Design -> Preview -> Run -> Compare -> Rate
    # ------------------------------------------------------------------

    def _build_workflow_facts(self) -> WorkflowFacts:
        """Read the live experiment, plan, ratings and design into the guide's facts (no I/O beyond file stats)."""
        controller = self.learning_controller
        state = controller.learning_state
        experiment = state.current_experiment
        plan = list(state.plan or [])

        def exists(ref: str) -> bool:
            try:
                return Path(ref).is_file()
            except (OSError, ValueError):
                return False

        rating = build_rating_progress(
            plan,
            is_saved=controller.is_image_rated,
            has_draft=lambda ref: controller.get_review_draft(ref) is not None,
            exists=exists,
        )
        progress = controller.get_evidence_progress()
        panel = self.experiment_panel
        return build_workflow_facts(
            experiment,
            plan,
            rating=rating,
            preview_stale=panel.preview_is_stale(),
            study_type=comparison_study_type(experiment)
            if experiment is not None
            else "controlled_variable",
            evidence_message=progress.message(),
            evidence_ready=progress.ready,
            design_blocker=panel.design_blocker(),
        )

    def _guide_projection(self) -> tuple[GuidedWorkflowProjection, WorkflowFacts]:
        facts = self._build_workflow_facts()
        projection = project_guided_workflow(facts, self._viewed_step)
        primary = projection.primary
        panel = self.experiment_panel
        if primary.enabled and primary.action == ACTION_RUN and not panel.can_run():
            primary = replace(
                primary, enabled=False, reason="Run is not available for this design yet."
            )
        elif primary.enabled and primary.action == ACTION_BUILD_PREVIEW:
            if str(panel.build_button.cget("state")) == "disabled":
                reason = (
                    getattr(panel, "readiness_reason", lambda: "")()
                    or "Complete the design to build a Preview."
                )
                primary = replace(primary, enabled=False, reason=reason)
        return replace(projection, primary=primary), facts

    def _refresh_guide(self, *, force: bool = False) -> None:
        """Re-render the step bar, Preview card and layout from current state; skipped when nothing changed."""
        if not hasattr(self, "workflow_bar") or self._guide_refreshing:
            return
        self._guide_refreshing = True
        try:
            projection, facts = self._guide_projection()
            experiment = self.learning_controller.learning_state.current_experiment
            snapshot = str(getattr(experiment, "execution_snapshot_json", "") or "")
            key = (
                projection,
                hash(snapshot),
                self._grid_present,
                getattr(experiment, "name", ""),
                facts.in_flight,
                self._content_visibility_mode,
            )
            if not force and key == self._guide_key:
                return
            self._guide_key = key
            self.workflow_bar.render(
                projection, experiment_name=str(getattr(experiment, "name", "") or "")
            )
            summary = build_preview_summary(
                experiment,
                self.learning_controller.learning_state.plan,
                show_model_names=self._content_visibility_mode == "nsfw",
            )
            self.preview_card.render(summary, stale=facts.run_blocked_by_stale_preview)
            counts = Counter(
                str(v.status or "pending").replace("_", " ")
                for v in self.learning_controller.learning_state.plan
            )
            self.run_progress_var.set(
                "Run progress: "
                + (
                    ", ".join(f"{n} {name}" for name, n in sorted(counts.items()))
                    or "nothing planned"
                )
                + f" | {projection.rating.describe()}"
            )
            self._apply_step_layout(projection.viewed_step)
            self.review_panel.set_mode("rate" if projection.viewed_step == STEP_RATE else "compare")
        finally:
            self._guide_refreshing = False

    def _goto_step(self, step: str) -> None:
        self._viewed_step = step if step in STEP_ORDER else STEP_DESIGN
        self._refresh_guide(force=True)
        if self._viewed_step in (STEP_COMPARE, STEP_RATE):
            self.review_panel.show_results()

    def _follow_recommended_step(self) -> None:
        """After a restore or a new session, open the step the facts say the experiment is at."""
        self._viewed_step = None
        projection, _facts = self._guide_projection()
        self._viewed_step = projection.recommended_step
        self._refresh_guide(force=True)

    def _on_step_selected(self, step: str) -> None:
        self._goto_step(step)

    def _on_preview_built(self) -> None:
        self._goto_step(STEP_PREVIEW)

    def _on_design_changed(self) -> None:
        self._refresh_guide()

    def _on_primary_action(self, action: str) -> None:
        """Route the one primary action; every route is an existing, already-gated handler."""
        panel = self.experiment_panel
        if action == ACTION_BUILD_PREVIEW:
            panel._on_build_preview()
        elif action == ACTION_RUN:
            panel.request_run()
            if self._build_workflow_facts().admitted:
                self._goto_step(STEP_RUN)
        elif action == ACTION_VIEW_PROGRESS:
            self._goto_step(STEP_RUN)
            self.plan_table.tree.focus_set()
        elif action == ACTION_REVIEW_RESULTS:
            self._goto_step(STEP_COMPARE)
        elif action == ACTION_RATE:
            self._goto_step(STEP_RATE)
        elif action == ACTION_SAVE_NEXT:
            self.review_panel.save_and_next()
        elif action == ACTION_RECOMMENDATIONS:
            self.review_panel.show_recommendations()
        self._refresh_guide(force=True)

    def _desired_panes(self, step: str) -> tuple[list[Any], list[Any]]:
        """``(top-level panes, workspace panes)`` for a step. Only one experiment task is shown at a time."""
        if step == STEP_DESIGN:
            return [self.design_host], []
        workspace: list[Any]
        if step in (STEP_PREVIEW, STEP_RUN):
            workspace = [self.summary_host, self.plan_host]
            if self._grid_present:
                workspace.append(self.grid_view)
        else:
            workspace = (
                [self.grid_view, self.review_host] if self._grid_present else [self.review_host]
            )
        return [self.workspace_host], workspace

    @staticmethod
    def _set_panes(paned: ttk.Panedwindow, desired: list[Any], weights: dict[Any, int]) -> None:
        current = [str(pane) for pane in paned.panes()]  # type: ignore[no-untyped-call]
        wanted = [str(widget) for widget in desired]
        if current == wanted:
            return
        for pane in current:
            paned.forget(pane)
        for widget in desired:
            paned.add(widget, weight=weights.get(widget, 1))

    def _apply_step_layout(self, step: str) -> None:
        top, workspace = self._desired_panes(step)
        self._set_panes(self.designed_horizontal_panes, top, {})
        self._set_panes(
            self.workspace_panes,
            workspace,
            {self.summary_host: 1, self.plan_host: 2, self.grid_view: 3, self.review_host: 3},
        )
        if step == STEP_PREVIEW:
            self.preview_card.grid()
            self.run_progress_label.grid_remove()
        elif step == STEP_RUN:
            self.preview_card.grid_remove()
            self.run_progress_label.grid()

    def _on_learning_toggle(self) -> None:
        """Handle the learning mode toggle button."""
        enabled = bool(self._learning_enabled_var.get())
        ctrl = getattr(self.learning_controller, "set_learning_enabled", None)
        if callable(ctrl):
            try:
                ctrl(enabled)
            except Exception:
                pass
        if self.app_state:
            try:
                self.app_state.set_learning_enabled(enabled)
            except Exception:
                pass
        self._persist_learning_session_state()

    def _on_commit_stored_drafts(self) -> None:
        """Save rated drafts stored in other experiments' sessions, after showing exactly what will be saved."""
        controller = self.learning_controller
        try:
            preview = controller.commit_stored_review_drafts(self.experiment_store, apply=False)
        except (OSError, RuntimeError, ValueError) as exc:
            messagebox.showerror("Learning", f"Could not scan the saved experiments: {exc}")
            return
        if not preview.summary.committed:
            messagebox.showinfo("Save Stored Drafts", preview.describe())
            return
        if not messagebox.askyesno(
            "Save Stored Drafts",
            f"{preview.describe()}\n\nSave them as ratings now? This appends to the learning records and "
            "cannot be undone.",
        ):
            return
        try:
            done = controller.commit_stored_review_drafts(self.experiment_store, apply=True)
        except (OSError, RuntimeError, ValueError) as exc:
            messagebox.showerror("Save Stored Drafts", f"Saving stopped: {exc}")
            return
        refresh = getattr(controller, "refresh_recommendations", None)
        if callable(refresh):
            refresh()
        messagebox.showinfo("Save Stored Drafts", done.describe())

    def _on_automation_mode_selected(self, _event: Any = None) -> None:
        """The operator chose a mode: remember it as a choice, not as the default."""
        self._automation_mode_var.set(mode_for_label(self._automation_mode_label_var.get()))
        self._automation_mode_user_set = True
        self._on_automation_mode_changed()

    def _set_automation_mode(self, mode: str, *, user_set: bool) -> None:
        mode = normalize_automation_mode(mode)
        self._automation_mode_var.set(mode)
        self._automation_mode_user_set = bool(user_set)
        self._on_automation_mode_changed()

    def _on_automation_mode_changed(self) -> None:
        mode = normalize_automation_mode(self._automation_mode_var.get())
        self._automation_mode_label_var.set(AUTOMATION_MODE_LABELS[mode])
        setter = getattr(self.learning_controller, "set_automation_mode", None)
        if callable(setter):
            try:
                setter(mode)
            except Exception:
                pass
        # The review panel enables Apply from the mode, so show the new state now.
        refresh = getattr(self.learning_controller, "refresh_recommendations", None)
        if callable(refresh):
            refresh()
        self._persist_learning_session_state()

    def _on_workflow_state_changed(self, state: str) -> None:
        contract = update_status_banner(state)
        self._workflow_state_var.set(contract.display_text)
        self._persist_learning_session_state()
        if hasattr(self, "workflow_bar"):
            # A fresh plan means a Preview exists to inspect; an empty workspace returns to Design.
            if state == "planned" and self._viewed_step == STEP_DESIGN:
                self._goto_step(STEP_PREVIEW)
            elif state == "idle":
                self._goto_step(STEP_DESIGN)

    def _schedule_summary_refresh(self) -> None:
        """Build the summary now and arm the 1 s timer that keeps it current while the tab is on screen."""
        self._refresh_summary()
        self._summary_refresh_after_id = self.after(1000, self._summary_tick)

    def _summary_tick(self) -> None:
        # The summary reads the job queue's diagnostics (queue-lock acquisitions) while a generation holds that lock
        # across every progress commit, so a tab nobody is looking at must not keep the Tk thread queued behind it.
        # The timer stays armed; the first tick after the tab is shown refreshes it.
        if self.winfo_ismapped():
            self._refresh_summary()
        self._summary_refresh_after_id = self.after(1000, self._summary_tick)

    def _on_learning_destroy(self, event: tk.Event[Any]) -> None:
        if event.widget is self:
            after_id = getattr(self, "_summary_refresh_after_id", None)
            if after_id is not None:
                self.after_cancel(after_id)
            self._inbox_runner.close()
            execution = self.learning_controller.execution_controller
            close = getattr(execution, "close", None)
            if callable(close):
                close()

    def _safe_refresh_guide(self) -> None:
        try:
            self._refresh_guide()
        except Exception:  # noqa: BLE001
            # A presentation refresh must never stop the periodic summary timer.
            _log.exception("Learning guide refresh failed")

    def _refresh_summary(self) -> None:
        self._safe_refresh_guide()
        getter = getattr(self.learning_controller, "get_learning_run_summary", None)
        if not callable(getter):
            self._summary_var.set("Plan: n/a")
            return
        summary = getter() or {}
        total_variants = int(summary.get("total_variants", 0) or 0)
        planned_images = int(summary.get("total_planned_images", 0) or 0)
        completed_images = int(summary.get("total_completed_images", 0) or 0)
        status_counts = summary.get("status_counts", {}) or {}
        pending = int(status_counts.get("pending", 0) or 0)
        queued = int(status_counts.get("queued", 0) or 0)
        running = int(status_counts.get("running", 0) or 0)
        failed = int(status_counts.get("failed", 0) or 0)
        cap = summary.get("queue_cap")
        depth = summary.get("queue_depth")
        queue_ok = bool(summary.get("queue_ok", True))
        queue_text = "Queue: ok"
        if cap is not None and depth is not None:
            queue_text = f"Queue: {depth}/{cap}"
        if not queue_ok:
            queue_text = f"{queue_text} (blocked)"
        self._summary_var.set(
            "Plan: "
            f"{total_variants} variants | Images: {completed_images}/{planned_images} | "
            f"Pending: {pending} Queued: {queued} Running: {running} Failed: {failed} | "
            f"{queue_text}"
        )
        from src.learning.experiment_reconciliation import reconciliation_summary

        recovered = reconciliation_summary(self.learning_controller.learning_state.plan)
        experiment = self.learning_controller.learning_state.current_experiment
        persistence_error = (getattr(experiment, "metadata", {}) or {}).get(
            "resume_persistence_error"
        )
        if recovered:
            self._summary_var.set(f"{self._summary_var.get()} | {recovered}")
        if persistence_error:
            self._summary_var.set(
                f"{self._summary_var.get()} | Resume save failed: {persistence_error}; do not retry jobs"
            )
        self._refresh_outcome()
        conclusion = dict(summary.get("conclusion") or {})
        if getattr(self, "review_panel", None) is not None:
            self.review_panel.set_prompt_slot_conclusion(conclusion)
        if conclusion.get("values"):
            self._summary_var.set(
                f"{self._summary_var.get()} | {conclusion.get('message', '')} "
                f"Saved/Draft/Unrated: {conclusion.get('saved', 0)}/"
                f"{conclusion.get('draft', 0)}/{conclusion.get('unrated', 0)}"
            )

    # ------------------------------------------------------------------
    # LEARN-OUTCOME-870: derived outcome, Close and Reopen
    # ------------------------------------------------------------------

    def _confirm(self, title: str, message: str) -> bool:
        """The one confirmation seam for closing an experiment (tests replace it; never a live dialog)."""
        return bool(messagebox.askyesno(title, message, parent=self))

    def _notify(self, title: str, message: str) -> None:
        messagebox.showinfo(title, message, parent=self)

    def _stored_closure(self, experiment_id: str) -> dict[str, Any] | None:
        """The saved session's closure block, re-read only when the session file changed."""
        from src.learning.experiment_outcome import closure_of

        path = self.experiment_store.session_path_for(experiment_id)
        try:
            stamp = path.stat().st_mtime_ns
        except OSError:
            return None
        cached = self._closure_cache
        if cached is not None and cached[0] == experiment_id and cached[1] == stamp:
            return cached[2]
        closure = closure_of(self.experiment_store.load_session(experiment_id))
        self._closure_cache = (experiment_id, stamp, closure)
        return closure

    def _open_experiment_evidence(self) -> tuple[str, dict[str, Any], dict[str, Any]] | None:
        """(experiment id, session payload, saved rating details) of the open experiment, else None."""
        controller = self.learning_controller
        state = controller.learning_state
        experiment_id = str(getattr(state.current_experiment, "experiment_id", "") or "")
        payload = self._build_store_payload() if experiment_id and state.plan else None
        if not experiment_id or payload is None:
            return None
        ratings: dict[str, Any] = {}
        for variant in state.plan:
            for ref in variant.image_refs:
                detail = controller.get_rating_details_for_image(ref)
                if detail:
                    ratings[str(ref)] = detail
        return experiment_id, payload, ratings

    def _refresh_outcome(self) -> None:
        from src.learning.experiment_outcome import closure_blocker, derive_outcome

        evidence = self._open_experiment_evidence()
        if evidence is None:
            self._last_outcome = None
            self._outcome_var.set("")
            self.close_experiment_button.configure(state="disabled")
            self.reopen_experiment_button.configure(state="disabled")
            return
        experiment_id, payload, ratings = evidence
        closure = self._stored_closure(experiment_id)
        outcome = derive_outcome(payload, ratings, closure=closure)
        self._last_outcome = outcome
        text = f"Outcome: {outcome.text}"
        if outcome.next_test and outcome.code == "inconclusive":
            text += f" | Next test: {outcome.next_test}"
        self._outcome_var.set(text)
        can_close = closure is None and not closure_blocker(payload)
        self.close_experiment_button.configure(state="normal" if can_close else "disabled")
        self.reopen_experiment_button.configure(
            state="normal" if closure is not None else "disabled"
        )

    @staticmethod
    def _close_prompt(outcome: Any) -> str:
        if outcome.unrated and outcome.code in ("awaiting_ratings", "insufficient_evidence"):
            return (
                f"{outcome.unrated} generated image(s) are still unrated. Closing records this experiment as "
                "insufficient evidence, closed by operator. No image, rating or job is changed, and you can "
                "reopen it later. Close it?"
            )
        return (
            f"Close this experiment? Its outcome stays derived from your ratings ({outcome.label}); closing only "
            "records that you finished with it, and you can reopen it later."
        )

    def close_experiment_by_id(
        self, experiment_id: str, payload: dict[str, Any], ratings: dict[str, Any]
    ) -> bool:
        """Confirm, then record the operator's closure of one experiment; True when it was closed."""
        from src.learning.experiment_outcome import (
            ClosureRefused,
            close_experiment,
            closure_blocker,
            derive_outcome,
        )

        reason = closure_blocker(payload)
        if reason:
            self._notify("Close Experiment", reason)
            return False
        outcome = derive_outcome(payload, ratings, closure=None)
        if not self._confirm("Close Experiment", self._close_prompt(outcome)):
            return False
        try:
            close_experiment(self.experiment_store, experiment_id, payload, ratings)
        except ClosureRefused as exc:
            self._notify("Close Experiment", str(exc))
            return False
        self._closure_cache = None
        return True

    def reopen_experiment_by_id(self, experiment_id: str) -> bool:
        from src.learning.experiment_outcome import ClosureRefused, reopen_experiment

        try:
            reopen_experiment(self.experiment_store, experiment_id)
        except ClosureRefused as exc:
            self._notify("Reopen Experiment", str(exc))
            return False
        self._closure_cache = None
        return True

    def _on_close_current_experiment(self) -> None:
        evidence = self._open_experiment_evidence()
        if evidence is None:
            return
        experiment_id, payload, ratings = evidence
        if not self.experiment_store.session_path_for(experiment_id).exists():
            # The session is saved once its jobs are admitted; make sure the closure has a session to live in.
            self._persist_learning_session_state()
        self.close_experiment_by_id(experiment_id, payload, ratings)
        self._refresh_outcome()

    def _on_reopen_current_experiment(self) -> None:
        evidence = self._open_experiment_evidence()
        if evidence is None:
            return
        self.reopen_experiment_by_id(evidence[0])
        self._refresh_outcome()

    def _build_store_payload(self) -> dict[str, Any] | None:
        if self.learning_controller.learning_state.current_experiment is None:
            return None
        payload = self.learning_controller.learning_state.to_dict()
        payload["workflow_state"] = str(self._workflow_state_var.get() or "")
        payload["learning_enabled"] = bool(self._learning_enabled_var.get())
        payload["automation_mode"] = normalize_automation_mode(self._automation_mode_var.get())
        payload[USER_SET_KEY] = bool(self._automation_mode_user_set)
        return payload

    def get_learning_session_state(self) -> dict[str, Any] | None:
        """Return learning tab session payload for app-level persistence."""
        return {
            "enabled": bool(self._learning_enabled_var.get()),
            "automation_mode": normalize_automation_mode(self._automation_mode_var.get()),
            USER_SET_KEY: bool(self._automation_mode_user_set),
            "last_experiment_id": self._active_experiment_id,
            "session": self._build_store_payload(),
        }

    @staticmethod
    def _payload_has_admission(payload: dict[str, Any] | None) -> bool:
        from src.learning.experiment_lifecycle import has_successful_admission

        return has_successful_admission(payload)

    def _persist_learning_session_state(self) -> None:
        """Persist learning session state immediately for resume-after-restart flows."""
        payload = self._build_store_payload()
        if isinstance(payload, dict) and self._payload_has_admission(payload):
            experiment = self.learning_controller.learning_state.current_experiment
            display_name = str(getattr(experiment, "name", "") or "Learning Experiment")
            durable_id = str(getattr(experiment, "experiment_id", "") or "") or None
            handle = self.experiment_store.save_session(
                display_name=display_name,
                payload=payload,
                experiment_id=durable_id,
            )
            self._active_experiment_id = handle.experiment_id
        ui_store = get_ui_state_store()
        learning_state = self.get_learning_session_state()
        self._safe_refresh_guide()
        if not ui_store.update_state(
            {"learning": learning_state if isinstance(learning_state, dict) else {}}
        ):
            raise RuntimeError("Learning resume UI state could not be saved")

    def _restore_from_store_payload(
        self,
        payload: dict[str, Any] | None,
        *,
        experiment_id: str | None = None,
    ) -> bool:
        if not isinstance(payload, dict):
            return False
        try:
            enabled = bool(payload.get("learning_enabled", payload.get("enabled", True)))
            self._learning_enabled_var.set(enabled)
            self._on_learning_toggle()
        except Exception:
            pass
        try:
            mode, user_set = resolve_persisted_mode(payload)
            self._set_automation_mode(mode, user_set=user_set)
        except Exception:
            pass
        restored = bool(self.learning_controller.restore_resume_state(payload))
        if restored:
            self._active_experiment_id = experiment_id or self._active_experiment_id
            self._restore_experiment_panel()
            self._follow_recommended_step()
        return restored

    def _save_to_store(self, *, force_new: bool) -> bool:
        payload = self._build_store_payload()
        if not isinstance(payload, dict):
            return False
        if not self._payload_has_admission(payload):
            self._persist_learning_session_state()
            return True
        experiment = self.learning_controller.learning_state.current_experiment
        display_name = str(getattr(experiment, "name", "") or "Learning Experiment")
        # Durable experiment identity, not the active tab pointer, owns the
        # session directory.  The explicit Clone action creates a new ID first.
        durable_id = str(getattr(experiment, "experiment_id", "") or "") or None
        handle = self.experiment_store.save_session(
            display_name=display_name,
            payload=payload,
            experiment_id=durable_id,
        )
        self._active_experiment_id = handle.experiment_id
        self._persist_learning_session_state()
        return True

    def _on_save_experiment(self) -> None:
        if not self._save_to_store(force_new=False):
            messagebox.showinfo("Learning", "No experiment is available to save.")

    def _on_save_experiment_as(self) -> None:
        if not self._save_to_store(force_new=True):
            messagebox.showinfo("Learning", "No experiment is available to save.")

    def _on_new_experiment(self) -> None:
        self.learning_controller.new_experiment_draft()
        self._active_experiment_id = None
        panel = getattr(self, "experiment_panel", None)
        if panel is not None and hasattr(panel, "restore_state"):
            try:
                from src.gui.learning_state import LearningExperiment

                panel.restore_state(LearningExperiment())
            except Exception:
                pass
        self._goto_step(STEP_DESIGN)

    def _on_clone_experiment(self) -> None:
        clone = self.learning_controller.clone_current_experiment_as_new()
        if clone is None:
            messagebox.showinfo("Learning", "No experiment is available to clone.")
            return
        self._active_experiment_id = clone.experiment_id
        self._restore_experiment_panel()
        self._persist_learning_session_state()
        self._follow_recommended_step()

    def _on_test_next(self) -> None:
        """Open the Model Evidence window on this experiment's checkpoint, showing what to test next."""
        from src.gui.views.model_evidence_window import open_model_evidence
        from src.learning.model_policy_service import selected_model

        controller = self.learning_controller
        experiment = controller.learning_state.current_experiment
        baseline = controller.authoring_baseline() or getattr(experiment, "baseline_config", {})
        stage = getattr(experiment, "stage", "txt2img") or "txt2img"
        window = open_model_evidence(self)
        window.request_next_test(selected_model(baseline or {}, stage))

    LIBRARY_FILTERS = ("Open", "Closed", "All")

    def _on_open_experiment_library(self) -> None:
        window = tk.Toplevel(self)
        window.title("Learning Experiment Library")
        window.geometry("1180x480")
        window.minsize(820, 300)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(1, weight=1)
        self.library_window = window
        top = ttk.Frame(window, padding=(6, 6, 6, 0))
        top.grid(row=0, column=0, columnspan=2, sticky="ew")
        ttk.Label(top, text="Show:").pack(side="left")
        self.library_filter_var = tk.StringVar(value="Open")
        self.library_filter_box = ttk.Combobox(
            top,
            textvariable=self.library_filter_var,
            values=self.LIBRARY_FILTERS,
            state="readonly",
            width=8,
        )
        self.library_filter_box.pack(side="left", padx=(4, 0))
        columns = (
            "id",
            "variable",
            "stage",
            "status",
            "outcome",
            "variants",
            "images",
            "review",
            "updated",
            "history",
        )
        tree = ttk.Treeview(window, columns=columns, show="tree headings", selectmode="browse")
        self.library_tree = tree
        tree.heading("#0", text="Experiment")
        headings = {
            "id": "ID",
            "variable": "Variable",
            "stage": "Stage",
            "status": "Status",
            "outcome": "Outcome",
            "variants": "Variants",
            "images": "Images",
            "review": "Review",
            "updated": "Updated",
            "history": "Job History",
        }
        for column in columns:
            tree.heading(column, text=headings[column])
            tree.column(column, width=90, anchor="w")
        tree.column("#0", width=180)
        tree.column("outcome", width=230)
        tree.column("history", width=260)
        tree.grid(row=1, column=0, sticky="nsew", padx=6, pady=6)
        scrollbar = ttk.Scrollbar(window, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scrollbar.set)
        scrollbar.grid(row=1, column=1, sticky="ns", pady=6)
        actions = ttk.Frame(window, padding=6)
        actions.grid(row=2, column=0, columnspan=2, sticky="ew")

        def _populate(_event: Any = None) -> None:
            self._populate_library(tree)

        def _open_selected() -> None:
            selection = tree.selection()
            if not selection:
                return
            experiment_id = str(selection[0])
            if self._restore_from_store_payload(
                self.experiment_store.load_session(experiment_id), experiment_id=experiment_id
            ):
                window.destroy()

        def _close_selected() -> None:
            selection = tree.selection()
            if selection and self.close_library_experiment(str(selection[0])):
                _populate()

        def _reopen_selected() -> None:
            selection = tree.selection()
            if selection and self.reopen_experiment_by_id(str(selection[0])):
                _populate()

        ttk.Button(actions, text="Open / Review", command=_open_selected).pack(side="left")
        self.library_close_button = ttk.Button(
            actions, text="Close Experiment", command=_close_selected
        )
        self.library_close_button.pack(side="left", padx=(6, 0))
        self.library_reopen_button = ttk.Button(
            actions, text="Reopen Experiment", command=_reopen_selected
        )
        self.library_reopen_button.pack(side="left", padx=(4, 0))
        ttk.Button(
            actions,
            text="New Experiment",
            command=lambda: (self._on_new_experiment(), window.destroy()),
        ).pack(side="right")
        tree.bind("<Double-1>", lambda _event: _open_selected())
        self.library_filter_box.bind("<<ComboboxSelected>>", _populate)
        self._populate_library(tree)

    def _populate_library(self, tree: Any) -> None:
        """Fill the Library for the chosen Open / Closed / All filter; status and outcome fill in off the GUI thread."""
        from src.learning.experiment_lifecycle import classify_experiment_lifecycle
        from src.learning.experiment_outcome import closure_of
        from src.learning.library_status import has_open_jobs

        wanted = self.library_filter_var.get()
        for item in tree.get_children():
            tree.delete(item)
        to_check: list[tuple[str, dict[str, Any], int]] = []
        payloads: dict[str, dict[str, Any]] = {}
        for handle in self.experiment_store.list_handles():
            payload = self.experiment_store.load_session(handle.experiment_id)
            if not self._payload_has_admission(payload):
                continue
            payload = payload or {}
            closed = closure_of(payload) is not None
            if (wanted == "Open" and closed) or (wanted == "Closed" and not closed):
                continue
            experiment = dict(payload.get("current_experiment") or {})
            plan = list(payload.get("plan") or [])
            completed = sum(
                int(item.get("completed_images", 0) or 0) for item in plan if isinstance(item, dict)
            )
            total = sum(
                int(item.get("planned_images", 0) or 0) for item in plan if isinstance(item, dict)
            )
            ratings = self.learning_record_writer.get_ratings_for_experiment(handle.experiment_id)
            lifecycle = classify_experiment_lifecycle(payload, saved_rating_count=len(ratings))
            tree.insert(
                "",
                "end",
                iid=handle.experiment_id,
                text=handle.display_name,
                values=(
                    handle.experiment_id[-8:],
                    experiment.get("variable_under_test", ""),
                    experiment.get("stage", ""),
                    lifecycle,
                    "Checking...",
                    len(plan),
                    f"{completed}/{total}",
                    f"{len(ratings)}/{completed}",
                    handle.updated_at.replace("T", " ")[:19],
                    "Checking job history..." if has_open_jobs(payload) else "",
                ),
            )
            payloads[handle.experiment_id] = payload
            if has_open_jobs(payload):
                to_check.append((handle.experiment_id, payload, len(ratings)))
        self._refresh_library_status(tree, to_check)
        self._refresh_library_outcomes(tree, payloads)

    def close_library_experiment(self, experiment_id: str) -> bool:
        """Close one saved experiment from the Library: confirm, then record the closure block only."""
        payload = self.experiment_store.load_session(experiment_id) or {}
        ratings = self.learning_record_writer.get_rating_details_for_experiment(experiment_id)
        return self.close_experiment_by_id(experiment_id, payload, ratings)

    def _refresh_library_outcomes(self, tree: Any, payloads: dict[str, dict[str, Any]]) -> None:
        """Derive each listed experiment's outcome from one read of the rating log, off the GUI thread."""
        if not payloads:
            return
        import functools

        from src.gui.ui_dispatcher import tk_dispatcher_for
        from src.learning.library_status import library_outcomes
        from src.utils.thread_registry import get_thread_registry

        records_path = getattr(self.learning_record_writer, "records_path", None)
        dispatcher = tk_dispatcher_for(tree)

        def show(outcomes: dict[str, Any]) -> None:
            try:
                for experiment_id, outcome in outcomes.items():
                    if tree.winfo_exists() and tree.exists(experiment_id):
                        tree.set(experiment_id, "outcome", outcome.text)
            except tk.TclError:  # the Library closed while the outcomes were derived
                pass

        def work() -> None:
            try:
                outcomes = library_outcomes(payloads, records_path)
            except (OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError):
                _log.exception("Library outcome derivation failed")
                outcomes = {}
            dispatcher.invoke(functools.partial(show, outcomes))

        try:
            get_thread_registry().spawn(
                target=work,
                name="learning-library-outcome",
                purpose="derive Library experiment outcomes",
            )
        except RuntimeError:
            for experiment_id in payloads:
                if tree.exists(experiment_id):
                    tree.set(experiment_id, "outcome", "Outcome unavailable")

    def _refresh_library_status(
        self, tree: Any, to_check: list[tuple[str, dict[str, Any], int]]
    ) -> None:
        """Read saved queued/running jobs by exact ID off the GUI thread; never saves, tracks or replays."""
        if not to_check:
            return
        import functools

        from src.gui.ui_dispatcher import tk_dispatcher_for
        from src.learning.library_status import LibraryStatus, library_status
        from src.utils.thread_registry import get_thread_registry

        execution = getattr(self.learning_controller, "execution_controller", None)
        repository = getattr(execution, "repository", None)
        dispatcher = tk_dispatcher_for(tree)  # the root's single pump; never a second owner

        def show(experiment_id: str, status: LibraryStatus) -> None:
            try:
                if tree.winfo_exists() and tree.exists(experiment_id):
                    tree.set(experiment_id, "status", status.lifecycle)
                    tree.set(experiment_id, "history", status.note)
            except tk.TclError:  # the Library closed while the check ran
                pass

        def work() -> None:
            for experiment_id, payload, rating_count in to_check:
                try:
                    status = library_status(payload, repository, saved_rating_count=rating_count)
                except (OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError):
                    # one unreadable session never hides the others
                    _log.exception("Library status check failed for %s", experiment_id)
                    status = LibraryStatus(
                        "Requires Attention", "Job history could not be read; open it to reconcile."
                    )
                dispatcher.invoke(functools.partial(show, experiment_id, status))

        try:
            get_thread_registry().spawn(
                target=work,
                name="learning-library-status",
                purpose="read Library job history by exact ID",
            )
        except RuntimeError:
            for experiment_id, _payload, _count in to_check:
                show(
                    experiment_id,
                    LibraryStatus(
                        tree.set(experiment_id, "status"), "Job history check unavailable."
                    ),
                )

    def _on_load_experiment(self) -> None:
        session_path = filedialog.askopenfilename(
            parent=self,
            title="Load Learning Experiment",
            initialdir=str(self.experiment_store.root),
            filetypes=[("Learning Session", "session.json"), ("JSON Files", "*.json")],
        )
        if not session_path:
            return
        resolved = Path(session_path)
        experiment_id = resolved.parent.name
        payload = self.experiment_store.load_session(experiment_id)
        if not self._restore_from_store_payload(payload, experiment_id=experiment_id):
            messagebox.showerror("Learning", "Unable to load the selected experiment.")

    def _restore_experiment_panel(self) -> None:
        experiment = getattr(self.learning_controller.learning_state, "current_experiment", None)
        panel = getattr(self, "experiment_panel", None)
        if not experiment or panel is None:
            return

        # Prefer delegating state restoration to the experiment panel itself,
        # falling back to the legacy attribute-based logic if needed.
        restore = getattr(panel, "restore_state", None)
        if callable(restore):
            try:
                restore(experiment)
            except Exception:
                # Swallow exceptions to match the previous best-effort behavior.
                pass
            return
        try:
            if hasattr(panel, "name_var"):
                panel.name_var.set(str(getattr(experiment, "name", "") or ""))
            if hasattr(panel, "desc_var"):
                panel.desc_var.set(str(getattr(experiment, "description", "") or ""))
            if hasattr(panel, "stage_var"):
                panel.stage_var.set(str(getattr(experiment, "stage", "txt2img") or "txt2img"))
            if hasattr(panel, "variable_var"):
                panel.variable_var.set(str(getattr(experiment, "variable_under_test", "") or ""))
            if hasattr(panel, "images_var"):
                panel.images_var.set(int(getattr(experiment, "images_per_value", 1) or 1))
            if hasattr(panel, "prompt_source_var"):
                prompt_text = str(getattr(experiment, "prompt_text", "") or "")
                panel.prompt_source_var.set("custom" if prompt_text else "workspace")
                if hasattr(panel, "custom_prompt_text"):
                    panel.custom_prompt_text.config(state=tk.NORMAL)
                    panel.custom_prompt_text.delete("1.0", tk.END)
                    panel.custom_prompt_text.insert("1.0", prompt_text)
                    if hasattr(panel, "_on_prompt_source_changed"):
                        panel._on_prompt_source_changed()
        except Exception:
            pass

    def restore_learning_session_state(self, payload: dict[str, Any] | None) -> bool:
        """Restore persisted learning tab session payload."""
        if not isinstance(payload, dict):
            return False
        experiment_id = str(payload.get("last_experiment_id") or "").strip() or None
        if isinstance(payload.get("session"), dict):
            restored = self._restore_from_store_payload(payload.get("session"))
            return restored
        if experiment_id:
            stored = self.experiment_store.load_session(experiment_id)
            if self._restore_from_store_payload(stored, experiment_id=experiment_id):
                return True
        try:
            enabled = bool(payload.get("enabled", True))
            self._learning_enabled_var.set(enabled)
            self._on_learning_toggle()
            mode, user_set = resolve_persisted_mode(payload)
            self._set_automation_mode(mode, user_set=user_set)
        except Exception:
            pass
        return False

    # ------------------------------------------------------------------
    # N6: Simple / Advanced workspace (presentation only; nothing is removed)
    # ------------------------------------------------------------------

    def set_workspace_mode(self, mode: str) -> None:
        """Simple hides the Discovered Outputs view and the zero-use study types; Advanced shows them as before."""

        discovered = getattr(self, "_discovered_tab_frame", None)
        if discovered is not None:
            shown = shows_discovered_outputs(mode)
            notebook = cast(Any, self._mode_notebook)
            if not shown and str(notebook.select()) == str(discovered):
                notebook.select(self.body_frame)
            notebook.tab(discovered, state="normal" if shown else "hidden")
        panel = getattr(self, "experiment_panel", None)
        hide = getattr(panel, "set_hidden_studies", None)
        if callable(hide):
            hide(hidden_study_slugs(mode))

    # ------------------------------------------------------------------
    # PR-GUI-LEARN-041: Discovered-review event handlers
    # ------------------------------------------------------------------

    def _on_notebook_tab_changed(self, _event: Any = None) -> None:
        """Refresh the discovered inbox whenever its tab is activated."""
        try:
            selected = self._mode_notebook.index(self._mode_notebook.select())
            if selected == 1:
                self._refresh_discovered_inbox()
            elif selected == 2:
                self._refresh_staged_curation_inbox()
        except Exception:
            pass

    def _refresh_discovered_inbox(self) -> None:
        self._load_inbox_off_thread(
            "discovered",
            self.learning_controller.refresh_discovered_inbox,
            self.discovered_inbox_panel.load_handles,
        )

    def _load_inbox_off_thread(self, key: str, read: Any, show: Any) -> None:
        """Read an inbox's group files on a worker and show the newest result on the UI thread.

        Each group's ``items.json`` is parsed and every item's file is checked, which froze this tab for seconds.
        """

        self._inbox_runner.submit(
            f"learning-inbox:{key}",
            read,
            on_result=show,
            on_error=lambda exc: _log.warning("Could not read the %s inbox: %s", key, exc),
            name="LearningInboxRefresh",
            purpose="Read discovered-review groups off the UI thread",
        )

    def _on_discovered_open_group(self, group_id: str) -> None:
        experiment = self.learning_controller.load_discovered_group(group_id)
        if experiment is None:
            return
        self.discovered_review_table.load_items(
            experiment.items,
            varying_fields=list(experiment.varying_fields or []),
            group_display_name=experiment.display_name or group_id,
        )

    def _on_discovered_close_group(self, group_id: str) -> None:
        self.learning_controller.close_discovered_group(group_id)
        self._refresh_discovered_inbox()

    def _on_discovered_ignore_group(self, group_id: str) -> None:
        self.learning_controller.ignore_discovered_group(group_id)
        self._refresh_discovered_inbox()

    def _resolve_discovered_output_root(self) -> str:
        config_manager = getattr(self.pipeline_controller, "_config_manager", None)
        configured_root = None

        getter = getattr(config_manager, "get_setting", None)
        if callable(getter):
            try:
                configured_root = getter("output_dir", None)
            except Exception:
                configured_root = None

        if not configured_root:
            try:
                configured_root = ConfigManager().get_setting("output_dir", "output")
            except Exception:
                configured_root = "output"

        return str(get_output_root(configured_root or "output", create=False))

    def _get_effective_discovered_scan_root(self) -> str:
        return str(self._custom_discovered_scan_root or self._resolve_discovered_output_root())

    def _set_discovered_scan_root(self, scan_root: str | None) -> None:
        self._custom_discovered_scan_root = str(scan_root) if scan_root else None
        effective_root = self._get_effective_discovered_scan_root()
        if hasattr(self, "discovered_inbox_panel"):
            self.discovered_inbox_panel.set_scan_root(effective_root)
        if hasattr(self, "staged_inbox_panel"):
            self.staged_inbox_panel.set_scan_root(effective_root)

    def _on_pick_discovered_scan_root(self) -> None:
        selected = filedialog.askdirectory(
            title="Choose Learning Scan Folder",
            initialdir=self._get_effective_discovered_scan_root(),
            mustexist=True,
        )
        if not selected:
            return
        self._set_discovered_scan_root(selected)

    def _on_reset_discovered_scan_root(self) -> None:
        self._set_discovered_scan_root(None)

    def _on_discovered_rescan(self) -> None:
        self.discovered_inbox_panel.set_scanning(True)
        self.learning_controller.trigger_background_scan(
            output_root=self._get_effective_discovered_scan_root(),
            on_complete=self._on_discovered_scan_complete,
        )

    def _on_discovered_prune_missing(self) -> None:
        preview = self.learning_controller.preview_missing_discovered_cleanup()
        message = (
            f"Scanner missing: {preview['scanner_missing_items']}\n"
            f"Legacy missing: {preview['legacy_missing_items']}\n"
            f"Zero-available groups: {preview['zero_available_groups']}\n"
            f"Affected scan-index entries: {preview['affected_scan_index_entries']}\n\n"
            "Clean scanner-owned missing references? Images and manifests are never deleted."
        )
        if not messagebox.askyesno("Clean Missing References", message):
            return
        include_legacy = False
        if preview["legacy_missing_items"]:
            include_legacy = messagebox.askyesno(
                "Include Legacy References?",
                "Also remove missing references from legacy-unknown groups? "
                "Controlled and imported groups remain protected.",
            )
        counts = self.learning_controller.clean_missing_discovered_outputs(
            include_legacy=include_legacy
        )
        self.discovered_inbox_panel._scan_status_label.configure(
            text=f"Pruned {counts['missing_items']} missing item(s); removed {counts['groups_removed']} empty scanner group(s)."
        )
        self._refresh_discovered_inbox()

    def _on_discovered_reopen_group(self, group_id: str) -> None:
        self.learning_controller.reopen_discovered_group(group_id)
        self._refresh_discovered_inbox()

    def _on_discovered_rebuild_scanned(self) -> None:
        if not messagebox.askyesno(
            "Rebuild Scanned Inbox",
            "Reset scanner-owned review groups and scanner index, then rescan this folder? Images, manifests, and imported groups are preserved.",
        ):
            return
        counts = self.learning_controller.reset_scanned_discovered_outputs()
        self.discovered_inbox_panel._scan_status_label.configure(
            text=f"Removed {counts['groups_removed']} scanner group(s); rescanning..."
        )
        self._on_discovered_rescan()

    def _on_discovered_scan_complete(self, result: Any) -> None:
        self.discovered_inbox_panel.set_scanning(False)
        self.discovered_inbox_panel.set_scan_result(result)
        self._refresh_discovered_inbox()

    def _on_discovered_rate_item(self, item_id: str, rating: int) -> None:
        group_id = self.learning_controller.learning_state.selected_discovered_group_id
        if not group_id:
            return
        self.learning_controller.save_discovered_item_rating(group_id, item_id, rating)
        self.discovered_review_table.refresh_item_rating(item_id, rating)

    # ------------------------------------------------------------------
    # PR-LEARN-259B: Staged-curation event handlers
    # ------------------------------------------------------------------

    def _refresh_staged_curation_inbox(self) -> None:
        self._load_inbox_off_thread(
            "staged",
            self.learning_controller.list_staged_curation_handles,
            self.staged_inbox_panel.load_handles,
        )

    def _on_staged_open_group(self, group_id: str) -> None:
        payload = self.learning_controller.load_staged_curation_group(group_id)
        if not isinstance(payload, dict):
            return
        experiment = payload.get("experiment")
        candidates = list(payload.get("candidates") or [])
        latest_events = dict(payload.get("latest_events") or {})
        self._staged_current_group_id = group_id
        self._staged_latest_events = latest_events
        self._staged_items_by_id = {
            str(item.item_id): item for item in list(getattr(experiment, "items", []) or [])
        }
        self._staged_candidates_by_id = {}
        self._staged_group_var.set(
            f"{getattr(experiment, 'display_name', group_id)} | "
            f"{len(self._staged_items_by_id)} candidate(s) | "
            f"varying: {', '.join(list(getattr(experiment, 'varying_fields', []) or [])) or 'n/a'}"
        )
        summary = self.learning_controller.get_staged_curation_workflow_summary(group_id) or {}
        decision_counts = dict(summary.get("decision_counts") or {})
        stage_counts = dict(summary.get("stage_counts") or {})
        summary_bits = [
            f"stages={', '.join(f'{k}:{v}' for k, v in sorted(stage_counts.items())) or 'n/a'}",
            f"decisions={', '.join(f'{k}:{v}' for k, v in sorted(decision_counts.items())) or 'n/a'}",
            f"rated={int(summary.get('rated_count', 0) or 0)}/{int(summary.get('candidate_count', 0) or 0)}",
        ]
        self._staged_workflow_summary_var.set("Workflow summary: " + " | ".join(summary_bits))
        self._staged_job_status_var.set("No derived jobs submitted yet")
        self._render_staged_candidates(candidates, latest_events)
        self._clear_staged_reason_tags()
        self._staged_notes_text.delete("1.0", tk.END)

    def _render_staged_candidates(
        self, candidates: list[Any], latest_events: dict[str, Any]
    ) -> None:
        self._staged_candidate_tree.delete(*self._staged_candidate_tree.get_children())
        self._staged_candidates_by_id = {}
        for candidate in candidates:
            item = self._staged_items_by_id.get(str(getattr(candidate, "candidate_id", "") or ""))
            if item is None:
                continue
            latest = latest_events.get(candidate.candidate_id)
            decision = str(getattr(latest, "decision", "") or "unreviewed").replace("_", " ")
            rating = "unrated"
            if int(getattr(item, "rating", 0) or 0) > 0:
                rating = f"{int(getattr(item, 'rating', 0))}/5"
            values = (
                decision,
                rating,
                str(getattr(item, "stage", "") or ""),
                _truncate(str(getattr(item, "model", "") or ""), 24),
                int(getattr(item, "steps", 0) or 0),
                f"{float(getattr(item, 'cfg_scale', 0.0) or 0.0):.1f}",
                _truncate(Path(str(getattr(item, "artifact_path", "") or "")).name, 32),
            )
            self._staged_candidates_by_id[candidate.candidate_id] = {
                "candidate": candidate,
                "item": item,
            }
            self._staged_candidate_tree.insert("", "end", iid=candidate.candidate_id, values=values)
        children = self._staged_candidate_tree.get_children()
        if children:
            selected_item_id = (
                self.learning_controller.learning_state.selected_staged_curation_item_id
            )
            first = selected_item_id if selected_item_id in children else children[0]
            self._staged_candidate_tree.selection_set(first)
            self._staged_candidate_tree.focus(first)
            self._update_staged_preview(first)
        else:
            self._update_staged_preview(None)

    def _staged_viewer_position(self) -> tuple[int, int]:
        children = self._staged_candidate_tree.get_children()
        selected = self._staged_candidate_tree.selection()
        current = selected[0] if selected else None
        return (children.index(current) if current in children else -1), len(children)

    def _staged_viewer_select(self, index: int) -> None:
        candidate_id = self._staged_candidate_tree.get_children()[index]
        self._staged_candidate_tree.selection_set(candidate_id)  # its select event shows it
        self._staged_candidate_tree.focus(candidate_id)
        self._staged_candidate_tree.see(candidate_id)

    def _build_staged_viewer_rating(self, strip: ViewerStrip) -> None:
        for button in self._staged_decision_buttons:
            strip.mirror(button)
        strip.status(
            lambda: self._staged_last_decision_var.get()
            if self._staged_candidate_tree.selection()
            else ""
        )

    def _on_staged_candidate_selected(self, _event: Any = None) -> None:
        selection = self._staged_candidate_tree.selection()
        candidate_id = selection[0] if selection else None
        self._update_staged_preview(candidate_id)

    def _update_staged_preview(self, candidate_id: str | None) -> None:
        if not candidate_id:
            self.learning_controller.learning_state.selected_staged_curation_item_id = None
            self._staged_preview_meta_var.set(
                "Select a candidate to preview and record a staged-curation decision"
            )
            self._staged_replay_summary_var.set("Replay chain: n/a")
            self._staged_plan_preview_var.set("Derived plan preview: n/a")
            self._staged_effective_settings_var.set("Effective settings: select a candidate")
            self._staged_prior_review_var.set("Prior Review: none")
            self._staged_last_decision_var.set("Latest decision: none")
            self._staged_preview_thumbnail.clear()
            self._set_readonly_text(self._staged_source_prompt_text, "")
            self._set_readonly_text(self._staged_source_negative_prompt_text, "")
            self._clear_staged_reason_tags()
            self._staged_notes_text.delete("1.0", tk.END)
            self._staged_syncing_face_tier = True
            self._staged_face_tier_var.set("medium")
            self._staged_syncing_face_tier = False
            self._update_staged_action_affordances(None)
            return
        row = self._staged_candidates_by_id.get(candidate_id) or {}
        item = row.get("item")
        if item is None:
            return
        self.learning_controller.learning_state.selected_staged_curation_item_id = candidate_id
        self.learning_controller.learning_state.selected_staged_curation_group_id = (
            self._staged_current_group_id
        )
        latest = self._staged_latest_events.get(candidate_id)
        replay_summary = None
        source_context = None
        if self._staged_current_group_id:
            replay_summary = self.learning_controller.get_staged_curation_candidate_replay_summary(
                self._staged_current_group_id,
                candidate_id,
            )
            source_context = self.learning_controller.get_staged_curation_candidate_source_context(
                self._staged_current_group_id,
                candidate_id,
                recommendation_patch=self._staged_applied_suggestion,
            )
        dimensions = ""
        if int(getattr(item, "width", 0) or 0) and int(getattr(item, "height", 0) or 0):
            dimensions = f"{item.width} x {item.height}"
        self._staged_preview_meta_var.set(
            " | ".join(
                [
                    part
                    for part in (
                        str(getattr(item, "stage", "") or ""),
                        str(getattr(item, "model", "") or ""),
                        dimensions,
                        f"sampler={getattr(item, 'sampler', '')}"
                        if getattr(item, "sampler", "")
                        else "",
                    )
                    if part
                ]
            )
            or "Candidate selected"
        )
        self._staged_preview_thumbnail.set_image_reference(
            str(getattr(item, "artifact_path", "") or ""), subject=item
        )
        self._clear_staged_reason_tags()
        self._staged_notes_text.delete("1.0", tk.END)
        prior_review_summary = self.learning_controller.get_prior_review_summary(
            str(getattr(item, "artifact_path", "") or "")
        )
        source_prompt = ""
        source_negative_prompt = ""
        if isinstance(source_context, dict):
            source_prompt = str(source_context.get("source_prompt") or "")
            source_negative_prompt = str(source_context.get("source_negative_prompt") or "")
            effective_settings_summary = str(
                source_context.get("effective_settings_summary") or ""
            ).strip()
            target_stage = str(source_context.get("target_stage") or "").replace("_", " ")
            path_label = str(source_context.get("path_label") or "Queue Now")
            if target_stage:
                self._staged_plan_preview_var.set(
                    f"Target stage: {target_stage} | Path: {path_label}"
                )
            else:
                self._staged_plan_preview_var.set(
                    f"Target stage: not queued yet | Path: {path_label}"
                )
        else:
            effective_settings_summary = ""
            self._staged_plan_preview_var.set("Derived plan preview: n/a")
        self._staged_effective_settings_var.set(
            effective_settings_summary or "Effective settings: not available for this candidate yet"
        )
        resolver = self._visibility_resolver()
        visibility_subject = {
            "positive_prompt": source_prompt,
            "negative_prompt": source_negative_prompt,
            "name": str(getattr(item, "artifact_path", "") or ""),
        }
        self._set_readonly_text(
            self._staged_source_prompt_text,
            resolver.redact_text(source_prompt, item=visibility_subject),
        )
        self._set_readonly_text(
            self._staged_source_negative_prompt_text,
            resolver.redact_text(source_negative_prompt, item=visibility_subject),
        )
        self._staged_prior_review_var.set(self._format_prior_review_summary(prior_review_summary))
        if isinstance(replay_summary, dict):
            replay_bits = [
                f"root={replay_summary.get('root_candidate_id') or candidate_id}",
                f"parent={replay_summary.get('parent_candidate_id') or 'none'}",
                f"decision={replay_summary.get('decision') or 'unreviewed'}",
            ]
            source_stage = ""
            source_model = ""
            if isinstance(source_context, dict):
                source_stage = str(source_context.get("source_stage") or "")
                source_model = str(source_context.get("source_model") or "")
            source_summary = " / ".join([part for part in (source_stage, source_model) if part])
            if source_summary:
                replay_bits.append(f"source={source_summary}")
            prompt_summary = (
                _truncate(" ".join(source_prompt.split()), 56) if source_prompt.strip() else ""
            )
            if prompt_summary:
                replay_bits.append(f"prompt={prompt_summary}")
            face_tier = str(replay_summary.get("face_triage_tier") or "").strip()
            if face_tier:
                replay_bits.append(f"face_tier={face_tier}")
            latest_stage = str(replay_summary.get("latest_derived_stage") or "").strip()
            latest_path = str(replay_summary.get("latest_derived_path") or "").strip()
            if latest_stage:
                replay_bits.append(f"latest={latest_stage}")
            if latest_path:
                replay_bits.append(f"derived={Path(latest_path).name}")
            self._staged_replay_summary_var.set("Replay chain: " + " | ".join(replay_bits))
        else:
            self._staged_replay_summary_var.set("Replay chain: n/a")
        tier_value = str(getattr(item, "extra_fields", {}).get("face_triage_tier") or "medium")
        self._staged_syncing_face_tier = True
        self._staged_face_tier_var.set(tier_value)
        self._staged_syncing_face_tier = False
        if latest is not None:
            self._staged_last_decision_var.set(
                f"Latest decision: {str(getattr(latest, 'decision', 'unreviewed')).replace('_', ' ')}"
            )
            for tag in list(getattr(latest, "reason_tags", []) or []):
                var = self._staged_reason_tag_vars.get(str(tag))
                if var is not None:
                    var.set(True)
            notes = str(getattr(latest, "notes", "") or "")
            if notes:
                self._staged_notes_text.insert("1.0", notes)
        else:
            self._staged_last_decision_var.set("Latest decision: unreviewed")
        self._update_staged_action_affordances(candidate_id)
        self._persist_learning_session_state()

    def _clear_staged_reason_tags(self) -> None:
        for var in self._staged_reason_tag_vars.values():
            var.set(False)

    def _collect_staged_reason_tags(self) -> list[str]:
        return [tag for tag, var in self._staged_reason_tag_vars.items() if bool(var.get())]

    def _open_staged_metadata_inspector(self) -> None:
        selection = self._staged_candidate_tree.selection()
        candidate_id = selection[0] if selection else None
        if not candidate_id:
            messagebox.showinfo("Metadata Inspector", "Select a candidate first.")
            return
        row = self._staged_candidates_by_id.get(candidate_id) or {}
        item = row.get("item")
        image_path = (
            str(getattr(item, "artifact_path", "") or "").strip() if item is not None else ""
        )
        if not image_path:
            messagebox.showinfo(
                "Metadata Inspector", "Selected candidate does not have an artifact path."
            )
            return

        def _refresh() -> dict[str, Any] | None:
            return self.learning_controller.inspect_artifact_metadata(image_path)

        try:
            payload = self.learning_controller.inspect_artifact_metadata(image_path)
        except Exception as exc:
            messagebox.showerror("Metadata Inspector", str(exc))
            return
        ArtifactMetadataInspectorDialog(self, inspection_payload=payload, on_refresh=_refresh)

    @staticmethod
    def _format_prior_review_summary(summary: Any) -> str:
        if not isinstance(summary, dict):
            return "Prior Review: none"
        source_label_map = {
            "internal_learning_record": "internal learning record",
            "embedded_review_metadata": "embedded artifact metadata",
            "sidecar_review_metadata": "sidecar artifact metadata",
        }
        source_type = str(summary.get("source_type") or "")
        rating = summary.get("user_rating")
        quality = str(summary.get("quality_label") or "")
        timestamp = str(summary.get("review_timestamp") or "")
        notes = str(summary.get("user_notes") or "").strip()
        prompt_changed = bool(
            str(summary.get("prompt_delta") or "").strip()
            or str(summary.get("negative_prompt_delta") or "").strip()
        )
        bits = [
            f"Source: {source_label_map.get(source_type, source_type.replace('_', ' ') or 'portable metadata')}",
        ]
        if rating is not None:
            rating_text = f"Rating: {rating}"
            if quality:
                rating_text += f" ({quality})"
            bits.append(rating_text)
        elif quality:
            bits.append(f"Quality: {quality}")
        if timestamp:
            bits.append(f"Reviewed on: {timestamp}")
        if notes:
            notes_excerpt = notes if len(notes) <= 80 else f"{notes[:77]}..."
            bits.append(f"Notes: {notes_excerpt}")
        bits.append(f"Prompt changed: {'yes' if prompt_changed else 'no'}")
        return " | ".join(bits)

    @staticmethod
    def _target_stage_for_decision(decision: str) -> str | None:
        mapping = {
            "advanced_to_refine": "refine",
            "advanced_to_face_triage": "face_triage",
            "advanced_to_upscale": "upscale",
        }
        return mapping.get(str(decision or "").strip().lower())

    def _count_marked_candidates_for_stage(self, target_stage: str) -> int:
        count = 0
        for event in self._staged_latest_events.values():
            event_target = self._target_stage_for_decision(
                str(getattr(event, "decision", "") or "")
            )
            if event_target == target_stage:
                count += 1
        return count

    def _update_staged_action_affordances(self, candidate_id: str | None) -> None:
        selected_target = None
        if candidate_id:
            latest = self._staged_latest_events.get(candidate_id)
            selected_target = self._target_stage_for_decision(
                str(getattr(latest, "decision", "") or "")
            )

        for target_stage, button in self._staged_queue_buttons.items():
            marked_count = self._count_marked_candidates_for_stage(target_stage)
            button.configure(state=("normal" if marked_count > 0 else "disabled"))

        for target_stage, button in self._staged_review_buttons.items():
            button.configure(state=("normal" if selected_target == target_stage else "disabled"))

        refine_count = self._count_marked_candidates_for_stage("refine")
        face_count = self._count_marked_candidates_for_stage("face_triage")
        upscale_count = self._count_marked_candidates_for_stage("upscale")
        self._staged_queue_guidance_var.set(
            get_staged_queue_runtime_guidance(refine_count, face_count, upscale_count)
        )

        if not candidate_id:
            self._staged_review_guidance_var.set(get_staged_review_runtime_guidance(None, None))
            return

        if selected_target is None:
            self._staged_review_guidance_var.set(get_staged_review_runtime_guidance(None))
            return

        marked_count = self._count_marked_candidates_for_stage(selected_target)
        self._staged_review_guidance_var.set(
            get_staged_review_runtime_guidance(selected_target, marked_count)
        )

    def _apply_staged_decision(self, decision: str) -> None:
        selection = self._staged_candidate_tree.selection()
        candidate_id = selection[0] if selection else None
        if not self._staged_current_group_id or not candidate_id:
            return
        notes = self._staged_notes_text.get("1.0", tk.END).strip()
        event = self.learning_controller.record_staged_curation_selection(
            self._staged_current_group_id,
            candidate_id,
            decision,
            reason_tags=self._collect_staged_reason_tags(),
            notes=notes,
        )
        if event is None:
            return
        self._staged_latest_events[candidate_id] = event
        latest_label = str(event.decision or "unreviewed").replace("_", " ")
        try:
            self._staged_candidate_tree.set(candidate_id, "decision", latest_label)
        except Exception:
            pass
        self._staged_last_decision_var.set(f"Latest decision: {latest_label}")
        self._refresh_staged_curation_inbox()
        self._update_staged_preview(candidate_id)
        self._persist_learning_session_state()

    def _on_staged_face_triage_tier_changed(self, _event: Any = None) -> None:
        if self._staged_syncing_face_tier:
            return
        selection = self._staged_candidate_tree.selection()
        candidate_id = selection[0] if selection else None
        if not self._staged_current_group_id or not candidate_id:
            return
        tier = str(self._staged_face_tier_var.get() or "medium")
        if not self.learning_controller.set_staged_curation_face_triage_tier(
            self._staged_current_group_id,
            candidate_id,
            tier,
        ):
            return
        row = self._staged_candidates_by_id.get(candidate_id) or {}
        item = row.get("item")
        if item is not None:
            extra_fields = dict(getattr(item, "extra_fields", {}) or {})
            extra_fields["face_triage_tier"] = tier
            item.extra_fields = extra_fields
        self._update_staged_preview(candidate_id)
        self._staged_job_status_var.set(f"Face triage tier set to {tier} for {candidate_id}")
        self._persist_learning_session_state()

    def _set_readonly_text(self, widget: tk.Text, value: str) -> None:
        widget.configure(state="normal")
        widget.delete("1.0", tk.END)
        widget.insert("1.0", value.strip() or "(not available)")
        widget.configure(state="disabled")

    def _visibility_resolver(self) -> ContentVisibilityResolver:
        return ContentVisibilityResolver(self._content_visibility_mode)

    def on_content_visibility_mode_changed(self, mode: str | None = None) -> None:
        self._content_visibility_mode = str(
            mode
            or getattr(getattr(self, "app_state", None), "content_visibility_mode", "nsfw")
            or "nsfw"
        )
        self._pending_visibility_refresh = False
        self._visibility_banner.configure(text="")
        grid_view = getattr(self, "grid_view", None)
        if grid_view is not None:
            grid_view.set_visibility_mode(self._content_visibility_mode)
        review_panel = getattr(self, "review_panel", None)
        if review_panel is not None:
            callback = getattr(review_panel, "on_content_visibility_mode_changed", None)
            if callable(callback):
                try:
                    callback(self._content_visibility_mode)
                except Exception:
                    pass
        self._refresh_discovered_inbox()
        self._refresh_staged_curation_inbox()
        self._update_staged_preview(
            self.learning_state.selected_staged_curation_item_id
            if getattr(self.learning_state, "selected_staged_curation_item_id", None)
            else None
        )

    def _on_grid_presence_changed(self, present: bool) -> None:
        self._grid_present = bool(present)
        self._refresh_guide(force=True)

    def _on_content_visibility_mode_changed(self) -> None:
        if not bool(self.winfo_ismapped()):
            self._pending_visibility_refresh = True
            self._content_visibility_mode = str(
                getattr(getattr(self, "app_state", None), "content_visibility_mode", "nsfw")
                or "nsfw"
            )
            return
        self.on_content_visibility_mode_changed()

    def _on_map(self, _event: Any = None) -> None:
        if not self._pending_visibility_refresh:
            return
        self.after_idle(
            lambda: self.on_content_visibility_mode_changed(self._content_visibility_mode)
        )

    def _submit_staged_jobs(self, target_stage: str) -> None:
        if not self._staged_current_group_id:
            messagebox.showinfo("Staged Curation", "Open a staged-curation group first.")
            return
        try:
            submitted = self.learning_controller.submit_staged_curation_advancement(
                self._staged_current_group_id,
                target_stage,
                candidate_ids=(
                    [str(self._staged_applied_suggestion.get("candidate_id"))]
                    if self._staged_applied_suggestion
                    and self._staged_applied_suggestion.get("requested_target_stage")
                    == target_stage
                    and self._staged_applied_suggestion.get("candidate_id")
                    else None
                ),
                recommendation_patch=(
                    self._staged_applied_suggestion
                    if self._staged_applied_suggestion
                    and self._staged_applied_suggestion.get("requested_target_stage")
                    == target_stage
                    else None
                ),
            )
        except Exception as exc:
            self._staged_job_status_var.set(f"Failed to submit {target_stage} jobs: {exc}")
            messagebox.showerror("Staged Curation", f"Failed to submit {target_stage} jobs:\n{exc}")
            return
        if submitted <= 0:
            label = target_stage.replace("_", " ")
            self._staged_job_status_var.set(
                f"No staged-curation candidates are marked for {label}."
            )
            messagebox.showinfo(
                "Staged Curation",
                f"No candidates are currently marked for {label}.",
            )
            return
        label = target_stage.replace("_", " ")
        self._staged_job_status_var.set(f"Submitted {submitted} {label} job(s) to the queue.")
        self._staged_applied_suggestion = None
        self._persist_learning_session_state()

    def _selected_staged_suggestion_target(self) -> tuple[str, str] | None:
        selection = self._staged_candidate_tree.selection()
        candidate_id = str(selection[0]) if selection else ""
        latest = self._staged_latest_events.get(candidate_id)
        target = self._target_stage_for_decision(str(getattr(latest, "decision", "") or ""))
        return (candidate_id, target) if candidate_id and target else None

    def _preview_staged_suggestions(self) -> None:
        selected = self._selected_staged_suggestion_target()
        if not self._staged_current_group_id or not selected:
            messagebox.showinfo(
                "Learning Suggestions",
                "Select a staged candidate and mark its intended next stage first.",
            )
            return
        candidate_id, target = selected
        preview = self.learning_controller.preview_staged_curation_suggestions(
            self._staged_current_group_id, candidate_id, target
        )
        preview["candidate_id"] = candidate_id
        preview["requested_target_stage"] = target
        self._staged_suggestion_preview = preview
        changes = list(preview.get("changes") or [])
        if not changes:
            self._staged_suggestion_var.set("No applicable learned changes for this candidate.")
            return
        descriptions = [
            f"{change['setting']}: {change.get('current')} -> {change.get('suggested')}"
            for change in changes
        ]
        self._staged_suggestion_var.set(" | ".join(descriptions))

    def _apply_staged_suggestions(self) -> None:
        preview = dict(self._staged_suggestion_preview or {})
        if not preview.get("changes"):
            messagebox.showinfo("Learning Suggestions", "Preview applicable changes first.")
            return
        if not messagebox.askyesno(
            "Apply to Derived Job",
            "Apply these suggestions only to the next derived-job plan? "
            "Pipeline cards, PromptPacks, source artifacts, and original jobs are unchanged.",
        ):
            return
        self._staged_applied_suggestion = preview
        self._staged_suggestion_var.set(
            f"Confirmed for next {preview.get('requested_target_stage')} derived job: "
            + self._staged_suggestion_var.get()
        )
        self._update_staged_preview(str(preview.get("candidate_id") or "") or None)

    def _open_staged_in_review(self, target_stage: str) -> None:
        if not self._staged_current_group_id:
            messagebox.showinfo("Staged Curation", "Open a staged-curation group first.")
            return

        selection = self._staged_candidate_tree.selection()
        candidate_id = selection[0] if selection else None
        if not candidate_id:
            messagebox.showinfo("Staged Curation", "Select a candidate first.")
            return

        latest = self._staged_latest_events.get(candidate_id)
        selected_target = self._target_stage_for_decision(
            str(getattr(latest, "decision", "") or "")
        )
        if selected_target != target_stage:
            label = target_stage.replace("_", " ")
            self._staged_job_status_var.set(
                f"Review stays single-candidate. Select one item marked for {label} first."
            )
            messagebox.showinfo(
                "Staged Curation",
                f"Select one candidate marked for {label} before opening Review.",
            )
            self._update_staged_action_affordances(candidate_id)
            return

        try:
            handoff = self.learning_controller.build_staged_curation_review_handoff(
                self._staged_current_group_id,
                target_stage,
                candidate_id=candidate_id,
            )
        except Exception as exc:
            self._staged_job_status_var.set(f"Failed to open {target_stage} in Review: {exc}")
            messagebox.showerror(
                "Staged Curation", f"Failed to open {target_stage} in Review:\n{exc}"
            )
            return

        if handoff is None or not handoff.image_paths:
            label = target_stage.replace("_", " ")
            self._staged_job_status_var.set(
                f"No staged-curation candidates are marked for {label}."
            )
            messagebox.showinfo(
                "Staged Curation",
                f"No candidates are currently marked for {label}.",
            )
            return

        main_window = (
            getattr(self.app_controller, "main_window", None) if self.app_controller else None
        )
        review_tab = getattr(main_window, "review_tab", None)
        if review_tab is None:
            messagebox.showerror("Review unavailable", "Review tab is not connected.")
            return

        loader = getattr(review_tab, "load_staged_curation_handoff", None)
        if not callable(loader):
            messagebox.showerror(
                "Review unavailable",
                "Connected Review tab does not support staged-curation handoff.",
            )
            return

        loader(handoff)
        notebook = getattr(main_window, "center_notebook", None)
        if notebook is not None:
            try:
                notebook.select(review_tab)
            except Exception:
                pass

        label = target_stage.replace("_", " ")
        marked_count = self._count_marked_candidates_for_stage(target_stage)
        self._staged_job_status_var.set(
            f"Opened the selected {label} candidate in Review. "
            f"Queue {label} now would enqueue {marked_count} marked candidate(s)."
        )
        self._persist_learning_session_state()

    def _compare_staged_latest_derived(self) -> None:
        selection = self._staged_candidate_tree.selection()
        candidate_id = selection[0] if selection else None
        if not candidate_id:
            messagebox.showinfo("Staged Curation", "Select a candidate first.")
            return

        row = self._staged_candidates_by_id.get(candidate_id) or {}
        item = row.get("item")
        image_path = (
            Path(str(getattr(item, "artifact_path", "") or "").strip())
            if item is not None
            else None
        )
        if image_path is None or not str(image_path):
            messagebox.showinfo(
                "Staged Curation", "The selected candidate does not have a source image."
            )
            return

        main_window = (
            getattr(self.app_controller, "main_window", None) if self.app_controller else None
        )
        review_tab = getattr(main_window, "review_tab", None)
        if review_tab is None:
            messagebox.showerror("Review unavailable", "Review tab is not connected.")
            return

        opener = getattr(review_tab, "open_staged_candidate_latest_derived_compare", None)
        if not callable(opener):
            messagebox.showerror(
                "Review unavailable",
                "Connected Review tab does not support latest-derived comparison.",
            )
            return

        opened = opener(
            image_path=image_path,
            candidate_id=str(candidate_id),
            workflow_title=str(self._staged_group_var.get() or ""),
        )
        if not opened:
            return

        notebook = getattr(main_window, "center_notebook", None)
        if notebook is not None:
            try:
                notebook.select(review_tab)
            except Exception:
                pass

        self._staged_job_status_var.set(
            f"Opened latest derived comparison in Review for {candidate_id}."
        )
        self._persist_learning_session_state()

    def _on_staged_close_group(self, group_id: str) -> None:
        self.learning_controller.close_discovered_group(group_id)
        if self._staged_current_group_id == group_id:
            self._clear_staged_group()
        self._refresh_staged_curation_inbox()

    def _on_staged_ignore_group(self, group_id: str) -> None:
        self.learning_controller.ignore_discovered_group(group_id)
        if self._staged_current_group_id == group_id:
            self._clear_staged_group()
        self._refresh_staged_curation_inbox()

    def _on_staged_rescan(self) -> None:
        self.staged_inbox_panel.set_scanning(True)
        self.learning_controller.trigger_background_scan(
            output_root=self._get_effective_discovered_scan_root(),
            on_complete=self._on_staged_scan_complete,
        )

    def _on_staged_scan_complete(self, result: Any) -> None:
        self.staged_inbox_panel.set_scanning(False)
        self.staged_inbox_panel.set_scan_result(result)
        self._refresh_staged_curation_inbox()

    def _clear_staged_group(self) -> None:
        self._staged_current_group_id = None
        self._staged_candidates_by_id = {}
        self._staged_items_by_id = {}
        self._staged_latest_events = {}
        self._staged_candidate_tree.delete(*self._staged_candidate_tree.get_children())
        self._staged_group_var.set("Open a discovered group to start staged curation")
        self._staged_workflow_summary_var.set("Workflow summary: n/a")
        self._staged_replay_summary_var.set("Replay chain: n/a")
        self._staged_plan_preview_var.set("Derived plan preview: n/a")
        self._staged_effective_settings_var.set("Effective settings: select a candidate")
        self._staged_job_status_var.set("No derived jobs submitted yet")
        self._update_staged_action_affordances(None)
        self._update_staged_preview(None)


LearningTabFrame = LearningTabFrame


def _truncate(text: str, max_len: int) -> str:
    if len(text) <= max_len:
        return text
    return text[: max_len - 3] + "..."
