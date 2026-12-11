"""Present workflow video settings, source selection, previews, and queue admission controls.

VUX-2: the Make bar at the top, the cards ``make_modes.cards_for`` lists for the mode, and one Queue on the Run
summary bar that routes by mode to the submission each old Queue button called.

VUX-3: one Source card owns the picture.  Every way in writes it through :meth:`_write_source` (which also drops a
stale clip bundle), and its badge says what that Queue will send.  Preview plan previews the job in its own session
and never turns the image list on; the end image is set aside while another mode is shown.
"""

from __future__ import annotations

import threading
import tkinter as tk
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

from src.app.clip_recipe_library import library_of
from src.app.motion_prompts import source_for as motion_prompt_source_for
from src.gui.help_text.stage_setting_help_v2 import VIDEO_WORKFLOW_SETTING_HELP
from src.gui.layout_v2 import configure_grid_columns
from src.gui.licence_attestation_dialog import NOT_CONFIRMED, ask_licence_attestation
from src.gui.tooltip import attach_tooltip
from src.gui.view_contracts.motion_library_contract import MotionLibraryPorts
from src.gui.view_contracts.pipeline_layout_contract import build_form_column_specs
from src.gui.view_contracts.video_batch_contract import VideoBatchSession
from src.gui.view_contracts.video_control_copy import VIDEO_WORKFLOW_CONTROL_COPY
from src.gui.view_contracts.video_driver_card_contract import TwoShotView, WholeDriverView
from src.gui.view_contracts.video_experiment_contract import VideoExperimentSession, WorkOutcome
from src.gui.view_contracts.video_motion_alignment_contract import (
    BLOCKED_FIELD as ALIGN_BLOCKED_FIELD,
)
from src.gui.view_contracts.video_motion_alignment_contract import (
    PREPARED_FIELD as ALIGN_PREPARED_FIELD,
)
from src.gui.view_contracts.video_motion_alignment_contract import AlignInputs
from src.gui.view_contracts.video_motion_prep_contract import (
    BLOCKED_FIELD as PREP_BLOCKED_FIELD,
)
from src.gui.view_contracts.video_motion_prep_contract import (
    PREPARED_FIELD,
    MotionPreparationSession,
)
from src.gui.view_contracts.video_motion_readiness_contract import MotionReadinessSession
from src.gui.view_contracts.video_runtime_readiness_contract import RuntimeReadinessSession
from src.gui.view_contracts.video_workspace_contract import (
    format_workflow_capability_label,
    summarize_video_workflow_source,
)
from src.gui.view_contracts.workspace_density_contract import changed_value_count
from src.gui.views.motion_batch_dialog import MotionBatchDialog
from src.gui.views.motion_conversion_dialog import (
    ConditioningPreviewWindow,
    MotionConversionDialog,
)
from src.gui.views.video_eval_panel_v2 import VideoEvalPanel
from src.gui.views.video_workflow_align_card_v2 import AlignCard
from src.gui.views.video_workflow_alignment_host import AlignmentHost, AlignmentRow
from src.gui.views.video_workflow_batch_panel_v2 import WorkflowBatchPanel
from src.gui.views.video_workflow_cards_v2 import (
    RUN_CARD,
    CardContainer,
    build_driver_row,
    build_driver_tools,
    build_evaluate_view,
    build_line_up_row,
    build_media_column,
    build_prompt_card,
    build_shots_card,
    build_source_card,
    build_variants_card,
)
from src.gui.views.video_workflow_continue_v2 import (
    ContinueClipHost,
    ContinueClipPanel,
    apply_continuation,
)
from src.gui.views.video_workflow_controls_panel_v2 import WorkflowControlsPanel
from src.gui.views.video_workflow_driver_card_v2 import DriverCard
from src.gui.views.video_workflow_driver_host_v2 import DriverClipHost, DriverInputs
from src.gui.views.video_workflow_evaluate_view_v2 import VideoWorkflowEvaluateView
from src.gui.views.video_workflow_experiment_panel_v2 import WorkflowExperimentPanel
from src.gui.views.video_workflow_finish_panel_v2 import FinishOptionsPanel
from src.gui.views.video_workflow_harvest_host import HarvestHost
from src.gui.views.video_workflow_helper_loras_v2 import HelperLorasPanel
from src.gui.views.video_workflow_layout_v2 import (
    PANE_FORM,
    PANE_MEDIA,
    VIEW_CREATE,
    VIEW_EVALUATE,
    TwoPaneLayout,
    ViewSwitch,
    media_allowed,
)
from src.gui.views.video_workflow_media_pane_v2 import (
    VideoWorkflowMediaPane,
    readiness_chip_text,
    readiness_is_relevant,
)
from src.gui.views.video_workflow_motion_ai_host import MotionAiHost
from src.gui.views.video_workflow_motion_ideas_v2 import MotionIdeasHost
from src.gui.views.video_workflow_motion_intent_v2 import MotionIntentPanel
from src.gui.views.video_workflow_motion_library_panel_v2 import WorkflowMotionLibraryPanel
from src.gui.views.video_workflow_motion_prep_panel_v2 import WorkflowMotionPreparationPanel
from src.gui.views.video_workflow_motion_readiness_panel_v2 import WorkflowMotionReadinessPanel
from src.gui.views.video_workflow_rate_review_v2 import RateReviewSection
from src.gui.views.video_workflow_recent_outputs_panel_v2 import WorkflowRecentOutputsPanel
from src.gui.views.video_workflow_recipe_host import ClipRecipeBar, VideoRecipeHost
from src.gui.views.video_workflow_rerun_host import RerunHost
from src.gui.views.video_workflow_run_summary_v2 import (
    ROUTE_BATCH,
    ROUTE_CONTINUE,
    ROUTE_SEQUENCE,
    ROUTE_SINGLE,
    ROUTE_VARIANTS,
    RunSummaryBar,
    aspect_label,
    driver_summary,
    queue_route,
    runtime_chip_text,
    seconds_text,
    two_shot_summary,
)
from src.gui.views.video_workflow_runtime_strip_v2 import WorkflowRuntimeReadinessStrip
from src.gui.views.video_workflow_sections_v2 import (
    build_details_section,
    build_keyframes_section,
    build_settings_section,
)
from src.gui.views.video_workflow_sequence_panel_v2 import WorkflowSequencePanel
from src.gui.views.video_workflow_source_card_v2 import (
    HIDE_CROP_LABEL,
    LEAVE_CONTINUE_QUESTION,
    LEAVE_CONTINUE_TITLE,
    SEVERAL_IMAGES_TASKS,
    SHOW_CROP_LABEL,
    SourceThumbnail,
    photo_from_png,
    picture_size,
    run_size_line,
    source_badge,
    source_detail_line,
)
from src.gui.views.video_workflow_task_panel_v2 import (
    SUMMARY_SEPARATOR,
    PinTracker,
    WorkflowTaskSelector,
)
from src.gui.widgets.disclosure_section_v2 import DisclosureSection
from src.gui.widgets.scrollable_frame_v2 import ScrollableFrame
from src.pipeline.policy_warnings import PolicyWarning
from src.state.output_routing import (
    OUTPUT_ROUTE_REPROCESS,
)
from src.video.conditioning_inspection import build_inspection_context
from src.video.driver_intent import (
    DEFAULT_BETWEEN_PROMPT,
    DEFAULT_DRIVER_PROMPT,
    WHOLE_MOVEMENT_LABEL,
)
from src.video.licence_attestation import ATTESTATION_KEY
from src.video.make_modes import MakeCard, cards_for
from src.video.motion_alignment_support import (
    OUTCOME_FIELD,
    OUTCOME_STALE,
    fallback_sentence,
    outcome_fields,
)
from src.video.motion_intent import (
    MOTION_INTENT_FIELD,
    LengthPolicy,
    choice_for_frames,
    compose_prompt,
    duration_label,
    duration_options,
    frames_for_duration,
    length_policy,
    motion_intent_record,
    parse_seconds,
)
from src.video.motion_library.handoff import (
    FIELD_LIBRARY_BINDING,
    HandoffPlan,
    binding_for_submission,
)
from src.video.motion_library.harvest_service import HarvestSourceRef
from src.video.motion_presets import (
    CONTROL_FIELD_PREFIX,
    FIELD_MOTION_PHRASE,
    INTENT_FOLLOW_DRIVER,
    INTENT_PROMPT_ONLY,
    MOTION_PROMPT_CONTROL,
    NO_PRESET_ID,
    NO_PRESET_LABEL,
    intent_suggestions,
    preset_by_id,
    preset_by_label,
    preset_duration_seconds,
    preset_is_modified,
)
from src.video.motion_rerun import (
    DRIVER_REPREPARE,
    DRIVER_REUSE,
    RERUN_LINEAGE_FIELD,
    RerunOpening,
    rerun_edits,
    rerun_lineage,
)
from src.video.motion_source_plan import (
    DRIVER_LEAD_IN_FIELD,
    DRIVER_LENGTH_MODE_FIELD,
    LENGTH_FIT_DRIVER,
)
from src.video.recent_video_outputs import RecentVideoOutput
from src.video.seedvr2_upscale import upscale_warning
from src.video.two_shot_plan import OfferedPairing, offered_pairings
from src.video.workflow_catalog_wan_animate2 import cache_variant, continuation_workflow
from src.video.workflow_frame_count import frame_count_advisory
from src.video.workflow_picker import offered_workflow_ids, short_engine_name, workflow_choices
from src.video.workflow_source_preparation import resolve_declared_target
from src.video.workflow_tasks import (
    FIELD_ENGINE,
    FIELD_LENGTH,
    FIELD_MOTION,
    FIELD_NEGATIVE,
    FIELD_SEED,
    FIELD_SMOOTH,
    NO_ENGINE_MESSAGE,
    TASK_ANIMATE,
    TASK_BATCH,
    TASK_BETWEEN,
    TASK_CONTINUE,
    TASK_FOLLOW_CLIP,
    TASK_SEQUENCE,
    TASKS,
    choose_workflow,
    eligible_workflows,
    infer_task,
    reconcile,
    smoothing_warning,
    suggest_settings,
)
from src.video.workflow_warnings import (
    end_frame_crop_warning_for_paths,
    source_crop_warning_for_path,
    source_size_warning_for_path,
)

_IMAGE_FILETYPES = [
    ("PNG files", "*.png"),
    ("Image files", "*.png *.jpg *.jpeg *.webp *.bmp *.tiff *.tif"),
    ("All files", "*.*"),
]
_VIDEO_FILETYPES = [
    ("Video files", "*.mp4 *.webm *.mov *.mkv"),
    ("All files", "*.*"),
]
# PR-VID-UX-360: the fields the Settings editor holds, and how a suggestion's reason is titled.
_SETTINGS_FIELD_TITLES = {
    FIELD_LENGTH: "Length",
    FIELD_MOTION: "Motion",
    FIELD_SMOOTH: "Smoothing",
    FIELD_SEED: "Seed",
    FIELD_NEGATIVE: "Negative",
    FIELD_MOTION_PHRASE: "Motion words",
}
_SETTINGS_FIELDS = frozenset({FIELD_ENGINE, *_SETTINGS_FIELD_TITLES})
# V1-3: the declared controls a driving-video preset sets (pinned once the operator edits one).
_PRESET_CONTROLS = (MOTION_PROMPT_CONTROL, "pose_strength", "reference_image_strength")


def _control_text(value: Any) -> str:
    return f"{value:g}" if isinstance(value, float) else str(value if value is not None else "")


def _settings_title(field: str) -> str:
    name = field.removeprefix(CONTROL_FIELD_PREFIX)
    copy = VIDEO_WORKFLOW_CONTROL_COPY.get(name)
    return _SETTINGS_FIELD_TITLES.get(field) or (
        copy[0] if copy else name.replace("_", " ").capitalize()
    )


def _frame_count_label(choice: dict[str, Any]) -> str:
    """Operator-facing label for one legal length, so nobody has to compute the duration."""

    return f"{int(choice['frames'])} frames (~{float(choice['seconds']):.1f} s)"


