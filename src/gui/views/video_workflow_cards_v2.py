"""Card builders for the Video Workflow tab (VIDEO-UX, VUX-2).

Each card of the redesign (``docs/work_packages/VIDEO-UX_video_workflow_redesign.md`` section 4) is built by one
function here, so a later package edits its own card instead of the tab file: the Source rows (VUX-3), the driving
video tools (VUX-4, VUX-7), the line-up row (VUX-5), the prompt (VUX-8), the shots, the media column and the Evaluate
view.  Every function builds into the parent it is given and attaches the same attributes to ``tab`` that the tab
always had.  Presentation only; nothing here reads a workflow record, builds a job or calls a controller itself.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any

from src.gui.help_text.stage_setting_help_v2 import VIDEO_WORKFLOW_SETTING_HELP
from src.gui.theme_v2 import style_text_widget
from src.gui.tooltip import attach_tooltip
from src.gui.view_contracts.video_sequence_contract import SequenceSession
from src.gui.views.video_eval_panel_v2 import VideoEvalPanel
from src.gui.views.video_workflow_alignment_host import AlignmentHost, AlignmentRow
from src.gui.views.video_workflow_continue_v2 import ContinueClipPanel
from src.gui.views.video_workflow_evaluate_view_v2 import VideoWorkflowEvaluateView
from src.gui.views.video_workflow_experiment_panel_v2 import WorkflowExperimentPanel
from src.gui.views.video_workflow_media_pane_v2 import VideoWorkflowMediaPane
from src.gui.views.video_workflow_motion_library_panel_v2 import WorkflowMotionLibraryPanel
from src.gui.views.video_workflow_motion_prep_panel_v2 import WorkflowMotionPreparationPanel
from src.gui.views.video_workflow_rate_review_v2 import (
    OPEN_OPERATOR_SITE_EVENT,
    RateReviewSection,
)
from src.gui.views.video_workflow_sequence_panel_v2 import WorkflowSequencePanel
from src.gui.widgets.disclosure_section_v2 import DisclosureSection

# ---------------------------------------------------------------- Source


def build_source_row(tab: Any, parent: ttk.Frame) -> None:
    """The source picture: entry, Browse... and Use Latest Output, with the Continue hint (VUX-3 owns this card)."""

    ttk.Label(parent, text="Source Image", style="Dark.TLabel").grid(
        row=0, column=0, sticky="w", padx=(0, 6)
    )
    tab.source_image_entry = ttk.Entry(
        parent, textvariable=tab.source_image_var, style="Dark.TEntry"
    )
    tab.source_image_entry.grid(row=0, column=1, sticky="ew", padx=(0, 6))
    ttk.Button(parent, text="Browse...", style="Dark.TButton", command=tab._on_browse_source).grid(
        row=0, column=2, sticky="ew", padx=(0, 6)
    )
    tab.use_latest_output_button = ttk.Button(
        parent,
        text="Use Latest Output",
        style="Dark.TButton",
        command=tab._on_use_latest_output,
    )
    tab.use_latest_output_button.grid(row=0, column=3, sticky="ew")
    tab.use_latest_output_tooltip = attach_tooltip(
        tab.use_latest_output_button,
        "Load the newest compatible image output into this workflow tab. This prepares the source input only; it does not queue the workflow yet.",
    )
    # VIDEO-TRAPS: while Continue is active the clip's chosen frame is the source; say so beside the entry.
    tab.source_hint_label = ttk.Label(
        parent,
        text="Continue a clip uses the clip's chosen frame. Browse... or Use Latest Output leaves Continue.",
        style="Dark.TLabel",
    )
    tab.source_hint_label.grid(row=3, column=0, columnspan=4, sticky="w", pady=(4, 0))
    tab.source_hint_label.grid_remove()


def build_continue_rows(tab: Any, parent: ttk.Frame, *, row: int) -> None:
    """V1-6: the clip, the frame to continue from and the fallbacks, for the "Continue a clip" task only."""

    panel = ContinueClipPanel(
        parent,
        on_frame=tab._on_continue_frame,
        on_prompt_only=tab._continue_as_prompt_only,
        on_end_picture=tab._continue_to_picture,
    )
    panel.grid(row=row, column=0, columnspan=4, sticky="ew")
    panel.grid_remove()
    tab.continue_panel = panel


def build_end_image_row(tab: Any, parent: ttk.Frame, *, row: int) -> None:
    """V1 end frame: the end image, for the "Start and end image" task only (the start image is the Source's)."""

    frame = ttk.Frame(parent, style="Panel.TFrame")
    frame.grid(row=row, column=0, columnspan=4, sticky="ew", pady=(0, 6))
    frame.grid_remove()
    tab.end_image_frame = frame
    label = ttk.Label(frame, text="End image", style="Dark.TLabel")
    label.pack(side="left", padx=(0, 6))
    entry = ttk.Entry(frame, textvariable=tab.end_anchor_var, style="Dark.TEntry", width=34)
    entry.pack(side="left", fill="x", expand=True)
    ttk.Button(
        frame, text="Browse...", style="Dark.TButton", command=tab._on_browse_end_anchor
    ).pack(side="left", padx=(6, 0))
    tab._attach_setting_help("end_anchor", VIDEO_WORKFLOW_SETTING_HELP["end_anchor"], label, entry)


# ---------------------------------------------------------------- What happens


def build_prompt_card(tab: Any, body: ttk.Frame) -> None:
    """Row 0 of the form: the prompt (every task); its label follows the workflow's operator projection."""

    prompt_label = ttk.Label(body, text="Prompt", style="Dark.TLabel")
    tab.prompt_label = prompt_label
    prompt_label.grid(row=0, column=0, sticky="nw", padx=(0, 8), pady=(8, 6))
    tab.prompt_text = tk.Text(body, height=5, wrap="word")
    style_text_widget(tab.prompt_text, elevated=True)
    tab.prompt_text.grid(row=0, column=1, columnspan=3, sticky="nsew", pady=(8, 6))
    tab._attach_setting_help(
        "prompt",
        VIDEO_WORKFLOW_SETTING_HELP["prompt"],
        prompt_label,
        tab.prompt_text,
    )


# ---------------------------------------------------------------- Driving video


def build_driver_row(tab: Any, parent: ttk.Frame, *, row: int) -> None:
    """V1-3: the driving video entry; shown for the follow-a-driver task only."""

    clip = ttk.Frame(parent, style="Panel.TFrame")
    clip.grid(row=row, column=0, columnspan=4, sticky="ew")
    clip.columnconfigure(0, weight=1)
    clip.grid_remove()
    tab.follow_clip_frame = clip
    tab.pose_video_frame = ttk.Frame(clip, style="Panel.TFrame")
    tab.pose_video_frame.grid(row=0, column=0, sticky="ew", pady=(0, 6))
    label = ttk.Label(tab.pose_video_frame, text="Driving video", style="Dark.TLabel")
    label.pack(side="left", padx=(0, 6))
    tab.pose_video_entry = ttk.Entry(
        tab.pose_video_frame, textvariable=tab.pose_video_var, style="Dark.TEntry", width=34
    )
    tab.pose_video_entry.pack(side="left", fill="x", expand=True)
    tab.pose_video_entry.bind("<KeyRelease>", tab._on_driver_typed, add="+")
    tab.pose_video_entry.bind("<<Paste>>", tab._on_driver_typed, add="+")
    for sequence in ("<Return>", "<FocusOut>"):
        tab.pose_video_entry.bind(sequence, tab._on_driver_entered, add="+")
    ttk.Button(
        tab.pose_video_frame,
        text="Browse...",
        style="Dark.TButton",
        command=tab._on_browse_pose_video,
    ).pack(side="left", padx=(6, 0))
    tab._attach_setting_help(
        "pose_video", VIDEO_WORKFLOW_SETTING_HELP["pose_video"], label, tab.pose_video_entry
    )


def build_driver_tools(tab: Any, body: ttk.Frame) -> None:
    """Row 4 of the form: the driving-clip tools (preparation window, alignment, Motion Library)."""

    inputs = ttk.Frame(body, style="Panel.TFrame")
    inputs.grid(row=4, column=0, columnspan=4, sticky="ew")
    inputs.columnconfigure(0, weight=1)
    # A permanent empty row keeps the stack shrinking when everything else in it is hidden.
    ttk.Frame(inputs, style="Panel.TFrame", height=0).grid(row=3, column=0, sticky="ew")
    tools = ttk.Frame(inputs, style="Panel.TFrame")
    tools.grid(row=2, column=0, sticky="ew")
    tools.columnconfigure(0, weight=1)
    tools.grid_remove()
    tab.follow_clip_tools = tools
    # V1-3: preparation happens by itself; the window and alignment editors are folded away.
    tab.driver_tools_section = DisclosureSection(tools, title="Adjust window and alignment")
    tab.driver_tools_section.grid(row=0, column=0, sticky="ew", pady=(0, 6))
    adjust = tab.driver_tools_section.body
    adjust.columnconfigure(0, weight=1)
    # PR-VID-MOTION-210: exact preparation of the driving clip for this workflow.
    tab.motion_prep_panel = WorkflowMotionPreparationPanel(
        adjust,
        session=tab._motion_prep_session,
        read_form=tab._read_motion_prep_form,
        on_change=tab._on_motion_prep_changed,
    )
    tab.motion_prep_panel.grid(row=0, column=0, sticky="ew", pady=(0, 6))
    tab.motion_prep_panel.grid_remove()
    build_line_up_row(tab, adjust, row=1)
    build_motion_library(tab, tools)


def build_line_up_row(tab: Any, parent: ttk.Frame, *, row: int) -> None:
    """PR-VID-MOTION-420: optional explicit spatial alignment of the driving motion (VUX-5 owns this card)."""

    tab.alignment_host = AlignmentHost(
        tab,
        controller=tab._experiment_controller,
        read_inputs=tab._read_alignment_inputs,
        media_allowed=tab._alignment_media_allowed,
        on_change=tab._invalidate_experiment_preview,
    )
    tab.alignment_row = AlignmentRow(parent, host=tab.alignment_host)
    tab.alignment_row.grid(row=row, column=0, sticky="ew", pady=(0, 6))


def build_motion_library(tab: Any, parent: ttk.Frame) -> None:
    """PR-VID-MOTION-LIB-353: the inline library; Use as Driving Video fills the driving-video field only (VUX-4)."""

    tab._recent_controller = tab._experiment_controller()
    tab.motion_library_button = ttk.Button(
        parent,
        text="Show Motion Library",
        style="Dark.TButton",
        command=tab._toggle_motion_library,
    )
    tab.motion_library_button.grid(row=1, column=0, sticky="w", pady=(0, 6))
    tab.motion_library_panel = WorkflowMotionLibraryPanel(
        parent,
        ports=tab._motion_library_ports(),
        mode_provider=lambda: str(
            getattr(tab.app_state, "content_visibility_mode", "nsfw") or "nsfw"
        ),
        selected_workflow=tab._selected_workflow_identity,
        on_handoff=tab._apply_library_handoff,
        on_convert=tab._open_motion_conversion,
        on_batch_convert=tab._open_motion_batch,
        on_preview_conditioning=tab._open_conditioning_preview,
        on_harvest=tab.open_motion_harvest,
    )
    tab.motion_library_panel.grid(row=2, column=0, sticky="ew", pady=(0, 6))
    tab.motion_library_panel.grid_remove()


# ---------------------------------------------------------------- Shots


def build_shots_card(tab: Any, body: ttk.Frame) -> None:
    """Row 5, built after the settings because the panel reads the form as it is created ("Multi-shot" only)."""

    # PR-VID-SEQ-331A: an ordered list of shots becomes one multi-segment job.
    tab.sequence_panel = WorkflowSequencePanel(
        body,
        session=SequenceSession(get_controller=tab._experiment_controller),
        read_form=lambda: (
            tab.source_image_var.get().strip(),
            tab.get_video_workflow_state(for_submission=True),
        ),
        frame_counts=lambda: dict(tab._frame_count_labels),
        block_reason=tab._queue_block_reason,
        on_queued=tab._on_sequence_queued,
        restore_form=tab._restore_form_for_storyboard,
    )
    tab.sequence_panel.grid(row=5, column=0, columnspan=4, sticky="ew", pady=(0, 6))
    tab.sequence_panel.grid_remove()
    tab.sequence_panel.refresh_lengths()


# ---------------------------------------------------------------- media column and Evaluate


def build_media_column(tab: Any, right: ttk.Frame) -> None:
    """The right pane: Show media, the source preview, readiness details (when relevant) and Recent outputs."""

    tab._media_pane = VideoWorkflowMediaPane(
        right,
        show_media_var=tab.show_media_var,
        readiness_kwargs={
            "session": tab._motion_readiness_session,
            "read_inputs": tab._read_motion_readiness_inputs,
            "media_allowed": tab._readiness_media_allowed,
            "on_render": tab._on_readiness_rendered,
        },
        recent_kwargs={
            "list_outputs": tab._list_recent_outputs,
            "send_to_movie": tab._send_output_to_movie,
            "add_to_library": tab._add_output_to_library,
            "on_library_changed": tab._refresh_motion_library,
            "harvest_motion": tab._harvest_recent_output,
            "continue_in_storyboard": tab._continue_output_in_storyboard,
            "continue_clip": lambda output: tab.open_continue(output.job_id),
            "rerun_with_tweaks": lambda output: tab.open_rerun(output.job_id),
        },
    )
    tab.show_media_check = tab._media_pane.check
    tab.source_preview = tab._media_pane.source_preview
    tab.motion_readiness_panel = tab._media_pane.readiness_panel
    tab.recent_outputs_panel = tab._media_pane.recent_panel


def build_evaluate_view(tab: Any, view: VideoWorkflowEvaluateView) -> None:
    """The Evaluate view: the eval kit, then one-control comparisons (VID-UX-384)."""

    # Kept as an attribute for the VID-UX-360 contract; it is the Evaluate container now.
    tab.compare_section = view
    tab.experiment_panel = WorkflowExperimentPanel(
        view.experiment_host,
        session=tab._experiment_session,
        read_form=lambda: (
            tab.source_image_var.get().strip(),
            tab.get_video_workflow_state(for_submission=True),
        ),
        on_queued=tab._on_experiment_queued,
        on_review=tab._on_open_experiment_review,
    )
    tab.experiment_panel.grid(row=0, column=0, sticky="ew", pady=(0, 6))
    tab.experiment_panel.grid_remove()
    view.adopt_experiment_panel(tab.experiment_panel)

    tab.eval_panel = VideoEvalPanel(
        view.eval_host,
        get_controller=tab._experiment_controller,
        output_dir=lambda: str(getattr(tab.app_controller, "output_dir", "") or "output"),
        eval_plans_dir=tab._configured_eval_plans_dir,
        show_prompts=lambda: (
            str(getattr(tab.app_state, "content_visibility_mode", "nsfw") or "nsfw") != "sfw"
        ),
        on_queued=tab._on_batch_queued_refresh_only,
        on_run_changed=lambda run: tab.rate_review.set_run(run),
    )
    tab.eval_panel.grid(row=0, column=0, sticky="ew", pady=(0, 6))
    tab.rate_review = RateReviewSection(
        view.rate_host,
        open_report=tab.eval_panel.open_selected_report,
        open_motion_review=tab.eval_panel.open_selected_motion_review,
        open_site=lambda: tab.winfo_toplevel().event_generate(
            OPEN_OPERATOR_SITE_EVENT, when="tail"
        ),
    )
    tab.rate_review.grid(row=0, column=0, sticky="ew")


__all__ = [
    "build_continue_rows",
    "build_driver_row",
    "build_driver_tools",
    "build_end_image_row",
    "build_evaluate_view",
    "build_line_up_row",
    "build_media_column",
    "build_motion_library",
    "build_prompt_card",
    "build_shots_card",
    "build_source_row",
]