class VideoWorkflowTabFrameV2(ttk.Frame):
    """Dedicated queue-backed UI for workflow-driven video generation."""

    # Widgets built by ``video_workflow_sections_v2``; declared here so type checking sees them.
    negative_prompt_text: tk.Text
    advanced_section: DisclosureSection
    workflow_combo: ttk.Combobox
    workflow_controls_panel: WorkflowControlsPanel
    finish_panel: FinishOptionsPanel
    helper_loras_panel: HelperLorasPanel
    end_anchor_entry: ttk.Entry
    end_anchor_browse: ttk.Button
    mid_anchors_entry: ttk.Entry
    mid_anchors_browse: ttk.Button
    motion_label: ttk.Label
    motion_combo: ttk.Combobox
    seed_label: ttk.Label
    seed_entry: ttk.Entry
    conditioning_frame: ttk.Frame
    conditioning_section: DisclosureSection
    keyframes_section: DisclosureSection
    frame_count_combo: ttk.Combobox
    frame_count_frame: ttk.Frame
    effective_settings_section: DisclosureSection
    suggestion_reasons_var: tk.StringVar
    why_button: ttk.Button
    negative_hint_label: ttk.Label
    finish_section: DisclosureSection
    settings_notes_var: tk.StringVar
    settings_notes_label: ttk.Label
    reasons_label: ttk.Label
    depth_path_entry: ttk.Entry
    depth_browse_button: ttk.Button
    motion_intent_panel: MotionIntentPanel
    follow_clip_frame: ttk.Frame
    end_image_frame: ttk.Frame
    continue_panel: ContinueClipPanel
    pose_video_frame: ttk.Frame
    pose_video_entry: ttk.Entry
    # Widgets built by ``video_workflow_cards_v2`` (VUX-2), declared for the same reason.
    source_image_entry: ttk.Entry
    use_latest_output_button: ttk.Button
    use_latest_output_tooltip: Any
    source_hint_label: ttk.Label
    # Widgets built by ``video_workflow_source_card_v2`` (VUX-3), declared for the same reason.
    source_badge_label: ttk.Label
    source_one_frame: ttk.Frame
    source_size_label: ttk.Label
    show_crop_button: ttk.Button
    source_crop_warning_label: ttk.Label
    change_source_button: ttk.Button
    source_history_button: ttk.Button
    source_crop_frame: ttk.Frame
    source_crop_image: ttk.Label
    source_crop_caption_var: tk.StringVar
    _source_crop_photo: tk.PhotoImage | None
    source_mode_switch: ttk.Frame
    one_image_radio: ttk.Radiobutton
    several_images_radio: ttk.Radiobutton
    end_preview: SourceThumbnail
    end_image_entry: ttk.Entry
    change_end_button: ttk.Button
    swap_images_button: ttk.Button
    end_detail_var: tk.StringVar
    plan_preview_panel: WorkflowBatchPanel
    prompt_label: ttk.Label
    prompt_text: tk.Text
    follow_clip_tools: ttk.Frame
    driver_card: DriverCard
    driver_tools_section: DisclosureSection
    motion_prep_panel: WorkflowMotionPreparationPanel
    alignment_host: AlignmentHost
    alignment_row: AlignmentRow
    align_card: AlignCard
    #: The Motion Library tab's panel (VUX-4), registered by that tab; ``None`` while it does not exist.
    motion_library_panel: WorkflowMotionLibraryPanel | None = None
    sequence_panel: WorkflowSequencePanel
    _media_pane: VideoWorkflowMediaPane
    show_media_check: ttk.Checkbutton
    source_preview: SourceThumbnail
    motion_readiness_panel: WorkflowMotionReadinessPanel
    recent_outputs_panel: WorkflowRecentOutputsPanel
    compare_section: VideoWorkflowEvaluateView
    experiment_panel: WorkflowExperimentPanel
    eval_panel: VideoEvalPanel
    rate_review: RateReviewSection
    batch_panel: WorkflowBatchPanel
    negative_label: ttk.Label
    use_svd_row: ttk.Frame
    output_route_combo: ttk.Combobox | ttk.Entry

    def __init__(
        self,
        master: tk.Misc,
        *,
        app_controller: Any = None,
        app_state: Any = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(master, **kwargs)
        self.app_controller = app_controller
        self.app_state = app_state
        self._workflow_map: dict[str, dict[str, Any]] = {}
        #: ANIM-LONG: the picker's own record of an engine whose pose-cache version is in ``_workflow_map`` right now.
        self._cache_base: dict[str, dict[str, Any]] = {}
        self._whole_driver_busy = False
        # Identity of the Motion Library clip last handed to the driving-video field
        # (PR-VID-MOTION-LIB-353); frozen with a job only while the field still names that file.
        self._library_binding: dict[str, Any] | None = None
        self._library_bound_path = ""
        self._last_folder = ""
        self._source_bundle: dict[str, Any] | None = None
        # VUX-3: where the Source card's picture came from (shown, never submitted) and the path that was written with
        # it; a different value in the field is the operator's own (typed), so a stale clip bundle is dropped.
        self._source_origin = ""
        self._origin_path = ""
        # The end picture set aside while another mode is shown; it comes back with Start & end image until a queue.
        self._end_aside = ""
        self._show_crop = False
        self._readiness_view: Any = None
        self._shown_media: dict[str, str] = {}
        self._card_memo: dict[str, Any] = {}
        # Asked before Change… or Latest output leaves Continue a clip; tests inject their answer (no dialog).
        self._confirm: Callable[[str, str], bool] | None = None
        self._setting_tooltips: dict[str, Any] = {}
        self._pending_visibility_refresh = False
        # PR-VID-UX-360: what the operator is making (a GUI intent only, never submitted), the fields
        # they edited (suggestions leave those alone) and what the last suggestion pass had to say.
        self._task = TASK_ANIMATE
        self._pins = PinTracker()
        self._suggestion_notes: list[str] = []
        #: VUX-8: the Motion words of the family not shown ("prompt" motion, or a "driver" engine's prompt).
        self._motion_words: dict[str, str] = {}
        self._engine_by_task: dict[str, str] = {}
        self._rife_found = False
        # V1-1: the chosen motion preset (a suggestion source, like the engine's own), why each value was chosen
        # (provenance only, D5) and the seconds the operator last typed with the length they resolved to.
        self._preset_id = NO_PRESET_ID
        self._suggestion_basis: dict[str, str] = {}
        self._requested_seconds: tuple[float, int] | None = None
        # V1-3: the driver clip of "Follow a driving video" (built once the body exists).
        self._driver_host: DriverClipHost | None = None
        self._duration_shown = ""
        self._driver_typed = False
        # V1-2: the finished job a Re-run with tweaks opened (its lineage applies while the source is unchanged).
        self._rerun: RerunOpening | None = None
        # VID-UX-384: which half of the tab is showing (a GUI preference, saved with the form, never
        # submitted), the one Show media preference shared by every media render in the tab, and whether
        # the operator opened the motion-readiness details from the header chip.
        self._view = VIEW_CREATE
        self.show_media_var = tk.BooleanVar(master=self, value=True)
        # N13: unrated speed arms and superseded arms are offered only when this is on (saved with the form).
        self.show_experimental_var = tk.BooleanVar(master=self, value=False)
        self._readiness_opened = False

        defaults = self._load_defaults()
        camera_intent_defaults = dict(defaults.get("camera_intent") or {})
        controlnet_defaults = dict(defaults.get("controlnet") or {})
        depth_input_defaults = dict(defaults.get("depth_input") or {})
        # ``workflow_var`` holds the workflow ID (what is submitted and persisted); the picker shows the
        # friendly label held in ``workflow_label_var`` and the two are kept in step.
        self.workflow_var = tk.StringVar(value=str(defaults.get("workflow_id") or ""))
        self.workflow_label_var = tk.StringVar(value="")
        self._workflow_label_to_id: dict[str, str] = {}
        self._workflow_id_to_label: dict[str, str] = {}
        # Trusted parent ids from a Make Video handoff, valid only for the source path they were given for.
        self._source_lineage: dict[str, str] = {}
        self._source_lineage_path = ""
        self._recent_controller: Any = None
        self.source_image_var = tk.StringVar(value=str(defaults.get("source_image_path") or ""))
        self.end_anchor_var = tk.StringVar(value=str(defaults.get("end_anchor_path") or ""))
        self.mid_anchors_var = tk.StringVar(value="; ".join(defaults.get("mid_anchor_paths") or []))
        self.motion_profile_var = tk.StringVar(
            value=str(defaults.get("motion_profile") or "gentle")
        )
        self.seed_var = tk.StringVar(value=str(defaults.get("seed") or ""))
        # Label of the selected legal length; the map turns it back into a frame count.  Empty
        # when the selected workflow declares no frame-count policy.
        self.frame_count_var = tk.StringVar(value="")
        self._frame_count_labels: dict[str, int] = {}
        # Inline advisory for a length above the workflow's declared advisory_above (VID-A14B-SPEED-374).
        self.frame_count_advisory_var = tk.StringVar(value="")
        # Driving video for workflows that transfer a clip's motion (shown only for those).
        self.pose_video_var = tk.StringVar(value="")
        self.camera_preset_var = tk.StringVar(
            value=str(camera_intent_defaults.get("preset") or "none")
        )
        self.camera_strength_var = tk.StringVar(
            value=str(camera_intent_defaults.get("strength") or 0.35)
        )
        self.depth_mode_var = tk.StringVar(value=str(depth_input_defaults.get("mode") or "none"))
        self.depth_path_var = tk.StringVar(value=str(depth_input_defaults.get("path") or ""))
        self.controlnet_model_var = tk.StringVar(
            value=str(controlnet_defaults.get("model") or "depth")
        )
        self.controlnet_weight_var = tk.StringVar(
            value=str(controlnet_defaults.get("weight") or 1.0)
        )
        self.controlnet_guidance_start_var = tk.StringVar(
            value=str(controlnet_defaults.get("guidance_start") or 0.0)
        )
        self.controlnet_guidance_end_var = tk.StringVar(
            value=str(controlnet_defaults.get("guidance_end") or 1.0)
        )
        # Baseline for the collapsed Advanced Conditioning header: operator edits are compared to these.
        self._conditioning_defaults = {
            "camera_preset": self.camera_preset_var.get(),
            "camera_strength": self.camera_strength_var.get(),
            "depth_mode": self.depth_mode_var.get(),
            "depth_path": self.depth_path_var.get(),
            "controlnet_model": self.controlnet_model_var.get(),
            "controlnet_weight": self.controlnet_weight_var.get(),
            "controlnet_guidance_start": self.controlnet_guidance_start_var.get(),
            "controlnet_guidance_end": self.controlnet_guidance_end_var.get(),
        }
        self.output_route_var = tk.StringVar(
            value=str(defaults.get("output_route") or OUTPUT_ROUTE_REPROCESS)
        )
        self.status_var = tk.StringVar(value="Ready to queue a workflow-driven video job.")
        self.workflow_detail_var = tk.StringVar(value="No workflow selected.")
        # Optional RIFE smoothing of the finished clip (a saved preference, unlike the per-job opt-in).
        self.smooth_var = tk.BooleanVar(value=False)
        # Why Queue is disabled for the selected workflow, or (N1) the warning Queue will accept for it; empty
        # when there is neither. With images listed it says why the one Queue waits for Preview plan (VUX-2).
        self.queue_block_reason_var = tk.StringVar(value="")
        self.source_summary_var = tk.StringVar(value="Source: none selected")
        # VUX-3: the Source card's badge (what Queue will send) and its lines; the switch is D2's Several images.
        self.source_badge_var = tk.StringVar(master=self, value="")
        self.source_detail_var = tk.StringVar(master=self, value="")
        self.source_size_var = tk.StringVar(master=self, value="")
        self.source_crop_warning_var = tk.StringVar(master=self, value="")
        self.several_images_var = tk.BooleanVar(master=self, value=False)
        self.effective_settings_var = tk.StringVar(value="Effective settings: defaults loaded")
        self._submitted_effective_settings: dict[str, Any] = {}
        self._defaults = dict(defaults)
        # Transient, unsaved Try variants state; previewing/queueing is delegated to the
        # Video Workflow controller, which owns the NJR build and the single admission.
        self._experiment_session = VideoExperimentSession(
            resolve_baseline=lambda form,
            name: self._experiment_controller().resolve_experiment_baseline(form, name),
            build_preview=lambda **kw: self._experiment_controller().preview_experiment(**kw),
            submit_plan=lambda plan: self._experiment_controller().submit_experiment(plan),
        )
        # Transient multi-source batch state (PR-VID-BATCH-200); never saved with the form.
        self._batch_session = VideoBatchSession(
            build_preview=lambda **kw: self._experiment_controller().preview_batch(**kw),
            submit_plan=lambda plan, **kw: self._experiment_controller().submit_batch(plan, **kw),
            select_sources=lambda paths, lineage=None, review_origin=False: (
                self._experiment_controller().select_batch_sources(
                    paths, lineage, review_origin=review_origin
                )
            ),
            scan_folder=lambda folder, recursive=True: (
                self._experiment_controller().scan_batch_folder(folder, recursive=recursive)
            ),
        )

        # VUX-3: Preview plan of one picture has its own session, so previewing never turns the image list on.
        self._plan_preview_session = VideoBatchSession(
            build_preview=lambda **kw: self._experiment_controller().preview_batch(**kw),
            submit_plan=lambda plan, **kw: self._experiment_controller().submit_batch(plan, **kw),
            select_sources=lambda paths, lineage=None, review_origin=False: (
                self._experiment_controller().select_batch_sources(
                    paths, lineage, review_origin=review_origin
                )
            ),
            scan_folder=lambda folder, recursive=True: (
                self._experiment_controller().scan_batch_folder(folder, recursive=recursive)
            ),
        )

        # Read-only source/driving-video readiness (PR-VID-196): display state only, never saved
        # with the form and never part of what is submitted.
        self._motion_readiness_session = MotionReadinessSession(
            preview_source=lambda path, policy: self._experiment_controller().preview_motion_source(
                path, policy
            ),
            inspect_video=lambda path, cancel: self._experiment_controller().inspect_driving_video(
                path, cancel
            ),
        )
        # Optional "Prepare Motion Source" (PR-VID-MOTION-210): transient, never saved with the
        # form; the controller prepares, the job builder re-verifies what it produced.
        self._motion_prep_session = MotionPreparationSession(
            prepare=lambda form, request, cancel: (
                self._experiment_controller().prepare_motion_source(form, request, cancel)
            )
        )

        # Read-only runtime readiness gates (PR-VID-UX-311): transient display state; a blocked gate keeps
        # Queue disabled with its reason, an unknown one never does.
        self._runtime_readiness_session = RuntimeReadinessSession(
            evaluate=lambda workflow_id, version: (
                self._experiment_controller().workflow_preflight(workflow_id, version)
            )
        )

        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=0)
        self.rowconfigure(1, weight=0)
        self.rowconfigure(2, weight=1)
        self.rowconfigure(3, weight=0)

        self._build_header()
        self._build_run_summary()
        self._build_body()
        self._driver_host = DriverClipHost(
            self,
            read_inputs=self._read_driver_inputs,
            inspect=lambda path: self._experiment_controller().inspect_driving_video(path),
            prep_panel=self.motion_prep_panel,
            apply_frames=self._apply_driver_frames,
            on_change=self._refresh_driver_view,
        )
        self.workflow_controls_panel.on_edit = lambda name: self._pins.pin(
            CONTROL_FIELD_PREFIX + name
        )
        self.motion_intent_panel.phrase_var.trace_add(
            "write", lambda *_args: self._invalidate_experiment_preview()
        )
        self.show_media_var.trace_add("write", lambda *_args: self._apply_show_media())
        self._apply_show_media()
        self.show_experimental_var.trace_add("write", lambda *_args: self._sync_engine_choices())
        self.bind("<Map>", self._on_map, add="+")
        self._refresh_workflow_choices()
        self._set_text_value(self.prompt_text, str(defaults.get("prompt") or ""))
        self._set_text_value(self.negative_prompt_text, str(defaults.get("negative_prompt") or ""))
        if self.app_state is not None and hasattr(self.app_state, "subscribe"):
            try:
                self.app_state.subscribe(
                    "content_visibility_mode",
                    self._on_content_visibility_mode_changed,
                )
            except Exception:
                pass
        self.workflow_label_var.trace_add("write", lambda *_args: self._on_workflow_label_changed())
        self.workflow_var.trace_add("write", lambda *_args: self._on_workflow_id_changed())
        for variable in (
            self.workflow_var,
            self.source_image_var,
            self.end_anchor_var,
            self.mid_anchors_var,
            self.motion_profile_var,
            self.seed_var,
            self.frame_count_var,
            self.pose_video_var,
            self.depth_mode_var,
            self.depth_path_var,
            self.camera_preset_var,
            self.camera_strength_var,
            self.controlnet_model_var,
            self.controlnet_weight_var,
            self.controlnet_guidance_start_var,
            self.controlnet_guidance_end_var,
            self.output_route_var,
        ):
            variable.trace_add("write", lambda *_args: self._refresh_workspace_summary())
        self.source_image_var.trace_add("write", lambda *_args: self._refresh_queue_gate())
        self.frame_count_var.trace_add("write", lambda *_args: self._refresh_frame_count_advisory())
        self.frame_count_var.trace_add("write", lambda *_args: self._sync_duration())
        self.motion_intent_panel.phrase_var.trace_add(
            "write", lambda *_args: self._refresh_suggested_line()
        )
        for sequence in ("<KeyRelease>", "<<Paste>>", "<<Cut>>"):
            self.prompt_text.bind(sequence, lambda _e: self._refresh_composed(), add="+")
        self.smooth_var.trace_add("write", lambda *_args: self._refresh_advanced_status())
        self.smooth_var.trace_add("write", lambda *_args: self._refresh_suggested_line())
        self.negative_prompt_text.bind(
            "<KeyRelease>", lambda _e: self._refresh_advanced_status(), add="+"
        )
        for prompt_widget in (self.prompt_text, self.negative_prompt_text):
            for sequence in ("<KeyRelease>", "<<Paste>>", "<<Cut>>"):
                prompt_widget.bind(
                    sequence, lambda _e: self._invalidate_experiment_preview(), add="+"
                )
        self.depth_mode_var.trace_add(
            "write", lambda *_args: self._refresh_conditioning_controls_state()
        )
        self._refresh_conditioning_controls_state()
        self._refresh_workspace_summary()
        self.on_content_visibility_mode_changed()
        # From here on a write to one of these is the operator's (or a restore's) own choice.
        watched: tuple[tuple[str, tk.Variable], ...] = (
            (FIELD_ENGINE, self.workflow_var),
            (FIELD_LENGTH, self.frame_count_var),
            (FIELD_MOTION, self.motion_profile_var),
            (FIELD_SMOOTH, self.smooth_var),
            (FIELD_SEED, self.seed_var),
        )
        for field, watched_variable in watched:
            self._pins.watch(field, watched_variable)
        # The Motion words pin whichever field they are for the mode.
        self.motion_intent_panel.phrase_var.trace_add(
            "write", lambda *_args: self._pins.pin(self._motion_words_field())
        )
        for sequence in ("<KeyRelease>", "<<Paste>>", "<<Cut>>"):
            self.negative_prompt_text.bind(
                sequence, lambda _e: self._pins.pin(FIELD_NEGATIVE), add="+"
            )
        self._adopt_task(infer_task(self._workflow_map.get(self.workflow_var.get().strip())))
        self._apply_suggestions()

    def _load_defaults(self) -> dict[str, Any]:
        controller = getattr(self, "app_controller", None)
        builder = getattr(controller, "build_video_workflow_defaults", None)
        if callable(builder):
            try:
                return dict(builder() or {})
            except Exception:
                pass
        return {
            "workflow_id": "",
            "workflow_version": "",
            "source_image_path": "",
            "end_anchor_path": "",
            "mid_anchor_paths": [],
            "prompt": "",
            "negative_prompt": "",
            "motion_profile": "gentle",
            "seed": "",
            "camera_intent": {"preset": "none", "strength": 0.35},
            "controlnet": {
                "model": "depth",
                "weight": 1.0,
                "guidance_start": 0.0,
                "guidance_end": 1.0,
            },
            "depth_input": {"mode": "none", "path": ""},
            "output_route": OUTPUT_ROUTE_REPROCESS,
        }

    def _build_header(self) -> None:
        header = ttk.Frame(self, style="Panel.TFrame", padding=8)
        header.grid(row=1, column=0, sticky="ew", padx=6, pady=(6, 4))
        header.columnconfigure(0, weight=1)
        # VUX-2: the first row is the Make bar (PR-VID-UX-360's task row, now the five Make options).  Choosing one
        # picks its engine, fills the settings and shows only the cards that mode needs.
        self.task_selector = WorkflowTaskSelector(header, on_select=self._on_task_selected)
        self.task_selector.grid(row=0, column=0, sticky="ew")
        # VID-UX-384: Create | Evaluate stays at the right of the Make bar.
        view_controls = ttk.Frame(header, style="Panel.TFrame")
        view_controls.grid(row=0, column=1, sticky="ne")
        self.view_switch = ViewSwitch(view_controls, on_change=self.select_view)
        self.view_switch.grid(row=0, column=0, sticky="e")
        # Shown only while the panes are stacked (a narrow window): one pane at a time, each at full height.
        self.pane_switch = ViewSwitch(
            view_controls,
            on_change=self._on_pane_chosen,
            choices=((PANE_FORM, "Form"), (PANE_MEDIA, "Media")),
            initial=PANE_FORM,
        )
        self.visibility_banner = ttk.Label(header, text="", style="Dark.TLabel")
        self._header_frame = header
        # RECIPES-3 RC-2: Recipes and Save as recipe, the same in every mode.
        self.recipe_host = VideoRecipeHost(self)
        self.recipe_bar = ClipRecipeBar(
            header,
            host=self.recipe_host,
            library_provider=lambda: library_of(self.app_controller),
            on_manage=self._manage_recipes,
        )
        self.recipe_bar.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(6, 0))

    def _build_run_summary(self) -> None:
        """VUX-2 (4.9): the sticky bar under the form with the one Queue, Preview plan and the readiness chips."""

        self.suggestion_reasons_var = tk.StringVar(value="")
        bar = RunSummaryBar(
            self,
            reasons_var=self.suggestion_reasons_var,
            on_why=self._toggle_reasons,
            status_var=self.status_var,
            block_var=self.queue_block_reason_var,
            source_var=self.source_badge_var,  # VUX-3: the Source card's badge stays in view beside Queue
            on_queue=self._on_queue,
            on_preview=self._on_preview_plan,
            on_runtime_chip=self._on_runtime_chip,
            on_readiness_chip=self._on_readiness_chip,
        )
        bar.grid(row=3, column=0, sticky="ew", padx=6, pady=(0, 6))
        self._run_summary = bar
        self.why_button = bar.why_button
        self.reasons_label = bar.reasons_label
        # The old attribute names (handoffs and tests read them) now name the bar's widgets.
        self._action_bar = bar.actions
        self.queue_workflow_button = bar.queue_button
        self.queue_workflow_tooltip = bar.queue_tooltip
        self.frozen_plan_button = bar.preview_button
        self.status_label = bar.status_label
        self.readiness_chip = bar.readiness_chip
        self.readiness_chip_tooltip = bar.readiness_chip_tooltip
        self.runtime_chip = bar.runtime_chip
        self.queue_block_label = bar.block_label
        self.queue_block_tooltip = bar.block_tooltip
        self.submission_notice = bar.submission_notice
        self.source_summary_label = bar.source_label

    def _build_body(self) -> None:
        # VID-UX-384: below the fixed header sit two views.  Create is a two-pane layout (the cards on the
        # left, media and status on the right); Evaluate is the full-width eval kit.
        self._create_view = TwoPaneLayout(self, on_mode_change=self._sync_pane_switch)
        self._create_view.grid(row=2, column=0, sticky="nsew", padx=6, pady=(0, 6))
        self.evaluate_view = VideoWorkflowEvaluateView(self)
        self.evaluate_view.grid(row=2, column=0, sticky="nsew", padx=6, pady=(0, 6))
        self.evaluate_view.grid_remove()
        right = self._create_view.right
        # PR-GUI-100: the workflow body keeps growing with workflow controls; it scrolls instead of growing the window.
        self._body_scroll = ScrollableFrame(self._create_view.left, style="Panel.TFrame")
        self._body_scroll.grid(row=0, column=0, sticky="nsew")
        self._body_scroll.inner.columnconfigure(0, weight=1)
        # No padding under the lowest panel: scrolled to the end, the last section sits flush with the viewport.
        body = ttk.Frame(self._body_scroll.inner, style="Panel.TFrame", padding=(8, 8, 8, 0))
        body.grid(row=1, column=0, sticky="nsew")
        self._form_columns = build_form_column_specs(
            label_columns=(0,),
            primary_columns=(1,),
            secondary_columns=(2, 3),
            secondary_min_width=140,
            secondary_weight=1,
        )
        configure_grid_columns(body, self._form_columns)
        self._body_frame = body

        # VUX-2: the cards, shown and hidden by make_modes.cards_for (4.3); the order on screen is CARD_ORDER.
        self._cards = CardContainer(body, form_columns=self._form_columns)
        self._cards.grid(row=0, column=0, columnspan=4, sticky="ew")
        source = self._cards.add("source")
        driver = self._cards.add("driver_video")
        line_up = self._cards.add("line_up")
        shots = self._cards.add("shots")
        what = self._cards.add("what_happens")
        length = self._cards.add("length_size")
        build_source_card(self, source)
        build_driver_row(self, driver, row=0)
        build_driver_tools(self, driver, row=1)
        build_line_up_row(self, line_up, row=0)
        build_prompt_card(self, what)
        build_settings_section(self, what, length)
        build_shots_card(
            self, shots
        )  # after the settings: the panel reads the form as it is created
        build_variants_card(self, self._cards.add("try_variants"))
        # PR-VID-UX-311: runtime readiness still keeps Queue off when a gate blocks; VUX-2 shows its gates only when
        # the ComfyUI chip on the Run summary opens them.
        self.runtime_readiness_strip = WorkflowRuntimeReadinessStrip(
            body,
            session=self._runtime_readiness_session,
            read_selection=self._read_runtime_readiness_selection,
            on_change=self._refresh_queue_gate,
            on_fix_setup=self._open_comfy_setup,
            start_open=False,
        )
        self.runtime_readiness_strip.grid(row=1, column=0, columnspan=4, sticky="ew", pady=(0, 6))
        self.runtime_readiness_strip.grid_remove()
        # VUX-3: Preview plan of the one picture shows here, from its own session (the list is never turned on).
        self.plan_preview_panel = WorkflowBatchPanel(
            body,
            details_parent=body,
            session=self._plan_preview_session,
            read_form=self._read_plan_form,
            action_parent=self._action_bar,
            show_actions=False,
            on_status=self.status_var.set,
            plan_only=True,
        )
        self.plan_preview_panel.place_details(
            row=2, column=0, columnspan=4, sticky="ew", pady=(0, 6)
        )
        self.bind("<Map>", self._on_tab_shown, add="+")
        build_keyframes_section(self, body)  # D7: built for its code and tests, never shown
        build_details_section(self, body)

        # Right pane: one Show media switch, the source preview, readiness details (only when relevant) and
        # the newest finished clips.
        build_media_column(self, right)
        build_evaluate_view(self, self.evaluate_view)

    @property
    def _media_scroll(self) -> ScrollableFrame:
        return self._create_view.media_scroller

    def reveal_media_pane(self) -> None:
        """Make the media pane visible: always in two-pane mode, by switching panes when stacked."""

        self._create_view.show_pane(PANE_MEDIA)
        self._sync_pane_switch()

    def _on_pane_chosen(self, pane: str) -> None:
        self._create_view.show_pane(pane)

    def _sync_pane_switch(self) -> None:
        """The Form | Media toggle exists only while the panes are stacked in the Create view."""

        switch = getattr(self, "pane_switch", None)
        if switch is None:
            return
        pane_view = getattr(self, "_create_view", None)
        if pane_view is not None and pane_view.stacked and self._view == VIEW_CREATE:
            switch.set_view(pane_view.active_pane)
            switch.grid(row=0, column=1, sticky="e", padx=(8, 0))
        else:
            switch.grid_remove()

    def _configured_eval_plans_dir(self) -> str:
        manager = getattr(self.app_controller, "_config_manager", None)
        getter = getattr(manager, "get_setting", None)
        value = getter("eval_plans_dir", "") if callable(getter) else ""
        return value if isinstance(value, str) else ""

    def _add_labeled_entry(
        self,
        parent: ttk.Frame,
        row: int,
        label: str,
        *,
        variable: tk.Variable,
        combo: bool = False,
        values: tuple[str, ...] | list[str] = (),
        width: int = 40,
        helper: str = "",
        help_key: str | None = None,
    ) -> ttk.Combobox | ttk.Entry:
        label_widget = ttk.Label(parent, text=label, style="Dark.TLabel")
        label_widget.grid(row=row, column=0, sticky="w", padx=(0, 8), pady=(0, 6))
        widget: ttk.Combobox | ttk.Entry
        if combo:
            widget = ttk.Combobox(
                parent,
                textvariable=variable,
                values=list(values),
                state="readonly",
                style="Dark.TCombobox",
                width=width,
            )
        else:
            widget = ttk.Entry(parent, textvariable=variable, style="Dark.TEntry", width=width)
        widget.grid(row=row, column=1, sticky="ew", pady=(0, 6))
        if help_key:
            self._attach_setting_help(
                help_key, VIDEO_WORKFLOW_SETTING_HELP[help_key], label_widget, widget
            )
        if helper:
            ttk.Label(parent, text=helper, style="Muted.TLabel").grid(
                row=row, column=3, sticky="w", padx=(8, 0), pady=(0, 6)
            )
        return widget

    def _attach_setting_help(self, key: str, text: str, *widgets: tk.Widget | None) -> None:
        live_widgets = [widget for widget in widgets if widget is not None]
        if not live_widgets:
            return
        primary = live_widgets[0]
        self._setting_tooltips[key] = attach_tooltip(primary, text)
        for widget in live_widgets[1:]:
            attach_tooltip(widget, text)

    def _refresh_workflow_choices(self) -> None:
        controller = getattr(self, "app_controller", None)
        loader = getattr(controller, "get_video_workflow_specs", None)
        specs = []
        if callable(loader):
            try:
                specs = list(loader() or [])
            except Exception:
                specs = []
        self._workflow_map = {
            str(item.get("workflow_id") or ""): dict(item)
            for item in specs
            if item.get("workflow_id")
        }
        self._cache_base = {}  # the map was rebuilt from the picker's own versions
        choices = workflow_choices(specs)
        self._workflow_label_to_id = {choice.label: choice.workflow_id for choice in choices}
        self._workflow_id_to_label = {choice.workflow_id: choice.label for choice in choices}
        self.workflow_combo["values"] = list(self._workflow_label_to_id)
        if not self.workflow_var.get() and choices:
            with self._pins.applying():
                self.workflow_var.set(choices[0].workflow_id)
        self._sync_workflow_label()
        self._sync_engine_choices()
        self._apply_cache_variant()
        self._refresh_workspace_summary()

    def _sync_workflow_label(self) -> None:
        """Show the friendly label of the selected workflow id (the id itself when it is unknown)."""

        workflow_id = self.workflow_var.get().strip()
        label = self._workflow_id_to_label.get(workflow_id) or workflow_id
        if label != self.workflow_label_var.get():
            self.workflow_label_var.set(label)

    def _on_workflow_label_changed(self) -> None:
        workflow_id = self._workflow_label_to_id.get(self.workflow_label_var.get())
        if workflow_id and workflow_id != self.workflow_var.get():
            self.workflow_var.set(workflow_id)

    def _on_workflow_id_changed(self) -> None:
        self._sync_workflow_label()
        self._sync_engine_choices()  # a hidden engine left behind drops out of the picker
        self._apply_cache_variant()
        self._invalidate_experiment_preview()
        self._refresh_queue_gate()

    def _on_workflow_selected(self, _event: tk.Event) -> None:
        self._invalidate_experiment_preview()
        self._refresh_queue_gate()

    def _experimental_warning_text(self) -> tuple[str, str]:
        """N1: the selected experimental workflow's warning beside Queue (short line, full text for the tooltip).

        Queue on this header records the job's opt-in; the full why-and-fix text is the same data the phone shows."""

        meta = self._workflow_map.get(self.workflow_var.get(), {})
        # VID-FRAME: a source this workflow would crop is warned about, approved or not.
        crop = source_crop_warning_for_path(
            (meta.get("motion_readiness") or {}).get("source_preparation"),
            f"{meta.get('workflow_id')}@{meta.get('workflow_version')}",
            self.source_image_var.get().strip(),
        )
        # LIM-VIDEO: a size not yet run on this experimental workflow is warned about with its figure, never blocked.
        not_run = source_size_warning_for_path(
            (meta.get("motion_readiness") or {}).get("source_preparation"),
            f"{meta.get('workflow_id')}@{meta.get('workflow_version')}",
            self.source_image_var.get().strip(),
        )
        if not_run is not None:
            crop = (
                not_run
                if crop is None
                else replace(
                    crop,
                    title=f"{crop.title} {not_run.title}",
                    why=f"{crop.why} {not_run.why}",
                    fix=f"{crop.fix} {not_run.fix}",
                )
            )
        if self._task == TASK_BETWEEN:
            end_crop = end_frame_crop_warning_for_paths(
                (meta.get("motion_readiness") or {}).get("source_preparation"),
                f"{meta.get('workflow_id')}@{meta.get('workflow_version')}",
                self.source_image_var.get().strip(),
                self.end_anchor_var.get().strip(),
            )
            if end_crop is not None:
                crop = (
                    end_crop
                    if crop is None
                    else replace(
                        crop,
                        title=f"{crop.title} {end_crop.title}",
                        why=f"{crop.why} {end_crop.why}",
                    )
                )
        panel = getattr(self, "finish_panel", None)
        if panel is not None and panel.upscale_selected():
            # VID-FINISH: the upscale is experimental on any workflow; Queue on this header is its opt-in.
            extra = upscale_warning()
            crop = (
                extra
                if crop is None
                else replace(
                    crop,
                    title=f"{crop.title} {extra.title}",
                    why=f"{crop.why} {extra.why}",
                    fix=f"{crop.fix} {extra.fix}",
                )
            )
        if not meta.get("experimental"):
            if crop is None:
                return "", ""
            return f"Warning: {crop.title} Queue runs it anyway (hover for why).", crop.text()
        warnings = [PolicyWarning.from_dict(item) for item in meta.get("policy_warnings") or ()]
        title = " ".join(warning.title for warning in warnings) or (
            f"{meta.get('display_name') or 'This workflow'} is experimental."
        )
        full = " ".join(warning.text() for warning in warnings) or title
        if crop is not None:
            title, full = f"{title} {crop.title}", f"{full} {crop.text()}"
        return (
            f"Warning: {title} Queue runs it anyway and records your opt-in (hover for why).",
            full,
        )

    def apply_make_video_defaults(self) -> str:
        """Preselect the recommended approved workflow for a Make Video handoff.

        An approved workflow the user already chose is kept; an experimental or missing selection is
        replaced by the recommended one. Nothing is queued, and the per-job experimental opt-in is never
        carried over (a changed selection resets it). Returns the selected workflow id."""
        self.finish_panel.restore(
            None
        )  # VID-FINISH: a new Make Video starts untrimmed and unlooped
        self.helper_loras_panel.restore(None)  # WAN-LORA: and without helpers

        controller = self._experiment_controller()
        getter = getattr(controller, "recommended_workflow_id", None)
        recommended = str(getter() or "") if callable(getter) else ""
        current = self._workflow_map.get(self.workflow_var.get().strip(), {})
        keeps_choice = current.get("governance_state") == "approved" and not current.get(
            "experimental"
        )
        keeps_driven_batch = self._task == TASK_FOLLOW_CLIP and self._batch_session.active
        if keeps_driven_batch:
            # VIDEO-TRAPS: several images handed over for a driving video keep the engine and driver.
            keeps_choice = True
        elif self._task in (TASK_FOLLOW_CLIP, TASK_SEQUENCE, TASK_BETWEEN, TASK_CONTINUE):
            self.select_task(TASK_ANIMATE)  # one image handed over: the plain image-to-video task
            current = self._workflow_map.get(self.workflow_var.get().strip(), {})
            keeps_choice = current.get("governance_state") == "approved" and not current.get(
                "experimental"
            )
        if recommended and recommended in self._workflow_map and not keeps_choice:
            with self._pins.applying():
                self.workflow_var.set(recommended)
        elif current.get("experimental"):
            self._invalidate_experiment_preview()
            self._refresh_queue_gate()
        self.submission_notice.clear()
        return self.workflow_var.get().strip()

    def _leave_batch_mode(self) -> bool:
        """A single-image choice makes single-image mode authoritative again.

        Returns False (and says why) while a batch step is still running: the batch is then left
        untouched and the single-image choice is not applied, so the form never claims one mode
        while the other is in force."""

        session = getattr(self, "_batch_session", None)
        panel = getattr(self, "batch_panel", None)
        if session is not None and session.busy:
            self.status_var.set(
                "A batch step is still running; wait for it to finish before choosing a single image."
            )
            return False
        # VUX-3: a single picture puts the switch back on One image.
        self.several_images_var.set(False)
        if session is None or not session.active:
            self._sync_batch_strip()
            return True
        session.clear()
        if panel is not None:
            panel.refresh()
        return True

    def _leave_batch_task(self) -> None:
        """A single image was chosen: the batch and continue tasks give way to plain image-to-video."""

        if self._task in (TASK_BATCH, TASK_CONTINUE):
            self.select_task(TASK_ANIMATE)

    def set_source_image_path(
        self,
        image_path: str,
        *,
        status_message: str | None = None,
        lineage: dict[str, str] | None = None,
        origin: str = "handed over",
    ) -> None:
        if not self._leave_batch_mode():
            return
        self._leave_batch_task()
        self._write_source(str(image_path), origin=origin)
        # Trusted parent ids from the entry point (History job, Review metadata); valid only for this exact path.
        self._source_lineage = {key: str(value) for key, value in (lineage or {}).items() if value}
        self._source_lineage_path = str(image_path) if self._source_lineage else ""
        self.submission_notice.clear()
        if status_message:
            self.status_var.set(status_message)
        self._refresh_workspace_summary()

    def set_source_bundle(
        self,
        bundle: dict[str, Any],
        *,
        status_message: str | None = None,
    ) -> None:
        """Accept a generic video-artifact handoff bundle (PR-VIDEO-215).

        Extracts the best source image for this workflow tab:
        thumbnail_path > source_image_path > first frame path.
        """
        from src.video.video_artifact_helpers import extract_source_image_for_handoff

        best_path = extract_source_image_for_handoff(bundle) if isinstance(bundle, dict) else None
        if best_path:
            if not self._leave_batch_mode():
                return
            self._leave_batch_task()
            self._write_source(str(best_path), origin="from a clip", bundle=bundle)
            self.status_var.set(
                status_message
                or f"Loaded from video output: {best_path.rsplit('/', 1)[-1].rsplit(chr(92), 1)[-1]}"
            )
            self._refresh_workspace_summary()

    # ------------------------------------------------------------------ the Source card (VUX-3)

    def _write_source(
        self, path: str, *, origin: str, bundle: Mapping[str, Any] | None = None
    ) -> None:
        """The one writer of the Source card's picture: every way in comes through here (4.4)."""

        if str(path).strip() != self.source_image_var.get().strip():
            panel = getattr(self, "plan_preview_panel", None)
            if panel is not None:
                panel.dismiss()  # a plan previewed for another picture no longer describes the form
        # Before the write, so the field's new value is known as this one's.
        self._origin_path = str(path).strip()
        self._source_origin = origin if self._origin_path else ""
        self._source_bundle = dict(bundle) if bundle else None
        self.source_image_var.set(str(path))
        self._refresh_source_card()

    def note_source_origin(self, origin: str) -> None:
        """A hand-over names where the picture came from ("from Review"); shown in the card, never submitted."""

        if origin and self.source_image_var.get().strip():
            self._source_origin = origin
            self._refresh_source_card()

    def _adopt_source_write(self) -> None:
        """A value in the field that no way in wrote is the operator's own: typed, with no clip bundle behind it."""

        path = self.source_image_var.get().strip()
        if path == self._origin_path:
            return
        self._origin_path = path
        self._source_origin = "typed" if path else ""
        # The stale-bundle fix: a bundle describes only the picture it came with.
        self._source_bundle = None
        panel = getattr(self, "plan_preview_panel", None)
        if panel is not None:
            panel.dismiss()  # a plan previewed for another picture no longer describes the form

    def _ask(self, title: str, question: str) -> bool:
        if self._confirm is not None:
            return bool(self._confirm(title, question))
        return bool(messagebox.askyesno(title, question, parent=self))

    def _may_leave_continue(self) -> bool:
        """Choosing a new picture in Continue a clip asks first (4.4): it no longer switches silently."""

        return self._task != TASK_CONTINUE or self._ask(
            LEAVE_CONTINUE_TITLE, LEAVE_CONTINUE_QUESTION
        )

    def _several_images(self) -> bool:
        session = getattr(self, "_batch_session", None)
        active = bool(session is not None and session.active)
        return active or (
            bool(self.several_images_var.get()) and self._task in SEVERAL_IMAGES_TASKS
        )

    def _on_source_mode_chosen(self) -> None:
        """The One image | Several images switch (D2)."""

        if self.several_images_var.get():
            if self._task not in SEVERAL_IMAGES_TASKS:
                self.several_images_var.set(False)
                return
            panel = getattr(self, "plan_preview_panel", None)
            if panel is not None:
                panel.dismiss()
        else:
            session = self._batch_session
            if session.active:
                count = session.count
                if session.busy:
                    self.several_images_var.set(True)
                    self.status_var.set(
                        "A step of the image list is still running; wait for it before going back to one image."
                    )
                    return
                if not self._ask(
                    "Back to one image?",
                    f"The {count} listed image(s) are taken off the list. The pictures themselves are not touched.",
                ):
                    self.several_images_var.set(True)
                    return
                session.clear()
                self.batch_panel.refresh()
        self._sync_batch_strip()
        self._refresh_queue_gate()
        self._refresh_workspace_summary()

    def _thumbnail_allowed(self, path: str) -> bool:
        return bool(self.show_media_var.get()) and media_allowed(self._content_mode(), path)

    def _picture(self, key: str, path: str) -> tuple[bool, tuple[int, int] | None]:
        """Whether ``path`` exists and its size, read once per value (the card refreshes often)."""

        memo = self._card_memo.get(key)
        if memo is not None and memo[0] == path:
            return memo[1], memo[2]
        found = bool(path) and Path(path).is_file()
        size = picture_size(path) if found else None
        self._card_memo[key] = (path, found, size)
        return found, size

    def _show_picture(self, key: str, thumbnail: SourceThumbnail, path: str) -> None:
        if self._shown_media.get(key) != path:
            self._shown_media[key] = path
            thumbnail.set_path(path)

    def _refresh_source_card(self) -> None:
        """Badge, picture, size line, crop warning and the end picture, from what the one Queue would send."""

        if not hasattr(self, "source_badge_label") or not hasattr(self, "continue_panel"):
            return  # the card is still being built
        self._adopt_source_write()
        path = self.source_image_var.get().strip()
        end = self.end_anchor_var.get().strip() if self._task == TASK_BETWEEN else ""
        found, size = self._picture("source", path)
        end_found, end_size = self._picture("end", end)
        route = self._queue_route()
        host = getattr(self, "_continue_host", None)
        opening = getattr(host, "opening", None)
        clip = getattr(opening, "clip", None)
        badge = source_badge(
            route,
            task_id=self._task,
            source_path=path,
            source_found=found,
            image_count=self._batch_session.count,
            end_path=end,
            end_found=end_found,
            clip_open=opening is not None,
            clip_takes_storyboard=bool(getattr(clip, "takes_storyboard", True)),
            continue_frame=self.continue_panel.chosen_index(),
        )
        self.source_badge_var.set(badge.line)
        several = route == ROUTE_BATCH
        meta = self._workflow_map.get(self.workflow_var.get().strip(), {})
        policy = (meta.get("motion_readiness") or {}).get("source_preparation")
        self.source_detail_var.set(source_detail_line(path, size, self._source_origin))
        self.source_size_var.set(run_size_line(policy, size))
        warning = self._card_crop_warning(meta, path, end)
        self.source_crop_warning_var.set(warning)
        if warning and not several:
            self.source_crop_warning_label.grid()
        else:
            self.source_crop_warning_label.grid_remove()
        if several:
            self.source_one_frame.grid_remove()
        else:
            self.source_one_frame.grid()
        self._show_picture("source", self.source_preview, path if found else "")
        self._show_picture("end", self.end_preview, end if end_found else "")
        self.end_detail_var.set(source_detail_line(end, end_size, "end picture") if end else "")
        if found:
            self.show_crop_button.grid()
        else:
            self.show_crop_button.grid_remove()
        self._render_crop()

    def _card_crop_warning(self, meta: Mapping[str, Any], path: str, end: str) -> str:
        """VID-FRAME: the crop warning for this picture (and the end picture), shown in the card (4.4)."""

        key = (path, end, meta.get("workflow_id"), meta.get("workflow_version"))
        memo = self._card_memo.get("crop")
        if memo is not None and memo[0] == key:
            return str(memo[1])
        policy = (meta.get("motion_readiness") or {}).get("source_preparation")
        subject = f"{meta.get('workflow_id')}@{meta.get('workflow_version')}"
        titles = []
        crop = source_crop_warning_for_path(policy, subject, path) if path else None
        if crop is not None:
            titles.append(crop.title)
        if end and path:
            end_crop = end_frame_crop_warning_for_paths(policy, subject, path, end)
            if end_crop is not None:
                titles.append(end_crop.title)
        text = (
            f"⚠ {' '.join(titles)} Queue runs it with the crop; Show crop shows it."
            if titles
            else ""
        )
        self._card_memo["crop"] = (key, text)
        return text

    def _toggle_show_crop(self) -> None:
        """Show crop: the prepared (cover-cropped) copy the builder freezes, as the readiness details computed it."""

        self._show_crop = not self._show_crop
        panel = getattr(self, "motion_readiness_panel", None)
        if self._show_crop and panel is not None:
            panel.request_refresh()  # debounced; the session reuses a preview it already made
        self._render_crop()

    def _render_crop(self) -> None:
        frame = getattr(self, "source_crop_frame", None)
        if frame is None:
            return
        shown = self._show_crop and self._queue_route() != ROUTE_BATCH
        self.show_crop_button.configure(text=HIDE_CROP_LABEL if shown else SHOW_CROP_LABEL)
        if not shown:
            frame.grid_remove()
            return
        frame.grid()
        view = self._readiness_view
        state = getattr(view, "source_state", "idle")
        photo = None
        if state == "ready":
            lines = [line for line in getattr(view, "source_lines", ()) if line]
            caption = " ".join(lines[1:2]) or "The prepared copy the engine is given."
            if self._readiness_media_allowed():
                photo = photo_from_png(getattr(view, "source_png", None))
            else:
                caption += " (Show media is off or the content setting hides it.)"
        elif state == "loading":
            caption = "Preparing the crop preview…"
        elif state == "error":
            caption = f"Crop preview unavailable: {getattr(view, 'source_message', '')}"
        else:
            caption = "This engine is given the picture as it is: there is no prepared copy."
        # A PhotoImage with no Python reference is garbage collected.
        self._source_crop_photo = photo
        self.source_crop_image.configure(image=photo or "")
        self.source_crop_caption_var.set(caption)

    def _on_source_from_history(self) -> None:
        from src.gui.controllers.video_workspace_handoff import show_queue_view

        if show_queue_view(getattr(self.app_controller, "main_window", None)):
            self.status_var.set(
                "In Job History, choose a finished job and Make Video: its picture comes back to this card."
            )
        else:
            self.status_var.set("Job History is not available from here; open the Pipeline tab.")

    def _swap_start_and_end(self) -> None:
        start, end = self.source_image_var.get().strip(), self.end_anchor_var.get().strip()
        if not start and not end:
            return
        self.end_anchor_var.set(start)
        self._write_source(end, origin="swapped with the end picture")
        self._refresh_workspace_summary()

    def get_video_workflow_state(self, *, for_submission: bool = False) -> dict[str, Any]:
        workflow_meta = self._workflow_map.get(self.workflow_var.get(), {})
        visible = dict(workflow_meta.get("form_visibility") or {})
        supported = (lambda key: bool(visible.get(key, True))) if visible else (lambda key: True)
        state: dict[str, Any] = {
            "workflow_id": self.workflow_var.get().strip(),
            "workflow_version": str(workflow_meta.get("workflow_version") or "").strip(),
            "source_image_path": self.source_image_var.get().strip(),
            # Inputs the selected workflow does not accept are never submitted.
            "end_anchor_path": self.end_anchor_var.get().strip() if supported("end_anchor") else "",
            "mid_anchor_paths": [
                item.strip() for item in self.mid_anchors_var.get().split(";") if item.strip()
            ]
            if supported("mid_anchors")
            else [],
            "prompt": self.prompt_text.get("1.0", "end").strip(),
            "negative_prompt": self.negative_prompt_text.get("1.0", "end").strip(),
            "camera_intent": {
                "preset": self.camera_preset_var.get().strip()
                if supported("camera_intent")
                else "none",
                "strength": self.camera_strength_var.get().strip(),
            },
            "controlnet": {
                "model": self.controlnet_model_var.get().strip(),
                "weight": self.controlnet_weight_var.get().strip(),
                "guidance_start": self.controlnet_guidance_start_var.get().strip(),
                "guidance_end": self.controlnet_guidance_end_var.get().strip(),
            },
            "depth_input": {
                "mode": self.depth_mode_var.get().strip()
                if supported("depth_conditioning")
                else "none",
                "path": self.depth_path_var.get().strip()
                if supported("depth_conditioning")
                else "",
            },
            "output_route": self.output_route_var.get().strip(),
        }
        if supported("motion_profile"):
            state["motion_profile"] = self.motion_profile_var.get().strip()
        if supported("seed"):
            state["seed"] = self.seed_var.get().strip()
        if self._frame_count_labels:
            state["frame_count"] = self._frame_count_labels.get(self.frame_count_var.get())
        if self.smooth_var.get():
            state["interpolation"] = {"enabled": True}
        if bool(visible.get("pose_video", False)):
            state["pose_video_path"] = self.pose_video_var.get().strip()
            # VUX-7: the driver card's length mode (only when it is not the default).  A submission
            # naming it is refused unless the prepared clip was made that way.
            state.update(self._driver_length_fields())
            if for_submission:
                # The prepared record, or a blocker while a preparation is running/failed/stale.
                state.update(self.motion_prep_panel.submission_fields())
                self.alignment_host.refresh()
                aligned = self.alignment_host.submission_fields()
                if aligned:
                    # An applied alignment supersedes the unaligned preparation, never mixes with it; "run it
                    # without" (switched off, failed, stale) keeps that preparation and says what happened.
                    if ALIGN_PREPARED_FIELD in aligned or ALIGN_BLOCKED_FIELD in aligned:
                        state.pop(ALIGN_PREPARED_FIELD, None)
                        state.pop(ALIGN_BLOCKED_FIELD, None)
                    state.update(aligned)
                binding = binding_for_submission(
                    self._library_binding,
                    current_path=str(state["pose_video_path"]),
                    bound_path=self._library_bound_path,
                )
                if binding is not None:
                    state[FIELD_LIBRARY_BINDING] = binding
        if self.workflow_controls_panel.control_names:
            state["operator_controls"] = self.workflow_controls_panel.get_values()
        if for_submission:
            state.update(self._finishing_fields())  # VID-FINISH: per job, never saved with the form
            state.update(self._helper_fields())  # WAN-LORA: per job, never saved with the form
        if for_submission and self._task == TASK_FOLLOW_CLIP:
            waiting = self._driver_block_reason()
            if waiting:  # never queue the unprepared clip while the panel is still preparing it
                state[PREP_BLOCKED_FIELD] = waiting
            state[MOTION_INTENT_FIELD] = self._motion_intent_record("")
            if not state["prompt"]:
                state["prompt"] = DEFAULT_DRIVER_PROMPT  # shown under the prompt before Queue
                state[MOTION_INTENT_FIELD]["basis"]["prompt"] = (
                    "The prompt box was empty: the default was sent."
                )
        if for_submission and self._task == TASK_BETWEEN:
            state[MOTION_INTENT_FIELD] = self._motion_intent_record("")
            if not state["prompt"]:
                state["prompt"] = DEFAULT_BETWEEN_PROMPT  # shown under the prompt before Queue
                state[MOTION_INTENT_FIELD]["basis"]["prompt"] = (
                    "The prompt box was empty: the default was sent."
                )
        phrase = self.motion_intent_panel.phrase_var.get().strip()
        if for_submission and self._task in (TASK_ANIMATE, TASK_CONTINUE):
            # V1-1 (D3, D5): the visible motion phrase is part of the submitted prompt; the preset and the basis of
            # each choice travel as provenance only.
            state["prompt"] = compose_prompt(state["prompt"], phrase)
            state[MOTION_INTENT_FIELD] = self._motion_intent_record(phrase)
        elif not for_submission:
            # VUX-8: while following a driver the field holds the engine's prompt (saved with its controls).
            state["motion_phrase"] = (
                self._motion_words.get("prompt", "").strip()
                if self._task == TASK_FOLLOW_CLIP
                else phrase
            )
            state["motion_preset"] = self._preset_id
        if for_submission:
            state.update(self._rerun_submission_fields(state))
            # N1: Queue on a header that shows the experimental warning is the job's opt-in; it is only ever part of
            # a submission, never saved state.
            state["experimental_opt_in"] = bool(workflow_meta.get("experimental"))
            state.update(self.recipe_host.submission_fields())  # RECIPES-3: provenance only
        else:
            # PR-VID-UX-360: a GUI intent, saved with the form and never part of a job.
            state["task"] = self._task
            # VID-UX-384: layout preferences, saved with the form and never part of a job.
            state["view"] = self._view
            state["show_media"] = bool(self.show_media_var.get())
            state["show_experimental"] = bool(self.show_experimental_var.get())  # N13
        return state

    def restore_video_workflow_state(self, state: dict[str, Any] | None) -> None:
        if not isinstance(state, dict):
            return
        self.recipe_bar.forget()  # a restored form is shown as saved, not as filled from a recipe
        self._refresh_workflow_choices()
        if self._driver_host is not None:
            self._driver_host.release()  # a restored form is shown as saved, never re-prepared by itself
        if hasattr(self, "driver_card"):
            self.driver_card.two_shot.reset()  # VUX-9f: a restore or re-run is one clip until asked
            self.driver_card.whole_driver.reset()  # ANIM-LONG: and neither long nor cached until asked
            self._apply_cache_variant()
        self.select_view(VIEW_EVALUATE if state.get("view") == VIEW_EVALUATE else VIEW_CREATE)
        if "show_media" in state:
            self.show_media_var.set(bool(state.get("show_media")))
        preset = preset_by_id(state.get("motion_preset"))
        self._preset_id = NO_PRESET_ID if preset is None else preset.preset_id
        if "show_experimental" in state:
            self.show_experimental_var.set(bool(state.get("show_experimental")))
        self._restore_task_and_engine(state)
        self._invalidate_experiment_preview()
        self._refresh_queue_gate()
        self._write_source(str(state.get("source_image_path") or ""), origin="saved form")
        self._end_aside = ""
        self.end_anchor_var.set(str(state.get("end_anchor_path") or ""))
        mid_anchors = state.get("mid_anchor_paths") or []
        if isinstance(mid_anchors, str):
            text = mid_anchors
        else:
            text = "; ".join(str(item) for item in mid_anchors if item)
        self.mid_anchors_var.set(text)
        self.motion_profile_var.set(
            str(state.get("motion_profile") or self.motion_profile_var.get())
        )
        self.seed_var.set(str(state.get("seed") or ""))
        camera_intent = dict(state.get("camera_intent") or {})
        controlnet = dict(state.get("controlnet") or {})
        depth_input = dict(state.get("depth_input") or {})
        self.camera_preset_var.set(str(camera_intent.get("preset") or "none"))
        self.camera_strength_var.set(str(camera_intent.get("strength") or 0.35))
        self.controlnet_model_var.set(str(controlnet.get("model") or "depth"))
        self.controlnet_weight_var.set(str(controlnet.get("weight") or 1.0))
        self.controlnet_guidance_start_var.set(str(controlnet.get("guidance_start") or 0.0))
        self.controlnet_guidance_end_var.set(str(controlnet.get("guidance_end") or 1.0))
        self.depth_mode_var.set(str(depth_input.get("mode") or "none"))
        self.depth_path_var.set(str(depth_input.get("path") or ""))
        self.output_route_var.set(str(state.get("output_route") or self.output_route_var.get()))
        self._set_text_value(self.prompt_text, str(state.get("prompt") or ""))
        self._set_text_value(self.negative_prompt_text, str(state.get("negative_prompt") or ""))
        self._source_bundle = None
        self._refresh_workspace_summary()
        self._select_frame_count(state.get("frame_count"))
        interpolation = state.get("interpolation")
        self.smooth_var.set(isinstance(interpolation, dict) and bool(interpolation.get("enabled")))
        self.finish_panel.restore(state.get("finishing"))  # absent in a saved form: all off
        self.helper_loras_panel.restore(state.get("helper_loras"))  # likewise: none chosen
        if self.pose_video_frame.winfo_manager():
            self.pose_video_var.set(str(state.get("pose_video_path") or ""))
        words = str(state.get("motion_phrase") or "")
        if self._task == TASK_FOLLOW_CLIP:
            self._motion_words["prompt"] = words
        else:
            self.motion_intent_panel.phrase_var.set(words)
        controls = state.get("operator_controls")
        self.workflow_controls_panel.set_values(controls)
        if isinstance(controls, Mapping):
            self._pins.pin_all(CONTROL_FIELD_PREFIX + str(name) for name in controls)
        # Restored values are the operator's own: suggestions never replace them (PR-VID-UX-360).
        self._pins.pin_all(_SETTINGS_FIELDS)
        self._apply_suggestions()
        self._refresh_advanced_status()

    def _restore_form_for_storyboard(self, state: dict[str, Any]) -> None:
        """A Storyboard restores the form from any task (Job History opens one), so its task comes too."""

        self.restore_video_workflow_state({**state, "task": TASK_SEQUENCE})
        self.note_source_origin("from the Storyboard")

    def _restore_task_and_engine(self, state: Mapping[str, Any]) -> None:
        """Select the saved engine and its task.  A snapshot without a task keeps the current task when
        the engine can serve it.  A workflow that is no longer installed is shown as saved under the
        plain image-to-video task: it is never swapped for another engine behind the operator's back."""

        saved_id = str(state.get("workflow_id") or "").strip()
        record = self._workflow_map.get(saved_id)
        if not saved_id:
            return
        if record is None:
            if self._task != TASK_BATCH or self._leave_batch_mode():
                self._adopt_task(TASK_ANIMATE)
            self.workflow_var.set(saved_id)
            return
        saved_task = state.get("task") or self._task
        if saved_task == TASK_BATCH and not self._batch_session.active:
            # D2: images are never saved with the form, so a saved "Many images" opens as Prompt-only motion.
            saved_task = TASK_ANIMATE
        task = infer_task(record, saved_task)
        self.select_task(task, pinned_workflow_id=str(record["workflow_id"]))

    def _apply_workflow_capabilities(self, workflow_meta: dict[str, Any]) -> None:
        """Show and enable the inputs declared by the selected workflow."""

        visible = dict(workflow_meta.get("form_visibility") or {})

        def enabled(key: str) -> bool:
            return bool(visible.get(key, True)) if visible else True

        def set_state(widget: Any, on: bool) -> None:
            try:
                widget.configure(state="normal" if on else "disabled")
            except Exception:
                pass

        for widget in (self.end_anchor_entry, self.end_anchor_browse):
            set_state(widget, enabled("end_anchor"))
        for widget in (self.mid_anchors_entry, self.mid_anchors_browse):
            set_state(widget, enabled("mid_anchors"))
        # D7: "Motion profile" is not on the form (no production engine binds it); its value is still only
        # submitted when the engine declares it (PR-VID-192).
        self.motion_label.grid_remove()
        self.motion_combo.grid_remove()
        # VUX-2: Negative shows only for an engine that reads it.
        for negative_widget in (
            self.negative_label,
            self.negative_prompt_text,
            self.negative_hint_label,
        ):
            if enabled("negative_prompt"):
                negative_widget.grid()
            else:
                negative_widget.grid_remove()
        projection = dict(workflow_meta.get("operator_projection") or {})
        self.prompt_label.configure(text=str(projection.get("prompt_label") or "Prompt"))
        self.workflow_controls_panel.apply(workflow_meta.get("operator_controls"))
        self.helper_loras_panel.apply(workflow_meta)
        self._sync_motion_words()
        # Comparison is offered only for controls the selected workflow declares.
        self.experiment_panel.apply_controls(
            workflow_meta.get("operator_controls")
            if self._experiment_controller() is not None
            else None
        )
        if enabled("seed"):
            self.seed_label.grid()
            self.seed_entry.grid()
            set_state(self.seed_entry, True)
        else:
            self.seed_label.grid_remove()
            self.seed_entry.grid_remove()
            self.seed_var.set("")
        self._apply_frame_count_choices(workflow_meta, enabled("frame_count"))
        if bool(visible.get("pose_video", False)):
            self.pose_video_frame.grid()
        else:
            self.pose_video_frame.grid_remove()
            self.pose_video_var.set("")
        # A spec without form_visibility (older or test fixtures) keeps the old show-everything behaviour.
        camera_declared = bool(visible.get("camera_intent", False)) if visible else True
        for row_widget in getattr(self, "_camera_rows", ()):
            if camera_declared:
                row_widget.grid()
            else:
                row_widget.grid_remove()
        conditioning_on = camera_declared or enabled("depth_conditioning")
        for child in self.conditioning_frame.winfo_children():
            set_state(child, conditioning_on)
        if conditioning_on:
            self.conditioning_section.grid()
            self._refresh_conditioning_controls_state()
        else:
            # Camera, depth and ControlNet fields a workflow does not declare are not shown at all.
            self.conditioning_section.grid_remove()
        self.keyframes_section.grid_remove()  # D7: "Keyframes and conditioning" is not on the form
        required_control = any(
            control.get("kind") == "text" and control.get("required")
            for control in workflow_meta.get("operator_controls") or ()
        )
        # Required inputs, and the picker where an experimental engine is authorised, must not hide behind a header.
        # V1-3: following a driver, Queue on the visible warning is the opt-in; the picker stays under Advanced.
        if required_control or (
            workflow_meta.get("experimental")
            and self._task not in (TASK_FOLLOW_CLIP, TASK_BETWEEN, TASK_CONTINUE)
        ):
            self.advanced_section.set_expanded(True)
        self._sync_cards()
        self._refresh_queue_gate()

    def _visible_cards(self) -> tuple[MakeCard, ...]:
        """The cards ``make_modes`` lists for the mode and the selected engine (4.3)."""

        return cards_for(self._task, self._workflow_map.get(self.workflow_var.get().strip(), {}))

    def _sync_cards(self) -> None:
        cards = getattr(self, "_cards", None)
        if cards is not None:
            cards.show(self._visible_cards())

    def visible_card_ids(self) -> tuple[str, ...]:
        """The cards on the Create form now, in screen order."""

        return self._cards.visible_ids

    # ------------------------------------------------------------------ one Queue (VUX-2, 4.9)

    def _queue_route(self) -> str:
        return queue_route(
            self._task, several_images=self._several_images(), variants=self._variants_on()
        )

    # ------------------------------------------------------------------ Try variants (VUX-8, D1)

    def _variants_on(self) -> bool:
        """Vary is set to a control, in a mode that has the card."""

        if not self._experiment_session.enabled or not hasattr(self, "_cards"):
            return False
        return any(card.card_id == "try_variants" for card in self._visible_cards())

    def _variants_block_reason(self) -> str:
        reason = self._queue_block_reason()
        if reason:
            return reason
        if self._two_shot().active:
            return "Try variants does not work with a two-shot clip. Set Vary to Nothing."
        if self._experiment_session.busy:
            return "A step of Try variants is still running."
        if not self._experiment_session.preview_valid:
            return "Preview plan first: it freezes every variant before Queue."
        return ""

    def _batch_queue_reason(self) -> str:
        if self._batch_session.count == 0:
            return "Add images to the list first (Add images… or Folder…)."
        if self._batch_session.busy:
            return "A step of the image list is still running."
        if not self._batch_session.preview_valid:
            return "Preview plan first: it checks every image before Queue."
        return ""

    def _preview_offered(self, route: str) -> bool:
        """Preview plan: for the image list always; otherwise where the mode's run card lists it and the engine
        declares a frozen preview."""

        if route in (ROUTE_BATCH, ROUTE_VARIANTS):
            return True
        if route == ROUTE_CONTINUE:
            return False
        run = next((card for card in self._visible_cards() if card.card_id == RUN_CARD), None)
        listed = run is not None and any(c.control_id == "preview_plan" for c in run.controls)
        meta = self._workflow_map.get(self.workflow_var.get().strip(), {})
        return listed and bool((meta.get("form_visibility") or {}).get("frozen_preview"))

    def _on_queue(self) -> None:
        """The one Queue: the same submission the old Queue button of this mode called, and only that."""

        if self._queue_route() == ROUTE_BATCH:
            self.submission_notice.clear()
            self.batch_panel.queue()
            return
        if self._queue_route() == ROUTE_VARIANTS:
            self.submission_notice.clear()
            self.experiment_panel.queue()
            return
        self._on_submit()

    def _on_preview_plan(self) -> None:
        if self._queue_route() == ROUTE_BATCH:
            self.batch_panel.preview()
            return
        if self._queue_route() == ROUTE_VARIANTS:
            self.experiment_panel.preview()
            self._body_scroll.reveal(self.experiment_panel)
            return
        self._preview_frozen_plan()

    def _on_runtime_chip(self) -> None:
        """Show or hide today's runtime readiness panel under the cards (a check runs when it opens)."""

        strip = self.runtime_readiness_strip
        self.select_view(VIEW_CREATE)
        strip.set_open(not strip.is_open)
        if strip.is_open:
            strip.request_refresh(force=True)
            self._body_scroll.reveal(strip)

    def _run_summary_parts(self) -> list[str]:
        """What the Run summary line says Queue will submit (design 4.9), from the state the submission reads."""

        workflow_id = self.workflow_var.get().strip()
        meta = self._workflow_map.get(workflow_id, {})
        label = self._workflow_id_to_label.get(workflow_id) or workflow_id
        engine = short_engine_name(workflow_id, label) or "No engine"
        parts = [engine + (" ⚠" if meta.get("experimental") else "")]
        policy, frames = self._length_policy(), self._current_frames()
        route = self._queue_route()
        driver = Path(self.pose_video_var.get().strip()).stem
        two_shot = self._two_shot()
        whole = self._whole_driver()
        if two_shot.active:
            engines, length, driver_part = two_shot_summary(
                two_shot,
                driver_name=driver,
                driven_experimental=bool(meta.get("experimental")),
            )
            parts = [engines, length]
        elif whole.active and whole.plan is not None:
            parts.append(
                f"{seconds_text(whole.plan.total_seconds)} in {len(whole.plan.segments)} parts"
            )
        elif route == ROUTE_SEQUENCE:
            shots = self.sequence_panel.shots()
            parts.append(f"{len(shots)} shot" + ("" if len(shots) == 1 else "s"))
            lengths = [
                policy.seconds(shot.frame_count)
                for shot in shots
                if policy is not None and shot.frame_count
            ]
            if shots and len(lengths) == len(shots):
                parts.append(seconds_text(sum(lengths)))
        elif policy is not None and frames is not None:
            length = seconds_text(policy.seconds(frames))
            if route == ROUTE_CONTINUE:
                chosen = self.continue_panel.chosen_index()
                where = "the last frame" if chosen is None else f"frame {chosen + 1}"
                length = f"+{length} from {where}"
            parts.append(length)
        if route == ROUTE_BATCH:
            count = self._batch_session.count
            parts.append(f"{count} clip" + ("" if count == 1 else "s"))
        elif route in (ROUTE_SINGLE, ROUTE_VARIANTS) and self._task in (
            TASK_ANIMATE,
            TASK_FOLLOW_CLIP,
        ):
            if not two_shot.active:
                parts.append(self._summary_aspect(meta))
        if self._task == TASK_BETWEEN:
            start = Path(self.source_image_var.get().strip()).name or "no start image"
            end = Path(self.end_anchor_var.get().strip()).name or "no end image"
            parts.append(f"{start} → {end}")
        preset = preset_by_id(self._preset_id)
        if preset is not None and self._task in (TASK_ANIMATE, TASK_FOLLOW_CLIP, TASK_CONTINUE):
            parts.append(preset.label + (" (changed)" if self._preset_modified() else ""))
        if two_shot.active:
            parts.append(driver_part)
        elif self._task == TASK_FOLLOW_CLIP:
            host = self._driver_host
            parts.extend(
                driver_summary(
                    driver,
                    None if host is None else host.length_view(),
                    mirrored=self.alignment_host.session.applied_mirror,
                )
            )
        if route == ROUTE_CONTINUE:
            opening = getattr(getattr(self, "_continue_host", None), "opening", None)
            clip = getattr(opening, "clip", None)
            title = str(getattr(clip, "storyboard_title", "") or "")
            if title:
                parts.append(f"joins Storyboard '{title}'")
            elif clip is not None:
                joins = "the clip's" if clip.storyboard_id else "a new"
                parts.append(f"joins {joins} Storyboard")
        if self.smooth_var.get():
            parts.append("smoothed" if self._rife_found else "not smoothed: RIFE not found")
        parts.extend(self.finish_panel.summary())
        parts.extend(self.helper_loras_panel.summary())
        if route == ROUTE_VARIANTS:
            panel = self.experiment_panel
            parts.append(f"{panel.variant_count()} variants of {panel.varying}")
        route_value = self.output_route_var.get().strip()
        if route_value and route_value != str(
            self._defaults.get("output_route") or OUTPUT_ROUTE_REPROCESS
        ):
            parts.append(
                f"output to {route_value}"
            )  # D7: the picker is off the form; a saved change is named
        visible = dict(meta.get("form_visibility") or {})
        if not visible or visible.get("seed"):
            seed = self.seed_var.get().strip()
            parts.append(f"seed {seed}" if seed else "new seed")
        return [part for part in parts if part]

    def _summary_aspect(self, meta: Mapping[str, Any]) -> str:
        """The shape the one picture runs at (``3:4``); empty without a readable picture."""

        path = self.source_image_var.get().strip()
        if not path:
            return ""
        _found, size = self._picture("source", path)
        if size is None:
            return ""
        policy = (meta.get("motion_readiness") or {}).get("source_preparation")
        if isinstance(policy, Mapping) and policy:
            try:
                target = resolve_declared_target(policy, *size)[1]
                size = (int(target["width"]), int(target["height"]))
            except (KeyError, TypeError, ValueError):
                pass
        return aspect_label(*size)

    def _refresh_run_summary(self) -> None:
        bar = getattr(self, "_run_summary", None)
        if bar is None or not hasattr(self, "finish_panel") or not hasattr(self, "sequence_panel"):
            return
        bar.set_summary(SUMMARY_SEPARATOR.join(self._run_summary_parts()))

    def _queue_block_reason(self) -> str:
        """Why the selected workflow cannot be queued yet, or an empty string."""

        driver_reason = self._driver_block_reason()
        if driver_reason:
            return driver_reason
        two_shot = self._two_shot()
        if two_shot.active and two_shot.refusal:
            return two_shot.refusal
        if two_shot.active and self._finishing_fields():
            return (
                "Loop, trim and upscale apply to single clips. Turn them off for a two-shot clip."
            )
        whole = self._whole_driver()
        if self._lining_up():
            return "Lining the movement up with your picture..."
        if self._whole_driver_busy:
            return "Preparing the parts of the whole-driver clip..."
        if whole.enabled and whole.refusal:
            return whole.refusal
        if whole.active and self._finishing_fields():
            return "Loop, trim and upscale apply to single clips. Turn them off for a whole-driver clip."
        runtime_reason = self._runtime_readiness_session.block_reason()
        if runtime_reason:
            # The full reason, and what to do about it, opens from the ComfyUI chip beside Queue.
            return (
                runtime_reason
                if len(runtime_reason) <= 120
                else runtime_reason[:117].rstrip() + "... (open the ComfyUI chip)"
            )
        return ""

    def _refresh_queue_gate(self) -> None:
        bar = getattr(self, "_run_summary", None)
        if bar is None or not hasattr(self, "batch_panel"):
            return  # the tab is still being built
        route = self._queue_route()
        # The image list keeps its own gate (a valid preview), as its old Queue did; every other route keeps the
        # selected workflow's (policy, driver, runtime).
        if route == ROUTE_BATCH:
            reason = self._batch_queue_reason()
        elif route == ROUTE_VARIANTS:
            reason = self._variants_block_reason()
        else:
            reason = self._queue_block_reason()
        warning, warning_detail = ("", "") if reason else self._experimental_warning_text()
        bar.set_block(reason or warning, warning_detail or reason)
        bar.set_queue_enabled(not reason)
        bar.show_preview(self._preview_offered(route))
        variants = getattr(self, "experiment_panel", None)
        if variants is not None:
            variants.set_unused(
                "Not used with Several images: Queue makes one clip per image."
                if route == ROUTE_BATCH
                else ""
            )
        strip = getattr(self, "runtime_readiness_strip", None)
        bar.set_runtime_chip(runtime_chip_text(strip.last_view if strip is not None else None))
        self._refresh_run_summary()
        self._refresh_source_card()

    # ------------------------------------------------------------------ lining up at Queue (ALIGN-DEFAULT)

    def _lining_up(self) -> bool:
        return getattr(getattr(self, "alignment_host", None), "lining_up", False) is True

    def _line_up_and_submit(
        self, form_data: dict[str, Any], submit: Callable[[dict[str, Any]], None]
    ) -> None:
        """``submit`` the form, after lining the movement up off the Tk thread unless there is nothing to line up."""

        if not self.alignment_host.line_up_then(form_data, submit):
            submit(form_data)
            return
        self.status_var.set("Lining the movement up with your picture...")
        self._refresh_queue_gate()

    # ------------------------------------------------------------------ two shots (VUX-9f)

    def _two_shot(self) -> TwoShotView:
        """The driver card's option for the form as it is now (nothing before the card is built).

        It is planned and redrawn on every read, so it follows the engine, task, length and Several images."""

        option = getattr(getattr(self, "driver_card", None), "two_shot", None)
        return TwoShotView() if option is None else option.refresh()

    def _two_shot_pairings(self) -> tuple[OfferedPairing, ...]:
        """What may follow the driven shot: only for one driven clip on an engine that passed Stage A."""

        if self._task != TASK_FOLLOW_CLIP or self._several_images():
            return ()
        if self._experiment_controller() is None:
            return ()
        meta = self._workflow_map.get(self.workflow_var.get().strip(), {})
        return offered_pairings(
            str(meta.get("workflow_id") or ""), str(meta.get("workflow_version") or "")
        )

    def _on_two_shot_changed(self) -> None:
        self.submission_notice.clear()
        card = getattr(self, "driver_card", None)
        if (
            card is not None
            and card.two_shot.enabled_var.get()
            and card.whole_driver.enabled_var.get()
        ):
            card.whole_driver.enabled_var.set(
                False
            )  # ANIM-LONG: one long clip or two shots, not both
        self._refresh_queue_gate()

    # ------------------------------------------------------------------ the whole driving video (ANIM-LONG)

    def _whole_driver(self) -> WholeDriverView:
        """The driver card's whole-driver option for the form as it is now (planned and redrawn on every read)."""

        option = getattr(getattr(self, "driver_card", None), "whole_driver", None)
        return WholeDriverView() if option is None else option.refresh()

    def _whole_driver_offers(self) -> tuple[bool, bool]:
        """``(a longer clip is offered, a pose cache is offered)`` for the engine in the form: one driven clip of an
        engine that has a continuation segment and a cache version."""

        if self._task != TASK_FOLLOW_CLIP or self._several_images():
            return False, False
        if self._experiment_controller() is None:
            return False, False
        workflow_id = self.workflow_var.get().strip()
        meta = self._cache_base.get(workflow_id) or self._workflow_map.get(workflow_id, {})
        key = (str(meta.get("workflow_id") or ""), str(meta.get("workflow_version") or ""))
        return continuation_workflow(*key) is not None, cache_variant(*key) is not None

    def _on_whole_driver_changed(self) -> None:
        self.submission_notice.clear()
        card = self.driver_card
        if card.whole_driver.enabled_var.get() and card.two_shot.enabled_var.get():
            card.two_shot.enabled_var.set(False)  # ANIM-LONG: one long clip or two shots, not both
        self._apply_cache_variant()
        self._refresh_queue_gate()

    def _apply_cache_variant(self) -> None:
        """Show the selected engine's pose-cache version in the form while the cache is wanted (and its own otherwise).

        The cache runs the same graph with the WanAnimate2Cache node in a version the picker never lists; the form's
        engine is swapped for it, so the driver is prepared for it and the single clip is queued as it.  A whole-driver
        clip runs its own cache versions and does not need the swap, but the swap is harmless to it."""

        card = getattr(self, "driver_card", None)
        controller = self._experiment_controller()
        if card is None or controller is None:
            return
        current = self.workflow_var.get().strip()
        offered = self._whole_driver_offers()[1]
        wanted = offered and card.whole_driver.cache_wanted
        changed = False
        for workflow_id in list(self._cache_base):
            if workflow_id != current or not wanted:
                self._workflow_map[workflow_id] = self._cache_base.pop(workflow_id)
                changed = True
        if wanted and current not in self._cache_base:
            base = self._workflow_map.get(current)
            target = (
                None
                if base is None
                else cache_variant(str(base.get("workflow_id")), str(base.get("workflow_version")))
            )
            if base is not None and target is not None:
                self._cache_base[current] = base
                self._workflow_map[current] = controller.workflow_record(*target)
                changed = True
        if changed and self._driver_host is not None:
            self._driver_host.replan()  # cheap unless the engine changed: then the driver is prepared for the new one

    def _queue_whole_driver(self, source_image_path: str, view: WholeDriverView) -> None:
        """One sequence job through the whole-driver facade; the driver's parts are prepared off the Tk thread."""

        plan, host, policy = view.plan, self._driver_host, self._length_policy()
        source = None if host is None or policy is None else host.whole_driver_source(policy.fps)
        if plan is None or source is None:
            self._fail(f"Not queued: {view.refusal or 'The driving video has not been read yet.'}")
            return
        form_data = self.get_video_workflow_state(for_submission=True)
        form_data.setdefault("interpolation", {"enabled": False})
        attestation = ask_licence_attestation(self, [plan.segments[0].workflow_id])
        if attestation is None:
            self._fail(NOT_CONFIRMED)
            return
        if attestation:
            form_data[ATTESTATION_KEY] = attestation
        controller = self._experiment_controller()
        cancel = threading.Event()
        lineup_report: dict[str, Any] = {}

        def work() -> WorkOutcome:
            return WorkOutcome(
                value=controller.submit_whole_driver_job(
                    source_image_path=source_image_path,
                    form_data=form_data,
                    plan=plan,
                    start=source.start,
                    convert=source.convert,
                    cover=source.cover,
                    cancel=cancel,
                    lineup_report=lineup_report,
                )
            )

        def done(outcome: WorkOutcome) -> None:
            self._whole_driver_busy = False
            if outcome.error:
                self._fail(f"Not queued: {outcome.error}")
                self._refresh_queue_gate()
                return
            sync = getattr(self.app_controller, "sync_queue_state_after_direct_submission", None)
            if callable(sync):
                sync()
            said = lineup_report.get(OUTCOME_FIELD) or form_data.get(OUTCOME_FIELD)
            message = f"Queued whole-driver clip job {outcome.value}{fallback_sentence(said)}"
            self._end_aside = ""
            self.status_var.set(message)
            self._refresh_workspace_summary()
            self._refresh_queue_gate()
            self.submission_notice.show_queued(message + ".", on_view_queue=self._on_view_queue)

        self._whole_driver_busy = True
        self.status_var.set("Preparing the parts of the whole-driver clip...")
        self._refresh_queue_gate()
        self.driver_card.whole_driver.work_runner().start("video-whole-driver-queue", work, done)

    def _queue_two_shot(self, source_image_path: str, view: TwoShotView) -> None:
        """One sequence job through the VUX-9b facade; the single clip's path is not used."""

        if view.plan is None or view.pairing is None:
            self._fail(f"Not queued: {view.refusal}")
            return
        words = self.driver_card.two_shot.words
        form_data = self.get_video_workflow_state(for_submission=True)
        # The joined clip is smoothed unless the form says otherwise, so "off" has to be said.
        form_data.setdefault("interpolation", {"enabled": False})
        attestation = ask_licence_attestation(
            self, [view.pairing.driven_id, view.pairing.prompt_engine_id]
        )
        if attestation is None:
            self._fail(NOT_CONFIRMED)
            return
        if attestation:
            form_data[ATTESTATION_KEY] = attestation
        plan = view.plan

        def submit(form: dict[str, Any]) -> None:
            try:
                job_id = self._experiment_controller().submit_two_shot_job(
                    source_image_path=source_image_path,
                    form_data=form,
                    plan=plan,
                    prompt_shot_prompt=words,
                )
            except (ValueError, RuntimeError, OSError, KeyError) as exc:
                self._fail(f"Not queued: {exc}")
                self._refresh_queue_gate()
                return
            sync = getattr(self.app_controller, "sync_queue_state_after_direct_submission", None)
            if callable(sync):
                sync()
            message = (
                f"Queued two-shot clip job {job_id}{fallback_sentence(form.get(OUTCOME_FIELD))}"
            )
            self._end_aside = ""
            self.status_var.set(message)
            self._refresh_workspace_summary()
            self._refresh_queue_gate()
            self.submission_notice.show_queued(message + ".", on_view_queue=self._on_view_queue)

        self._line_up_and_submit(form_data, submit)

    def _apply_frame_count_choices(self, workflow_meta: dict[str, Any], enabled: bool) -> None:
        """Offer exactly the legal lengths the selected workflow declares (default selected)."""

        projection = workflow_meta.get("frame_count")
        choices = projection.get("choices") if isinstance(projection, dict) else None
        if not enabled or not choices:
            self._frame_count_labels = {}
            self.frame_count_combo["values"] = []
            self.frame_count_var.set("")
            self.frame_count_frame.grid_remove()
            self.motion_intent_panel.show_duration(False)
            self._refresh_sequence_lengths()
            return
        self._frame_count_labels = {
            _frame_count_label(choice): int(choice["frames"]) for choice in choices
        }
        self.frame_count_combo["values"] = list(self._frame_count_labels)
        self._sync_length_row()
        self.motion_intent_panel.show_duration(True)
        self._select_frame_count(projection.get("default"))
        self._sync_duration()
        self._refresh_sequence_lengths()

    def _refresh_sequence_lengths(self) -> None:
        panel = getattr(self, "sequence_panel", None)
        if panel is not None:
            panel.refresh_lengths()

    def _refresh_frame_count_advisory(self) -> None:
        """Show the selected workflow's advisory when the chosen length is above its advisory threshold."""

        workflow_meta = self._workflow_map.get(self.workflow_var.get().strip(), {})
        selected = self._frame_count_labels.get(self.frame_count_var.get())
        self.frame_count_advisory_var.set(
            frame_count_advisory(workflow_meta.get("frame_count"), selected)
        )

    def _select_frame_count(self, frame_count: Any) -> None:
        for label, count in self._frame_count_labels.items():
            if str(count) == str(frame_count or "").strip():
                self.frame_count_var.set(label)
                return

    def _refresh_workspace_summary(self) -> None:
        workflow_meta = self._workflow_map.get(self.workflow_var.get(), {})
        identity = self._selected_workflow_identity()
        if identity != getattr(self, "_capability_workflow_identity", None):
            self._capability_workflow_identity = identity
            self._follow_engine(workflow_meta)
            kept_length = self._frame_count_labels.get(self.frame_count_var.get())
            with self._pins.applying():  # the form adapting itself is not an operator edit
                self._apply_workflow_capabilities(workflow_meta)
            self._apply_suggestions(kept_length)
            strip = getattr(self, "runtime_readiness_strip", None)
            if strip is not None and self.winfo_ismapped():
                strip.request_refresh()  # a hidden tab probes nothing; showing it does (_on_tab_shown)
        self._sync_source_preview()
        detail = format_workflow_capability_label(workflow_meta)
        if workflow_meta.get("experimental"):
            detail += " Choosing this workflow and selecting Queue authorizes experimental execution for the job."
        self.workflow_detail_var.set(detail)
        summary = summarize_video_workflow_source(
            source_image_path=self.source_image_var.get().strip(),
            workflow_spec=workflow_meta,
            end_anchor_path=self.end_anchor_var.get().strip(),
            mid_anchor_paths=self.mid_anchors_var.get(),
            bundle=self._source_bundle,
        )
        detail = summary.detail.strip()
        headline = summary.headline
        batch_session = getattr(self, "_batch_session", None)
        if batch_session is not None and batch_session.active:
            headline = f"Source: batch of {batch_session.count} image(s)"
        if detail:
            self.source_summary_var.set(f"{headline} | {detail}")
        else:
            self.source_summary_var.set(headline or summary.empty_state)
        workflow_value = self.workflow_var.get().strip() or "none"
        workflow_source = (
            "default"
            if workflow_value == str(self._defaults.get("workflow_id") or "").strip()
            else "selected here"
        )
        output_value = self.output_route_var.get().strip() or OUTPUT_ROUTE_REPROCESS
        output_source = (
            "default"
            if output_value
            == str(self._defaults.get("output_route") or OUTPUT_ROUTE_REPROCESS).strip()
            else "selected here"
        )
        anchor_state = (
            "explicit anchors"
            if (self.end_anchor_var.get().strip() or self.mid_anchors_var.get().strip())
            else "source-only"
        )
        depth_mode = self.depth_mode_var.get().strip() or "none"
        depth_path = (
            Path(self.depth_path_var.get().strip()).name
            if self.depth_path_var.get().strip()
            else ""
        )
        if depth_mode == "upload" and depth_path:
            conditioning_depth = f"depth=upload[{depth_path}]"
        elif depth_mode == "auto":
            conditioning_depth = "depth=auto"
        else:
            conditioning_depth = "depth=off"
        camera_preset = self.camera_preset_var.get().strip() or "none"
        camera_strength = self.camera_strength_var.get().strip() or "0.35"
        camera_summary = (
            "camera=off" if camera_preset == "none" else f"camera={camera_preset}@{camera_strength}"
        )
        control_model = self.controlnet_model_var.get().strip() or "depth"
        control_weight = self.controlnet_weight_var.get().strip() or "1.0"
        guide_start = self.controlnet_guidance_start_var.get().strip() or "0.0"
        guide_end = self.controlnet_guidance_end_var.get().strip() or "1.0"
        control_summary = (
            "controlnet=off"
            if depth_mode == "none"
            else f"controlnet={control_model}@{control_weight}[{guide_start}-{guide_end}]"
        )
        effective_parts = [
            f"workflow={workflow_value} [{workflow_source}]",
            f"output={output_value} [{output_source}]",
            f"anchor plan={anchor_state}",
        ]
        visible = dict(workflow_meta.get("form_visibility") or {})
        if not visible or visible.get("motion_profile", False):
            motion_value = self.motion_profile_var.get().strip() or "gentle"
            motion_source = (
                "default"
                if motion_value == str(self._defaults.get("motion_profile") or "gentle").strip()
                else "selected here"
            )
            effective_parts.append(f"motion={motion_value} [{motion_source}]")
        if not visible or visible.get("seed", False):
            seed_value = self.seed_var.get().strip() or "Random (frozen at admission)"
            effective_parts.append(f"seed={seed_value}")
        if self._frame_count_labels and self.frame_count_var.get():
            policy, frames = self._length_policy(), self._current_frames()
            shown = self.frame_count_var.get()
            if self._task == TASK_FOLLOW_CLIP and policy is not None and frames is not None:
                shown = duration_label(frames, policy)  # V1-3: this task never shows frame counts
            effective_parts.append(f"length={shown}")
        effective_parts.extend(self.workflow_controls_panel.summary_parts())
        panel = getattr(self, "finish_panel", None)
        effective_parts.extend(panel.summary() if panel is not None else [])
        helpers = getattr(self, "helper_loras_panel", None)
        effective_parts.extend(helpers.summary() if helpers is not None else [])
        if (
            not visible
            or visible.get("camera_intent", False)
            or visible.get("depth_conditioning", False)
        ):
            effective_parts.extend((conditioning_depth, camera_summary, control_summary))
        fixed_settings = dict(workflow_meta.get("operator_projection") or {}).get("fixed_settings")
        if isinstance(fixed_settings, dict):
            fixed_text = ", ".join(
                f"{key}={value}" for key, value in fixed_settings.items() if value not in (None, "")
            )
            if fixed_text:
                effective_parts.append(f"fixed: {fixed_text}")
        submitted_seed = self._submitted_effective_settings.get("seed")
        submitted_source = self._submitted_effective_settings.get("source_preparation")
        if submitted_seed is not None:
            effective_parts.append(f"submitted seed={submitted_seed}")
        if isinstance(submitted_source, dict):
            target = dict(submitted_source.get("target_dimensions") or {})
            if target.get("width") and target.get("height"):
                effective_parts.append(f"submitted target={target['width']}x{target['height']}")
        self.effective_settings_var.set("Effective settings: " + " | ".join(effective_parts))
        self.effective_settings_section.set_status(" | ".join(effective_parts[:2])[:72])
        self._refresh_conditioning_status(workflow_meta)
        self._invalidate_experiment_preview()
        readiness_panel = getattr(self, "motion_readiness_panel", None)
        if readiness_panel is not None:
            readiness_panel.request_refresh()  # debounced; the session de-duplicates unchanged inputs
        prep_panel = getattr(self, "motion_prep_panel", None)
        if prep_panel is not None:
            prep_panel.refresh()
        alignment_row = getattr(self, "alignment_row", None)
        if alignment_row is not None:
            alignment_row.refresh()
        self._refresh_advanced_status()
        self._refresh_suggested_line()
        host = getattr(self, "_driver_host", None)
        if host is not None:
            host.replan()  # cheap unless the driver, source or engine changed

    def _refresh_advanced_status(self) -> None:
        """Collapsed-header hints: say so when a closed section holds something the operator set."""

        section = getattr(self, "advanced_section", None)
        if section is None or not hasattr(self, "details_section"):
            return
        # Advanced speaks for what it holds: the seed, the things to avoid and the engine's own settings.
        words = CONTROL_FIELD_PREFIX + MOTION_PROMPT_CONTROL
        modified = bool(self._pins.pinned & {FIELD_SEED, FIELD_NEGATIVE}) or any(
            field.startswith(CONTROL_FIELD_PREFIX) and field != words for field in self._pins.pinned
        )
        helpers = getattr(self, "helper_loras_panel", None)
        modified = modified or (helpers is not None and helpers.value() is not None)
        section.set_status("modified" if modified else "", active=modified)
        finish = ", ".join(self.finish_panel.summary())
        self.finish_section.set_status(finish, active=bool(finish))
        keyframes: list[str] = []
        if self.end_anchor_var.get().strip():
            keyframes.append("end anchor")
        if self.mid_anchors_var.get().strip():
            keyframes.append("mid anchors")
        self.keyframes_section.set_status(
            ("set: " + ", ".join(keyframes)) if keyframes else "", active=bool(keyframes)
        )
        # D7: the output route is off the form; a changed one is named on the Run summary instead.
        self.details_section.set_status("")

    # ------------------------------------------------------------------ task (PR-VID-UX-360)

    def current_task(self) -> str:
        return self._task

    def select_task(self, task_id: str, *, pinned_workflow_id: str = "") -> bool:
        """Switch to ``task_id``: pick its engine, fill unpinned settings, show only its inputs.

        Returns False, changing nothing, when no installed workflow can serve the task or a batch step is
        still running.  It never records experimental consent: only the picker's own selection does."""

        if task_id not in {task.task_id for task in TASKS}:
            return False
        before = self._task
        leaves_list = (self._task == TASK_BATCH and task_id != TASK_BATCH) or (
            self._batch_session.active and task_id not in SEVERAL_IMAGES_TASKS
        )
        if leaves_list and not self._leave_batch_mode():
            self.task_selector.set_task(self._task)
            return False
        current = self.workflow_var.get().strip()
        if FIELD_ENGINE in self._pins.pinned and current:
            self._engine_by_task[self._task] = (
                current  # the operator's pick for the task being left
            )
        pinned = pinned_workflow_id or self._engine_by_task.get(task_id, "")
        if not pinned and FIELD_ENGINE in self._pins.pinned:
            pinned = current
        choice = choose_workflow(task_id, self._offered_records(pinned), pinned)
        if choice is None:
            self.task_selector.set_task(self._task)
            self.status_var.set(NO_ENGINE_MESSAGE)
            return False
        self._adopt_task(task_id)
        # The engine counts as the operator's own only when it is the one they picked for this task.
        if pinned and choice.workflow_id == pinned:
            self._pins.pinned.add(FIELD_ENGINE)
        else:
            self._pins.pinned.discard(FIELD_ENGINE)
        if choice.workflow_id != self.workflow_var.get().strip():
            with self._pins.applying():
                self.workflow_var.set(choice.workflow_id)  # capabilities and suggestions follow
        else:
            self._apply_suggestions()
        self._refresh_advanced_status()
        if task_id != before:
            self.recipe_bar.forget()  # the line named the form that was left
        return True

    def _on_task_selected(self, task_id: str) -> bool:
        return self.select_task(task_id)

    def _follow_engine(self, workflow_meta: Mapping[str, Any]) -> None:
        """An engine chosen some other way (a restore, a handoff) brings its task with it."""

        if self._pins.is_applying or not workflow_meta.get("workflow_id"):
            return
        if not eligible_workflows(self._task, [workflow_meta]):
            self._adopt_task(infer_task(workflow_meta))

    def _adopt_task(self, task_id: str) -> None:
        previous, self._task = self._task, task_id
        self.task_selector.set_task(task_id)
        if (previous == TASK_FOLLOW_CLIP) != (task_id == TASK_FOLLOW_CLIP):
            self._swap_motion_words(to_driver=task_id == TASK_FOLLOW_CLIP)
        if previous == TASK_FOLLOW_CLIP and task_id != TASK_FOLLOW_CLIP:
            # Nothing tied to a driving clip may travel with an engine that does not take one.
            with self._pins.applying():
                self.pose_video_var.set("")
            self._library_binding = None
            self._library_bound_path = ""
            self._motion_prep_session.clear()
            self.motion_prep_panel.refresh()
            self.alignment_host.discard()
            if self._driver_host is not None:
                self._driver_host.release()
            self.driver_card.two_shot.reset()
            self.driver_card.whole_driver.reset()
            self._apply_cache_variant()
        if task_id == TASK_FOLLOW_CLIP:
            if previous != TASK_FOLLOW_CLIP and self._driver_host is not None:
                self._driver_host.requested_seconds = preset_duration_seconds(
                    preset_by_id(self._preset_id)
                )
            self.follow_clip_frame.grid()
            self.follow_clip_tools.grid()
        else:
            self.follow_clip_frame.grid_remove()
            self.follow_clip_tools.grid_remove()
        if task_id == TASK_SEQUENCE:
            self.sequence_panel.grid()
        else:
            self.sequence_panel.grid_remove()
        if task_id == TASK_CONTINUE:
            self.continue_panel.grid()
            # What you see is what runs: Queue continues the clip frame, so a typed picture is not accepted here.
            self.source_image_entry.configure(state="readonly")
            self.source_hint_label.grid()
        else:
            self.continue_panel.grid_remove()
            self.source_image_entry.configure(state="normal")
            self.source_hint_label.grid_remove()
        self._sync_motion_words()
        if task_id == TASK_BETWEEN:
            self.end_image_frame.grid()
            self.keyframes_section.grid_remove()
        else:
            self.end_image_frame.grid_remove()
        self._set_end_image_aside(previous, task_id)
        if task_id == TASK_BATCH:
            # The saved "Many images" task is Prompt-only with Several images.
            self.several_images_var.set(True)
        elif task_id not in SEVERAL_IMAGES_TASKS and not self._batch_session.active:
            self.several_images_var.set(False)
        plan = getattr(self, "plan_preview_panel", None)
        if plan is not None and previous != task_id:
            plan.dismiss()
        self._sync_length_row()
        self._sync_duration()
        self._sync_batch_strip()
        self._sync_engine_choices()
        self._sync_cards()
        self._refresh_queue_gate()
        readiness = getattr(self, "motion_readiness_panel", None)
        if readiness is not None:
            readiness.render()

    # ------------------------------------------------------------------ motion words (VUX-8)

    def _motion_words_field(self) -> str:
        """Which pin the Motion words hold: the engine's prompt while following a driver, else the phrase."""

        if self._task == TASK_FOLLOW_CLIP:
            return CONTROL_FIELD_PREFIX + MOTION_PROMPT_CONTROL
        return FIELD_MOTION_PHRASE

    def _swap_motion_words(self, *, to_driver: bool) -> None:
        """One field, one text per family: a driver engine's prompt never travels into a prompt, or back."""

        old, new = ("prompt", "driver") if to_driver else ("driver", "prompt")
        variable = self.motion_intent_panel.phrase_var
        self._motion_words[old] = variable.get()
        with self._pins.applying():
            variable.set(self._motion_words.get(new, ""))

    def _sync_motion_words(self) -> None:
        """Motion words and Movement chips for the mode; following a driver, only for an engine with a prompt."""

        meta = self._workflow_map.get(self.workflow_var.get().strip(), {})
        declared = any(
            control.get("name") == MOTION_PROMPT_CONTROL
            for control in meta.get("operator_controls") or ()
        )
        driver = self._task == TASK_FOLLOW_CLIP
        self.motion_intent_panel.show_mode(
            phrase=self._task in (TASK_ANIMATE, TASK_CONTINUE) or (driver and declared),
            preset=self._task in (TASK_ANIMATE, TASK_FOLLOW_CLIP, TASK_CONTINUE),
            sends=self._task == TASK_BETWEEN,
            hint=VIDEO_WORKFLOW_CONTROL_COPY[MOTION_PROMPT_CONTROL][1] if driver else "",
        )

    def _set_end_image_aside(self, previous: str, task_id: str) -> None:
        """VUX-3: the end image never travels to another mode; it comes back with Start & end image until a queue."""

        if previous == TASK_BETWEEN and task_id != TASK_BETWEEN:
            self._end_aside = self.end_anchor_var.get().strip()
            if self._end_aside:
                with self._pins.applying():
                    self.end_anchor_var.set("")
        elif task_id == TASK_BETWEEN and previous != TASK_BETWEEN:
            if self._end_aside and not self.end_anchor_var.get().strip():
                with self._pins.applying():
                    self.end_anchor_var.set(self._end_aside)
            self._end_aside = ""

    def _sync_batch_strip(self) -> None:
        """The One image | Several images switch shows where Several images applies (D2: Prompt-only and Follow a
        driving video, where many images can share one clip; the saved batch task is Prompt-only) and whenever a list
        is in force; the list shows while the switch is on Several images."""

        panel = getattr(self, "batch_panel", None)
        switch = getattr(self, "source_mode_switch", None)
        if panel is None or switch is None:
            return
        offered = self._task in SEVERAL_IMAGES_TASKS or self._batch_session.active
        if offered:
            switch.grid()
        else:
            switch.grid_remove()
        if offered and self._several_images():
            panel.grid()
        else:
            panel.grid_remove()

    def _sync_engine_choices(self) -> None:
        """Offer only the engines that can serve the task; disable a task no engine can serve."""

        if not hasattr(self, "task_selector"):
            return
        # N13: only offered engines (Show experimental decides the unrated arms), plus the selected one.
        records = self._offered_records(self.workflow_var.get().strip())
        eligible = {record["workflow_id"] for record in eligible_workflows(self._task, records)}
        self.workflow_combo["values"] = [
            label
            for label, workflow_id in self._workflow_label_to_id.items()
            if workflow_id in eligible
        ]
        self.task_selector.set_availability(
            {
                task.task_id: "" if choose_workflow(task.task_id, records) else NO_ENGINE_MESSAGE
                for task in TASKS
            }
        )

    def _offered_records(self, *keep: str) -> list[dict[str, Any]]:
        """N13: the records the picker offers now, plus ``keep`` (a selected or pinned engine stays offered)."""

        records = list(self._workflow_map.values())
        show = bool(self.show_experimental_var.get())
        offered = offered_workflow_ids(records, show_experimental=show, keep=keep)
        return [record for record in records if record["workflow_id"] in offered]

    def _rife_available(self) -> bool:
        getter = getattr(self._experiment_controller(), "rife_available", None)
        return bool(getter()) if callable(getter) else False  # the controller's check never raises

    def _apply_suggestions(self, kept_length: int | None = None) -> None:
        """Fill every setting the operator has not edited from what the engine declares, with reasons."""

        workflow_meta = self._workflow_map.get(self.workflow_var.get().strip(), {})
        self._suggestion_notes = []
        reasons: list[str] = []
        if workflow_meta.get("workflow_id"):
            self._rife_found = self._rife_available()
            suggestions = suggest_settings(
                self._task, workflow_meta, rife_available=self._rife_found
            )
            # V1-1: the motion preset is one more suggestion source, through the same pins.
            overlay, intent_notes = intent_suggestions(self._task, self._preset_id, workflow_meta)
            suggestions.update(overlay)
            if (
                self._task == TASK_FOLLOW_CLIP
                and self._driver_host is not None
                and self._driver_host.engaged
            ):
                suggestions.pop(FIELD_LENGTH, None)  # V1-3: the length follows the driver
            if kept_length is None:
                kept_length = self._frame_count_labels.get(self.frame_count_var.get())
            values, notes = reconcile(
                {FIELD_LENGTH: kept_length}, self._pins.pinned, suggestions, workflow_meta
            )
            with self._pins.applying():
                if FIELD_LENGTH in self._pins.pinned and FIELD_LENGTH not in values:
                    self._select_frame_count(
                        kept_length
                    )  # an engine change reset it to the default
                for field, value in values.items():
                    self._write_suggested(field, value)
            self._suggestion_notes = notes + intent_notes
            self._suggestion_basis = {
                field: suggestion.reason for field, suggestion in suggestions.items()
            }
            records = list(self._workflow_map.values())
            automatic = choose_workflow(self._task, records)
            if automatic is not None and automatic.workflow_id == workflow_meta["workflow_id"]:
                reasons.append(f"Engine: {automatic.reason}")
                self._suggestion_basis[FIELD_ENGINE] = automatic.reason
            else:
                reasons.append("Engine: Your choice.")
            reasons.extend(
                f"{_settings_title(field)}: "
                + ("Your choice." if field in self._pins.pinned else suggestion.reason)
                for field, suggestion in suggestions.items()
            )
        self.suggestion_reasons_var.set("\n".join(reasons))
        self._refresh_suggested_line()
        if self._driver_host is not None:
            self._driver_host.replan()

    def _write_suggested(self, field: str, value: Any) -> None:
        if field == FIELD_LENGTH:
            self._select_frame_count(value)
        elif field == FIELD_MOTION:
            self.motion_profile_var.set(str(value))
        elif field == FIELD_SMOOTH:
            self.smooth_var.set(bool(value))
        elif field == FIELD_SEED:
            self.seed_var.set(str(value))
        elif field == FIELD_NEGATIVE:
            self._set_text_value(self.negative_prompt_text, str(value))
        elif field == FIELD_MOTION_PHRASE:
            self.motion_intent_panel.phrase_var.set(str(value))
        elif field.startswith(CONTROL_FIELD_PREFIX):
            name = field.removeprefix(CONTROL_FIELD_PREFIX)
            self.workflow_controls_panel.set_values({name: _control_text(value)})

    def _refresh_suggested_line(self) -> None:
        """The Movement status and Reset, the "Sends:" line, the notes and the Run summary."""

        notes_label = getattr(self, "settings_notes_label", None)
        if notes_label is None:
            return
        self._refresh_composed()
        self._refresh_preset_status()
        smooth = bool(self.smooth_var.get())
        notes = [
            *self._suggestion_notes,
            smoothing_warning(
                self._task,
                smooth and FIELD_SMOOTH in self._pins.pinned,
                rife_available=self._rife_found,
            ),
        ]
        self.settings_notes_var.set("\n".join(str(note) for note in notes if note))
        if self.settings_notes_var.get():
            notes_label.grid()
        else:
            notes_label.grid_remove()
        self._refresh_run_summary()

    # ------------------------------------------------------------------ motion intent (V1-1)

    def _length_policy(self) -> LengthPolicy | None:
        if not self._frame_count_labels:
            return None
        meta = self._workflow_map.get(self.workflow_var.get().strip(), {})
        return length_policy(meta.get("frame_count"))

    def _current_frames(self) -> int | None:
        return self._frame_count_labels.get(self.frame_count_var.get())

    def _sync_duration(self) -> None:
        """Show the selected legal length as seconds (and its frames); writing the display is never an edit."""

        policy, frames = self._length_policy(), self._current_frames()
        if policy is None or frames is None:
            self._duration_shown = ""
            self.motion_intent_panel.set_duration("", "", "", ())
            return
        if self._task == TASK_FOLLOW_CLIP:
            self._sync_driver_duration(policy, frames)
            return
        choice = choice_for_frames(frames, policy)
        options = [option.label for option in duration_options(policy)]
        self._duration_shown = duration_label(frames, policy)
        self.motion_intent_panel.set_duration(
            self._duration_shown, choice.line(), choice.advisory, options
        )

    def _sync_driver_duration(self, policy: LengthPolicy, frames: int) -> None:
        """V1-3: the duration of a driven clip, in seconds only; what the driver allows is said beside it."""

        host = self._driver_host
        requested = None if host is None else host.requested_seconds
        clip = self.pose_video_var.get().strip()
        whole = requested is None and (not clip or (host is not None and host.engaged))
        self._duration_shown = WHOLE_MOVEMENT_LABEL if whole else duration_label(frames, policy)
        status = host.status() if host is not None else ""
        if not clip:
            status = "Choose a driving video: the clip follows its movement."
        options = [WHOLE_MOVEMENT_LABEL, *(option.label for option in duration_options(policy))]
        self.motion_intent_panel.set_duration(self._duration_shown, "", status, options)
        card = getattr(self, "driver_card", None)
        if card is not None:
            card.refresh()  # VUX-7: the choices and timeline follow the length

    def _on_duration_entered(self, text: str) -> None:
        """The operator chose or typed a duration: the nearest legal length becomes their (pinned) length."""

        policy = self._length_policy()
        if policy is None:
            return
        if self._task == TASK_FOLLOW_CLIP:
            self._on_driver_duration(text, policy)
            return
        try:
            seconds = parse_seconds(text)
            choice = frames_for_duration(seconds, policy)
        except ValueError as exc:
            self.status_var.set(str(exc))
            self._sync_duration()
            return
        if choice.frames == self._current_frames():
            self._sync_duration()  # the same length again is not an edit
            return
        self._requested_seconds = (seconds, choice.frames)
        self._select_frame_count(choice.frames)

    def _on_driver_duration(self, text: str, policy: LengthPolicy) -> None:
        """ "Whole movement" or seconds; the driver then decides how much of it fits."""

        host = self._driver_host
        if host is None or text == self._duration_shown:
            return  # leaving the box unchanged is not a choice
        seconds: float | None = None
        if text.strip().lower() != WHOLE_MOVEMENT_LABEL.lower():
            try:
                seconds = parse_seconds(text)
                chosen = frames_for_duration(seconds, policy).frames
            except ValueError as exc:
                self.status_var.set(str(exc))
                self._sync_duration()
                return
        else:
            chosen = policy.default
        with self._pins.applying():
            self._select_frame_count(
                chosen
            )  # without a driver this is the length; with one it is re-fitted
        card = getattr(self, "driver_card", None)
        if card is not None:
            card.two_shot.operator_chose_length()  # a chosen length is never clamped by the two-shot option
        host.set_duration(seconds)
        self._sync_duration()

    def _on_preset_chosen(self, label: str) -> None:
        preset = preset_by_label(label)
        self._preset_id = NO_PRESET_ID if preset is None else preset.preset_id
        if self._task == TASK_FOLLOW_CLIP:
            self._apply_driver_preset(preset)
            return
        self._apply_suggestions()

    def _apply_driver_preset(self, preset: Any) -> None:
        """V1-3: a preset sets the motion controls and how long the clip should be; edited controls are kept."""

        if preset is None:
            meta = self._workflow_map.get(self.workflow_var.get().strip(), {})
            defaults = {
                control["name"]: ""
                if control.get("kind") == "text"
                else _control_text(control.get("default"))
                for control in meta.get("operator_controls") or ()
                if control["name"] in _PRESET_CONTROLS
                and CONTROL_FIELD_PREFIX + control["name"] not in self._pins.pinned
            }
            with self._pins.applying():
                self.workflow_controls_panel.set_values(defaults)
        host = self._driver_host
        if host is not None:
            card = getattr(self, "driver_card", None)
            if card is not None:
                card.two_shot.operator_chose_length()
            host.requested_seconds = preset_duration_seconds(preset)
        self._apply_suggestions()
        if host is not None:
            host.engage()
        self._sync_duration()

    def _preset_modified(self) -> bool:
        meta = self._workflow_map.get(self.workflow_var.get().strip(), {})
        preset = preset_by_id(self._preset_id)
        if self._task == TASK_FOLLOW_CLIP:
            host = self._driver_host
            if (
                preset is not None
                and host is not None
                and host.requested_seconds != preset_duration_seconds(preset)
            ):
                return True
            values = self.workflow_controls_panel.get_values()
            current_controls = {
                CONTROL_FIELD_PREFIX + name: value for name, value in values.items()
            }
            return preset_is_modified(preset, INTENT_FOLLOW_DRIVER, meta, current_controls)
        current = {
            FIELD_LENGTH: self._current_frames(),
            FIELD_MOTION_PHRASE: self.motion_intent_panel.phrase_var.get(),
        }
        return preset_is_modified(preset_by_id(self._preset_id), INTENT_PROMPT_ONLY, meta, current)

    def _refresh_preset_status(self) -> None:
        panel = self.motion_intent_panel
        preset = preset_by_id(self._preset_id)
        if preset is None:
            panel.set_preset(NO_PRESET_LABEL, "")
            panel.show_reset(bool(self._pins.pinned))
            return
        modified = self._preset_modified()
        side = preset.follow_driver if self._task == TASK_FOLLOW_CLIP else preset.prompt_only
        changed = f"{preset.label} (changed)." if modified else ""
        panel.set_preset(
            preset.label, " ".join(part for part in (changed, side.basis, side.warning) if part)
        )
        panel.show_reset(modified or bool(self._pins.pinned))

    def _refresh_composed(self) -> None:
        """Preview of the prompt that is sent, whenever a motion phrase is added to it (D3)."""

        phrase = self.motion_intent_panel.phrase_var.get().strip()
        prompt = self.prompt_text.get("1.0", "end").strip()
        default = {
            TASK_FOLLOW_CLIP: DEFAULT_DRIVER_PROMPT,
            TASK_BETWEEN: DEFAULT_BETWEEN_PROMPT,
        }.get(self._task)
        if default:
            self.motion_intent_panel.set_composed("" if prompt else default)
            return
        shown = phrase and self._task in (TASK_ANIMATE, TASK_CONTINUE)
        self.motion_intent_panel.set_composed(compose_prompt(prompt, phrase) if shown else "")

    def _motion_intent_record(self, phrase: str) -> dict[str, Any]:
        policy, frames = self._length_policy(), self._current_frames()
        duration = None
        if policy is not None and frames is not None:
            typed = self._requested_seconds
            requested = typed[0] if typed is not None and typed[1] == frames else None
            if self._task == TASK_FOLLOW_CLIP:
                requested = (
                    None if self._driver_host is None else self._driver_host.requested_seconds
                )
            duration = choice_for_frames(frames, policy, requested)
        basis = {
            field: "Your choice." if field in self._pins.pinned else reason
            for field, reason in self._suggestion_basis.items()
        }
        if FIELD_ENGINE in self._pins.pinned or FIELD_ENGINE not in basis:
            basis[FIELD_ENGINE] = "Your choice."
        return motion_intent_record(
            intent=self._task,
            preset=preset_by_id(self._preset_id),
            preset_modified=self._preset_modified(),
            motion_phrase=phrase,
            duration=duration,
            basis=basis,
        )

    @property
    def motion_ai_host(self) -> MotionAiHost:
        host = getattr(self, "_motion_ai_host", None)
        if host is None:
            panel = self.motion_intent_panel
            host = self._motion_ai_host = MotionAiHost(
                self,
                ai=lambda: getattr(self.app_controller, "ai_assist", None),
                source=self.source_image_var.get,
                prompt=lambda: self.prompt_text.get("1.0", "end"),
                phrase_var=panel.phrase_var,
                pins=self._pins,
                pin_field=self._motion_words_field,
                on_status=self.status_var.set,
                on_busy=panel.set_suggest_busy,
                on_undo_available=panel.show_undo,
            )
        return host

    def use_recipe(self, recipe_id: str) -> None:
        """Use in Video: show the form the recipe was made for and fill it from the recipe's newest revision.

        Fills the form only; nothing is queued."""

        self.recipe_bar.use(recipe_id)

    def _manage_recipes(self, recipe_id: str) -> None:
        """Manage recipes...: the Recipes tab, on ``recipe_id`` when the form was filled from one."""

        window = getattr(self.app_controller, "main_window", None)
        show = getattr(window, "show_recipe", None)
        if callable(show):
            show(recipe_id)
        else:
            self.status_var.set("The Recipes tab is not available here.")

    @property
    def motion_ideas_host(self) -> MotionIdeasHost:
        """MOTION-PROMPTS: Motion ideas and the star beside the Motion field."""

        host = getattr(self, "_motion_ideas_host", None)
        if host is None:
            app = self.app_controller

            def source() -> Any:
                return None if app is None else motion_prompt_source_for(app)

            host = self._motion_ideas_host = MotionIdeasHost(
                self,
                source=source,
                ai=lambda: getattr(self.app_controller, "ai_assist", None),
                picture=self.source_image_var.get,
                prompt=lambda: self.prompt_text.get("1.0", "end"),
                phrase_var=self.motion_intent_panel.phrase_var,
                on_status=self.status_var.set,
            )
        return host

    # ------------------------------------------------------------------ follow a driving video (V1-3)

    def _read_driver_inputs(self) -> DriverInputs:
        session = getattr(self, "_batch_session", None)
        return DriverInputs(
            active=self._task == TASK_FOLLOW_CLIP,
            clip_path=self.pose_video_var.get().strip(),
            source_path=self.source_image_var.get().strip(),
            record=self._workflow_map.get(self.workflow_var.get().strip(), {}),
            batch=bool(session is not None and session.active),
        )

    def _apply_driver_frames(self, frames: int) -> None:
        with (
            self._pins.applying()
        ):  # the driver's length is the form adapting, not an operator edit
            self._select_frame_count(frames)

    def _driver_length_fields(self) -> dict[str, Any]:
        mode, lead_in_s = self.motion_prep_panel.length_choice(self.pose_video_var.get().strip())
        if mode == LENGTH_FIT_DRIVER:
            return {}
        fields: dict[str, Any] = {DRIVER_LENGTH_MODE_FIELD: mode}
        if lead_in_s is not None:
            fields[DRIVER_LEAD_IN_FIELD] = lead_in_s
        return fields

    def _driver_block_reason(self) -> str:
        host = getattr(self, "_driver_host", None)
        return "" if host is None else host.block_reason()

    def _refresh_driver_view(self) -> None:
        self._sync_duration()
        self._refresh_queue_gate()
        self._refresh_suggested_line()

    def _sync_length_row(self) -> None:
        """VUX-2: one Length, in seconds (the Duration); the raw frame-count list is not on the form."""

        self.frame_count_frame.grid_remove()

    def _on_driver_typed(self, _event: Any = None) -> None:
        self._driver_typed = True

    def _on_driver_entered(self, _event: Any = None) -> None:
        """A path typed or pasted into the driver field was committed (Return or leaving the field)."""

        if self._driver_typed and self._driver_host is not None:
            self._driver_typed = False
            self._driver_host.choose(self.pose_video_var.get())
            self._sync_duration()

    # ------------------------------------------------------------------ continue a clip (V1-6)

    @property
    def continue_host(self) -> ContinueClipHost:
        host = getattr(self, "_continue_host", None)
        if host is None:
            host = self._continue_host = ContinueClipHost(
                self,
                service=lambda: self.app_controller.get_video_workflow_controller().storyboards,
                on_opened=lambda opening: apply_continuation(self, opening),
                on_queued=self._on_continue_queued,
                on_refused=self._fail,
                on_status=self.status_var.set,
            )
        return host

    def open_continue(self, job_id: str) -> None:
        """Continue a finished clip: read it on a worker, then fill the form (nothing is queued)."""

        if not self._leave_batch_mode() or not self.select_task(TASK_CONTINUE):
            return
        self.select_view(VIEW_CREATE)
        self.submission_notice.clear()
        self.continue_panel.clear("Reading the clip...")
        self.continue_host.open(job_id)

    def _on_continue_frame(self, path: str) -> None:
        self._write_source(path, origin="the clip's chosen frame")
        self._refresh_workspace_summary()

    def _continue_as_prompt_only(self) -> None:
        frame = self.source_image_var.get().strip()
        if frame and self.select_task(TASK_ANIMATE):
            self.set_source_image_path(
                frame,
                status_message="The clip's last frame starts a new clip, outside any Storyboard.",
                origin="the clip's frame",
            )

    def _continue_to_picture(self) -> None:
        frame = self.source_image_var.get().strip()
        if frame and self.select_task(TASK_BETWEEN):
            self.set_source_image_path(
                frame,
                status_message="Choose the end image. This clip is made on its own, outside any Storyboard.",
                origin="the clip's frame",
            )

    def _on_continue_queued(self, result: Any) -> None:
        message = f"Queued continuation job {', '.join(result.job_ids)} in Storyboard '{result.tree.title}'"
        self._end_aside = ""
        self.status_var.set(message)
        self.submission_notice.show_queued(message + ".", on_view_queue=self._on_view_queue)

    # ------------------------------------------------------------------ re-run with tweaks (V1-2)

    @property
    def rerun_host(self) -> RerunHost:
        host = getattr(self, "_rerun_host", None)
        if host is None:
            host = self._rerun_host = RerunHost(
                self,
                repository=lambda: getattr(
                    getattr(self.app_controller, "job_service", None), "history_store", None
                ),
                on_opened=self.apply_rerun,
                on_refused=self._fail,
                on_status=self.status_var.set,
            )
        return host

    def open_rerun(self, job_id: str) -> None:
        """Re-run with tweaks: read the finished job on a worker, then fill the form from it (nothing is queued)."""

        self.rerun_host.open(job_id)

    def apply_rerun(self, opening: RerunOpening) -> None:
        """Fill the form from a finished job (every value pinned, a new random seed); Queue builds a new NJR with
        lineage to it through the normal builder."""

        if not self._leave_batch_mode():
            return
        self.select_view(VIEW_CREATE)
        self.submission_notice.clear()
        self.restore_video_workflow_state(dict(opening.form))
        self.note_source_origin(f"re-run of job {opening.snapshot.job_id[:8]}")
        self._rerun = opening
        message = (
            f"Re-run with tweaks of job {opening.snapshot.job_id}: change what you like, then Queue "
            "(a new random seed is used)."
        )
        binding, driver = opening.snapshot.driver, opening.driver
        if binding is not None and driver is not None:
            settings = binding.settings
            requested = settings.get("requested") if isinstance(settings, Mapping) else None
            start = (requested or {}).get("start") if isinstance(requested, Mapping) else None
            end = (requested or {}).get("end") if isinstance(requested, Mapping) else None
            self.motion_prep_panel.set_window(
                start=float(start) if isinstance(start, int | float) else 0.0,
                end=float(end) if isinstance(end, int | float) else None,
                convert=settings.get("fps_conversion") == "workflow_rate",
                length=binding.length_fields,
            )
            if driver.action == DRIVER_REPREPARE:
                self.motion_prep_panel.prepare()
                message += f" {driver.reason}"
            elif driver.prepared is not None and not binding.aligned:
                self.motion_prep_panel.adopt_record(driver.prepared, driver.reason)
            elif driver.prepared is not None:
                message += " The aligned driving clip is reused while the length stays the same."
            self._sync_duration()  # VUX-7: the card shows the restored length choice
        self.status_var.set(message)

    def _rerun_submission_fields(self, state: Mapping[str, Any]) -> dict[str, Any]:
        """The lineage (and an aligned clip the re-run reuses) while the form still starts from that job's source."""

        opening = self._rerun
        if opening is None or self.source_image_var.get().strip() != str(
            opening.form.get("source_image_path") or ""
        ):
            return {}
        fields: dict[str, Any] = {}
        binding, driver = opening.snapshot.driver, opening.driver
        if (
            binding is not None
            and binding.aligned
            and driver is not None
            and driver.action == DRIVER_REUSE
            and driver.prepared is not None
            and ALIGN_PREPARED_FIELD not in state
            and OUTCOME_FIELD not in state
            and state.get("pose_video_path") == binding.path
        ):
            if state.get("frame_count") == opening.snapshot.frame_count:
                fields[ALIGN_PREPARED_FIELD] = dict(driver.prepared)
            else:
                fields.update(
                    outcome_fields(
                        OUTCOME_STALE,
                        f"The lined-up driving clip was made for {opening.snapshot.frame_count} frames.",
                    )
                )
        form = {
            **self.get_video_workflow_state(),
            **self._finishing_fields(),
            **self._helper_fields(),
        }
        edits = rerun_edits(opening.snapshot, form)
        fields[RERUN_LINEAGE_FIELD] = rerun_lineage(opening.snapshot, edits)
        return fields

    def _finishing_fields(self) -> dict[str, Any]:
        panel = getattr(self, "finish_panel", None)
        value = panel.value() if panel is not None else None
        return {} if value is None else {"finishing": value}

    def _helper_fields(self) -> dict[str, Any]:
        panel = getattr(self, "helper_loras_panel", None)
        value = panel.value() if panel is not None else None
        return {} if value is None else {"helper_loras": value}

    def _on_finishing_changed(self) -> None:
        self._refresh_workspace_summary()
        self._refresh_queue_gate()

    def _toggle_settings(self) -> None:
        self.advanced_section.toggle()

    def _toggle_reasons(self) -> None:
        """Show or hide why the suggested settings were chosen (the reasons are text, not controls)."""

        if self.reasons_label.winfo_manager():
            self.reasons_label.grid_remove()
        else:
            self.reasons_label.grid()

    # ------------------------------------------------------------------ views and media (VID-UX-384)

    def current_view(self) -> str:
        return self._view

    def select_view(self, view_id: str) -> None:
        """Switch between Create and Evaluate.  Both views stay built, so no form state is lost."""

        if view_id not in (VIEW_CREATE, VIEW_EVALUATE):
            return
        self._view = view_id
        self.view_switch.set_view(view_id)
        if view_id == VIEW_EVALUATE:
            self._create_view.grid_remove()
            self.recipe_bar.grid_remove()  # recipes fill the Create form
            self._run_summary.grid_remove()  # Queue shows only in Create (4.2)
            self.evaluate_view.grid()
        else:
            self.evaluate_view.grid_remove()
            self._create_view.grid()
            self.recipe_bar.grid()
            self._run_summary.grid()
        self._sync_pane_switch()
        # One Primary per visible surface: Queue video is Create's; the eval panel's own Queue is Evaluate's.
        self.queue_workflow_button.configure(
            style="Primary.TButton" if view_id == VIEW_CREATE else "Dark.TButton"
        )

    def _content_mode(self) -> str:
        return str(getattr(self.app_state, "content_visibility_mode", "nsfw") or "nsfw")

    def _readiness_media_allowed(self) -> bool:
        """Show media is on AND the application content-visibility policy lets the source render."""

        path = self.source_image_var.get().strip()
        return bool(self.show_media_var.get()) and media_allowed(self._content_mode(), path)

    def _apply_show_media(self) -> None:
        pane = getattr(self, "_media_pane", None)
        if pane is not None:
            pane.apply_show_media()
        for name in ("source_preview", "end_preview"):
            thumbnail = getattr(self, name, None)
            if thumbnail is not None:
                thumbnail.refresh()
        panel = getattr(self, "batch_panel", None)
        if panel is not None:
            panel.refresh_thumbnails()
        self._render_crop()

    def _sync_source_preview(self) -> None:
        """VUX-3: the source picture is the Source card's (the right pane no longer previews it)."""

        self._refresh_source_card()

    def _on_readiness_rendered(self, view: Any) -> None:
        """Decide whether the readiness details earn a place on screen, and say the gist in the header chip.  The
        prepared copy it computed is what the Source card's Show crop shows (VUX-3)."""

        self._readiness_view = view
        self._render_crop()
        panel = getattr(
            self, "motion_readiness_panel", None
        )  # absent while the panel is being built
        if panel is not None:
            panel.set_relevant(
                readiness_is_relevant(
                    view,
                    follow_clip_task=self._task == TASK_FOLLOW_CLIP,
                    opened=self._readiness_opened,
                )
            )
        chip = getattr(self, "readiness_chip", None)
        if chip is not None:
            chip.configure(
                text=readiness_chip_text(view, has_source=bool(self.source_image_var.get().strip()))
            )

    def _on_readiness_chip(self) -> None:
        """Open the readiness details in the right pane (and make sure the Create view is showing)."""

        self._readiness_opened = True
        self.select_view(VIEW_CREATE)
        self.reveal_media_pane()
        panel = self.motion_readiness_panel
        panel.set_relevant(True)
        panel.render()
        panel.request_refresh(force=True)

    def _reset_to_suggested(self) -> None:
        """The one Reset (4.7): forget every operator edit to the settings and take the suggestions again."""

        meta = self._workflow_map.get(self.workflow_var.get().strip(), {})
        edited = {
            control["name"]: ""
            if control.get("kind") == "text"
            else _control_text(control.get("default"))
            for control in meta.get("operator_controls") or ()
            if CONTROL_FIELD_PREFIX + control["name"] in self._pins.pinned
        }
        with self._pins.applying():
            self.workflow_controls_panel.set_values(edited)
        self._pins.clear()
        self._engine_by_task.clear()
        self.select_task(self._task)
        if self._task == TASK_FOLLOW_CLIP:
            self._apply_driver_preset(preset_by_id(self._preset_id))
        self._refresh_advanced_status()

    def _refresh_conditioning_status(self, workflow_meta: dict[str, Any]) -> None:
        """Collapsed-header hint: say so when hidden conditioning is active or edited from its default."""

        visible = dict(workflow_meta.get("form_visibility") or {})
        if visible and not (visible.get("camera_intent") or visible.get("depth_conditioning")):
            self.conditioning_section.set_status("not used by this workflow")
            return
        current = {
            "camera_preset": self.camera_preset_var.get(),
            "camera_strength": self.camera_strength_var.get(),
            "depth_mode": self.depth_mode_var.get(),
            "depth_path": self.depth_path_var.get(),
            "controlnet_model": self.controlnet_model_var.get(),
            "controlnet_weight": self.controlnet_weight_var.get(),
            "controlnet_guidance_start": self.controlnet_guidance_start_var.get(),
            "controlnet_guidance_end": self.controlnet_guidance_end_var.get(),
        }
        active: list[str] = []
        camera = self.camera_preset_var.get().strip() or "none"
        depth = self.depth_mode_var.get().strip() or "none"
        if visible and not visible.get("camera_intent", False):
            # CAM-343: a hidden, undeclared camera field is not counted as active or edited.
            camera = "none"
            current.pop("camera_preset", None)
            current.pop("camera_strength", None)
        if camera != "none":
            active.append(f"camera={camera}")
        if depth != "none":
            active.append(f"depth={depth}")
        changed = changed_value_count(current, self._conditioning_defaults)
        if active:
            self.conditioning_section.set_status("active: " + ", ".join(active), active=True)
        elif changed:
            self.conditioning_section.set_status(f"{changed} edited (inactive)", active=True)
        else:
            self.conditioning_section.set_status("")

    def _experiment_controller(self) -> Any:
        getter = getattr(self.app_controller, "get_video_workflow_controller", None)
        return getter() if callable(getter) else None

    def _on_tab_shown(self, _event: Any = None) -> None:
        """Re-check the runtime when the tab is shown, so a hidden tab never probes the host at start-up."""

        strip = getattr(self, "runtime_readiness_strip", None)
        if strip is not None:
            strip.request_refresh(force=True)
        recent = getattr(self, "recent_outputs_panel", None)
        if recent is not None:
            # Resolved on the Tk thread; the worker only calls the already-built controller.
            self._recent_controller = self._experiment_controller()
            recent.request_refresh()
        self._refresh_motion_library()

    def _open_comfy_setup(self) -> None:
        """Open the existing Engine Settings > Video runtime (ComfyUI) section; nothing is edited or started here."""

        opener = getattr(self.app_controller, "on_open_settings", None)
        if not callable(opener):
            return
        strip = self.runtime_readiness_strip
        view = strip.last_view
        opener(
            focus_video_runtime=True,
            comfy_repair_reason=view.repair_reason if view else "",
            on_closed=lambda: strip.request_refresh(
                force=True
            ),  # shows a restart-pending save at once
        )

    # ------------------------------------------------------------------ Motion Library

    def _library_controller(self) -> Any:
        controller = getattr(self, "_recent_controller", None)
        if controller is None:
            raise RuntimeError("The Video Workflow controller is not available.")
        return controller

    def _motion_library_ports(self) -> MotionLibraryPorts:
        def lib() -> Any:
            return self._library_controller()

        return MotionLibraryPorts(
            snapshot=lambda: lib().motion_library_snapshot(),
            inspect=lambda asset_id, cancel: lib().inspect_motion_asset(asset_id, cancel),
            import_file=lambda path, mode, notes, cancel: lib().import_motion_video(
                path, mode=mode, annotations=notes, cancel=cancel
            ),
            import_folder=lambda folder, mode, notes, cancel: lib().import_motion_folder(
                folder, mode=mode, annotations=notes, cancel=cancel
            ),
            annotate=lambda asset_id, changes: lib().annotate_motion_asset(asset_id, changes),
            relink=lambda asset_id, path, cancel: lib().relink_motion_asset(asset_id, path, cancel),
            configure=lambda root: lib().configure_motion_library(root),
            plan_handoff=lambda asset_id, workflow_id, version, cancel: (
                lib().plan_motion_library_handoff(asset_id, workflow_id, version, cancel)
            ),
        )

    def _open_motion_conversion(self) -> None:
        """PR-VID-MOTION-354: the non-modal Convert Motion dialog (Blender, CPU only); queues nothing."""

        existing = getattr(self, "_motion_conversion_dialog", None)
        try:
            if existing is not None and existing.winfo_exists():
                existing.lift()
                return
        except tk.TclError:
            pass
        self._motion_conversion_dialog = MotionConversionDialog(
            self,
            ports=self._library_controller().motion_conversion_ports(
                self._selected_workflow_identity
            ),
            on_accepted=self._focus_library_asset,
        )

    def _open_motion_batch(self) -> None:
        """PR-VID-MOTION-356: the non-modal Batch Convert Motion dialog (offline, Blender CPU); queues nothing."""

        existing = getattr(self, "_motion_batch_dialog", None)
        try:
            if existing is not None and existing.winfo_exists():
                existing.lift()
                return
        except tk.TclError:
            pass
        self._motion_batch_dialog = MotionBatchDialog(
            self,
            ports=self._library_controller().motion_batch_ports(self._selected_workflow_identity),
            on_finished=self._refresh_motion_library,
        )

    def _conditioning_context(self, detail: Any) -> Any:
        """The effective-driver inspection context for the selected engine, or ``None`` when it takes no driving clip."""

        resolve = getattr(self._library_controller(), "motion_conversion_workflow", None)
        if resolve is None:
            return None
        choice = resolve(*self._selected_workflow_identity())
        if getattr(choice, "spec", None) is None:
            return None
        prepared = self._motion_prep_session.submission_fields().get(PREPARED_FIELD)
        return build_inspection_context(
            choice.spec,
            detail.asset,
            detail.media_path,
            prepared if isinstance(prepared, Mapping) else None,
            frame_count=self._read_motion_prep_form().get("frame_count"),
        )

    def _run_conditioning_preview(
        self, path: str, sha: str, size: tuple[int, int], cancel: Any
    ) -> Any:
        context = getattr(self, "_conditioning_inspection", None)
        controller = self._library_controller()
        if context is not None:
            return controller.motion_conditioning_inspection(context, cancel)
        return controller.motion_conditioning_preview(path, sha, size, cancel)

    def _open_conditioning_preview(self, detail: Any) -> None:
        """Approximate Canny preview of the effective driving clip for the selected engine (no queue, Comfy or GPU).

        The effective clip is the verified prepared or aligned derivative when one exists for this engine and length; a
        preparation made for another engine is never used and is reported as stale (PR-VID-MOTION-430)."""

        window = getattr(self, "_conditioning_preview_window", None)
        try:
            if window is None or not window.winfo_exists():
                window = ConditioningPreviewWindow(self, preview=self._run_conditioning_preview)
                self._conditioning_preview_window = window
            else:
                window.lift()
        except tk.TclError:
            return
        asset = detail.asset
        context = self._conditioning_context(detail)
        self._conditioning_inspection = context
        if context is not None:
            window.show_clip(
                context.driver.path, context.driver.sha256, context.target_size, context.heading
            )
            return
        portrait = not asset.width or not asset.height or asset.height >= asset.width
        size = (480, 832) if portrait else (832, 480)
        window.show_clip(
            detail.media_path, asset.sha256, size, f"{asset.display_name} - {size[0]}x{size[1]}"
        )

    def open_motion_harvest(
        self, ref: HarvestSourceRef, *, on_saved: Callable[[Any], None] | None = None
    ) -> None:
        """PR-VID-MOTION-400: the one non-modal Harvest Motion workspace (offline; queues nothing, edits no field)."""

        host = getattr(self, "_harvest_host", None)
        if host is None:
            host = self._harvest_host = HarvestHost(
                self,
                controller=self._library_controller,
                read_form=self._read_motion_prep_form,
                mode_provider=lambda: str(
                    getattr(self.app_state, "content_visibility_mode", "nsfw") or "nsfw"
                ),
                source_image=lambda: self.source_image_var.get().strip(),
                on_saved=lambda record: self._refresh_motion_library(),
            )
        host.open(ref, on_saved=on_saved)

    def _selected_workflow_identity(self) -> tuple[str, str]:
        meta = self._workflow_map.get(self.workflow_var.get().strip(), {})
        return (str(meta.get("workflow_id") or ""), str(meta.get("workflow_version") or ""))

    def driving_workflow_identity(self) -> tuple[str, str]:
        """The engine Follow a driving video would use: the Motion Library tab checks a clip against it (VUX-4).

        In that mode it is the selected engine; otherwise it is the one ``select_task`` would pick for it, which is
        the engine ``_apply_library_handoff`` then switches to.  ``("", "")`` when no installed engine serves it."""

        if self._task == TASK_FOLLOW_CLIP:
            return self._selected_workflow_identity()
        current = self.workflow_var.get().strip()
        pinned = self._engine_by_task.get(TASK_FOLLOW_CLIP, "")
        if not pinned and FIELD_ENGINE in self._pins.pinned:
            pinned = current
        choice = choose_workflow(TASK_FOLLOW_CLIP, self._offered_records(pinned), pinned)
        if choice is None:
            return ("", "")
        meta = self._workflow_map.get(choice.workflow_id, {})
        return (
            str(meta.get("workflow_id") or choice.workflow_id),
            str(meta.get("workflow_version") or ""),
        )

    def _refresh_motion_library(self) -> None:
        panel = getattr(self, "motion_library_panel", None)
        if panel is not None:
            panel.request_refresh()

    def _focus_library_asset(self, asset_id: str) -> None:
        panel = self.motion_library_panel
        if panel is not None:
            panel.focus_asset(asset_id)

    def _add_output_to_library(self, output: RecentVideoOutput, details: Mapping[str, Any]) -> Any:
        """Worker-side: keep a finished clip as a motion reference (explicit operator action)."""

        return self._library_controller().add_job_to_motion_library(
            output.job_id,
            mode=str(details.get("mode") or "linked"),
            motion_label=str(details.get("motion_label") or ""),
            motion_achieved=details.get("motion_achieved"),
            good_for_motion=details.get("good_for_motion"),
            known_artifacts=str(details.get("known_artifacts") or ""),
            reuse_conditions=str(details.get("reuse_conditions") or ""),
        )

    def _apply_library_handoff(self, plan: HandoffPlan) -> None:
        """Fill only the driving-video field with the verified clip (nothing is previewed or queued)."""

        fields = plan.form_fields
        if not fields:
            return
        if self._task != TASK_FOLLOW_CLIP:
            self.select_task(TASK_FOLLOW_CLIP, pinned_workflow_id=plan.workflow_id)
        self.pose_video_var.set(fields["pose_video_path"])
        self._library_binding = plan.binding
        self._library_bound_path = plan.path
        self._invalidate_experiment_preview()
        if self._driver_host is not None:
            self._driver_host.choose(self.pose_video_var.get())
            self._sync_duration()
        self.status_var.set(
            "Driving video set from the Motion Library. Preview the job to confirm it. "
            + " ".join(plan.advisories[:2])
        )

    def _list_recent_outputs(self) -> list[Any]:
        getter = getattr(self._recent_controller, "list_recent_video_outputs", None)
        return list(getter()) if callable(getter) else []

    def _send_output_to_movie(self, output: Any) -> None:
        """Hand a recent clip's recorded bundle to Movie Clips (intent only; nothing is queued)."""

        from src.gui.controllers.video_workspace_handoff import route_bundle_to_movie_clips

        main_window = getattr(self.app_controller, "main_window", None)
        if main_window is None:
            raise RuntimeError("The main window is not available.")
        route_bundle_to_movie_clips(
            main_window=main_window,
            bundle=dict(output.bundle),
            status_message=f"Loaded {output.file_name} into Movie Clips.",
        )

    def _continue_output_in_storyboard(self, output: Any) -> None:
        """Open a recent clip's job in the Storyboard tab as a new root (intent only; nothing is queued)."""

        from src.gui.controllers.video_workspace_handoff import route_job_to_storyboard

        main_window = getattr(self.app_controller, "main_window", None)
        if main_window is None:
            raise RuntimeError("The main window is not available.")
        route_job_to_storyboard(main_window=main_window, job_id=output.job_id)

    def _read_runtime_readiness_selection(self) -> tuple[str, str]:
        """The selected workflow for the runtime strip; empty (strip hidden) when there is no controller."""

        if self._experiment_controller() is None:
            return ("", "")
        meta = self._workflow_map.get(self.workflow_var.get(), {})
        return (str(meta.get("workflow_id") or ""), str(meta.get("workflow_version") or ""))

    def _read_motion_readiness_inputs(self) -> dict[str, Any]:
        """Plain snapshot of what the readiness panel shows (Tk reads happen here, never on a worker)."""

        meta = self._workflow_map.get(self.workflow_var.get(), {})
        readiness = meta.get("motion_readiness")
        selected = self._frame_count_labels.get(self.frame_count_var.get())
        return {
            "source_path": self.source_image_var.get().strip(),
            "video_path": self.pose_video_var.get().strip(),
            "readiness": readiness if isinstance(readiness, dict) else None,
            "frame_count": meta.get("frame_count"),
            "selected_frames": selected,
        }

    def _on_motion_prep_changed(self) -> None:
        self._invalidate_experiment_preview()
        row = getattr(self, "alignment_row", None)
        if row is not None:
            row.refresh()  # the window or rate conversion changed: an applied alignment may be stale
        if getattr(self, "_driver_host", None) is not None:
            self._refresh_driver_view()

    def _alignment_media_allowed(self) -> bool:
        clip = self.pose_video_var.get().strip()
        return self._readiness_media_allowed() and media_allowed(self._content_mode(), clip)

    def _read_alignment_inputs(self) -> AlignInputs:
        """What the Align Motion workspace needs from the form (Tk reads happen here, on the UI thread)."""

        form = self._read_motion_prep_form()
        available, reason = bool(form["available"]), str(form["unavailable_reason"])
        controller = self._experiment_controller()
        if available and controller is not None:
            support = controller.motion_alignment_support(
                {"workflow_id": form["workflow_id"], "workflow_version": form["workflow_version"]}
            )
            available, reason = support.supported, "" if support.supported else support.reason
        panel = self.motion_prep_panel
        binding = binding_for_submission(
            self._library_binding,
            current_path=str(form["clip_path"]),
            bound_path=self._library_bound_path,
        )
        source = self.source_image_var.get().strip()

        def stat(path: str) -> tuple[int, int] | None:
            try:
                info = Path(path).expanduser().stat()
            except (OSError, ValueError):
                return None
            return (info.st_size, info.st_mtime_ns)

        return AlignInputs(
            available=available,
            unavailable_reason=reason,
            workflow_id=str(form["workflow_id"]),
            workflow_version=str(form["workflow_version"]),
            frame_count=form["frame_count"],
            output_fps=form["output_fps"],
            clip_path=str(form["clip_path"]),
            source_path=source,
            start_text=panel.start_var.get(),
            end_text=panel.end_var.get(),
            convert=bool(panel.convert_var.get()),
            clip_stat=stat(str(form["clip_path"])) if form["clip_path"] else None,
            source_stat=stat(source) if source else None,
            library_asset_id=str((binding or {}).get("asset_id") or ""),
            length_mode=panel.length_choice(str(form["clip_path"]))[0],
            driver_lead_in_s=panel.length_choice(str(form["clip_path"]))[1],
        )

    def _read_motion_prep_form(self) -> dict[str, Any]:
        """What the Prepare Motion Source panel needs from the form (Tk reads happen here)."""

        meta = self._workflow_map.get(self.workflow_var.get(), {})
        readiness = dict(meta.get("motion_readiness") or {})
        accepts = bool(readiness.get("accepts_driving_video"))
        consumption = dict(readiness.get("driving_frame_consumption") or {})
        frame_meta = dict(meta.get("frame_count") or {})
        available = accepts and bool(consumption.get("verified")) and bool(frame_meta)
        reason = ""
        if accepts and not available:
            detail = str(consumption.get("reason") or "") or "it declares no generation length."
            reason = f"Preparation is not offered for this workflow: {detail}"
        return {
            "available": available,
            "unavailable_reason": reason,
            "workflow_id": str(meta.get("workflow_id") or self.workflow_var.get()),
            "workflow_version": str(meta.get("workflow_version") or ""),
            "frame_count": self._frame_count_labels.get(self.frame_count_var.get()),
            "output_fps": frame_meta.get("fps"),
            "clip_path": self.pose_video_var.get().strip(),
        }

    def _on_alignment_changed(self) -> None:
        self._invalidate_experiment_preview()
        option = getattr(getattr(self, "driver_card", None), "whole_driver", None)
        if option is not None and option.enabled_var.get():
            option.refresh()  # ALIGN-DEFAULT: the parts are shorter while Queue will line them up

    def _invalidate_experiment_preview(self) -> None:
        panel = getattr(self, "experiment_panel", None)
        if panel is not None:
            panel.invalidate_if_changed()
        for name in ("batch_panel", "plan_preview_panel"):
            batch_panel = getattr(self, name, None)
            if batch_panel is not None:
                batch_panel.invalidate_if_changed()

    def _read_batch_form(self) -> dict[str, Any]:
        # The batch owns its sources; the single-image field is not part of the batch inputs.
        form = self.get_video_workflow_state(for_submission=True)
        form.pop("source_image_path", None)
        return form

    def _read_plan_form(self) -> dict[str, Any]:
        # Preview plan of the one picture: the same inputs, with the picture as the reference the plan is for.
        form = self._read_batch_form()
        form["_preview_reference_path"] = self.source_image_var.get().strip()
        return form

    def _preview_frozen_plan(self) -> None:
        """Preview plan: freeze the one picture through the existing one-source batch compiler and worker, in the
        plan preview's own session (VUX-3: it never enters batch mode, so Queue still queues this one job)."""
        source = self.source_image_var.get().strip()
        if not source:
            self.status_var.set("Choose a picture in the Source card before Preview plan.")
            return
        self.plan_preview_panel.preview_single_source(source)
        self._body_scroll.reveal(self.plan_preview_panel.details)

    def _on_batch_mode_change(self, active: bool) -> None:
        # One authoritative source mode at a time: while images are listed, the one Queue queues the list.
        if hasattr(self, "source_mode_switch"):
            # The switch follows the list: images listed is Several images, and Clear goes back to One image.
            self.several_images_var.set(active)
        if not active and self._task == TASK_BATCH and hasattr(self, "motion_intent_panel"):
            self._adopt_task(TASK_ANIMATE)  # D2: an emptied list leaves plain Prompt-only motion
        self._sync_batch_strip()
        self._refresh_queue_gate()
        if hasattr(self, "workflow_controls_panel"):  # the body is built after the header
            self._refresh_workspace_summary()

    def _on_batch_queued_refresh_only(self, _job_ids: list[str]) -> None:
        # Eval admission ran on a worker; GUI-visible queue state is refreshed here, on Tk.
        sync = getattr(self.app_controller, "sync_queue_state_after_direct_submission", None)
        if callable(sync):
            sync()

    def _on_batch_queued(self, job_ids: list[str]) -> None:
        # Admission ran on a worker; refreshing GUI-visible queue state happens here, on Tk.
        sync = getattr(self.app_controller, "sync_queue_state_after_direct_submission", None)
        if callable(sync):
            sync()
        if not job_ids:
            return  # a refusal: the session message (already shown) is the status
        self._end_aside = ""
        result = self._batch_session.last_result
        batch_id = getattr(result, "batch_id", "")
        message = f"Queued {len(job_ids)} video jobs as batch {batch_id}"
        self.status_var.set(message + ". See Queue / History.")
        self.submission_notice.show_queued(message + ".", on_view_queue=self._on_view_queue)

    def set_source_batch(
        self,
        paths: list[str],
        *,
        lineage_by_path: dict[str, dict[str, str]] | None = None,
        status_message: str | None = None,
    ) -> bool:
        """Accept an ordered Review selection as batch sources (intent only; nothing is queued)."""

        accepted = self.batch_panel.set_review_selection(list(paths), dict(lineage_by_path or {}))
        if accepted and self._task not in (TASK_BATCH, TASK_FOLLOW_CLIP):
            self.select_task(TASK_BATCH)  # a driving-clip batch keeps its task, engine and clip
        if accepted and status_message:
            self.status_var.set(status_message)
        return accepted

    def _on_sequence_queued(self, job_id: str) -> None:
        sync = getattr(self.app_controller, "sync_queue_state_after_direct_submission", None)
        if callable(sync):
            sync()
        self._end_aside = ""
        message = f"Queued multi-shot sequence job {job_id}"
        self.status_var.set(message)
        self.submission_notice.show_queued(message + ".", on_view_queue=self._on_view_queue)

    def _on_experiment_queued(self, job_ids: list[str]) -> None:
        # Admission ran on a worker; refreshing GUI-visible queue state happens here, on Tk.
        sync = getattr(self.app_controller, "sync_queue_state_after_direct_submission", None)
        if callable(sync):
            sync()
        self.status_var.set(f"Queued {len(job_ids)} experiment jobs: " + ", ".join(job_ids))
        self.submission_notice.show_queued(
            f"Queued {len(job_ids)} variants.", on_view_queue=self._on_view_queue
        )

    def _on_open_experiment_review(self, job_id: str) -> None:
        # Entry point to the compare-and-rate window; it reads canonical history, never the form.
        from src.gui.views.video_experiment_review_window import open_video_experiment_review

        if open_video_experiment_review(self, self.app_controller, job_id) is None:
            self.status_var.set("Experiment review is unavailable: no job repository.")

    def _set_text_value(self, widget: tk.Text, value: str) -> None:
        widget.delete("1.0", "end")
        widget.insert("1.0", value)
        self._refresh_advanced_status()

    def on_content_visibility_mode_changed(self, mode: str | None = None) -> None:
        self._pending_visibility_refresh = False
        self.visibility_banner.configure(text="")
        readiness = getattr(self, "motion_readiness_panel", None)
        if readiness is not None:
            readiness.render()  # an application "hidden" mode wins over the Show media checkbox
        batch = getattr(self, "batch_panel", None)
        if batch is not None:
            batch.refresh_thumbnails()  # the list's thumbnails follow the same rule
        for name in ("source_preview", "end_preview"):
            thumbnail = getattr(self, name, None)
            if thumbnail is not None:
                thumbnail.refresh()

    def _on_content_visibility_mode_changed(self) -> None:
        if not bool(self.winfo_ismapped()):
            self._pending_visibility_refresh = True
            return
        self.on_content_visibility_mode_changed()

    def _on_map(self, _event=None) -> None:
        if not self._pending_visibility_refresh:
            return
        self.after_idle(self.on_content_visibility_mode_changed)

    def _on_browse_source(self) -> None:
        path = filedialog.askopenfilename(
            title="Choose source image",
            filetypes=_IMAGE_FILETYPES,
            initialdir=self._last_folder or None,
        )
        if path:
            self._last_folder = str(Path(path).parent)
            if not self._may_leave_continue() or not self._leave_batch_mode():
                return
            self._leave_batch_task()
            self._write_source(path, origin="chosen file")

    def _on_browse_pose_video(self) -> None:
        path = filedialog.askopenfilename(
            title="Select Driving Video",
            filetypes=_VIDEO_FILETYPES,
            initialdir=self._last_folder or None,
        )
        if path:
            self._last_folder = str(Path(path).parent)
            self.pose_video_var.set(path)
            if self._driver_host is not None:
                self._driver_host.choose(path)
                self._sync_duration()

    def _on_browse_end_anchor(self) -> None:
        path = filedialog.askopenfilename(
            title="Choose end anchor image",
            filetypes=_IMAGE_FILETYPES,
            initialdir=self._last_folder or None,
        )
        if path:
            self._last_folder = str(Path(path).parent)
            self.end_anchor_var.set(path)

    def _on_browse_mid_anchors(self) -> None:
        paths = filedialog.askopenfilenames(
            title="Choose mid anchor images",
            filetypes=_IMAGE_FILETYPES,
            initialdir=self._last_folder or None,
        )
        if paths:
            self._last_folder = str(Path(paths[0]).parent)
            self.mid_anchors_var.set("; ".join(str(path) for path in paths))

    def _on_browse_depth_map(self) -> None:
        path = filedialog.askopenfilename(
            title="Choose depth map image",
            filetypes=_IMAGE_FILETYPES,
            initialdir=self._last_folder or None,
        )
        if path:
            self._last_folder = str(Path(path).parent)
            self.depth_path_var.set(path)

    def _refresh_conditioning_controls_state(self) -> None:
        upload_enabled = self.depth_mode_var.get().strip().lower() == "upload"
        entry_state = "normal" if upload_enabled else "disabled"
        button_state = "normal" if upload_enabled else "disabled"
        self.depth_path_entry.configure(state=entry_state)
        self.depth_browse_button.configure(state=button_state)

    def _on_use_latest_output(self) -> None:
        controller = getattr(self, "app_controller", None)
        getter = getattr(controller, "get_latest_output_image_path", None)
        latest = getter() if callable(getter) else None
        if latest:
            if not self._may_leave_continue() or not self._leave_batch_mode():
                return
            self._leave_batch_task()
            self._write_source(str(latest), origin="latest output")
            self.status_var.set(f"Loaded latest output: {Path(str(latest)).name}")
            self._refresh_workspace_summary()
        else:
            self.status_var.set("No recent image output available to route into Video Workflow.")

    def _fail(self, message: str) -> None:
        """Show a failure beside the form (and in the status line); it stays until dismissed or retried."""

        self.status_var.set(message)
        self.submission_notice.show_error(message)

    def _current_lineage(self) -> dict[str, str]:
        if (
            self._source_lineage
            and self.source_image_var.get().strip() == self._source_lineage_path
        ):
            return dict(self._source_lineage)
        return {}

    def _on_view_queue(self) -> None:
        from src.gui.controllers.video_workspace_handoff import show_queue_view

        if not show_queue_view(getattr(self.app_controller, "main_window", None)):
            self.status_var.set("The queue view is not available from here; open the Pipeline tab.")

    def _on_use_svd(self) -> None:
        source = self.source_image_var.get().strip()
        sender = getattr(self.app_controller, "send_image_to_svd", None)
        if not source:
            self._fail("Choose a source image first.")
        elif not callable(sender):
            self._fail("The native SVD tab is not available.")
        else:
            try:
                sender(source)
            except (OSError, RuntimeError, ValueError) as exc:
                self._fail(f"Could not open the SVD tab: {exc}")

    def _on_submit(self) -> None:
        if self._lining_up():
            return  # the first press is still being lined up
        self.submission_notice.clear()
        if self._task == TASK_CONTINUE:
            # V1-6: a continuation is a Storyboard take, queued by the facade, not a new job from this form.
            self.continue_host.queue(
                self.get_video_workflow_state(for_submission=True),
                self.continue_panel.chosen_index(),
            )
            return
        if self._task == TASK_SEQUENCE:
            # VIDEO-TRAPS: Multi-shot's Queue is the sequence's own (one canonical submission path).
            self.sequence_panel.queue()
            return
        controller = getattr(self, "app_controller", None)
        handler = getattr(controller, "submit_video_workflow_job", None)
        if not callable(handler):
            self._fail("Video workflow submission is not available.")
            return
        source_image_path = self.source_image_var.get().strip()
        if not source_image_path:
            self._fail(
                "Choose a source image first: Change… or Latest output in the Source card, or Make Video from "
                "Review, History or the Pipeline preview."
            )
            return
        two_shot = self._two_shot()
        if two_shot.active:
            self._queue_two_shot(source_image_path, two_shot)
            return
        whole = self._whole_driver()
        if whole.active:
            self._queue_whole_driver(source_image_path, whole)
            return
        form_data = self.get_video_workflow_state(for_submission=True)
        lineage = self._current_lineage()
        if lineage:
            form_data["source_lineage"] = lineage
        attestation = ask_licence_attestation(self, [form_data.get("workflow_id")])
        if attestation is None:
            self._fail(NOT_CONFIRMED)
            return
        if attestation:
            form_data[ATTESTATION_KEY] = attestation

        def submit(form: dict[str, Any]) -> None:
            try:
                job_id = handler(source_image_path=source_image_path, form_data=form)
            except Exception as exc:
                self._fail(f"Not queued: {exc}")
                self._refresh_queue_gate()
                return
            self._submitted_effective_settings = dict(
                form.get("_stable_new_submission_projection") or {}
            )
            submitted_seed = self._submitted_effective_settings.get("seed")
            status_suffix = f" (seed {submitted_seed})" if submitted_seed is not None else ""
            status_suffix += fallback_sentence(form.get(OUTCOME_FIELD))
            message = f"Queued video workflow job {job_id}{status_suffix}"
            self._end_aside = ""
            self.status_var.set(message)
            self._refresh_workspace_summary()
            self._refresh_queue_gate()
            self.submission_notice.show_queued(message + ".", on_view_queue=self._on_view_queue)

        self._line_up_and_submit(form_data, submit)
