"""Present Native SVD settings, source and folder selection, and queued submission controls."""

from __future__ import annotations

import logging
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

from src.gui.help_text.stage_setting_help_v2 import SVD_SETTING_HELP
from src.gui.help_text.workflow_guidance_v2 import build_svd_workflow_guidance
from src.gui.layout_v2 import configure_grid_columns
from src.gui.tooltip import attach_tooltip
from src.gui.view_contracts.media_inspector_contract import ViewerNavigator
from src.gui.view_contracts.pipeline_layout_contract import (
    PRIMARY_CONTROL_MIN_WIDTH,
    get_two_pane_workspace_column_specs,
)
from src.gui.widgets.action_explainer_panel_v2 import ActionExplainerPanel
from src.gui.widgets.media_inspector import MediaInspector as ThumbnailWidget
from src.gui.widgets.responsive_wrap_v2 import bind_wraplength
from src.gui.widgets.scrollable_frame_v2 import ScrollableFrame
from src.gui.widgets.submission_notice_v2 import SubmissionNotice
from src.gui.widgets.tab_overview_panel_v2 import TabOverviewPanel, get_tab_overview_content
from src.state.output_routing import OUTPUT_ROUTE_SVD, OUTPUT_ROUTE_TESTING
from src.video.loop_export import LOOP_MODES, MAX_EXTEND_SECONDS
from src.video.rife_runtime import default_rife_multiplier
from src.video.svd_config import (
    DEFAULT_FACE_RESTORE_FIDELITY,
    OFFERED_FACE_RESTORE_METHODS,
    RETIRED_FACE_RESTORE_METHODS,
)
from src.video.svd_errors import SVDConfigError
from src.video.svd_models import (
    get_default_svd_cache_dir,
    get_default_svd_model_id,
    get_supported_svd_models,
    get_svd_model_options,
    resolve_svd_model_spec,
)
from src.video.svd_preprocess import read_svd_source_size
from src.video.svd_target import SVD_TARGET_SIZES, select_svd_target_size

logger = logging.getLogger(__name__)

_IMAGE_FILETYPES = [
    ("PNG files", "*.png"),
    ("Image files", "*.png *.jpg *.jpeg *.webp *.bmp *.tiff *.tif"),
    ("All files", "*.*"),
]
_TARGET_AUTO_LABEL = "Match Source Aspect"
_TARGET_PRESETS: dict[str, tuple[int, int] | None] = {
    _TARGET_AUTO_LABEL: None,
    "Landscape 1024x576": SVD_TARGET_SIZES[6],
    "Portrait 576x1024": SVD_TARGET_SIZES[0],
    "Portrait 640x960": SVD_TARGET_SIZES[1],
    "Portrait 704x896": SVD_TARGET_SIZES[2],
    "Square 768x768": SVD_TARGET_SIZES[3],
    "Landscape 896x704": SVD_TARGET_SIZES[4],
    "Landscape 960x640": SVD_TARGET_SIZES[5],
}
_RESIZE_MODES = ("letterbox", "center_crop", "contain_then_crop")
_OUTPUT_FORMATS = ("mp4", "gif", "frames")
# GFPGAN is retired (decision D8): a stored config may still name it, but it is not offered.
_FACE_RESTORE_METHODS = OFFERED_FACE_RESTORE_METHODS
_DEFAULT_TARGET_PRESET = _TARGET_AUTO_LABEL
_DEFAULT_SVD_PRESET = "Recommended 12GB / XT 25f"
_CUSTOM_SVD_PRESET = "Custom"
_SVD_OUTPUT_ROUTES = (OUTPUT_ROUTE_SVD, OUTPUT_ROUTE_TESTING)
_SVD_MAX_FRAMES = 25
# Decode chunk 8 splits a 25-frame clip as 7/7/7/4 (see balanced_decode_chunk_size); High Memory
# presets decode in two halves. Larger chunks give the temporal VAE more context: less flicker.
_SVD_PRESETS: dict[str, dict[str, Any]] = {
    "Recommended 12GB / XT 25f": {
        "model_id": "stabilityai/stable-video-diffusion-img2vid-xt",
        "frames": 25,
        "fps": 7,
        "output_format": "mp4",
        "save_frames": False,
        "num_inference_steps": 25,
        "decode_chunk_size": 8,
        "motion_bucket": 110,
        "noise_aug": 0.02,
        "cpu_offload": True,
        "forward_chunking": True,
        "local_files_only": True,
        "resize_mode": "center_crop",
        "target_preset": _TARGET_AUTO_LABEL,
    },
    "Quality 25f MP4 / High Memory": {
        "frames": 25,
        "fps": 7,
        "output_format": "mp4",
        "save_frames": False,
        "num_inference_steps": 30,
        "decode_chunk_size": 13,
        "motion_bucket": 110,
        "noise_aug": 0.02,
    },
    "Subtle Motion / Realism 25f / High Memory": {
        "frames": 25,
        "fps": 7,
        "output_format": "mp4",
        "save_frames": False,
        "num_inference_steps": 35,
        "decode_chunk_size": 13,
        "motion_bucket": 72,
        "noise_aug": 0.02,
        "resize_mode": "center_crop",
    },
    "Short 14f MP4": {
        "frames": 14,
        "fps": 7,
        "output_format": "mp4",
        "save_frames": False,
        "num_inference_steps": 28,
        "decode_chunk_size": 7,
        "motion_bucket": 110,
        "noise_aug": 0.02,
    },
    "GIF Preview": {
        "frames": 14,
        "fps": 8,
        "output_format": "gif",
        "save_frames": False,
        "num_inference_steps": 25,
        "decode_chunk_size": 7,
        "motion_bucket": 110,
        "noise_aug": 0.05,
    },
    "More Motion / Stylized 25f / High Memory": {
        "frames": 25,
        "fps": 7,
        "output_format": "mp4",
        "save_frames": False,
        "num_inference_steps": 25,
        "decode_chunk_size": 13,
        "motion_bucket": 160,
        "noise_aug": 0.06,
    },
    "Frames Only 25f / High Memory": {
        "frames": 25,
        "fps": 7,
        "output_format": "frames",
        "save_frames": True,
        "num_inference_steps": 30,
        "decode_chunk_size": 13,
        "motion_bucket": 110,
        "noise_aug": 0.02,
    },
}
# The pre-2026-10-20 default. Saved tab state that still matches it exactly is upgraded to the
# new default on restore; any value the operator changed keeps the state as "Custom".
_LEGACY_DEFAULT_SVD_PRESET_NAME = "Recommended 12GB / XT 14f"
_LEGACY_DEFAULT_SVD_PRESET: dict[str, Any] = {
    "frames": 14,
    "fps": 7,
    "num_inference_steps": 25,
    "decode_chunk_size": 2,
    "motion_bucket": 48,
    "noise_aug": 0.01,
}


class SVDTabFrameV2(ttk.Frame):
    """Standalone native SVD submission tab."""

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
        self._last_folder = ""
        self._status_text = ""
        self._capability_text = ""
        self._recent_runs_by_item: dict[str, dict[str, Any]] = {}
        self._recent_selected_item: str | None = None
        self._applied_runtime_defaults = False
        self._setting_tooltips: dict[str, Any] = {}
        self._history_listener_registered = False
        self._pending_recent_runs_refresh = False
        self._preset_sync_in_progress = False

        model_options = self._get_model_options()
        preferred_model = get_default_svd_model_id()
        if preferred_model in model_options:
            default_model = preferred_model
        else:
            default_model = model_options[0] if model_options else preferred_model

        self.source_image_var = tk.StringVar()
        self.source_mode_var = tk.StringVar(value="single")
        self.source_folder_var = tk.StringVar()
        self._folder_batch_preview: dict[str, Any] = {}
        self.preset_var = tk.StringVar(value=_DEFAULT_SVD_PRESET)
        self.model_var = tk.StringVar(value=default_model)
        self.frames_var = tk.IntVar(value=25)
        self.fps_var = tk.IntVar(value=7)
        self.motion_bucket_var = tk.IntVar(value=110)
        self.noise_aug_var = tk.DoubleVar(value=0.02)
        self.inference_steps_var = tk.IntVar(value=25)
        self.seed_var = tk.StringVar()
        self.target_preset_var = tk.StringVar(value=_DEFAULT_TARGET_PRESET)
        self.resize_mode_var = tk.StringVar(value="center_crop")
        self.output_format_var = tk.StringVar(value="mp4")
        self.loop_mode_var = tk.StringVar(value="none")
        self.extend_seconds_var = tk.DoubleVar(value=0.0)
        self.output_route_var = tk.StringVar(value=OUTPUT_ROUTE_SVD)
        self.save_frames_var = tk.BooleanVar(value=False)
        self.cpu_offload_var = tk.BooleanVar(value=True)
        self.forward_chunking_var = tk.BooleanVar(value=True)
        self.local_files_only_var = tk.BooleanVar(value=True)
        self.decode_chunk_size_var = tk.IntVar(value=8)
        self.cache_dir_var = tk.StringVar(value=str(get_default_svd_cache_dir()))
        self.face_restore_enabled_var = tk.BooleanVar(value=False)
        self.face_restore_method_var = tk.StringVar(value="CodeFormer")
        self.face_restore_fidelity_var = tk.DoubleVar(value=DEFAULT_FACE_RESTORE_FIDELITY)
        self.interpolation_enabled_var = tk.BooleanVar(value=False)
        # x4 of the 7 fps default lands at 28 fps; the controller's defaults set it from the source fps.
        self.interpolation_multiplier_var = tk.IntVar(value=default_rife_multiplier(7))
        self.rife_executable_var = tk.StringVar()
        self.frame_upscale_enabled_var = tk.BooleanVar(value=False)
        self.frame_upscale_factor_var = tk.DoubleVar(value=2.0)
        self.local_files_only_var.trace_add("write", self._on_model_availability_changed)

        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=0)
        self.rowconfigure(1, weight=0)
        self.rowconfigure(2, weight=1)

        self.overview_panel = TabOverviewPanel(
            self,
            content=get_tab_overview_content("svd"),
            app_state=self.app_state,
        )
        self.overview_panel.grid(row=0, column=0, sticky="ew", padx=6, pady=(6, 0))
        self.bind("<Map>", self._on_map, add="+")

        self._build_header()
        self._build_body(model_options)
        self._apply_preset(_DEFAULT_SVD_PRESET, update_status=False)
        self._apply_runtime_defaults()
        self._install_preset_state_traces()
        self.model_var.trace_add("write", self._apply_model_conditioning_lock)
        self._refresh_capabilities()
        self._refresh_summary()
        self._refresh_recent_runs()
        self.source_image_var.trace_add("write", self._on_source_image_changed)

        if app_state and hasattr(app_state, "subscribe"):
            try:
                app_state.subscribe("history_items", self._on_history_items_changed)
                self._history_listener_registered = True
            except Exception:
                pass

    def _build_header(self) -> None:
        header = ttk.Frame(self, style="Panel.TFrame", padding=8)
        header.grid(row=1, column=0, sticky="ew", padx=6, pady=(6, 4))
        header.columnconfigure(1, weight=1)
        header.columnconfigure(5, weight=1)

        ttk.Label(header, text="Source Image", style="Dark.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 6)
        )
        self.source_entry = ttk.Entry(
            header,
            textvariable=self.source_image_var,
            style="Dark.TEntry",
            width=52,
        )
        self.source_entry.grid(row=0, column=1, columnspan=3, sticky="ew", padx=(0, 6))
        ttk.Button(
            header,
            text="Browse...",
            style="Dark.TButton",
            command=self._on_browse_image,
        ).grid(row=0, column=4, sticky="w", padx=(0, 6))
        self.use_latest_output_button = ttk.Button(
            header,
            text="Use Latest Output",
            style="Dark.TButton",
            command=self._on_use_latest_output,
        )
        self.use_latest_output_button.grid(row=0, column=5, sticky="w")
        self.use_latest_output_tooltip = attach_tooltip(
            self.use_latest_output_button,
            "Pull the newest compatible still image into SVD so you can animate it without browsing manually. This chooses the source image; it does not queue a job yet.",
        )

        ttk.Label(header, text="Folder Batch", style="Dark.TLabel").grid(
            row=1, column=0, sticky="w", padx=(0, 6), pady=(6, 0)
        )
        self.folder_entry = ttk.Entry(
            header,
            textvariable=self.source_folder_var,
            style="Dark.TEntry",
            width=52,
        )
        self.folder_entry.grid(row=1, column=1, columnspan=3, sticky="ew", padx=(0, 6), pady=(6, 0))
        ttk.Button(
            header,
            text="Select Folder...",
            style="Dark.TButton",
            command=self._on_browse_folder,
        ).grid(row=1, column=4, sticky="w", padx=(0, 6), pady=(6, 0))

        # PR-GUI-110: the primary submission action lives in the fixed header, not at the bottom of the scrolling
        # settings; it is the same widget with the same callback and the same legal enabled states.
        self.animate_btn = ttk.Button(
            header,
            text="Animate Image",
            style="Primary.TButton",
            command=self._on_submit,
        )
        self.animate_btn.grid(row=1, column=5, sticky="w", pady=(6, 0))
        self.animate_tooltip = attach_tooltip(
            self.animate_btn,
            "Queue a native SVD animation job using the source image and settings shown here.",
        )

        # Status and admission rows are mapped only while they have something to say (admission only when it
        # blocks or warns: "ready" is the absence of an action-required message).
        self.status_label = ttk.Label(header, text="", style="Dark.TLabel", justify="left")
        self.status_label.grid(row=2, column=0, columnspan=6, sticky="ew", pady=(6, 0))
        self.status_label.grid_remove()
        bind_wraplength(self.status_label)
        self.admission_label = ttk.Label(header, text="", style="Dark.TLabel", justify="left")
        self.admission_label.grid(row=3, column=0, columnspan=6, sticky="ew", pady=(4, 0))
        self.admission_label.grid_remove()
        bind_wraplength(self.admission_label)
        # PR-VID-UX-313: inline, non-modal Queue feedback instead of blocking "Submitted" / failure dialogs.
        self.submission_notice = SubmissionNotice(header)
        self.submission_notice.grid(row=4, column=0, columnspan=6, sticky="ew", pady=(4, 0))

    def _build_body(self, model_options: list[str]) -> None:
        # PR-GUI-100: the settings workspace is taller than many viewports; it scrolls instead of growing the window.
        self._body_scroll = ScrollableFrame(self, style="Panel.TFrame")
        self._body_scroll.grid(row=2, column=0, sticky="nsew", padx=6, pady=(0, 6))
        self._body_scroll.inner.columnconfigure(0, weight=1)
        body = ttk.Frame(self._body_scroll.inner, style="Panel.TFrame")
        body.grid(row=0, column=0, sticky="nsew")
        configure_grid_columns(
            body,
            get_two_pane_workspace_column_specs(
                left_weight=3,
                right_weight=2,
                left_min_width=420,
                right_min_width=320,
            ),
        )
        body.rowconfigure(0, weight=0)
        body.rowconfigure(1, weight=1)
        self._body_frame = body

        help_frame = ttk.LabelFrame(body, text="SVD Img2Vid", style="Dark.TLabelframe", padding=8)
        help_frame.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        help_frame.columnconfigure(0, weight=1)

        help_text = (
            "Stable Video Diffusion animates an existing still image into a short clip.\n"
            "This path is native Python and does not use A1111/WebUI generation APIs.\n"
            "Recommended baseline: XT at 14 frames for ~12GB Windows GPUs. "
            "25 frames is a higher-memory, potentially much slower option."
        )
        ttk.Label(
            help_frame,
            text=help_text,
            style="Dark.TLabel",
            justify="left",
            wraplength=520,
        ).grid(row=0, column=0, sticky="nw")

        self.summary_label = ttk.Label(
            help_frame,
            text="Ready to submit a native SVD job.",
            style="Dark.TLabel",
            justify="left",
            wraplength=520,
        )
        self.summary_label.grid(row=1, column=0, sticky="nw", pady=(10, 0))
        self.capabilities_label = ttk.Label(
            help_frame,
            text="",
            style="Dark.TLabel",
            justify="left",
            wraplength=520,
        )
        self.capabilities_label.grid(row=3, column=0, sticky="nw", pady=(10, 0))
        self.workflow_help_panel = ActionExplainerPanel(
            help_frame,
            content=build_svd_workflow_guidance(),
            app_state=self.app_state,
            wraplength=520,
        )
        self.workflow_help_panel.grid(row=4, column=0, sticky="ew", pady=(10, 0))

        settings = ttk.LabelFrame(body, text="Settings", style="Dark.TLabelframe", padding=8)
        settings.grid(row=0, column=1, sticky="ns")
        settings.columnconfigure(1, weight=1, minsize=PRIMARY_CONTROL_MIN_WIDTH)
        self._settings_frame = settings

        row = 0
        self.preset_combo = self._add_combo(
            settings,
            row,
            "Preset",
            self.preset_var,
            [*list(_SVD_PRESETS.keys()), _CUSTOM_SVD_PRESET],
            help_key="preset",
        )
        self.preset_combo.bind("<<ComboboxSelected>>", self._on_preset_selected)
        row += 1
        self.model_combo = self._add_combo(
            settings,
            row,
            "Model",
            self.model_var,
            model_options,
            help_key="model",
        )
        row += 1
        self._add_spinbox(
            settings, row, "Frames", self.frames_var, from_=1, to=_SVD_MAX_FRAMES, help_key="frames"
        )
        row += 1
        self._add_spinbox(settings, row, "FPS", self.fps_var, from_=1, to=30, help_key="fps")
        row += 1
        self._add_spinbox(
            settings,
            row,
            "Motion bucket",
            self.motion_bucket_var,
            from_=0,
            to=255,
            help_key="motion_bucket",
        )
        row += 1
        self._add_spinbox(
            settings,
            row,
            "Noise aug",
            self.noise_aug_var,
            from_=0.0,
            to=1.0,
            increment=0.01,
            help_key="noise_aug",
        )
        row += 1
        self._add_spinbox(
            settings,
            row,
            "Inference steps",
            self.inference_steps_var,
            from_=1,
            to=100,
            help_key="inference_steps",
        )
        row += 1

        seed_label = ttk.Label(settings, text="Seed", style="Dark.TLabel")
        seed_label.grid(row=row, column=0, sticky="w", padx=(0, 8), pady=(0, 6))
        self.seed_entry = ttk.Entry(
            settings, textvariable=self.seed_var, style="Dark.TEntry", width=14
        )
        self.seed_entry.grid(row=row, column=1, sticky="ew", pady=(0, 6))
        self._attach_setting_help("seed", SVD_SETTING_HELP["seed"], seed_label, self.seed_entry)
        row += 1

        self.target_combo = self._add_combo(
            settings,
            row,
            "Target size",
            self.target_preset_var,
            list(_TARGET_PRESETS.keys()),
            help_key="target_size",
        )
        self.target_combo.bind("<<ComboboxSelected>>", self._on_target_selected)
        row += 1
        self._add_combo(
            settings,
            row,
            "Resize mode",
            self.resize_mode_var,
            list(_RESIZE_MODES),
            help_key="resize_mode",
        )
        row += 1
        self._add_combo(
            settings,
            row,
            "Output",
            self.output_format_var,
            list(_OUTPUT_FORMATS),
            help_key="output",
        )
        row += 1
        self._add_combo(
            settings,
            row,
            "Loop",
            self.loop_mode_var,
            list(LOOP_MODES),
            help_key="loop_mode",
        )
        row += 1
        self._add_spinbox(
            settings,
            row,
            "Extend to (s)",
            self.extend_seconds_var,
            from_=0,
            to=MAX_EXTEND_SECONDS,
            increment=1,
            help_key="extend_seconds",
        )
        row += 1
        self._add_combo(
            settings,
            row,
            "Route",
            self.output_route_var,
            list(_SVD_OUTPUT_ROUTES),
            help_key="route",
        )
        row += 1
        self._add_spinbox(
            settings,
            row,
            "Decode chunk",
            self.decode_chunk_size_var,
            from_=1,
            to=16,
            help_key="decode_chunk",
        )
        row += 1

        save_frames_check = ttk.Checkbutton(
            settings,
            text="Save frames",
            variable=self.save_frames_var,
            style="Dark.TCheckbutton",
        )
        save_frames_check.grid(row=row, column=0, columnspan=2, sticky="w", pady=(0, 4))
        self._attach_setting_help("save_frames", SVD_SETTING_HELP["save_frames"], save_frames_check)
        row += 1
        cpu_offload_check = ttk.Checkbutton(
            settings,
            text="CPU offload",
            variable=self.cpu_offload_var,
            style="Dark.TCheckbutton",
        )
        cpu_offload_check.grid(row=row, column=0, columnspan=2, sticky="w", pady=(0, 4))
        self._attach_setting_help("cpu_offload", SVD_SETTING_HELP["cpu_offload"], cpu_offload_check)
        row += 1
        forward_chunking_check = ttk.Checkbutton(
            settings,
            text="Forward chunking",
            variable=self.forward_chunking_var,
            style="Dark.TCheckbutton",
        )
        forward_chunking_check.grid(row=row, column=0, columnspan=2, sticky="w", pady=(0, 4))
        self._attach_setting_help(
            "forward_chunking",
            SVD_SETTING_HELP["forward_chunking"],
            forward_chunking_check,
        )
        row += 1
        local_files_check = ttk.Checkbutton(
            settings,
            text="Local files only",
            variable=self.local_files_only_var,
            style="Dark.TCheckbutton",
        )
        local_files_check.grid(row=row, column=0, columnspan=2, sticky="w", pady=(0, 8))
        self._attach_setting_help(
            "local_files_only",
            SVD_SETTING_HELP["local_files_only"],
            local_files_check,
        )
        row += 1

        cache_label = ttk.Label(settings, text="Cache dir", style="Dark.TLabel")
        cache_label.grid(row=row, column=0, sticky="w", padx=(0, 8), pady=(0, 6))
        cache_frame = ttk.Frame(settings, style="Panel.TFrame")
        cache_frame.grid(row=row, column=1, sticky="ew", pady=(0, 6))
        cache_frame.columnconfigure(0, weight=1)
        self.cache_entry = ttk.Entry(
            cache_frame, textvariable=self.cache_dir_var, style="Dark.TEntry", width=22
        )
        self.cache_entry.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        ttk.Button(
            cache_frame,
            text="...",
            width=3,
            style="Dark.TButton",
            command=self._on_browse_cache_dir,
        ).grid(row=0, column=1, sticky="e")
        self._attach_setting_help(
            "cache_dir", SVD_SETTING_HELP["cache_dir"], cache_label, self.cache_entry
        )
        row += 1

        face_cleanup_check = ttk.Checkbutton(
            settings,
            text="Face cleanup",
            variable=self.face_restore_enabled_var,
            style="Dark.TCheckbutton",
        )
        face_cleanup_check.grid(row=row, column=0, columnspan=2, sticky="w", pady=(0, 4))
        self._attach_setting_help(
            "face_cleanup", SVD_SETTING_HELP["face_cleanup"], face_cleanup_check
        )
        row += 1
        self.face_method_combo = self._add_combo(
            settings,
            row,
            "Face method",
            self.face_restore_method_var,
            list(_FACE_RESTORE_METHODS),
            help_key="face_method",
        )
        row += 1
        self._add_spinbox(
            settings,
            row,
            "Face fidelity",
            self.face_restore_fidelity_var,
            from_=0.0,
            to=1.0,
            increment=0.05,
            help_key="face_fidelity",
        )
        row += 1
        rife_interpolate_check = ttk.Checkbutton(
            settings,
            text="RIFE interpolate",
            variable=self.interpolation_enabled_var,
            style="Dark.TCheckbutton",
        )
        rife_interpolate_check.grid(row=row, column=0, columnspan=2, sticky="w", pady=(0, 4))
        self._attach_setting_help(
            "rife_interpolate",
            SVD_SETTING_HELP["rife_interpolate"],
            rife_interpolate_check,
        )
        row += 1
        self.rife_multiplier_combo = self._add_combo(
            settings,
            row,
            "RIFE multiplier",
            self.interpolation_multiplier_var,
            ["2", "4"],
            help_key="rife_multiplier",
        )
        row += 1
        rife_label = ttk.Label(settings, text="RIFE exe", style="Dark.TLabel")
        rife_label.grid(row=row, column=0, sticky="w", padx=(0, 8), pady=(0, 6))
        rife_frame = ttk.Frame(settings, style="Panel.TFrame")
        rife_frame.grid(row=row, column=1, sticky="ew", pady=(0, 6))
        rife_frame.columnconfigure(0, weight=1)
        self.rife_entry = ttk.Entry(
            rife_frame, textvariable=self.rife_executable_var, style="Dark.TEntry", width=22
        )
        self.rife_entry.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        ttk.Button(
            rife_frame,
            text="Locate RIFE",
            width=11,
            style="Dark.TButton",
            command=self._on_browse_rife_executable,
        ).grid(row=0, column=1, sticky="e")
        self._attach_setting_help(
            "rife_exe", SVD_SETTING_HELP["rife_exe"], rife_label, self.rife_entry
        )
        row += 1
        upscale_frames_check = ttk.Checkbutton(
            settings,
            text="Upscale frames",
            variable=self.frame_upscale_enabled_var,
            style="Dark.TCheckbutton",
        )
        upscale_frames_check.grid(row=row, column=0, columnspan=2, sticky="w", pady=(0, 4))
        self._attach_setting_help(
            "upscale_frames", SVD_SETTING_HELP["upscale_frames"], upscale_frames_check
        )
        row += 1
        self._add_spinbox(
            settings,
            row,
            "Upscale factor",
            self.frame_upscale_factor_var,
            from_=1.0,
            to=4.0,
            increment=0.5,
            help_key="upscale_frames",
        )
        row += 1

        ttk.Button(
            settings,
            text="Clear Loaded Cache",
            style="Dark.TButton",
            command=self._on_clear_model_cache,
        ).grid(row=row, column=0, columnspan=2, sticky="ew", pady=(0, 12))
        row += 1

        recent = ttk.LabelFrame(
            body, text="Recent SVD Outputs", style="Dark.TLabelframe", padding=8
        )
        recent.grid(row=1, column=0, columnspan=2, sticky="nsew", pady=(8, 0))
        recent.columnconfigure(0, weight=1)
        recent.columnconfigure(1, weight=0)
        recent.rowconfigure(1, weight=1)

        recent_actions = ttk.Frame(recent, style="Panel.TFrame")
        recent_actions.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        ttk.Button(
            recent_actions,
            text="Refresh",
            style="Dark.TButton",
            command=self._refresh_recent_runs,
        ).pack(side=tk.LEFT)
        ttk.Label(
            recent_actions,
            text="Recent completed native SVD jobs from history.",
            style="Dark.TLabel",
        ).pack(side=tk.LEFT, padx=(8, 0))

        tree_frame = ttk.Frame(recent, style="Panel.TFrame")
        tree_frame.grid(row=1, column=0, sticky="nsew", padx=(0, 8))
        tree_frame.columnconfigure(0, weight=1)
        tree_frame.rowconfigure(0, weight=1)

        recent_columns = ("time", "model", "frames", "post", "output")
        self.recent_tree = ttk.Treeview(
            tree_frame,
            columns=recent_columns,
            show="headings",
            height=8,
        )
        self.recent_tree.heading("time", text="Completed")
        self.recent_tree.heading("model", text="Model")
        self.recent_tree.heading("frames", text="Frames")
        self.recent_tree.heading("post", text="Post")
        self.recent_tree.heading("output", text="Output")
        self.recent_tree.column("time", width=150, stretch=False, anchor=tk.W)
        self.recent_tree.column("model", width=180, stretch=True, anchor=tk.W)
        self.recent_tree.column("frames", width=70, stretch=False, anchor=tk.W)
        self.recent_tree.column("post", width=150, stretch=False, anchor=tk.W)
        self.recent_tree.column("output", width=180, stretch=True, anchor=tk.W)
        recent_scroll = ttk.Scrollbar(tree_frame, orient="vertical", command=self.recent_tree.yview)
        self.recent_tree.configure(yscrollcommand=recent_scroll.set)
        self.recent_tree.grid(row=0, column=0, sticky="nsew")
        recent_scroll.grid(row=0, column=1, sticky="ns")
        self.recent_tree.bind("<<TreeviewSelect>>", self._on_recent_select)
        self.recent_tree.bind("<Double-Button-1>", self._on_recent_use_source)

        details = ttk.Frame(recent, style="Panel.TFrame")
        details.grid(row=1, column=1, sticky="ns")
        details.columnconfigure(0, weight=1)
        self.recent_preview = ThumbnailWidget(
            details,
            width=240,
            height=180,
            placeholder_text="Select a recent SVD run",
        )
        self.recent_preview.grid(row=0, column=0, sticky="ew")
        self.recent_preview.set_viewer_host(
            navigator=ViewerNavigator(
                position=self._recent_viewer_position, select=self._recent_viewer_select
            )
        )
        self.recent_meta_label = ttk.Label(
            details,
            text="No recent SVD run selected.",
            style="Dark.TLabel",
            justify="left",
            wraplength=240,
        )
        self.recent_meta_label.grid(row=1, column=0, sticky="ew", pady=(8, 8))
        self.use_recent_btn = ttk.Button(
            details,
            text="Use Selected Source",
            style="Dark.TButton",
            command=self._on_recent_use_source,
            state=tk.DISABLED,
        )
        self.use_recent_btn.grid(row=2, column=0, sticky="ew", pady=(0, 4))
        self.open_recent_btn = ttk.Button(
            details,
            text="Open Output Folder",
            style="Dark.TButton",
            command=self._on_open_recent_output,
            state=tk.DISABLED,
        )
        self.open_recent_btn.grid(row=3, column=0, sticky="ew", pady=(0, 4))
        self.open_manifest_btn = ttk.Button(
            details,
            text="Open Manifest Folder",
            style="Dark.TButton",
            command=self._on_open_recent_manifest,
            state=tk.DISABLED,
        )
        self.open_manifest_btn.grid(row=4, column=0, sticky="ew")

    def _add_combo(
        self,
        parent: ttk.LabelFrame,
        row: int,
        label: str,
        variable: tk.Variable,
        values: list[str],
        *,
        help_key: str | None = None,
    ) -> ttk.Combobox:
        label_widget = ttk.Label(parent, text=label, style="Dark.TLabel")
        label_widget.grid(row=row, column=0, sticky="w", padx=(0, 8), pady=(0, 6))
        combo = ttk.Combobox(
            parent,
            textvariable=variable,
            values=values,
            state="readonly",
            style="Dark.TCombobox",
            width=28,
        )
        combo.grid(row=row, column=1, sticky="ew", pady=(0, 6))
        if help_key:
            self._attach_setting_help(help_key, SVD_SETTING_HELP[help_key], label_widget, combo)
        return combo

    def _add_spinbox(
        self,
        parent: ttk.LabelFrame,
        row: int,
        label: str,
        variable: tk.Variable,
        *,
        from_: float,
        to: float,
        increment: float = 1,
        help_key: str | None = None,
    ) -> None:
        label_widget = ttk.Label(parent, text=label, style="Dark.TLabel")
        label_widget.grid(row=row, column=0, sticky="w", padx=(0, 8), pady=(0, 6))
        spinbox = ttk.Spinbox(
            parent,
            from_=from_,
            to=to,
            increment=increment,
            textvariable=variable,
            width=10,
            style="Dark.TSpinbox",
        )
        spinbox.grid(row=row, column=1, sticky="ew", pady=(0, 6))
        if help_key:
            self._attach_setting_help(help_key, SVD_SETTING_HELP[help_key], label_widget, spinbox)

    def _attach_setting_help(self, key: str, text: str, *widgets: tk.Widget | None) -> None:
        live_widgets = [widget for widget in widgets if widget is not None]
        if not live_widgets:
            return
        primary = live_widgets[0]
        self._setting_tooltips[key] = attach_tooltip(primary, text)
        for widget in live_widgets[1:]:
            attach_tooltip(widget, text)

    def _get_model_options(self) -> list[str]:
        cache_dir = None
        if hasattr(self, "cache_dir_var"):
            value = str(self.cache_dir_var.get()).strip()
            cache_dir = value or None
        local_files_only = False
        if hasattr(self, "local_files_only_var"):
            local_files_only = bool(self.local_files_only_var.get())
        controller = self.app_controller
        getter = getattr(controller, "get_supported_svd_models", None)
        if callable(getter):
            try:
                values = [
                    str(value)
                    for value in getter(cache_dir=cache_dir, local_files_only=local_files_only)
                    if value
                ]
                if values:
                    preferred = get_default_svd_model_id()
                    if preferred in values:
                        return [preferred, *[value for value in values if value != preferred]]
                    return values
            except TypeError:
                try:
                    values = [str(value) for value in getter() if value]
                    if values:
                        preferred = get_default_svd_model_id()
                        if preferred in values:
                            return [preferred, *[value for value in values if value != preferred]]
                        return values
                except Exception:
                    logger.exception("Failed to load SVD model options from controller")
            except Exception:
                logger.exception("Failed to load SVD model options from controller")
        preferred = get_default_svd_model_id()
        values = list(get_svd_model_options(cache_dir=cache_dir, local_files_only=local_files_only))
        if preferred in values:
            return [preferred, *[value for value in values if value != preferred]]
        return values

    def _refresh_model_options(self) -> None:
        values = self._get_model_options()
        if not values:
            values = list(get_supported_svd_models().keys())
        current = self.model_var.get().strip()
        preferred = get_default_svd_model_id()
        if hasattr(self, "model_combo"):
            self.model_combo.configure(values=values)
        if current in values:
            return
        if preferred in values:
            self.model_var.set(preferred)
        elif values:
            self.model_var.set(values[0])

    def _on_model_availability_changed(self, *_args: Any) -> None:
        if self._preset_sync_in_progress:
            return
        self._refresh_model_options()
        self._refresh_summary()
        self._refresh_capabilities()

    def _on_source_image_changed(self, *_args: Any) -> None:
        self._refresh_summary()
        self._refresh_capabilities()

    def set_source_image_path(self, path: str | Path, *, status_message: str | None = None) -> None:
        self.source_mode_var.set("single")
        string_path = str(path)
        self.source_image_var.set(string_path)
        try:
            self._last_folder = str(Path(string_path).parent)
        except Exception:
            pass
        self._refresh_summary(string_path)
        self._refresh_capabilities()
        if status_message:
            self._set_status(status_message)

    def _on_browse_image(self) -> None:
        initial_dir = self._last_folder or None
        path = filedialog.askopenfilename(
            title="Select source image", initialdir=initial_dir, filetypes=_IMAGE_FILETYPES
        )
        if path:
            self.set_source_image_path(path, status_message=f"Selected {Path(path).name}")

    def _on_browse_folder(self) -> None:
        initial_dir = self._last_folder or None
        folder = filedialog.askdirectory(title="Select SVD source folder", initialdir=initial_dir)
        if folder:
            self.set_source_folder_path(folder)

    def set_source_folder_path(
        self, folder: str | Path, *, status_message: str | None = None
    ) -> None:
        self.source_mode_var.set("folder")
        self.source_folder_var.set(str(folder))
        self._last_folder = str(folder)
        self._refresh_folder_batch_preview()
        self._refresh_summary()
        self._refresh_capabilities()
        if status_message:
            self._set_status(status_message)

    def _is_folder_mode(self) -> bool:
        return (
            getattr(self, "source_mode_var", None) is not None
            and self.source_mode_var.get() == "folder"
        )

    def _refresh_folder_batch_preview(self) -> None:
        self._folder_batch_preview = {}
        folder = self.source_folder_var.get().strip()
        if not folder:
            return
        preview = getattr(self.app_controller, "preview_svd_folder_batch", None)
        if not callable(preview):
            self._folder_batch_preview = {"error": "SVD folder submission is not connected."}
            return
        try:
            result = preview(folder_path=folder)
            self._folder_batch_preview = dict(result) if isinstance(result, dict) else {}
        except Exception as exc:
            self._folder_batch_preview = {"error": str(exc)}

    def _sync_admission_visibility(self, message: str) -> None:
        """Show the admission line only when it is action-required (blocked or warning), never hide it then."""
        actionable = bool(message) and message != "SVD admission: ready"
        grid = getattr(self.admission_label, "grid", None)
        remove = getattr(self.admission_label, "grid_remove", None)
        if actionable and callable(grid):
            grid()
        elif not actionable and callable(remove):
            remove()

    def _update_submission_action(self) -> None:
        if not hasattr(self, "animate_btn"):
            return
        if not self._is_folder_mode():
            self.animate_btn.configure(text="Animate Image")
            return
        count = int(self._folder_batch_preview.get("compatible_count") or 0)
        invalid = self._folder_batch_preview.get("invalid_candidates") or []
        text = f"Queue {count} SVD Jobs" if count else "Queue SVD Folder Jobs"
        self.animate_btn.configure(
            text=text, state="normal" if count and not invalid else "disabled"
        )

    def _on_use_latest_output(self) -> None:
        controller = self.app_controller
        getter = getattr(controller, "get_latest_output_image_path", None)
        if not callable(getter):
            messagebox.showerror("Controller missing", "Latest output lookup is not connected.")
            return
        try:
            latest_path = getter()
        except Exception as exc:
            messagebox.showerror("Lookup failed", str(exc))
            return
        if not latest_path:
            messagebox.showinfo("No output found", "No recent image output is available.")
            return
        self.set_source_image_path(
            latest_path, status_message=f"Using latest output: {Path(latest_path).name}"
        )

    def _on_submit(self) -> None:
        controller = self.app_controller
        self.submission_notice.clear()
        if self._is_folder_mode():
            handler = getattr(controller, "submit_svd_folder_batch", None)
            folder = self.source_folder_var.get().strip()
            self._refresh_folder_batch_preview()
            count = int(self._folder_batch_preview.get("compatible_count") or 0)
            invalid = self._folder_batch_preview.get("invalid_candidates") or []
            if not folder or not count or invalid:
                messagebox.showwarning(
                    "Folder batch unavailable", "Select a folder with valid compatible images."
                )
                return
            if not callable(handler):
                messagebox.showerror(
                    "Controller missing", "SVD folder submission is not connected."
                )
                return
            if not messagebox.askyesno(
                "Queue SVD folder batch",
                f"Queue {count} SVD jobs using the currently displayed settings?",
            ):
                return
            try:
                job_ids = handler(
                    folder_path=folder,
                    form_data=self._build_form_data(),
                    match_source_aspect=self.target_preset_var.get() == _TARGET_AUTO_LABEL,
                )
                self._set_status(f"Queued {len(job_ids)} SVD jobs from {Path(folder).name}")
                self._refresh_folder_batch_preview()
                self._refresh_summary()
                self.submission_notice.show_queued(
                    f"Queued {len(job_ids)} SVD jobs.", on_view_queue=self._on_view_queue
                )
            except Exception as exc:
                self._fail(f"SVD folder batch failed: {exc}")
            return
        handler = getattr(controller, "submit_svd_job", None)
        if not callable(handler):
            messagebox.showerror("Controller missing", "SVD controller is not connected.")
            return
        source = self.source_image_var.get().strip()
        if not source:
            self._fail("Select a PNG or image file first.")
            return
        try:
            job_id = handler(
                source_image_path=source,
                form_data=self._build_form_data(),
            )
            self._set_status(f"Queued SVD job {job_id} for {Path(source).name}")
            self._refresh_summary(source)
            self.submission_notice.show_queued(
                f"Queued SVD job {job_id}.", on_view_queue=self._on_view_queue
            )
        except Exception as exc:
            self._fail(f"SVD submit failed: {exc}")

    def _fail(self, message: str) -> None:
        """Show a Queue failure beside the form; it stays until dismissed or the next attempt."""

        self._set_status(message)
        self.submission_notice.show_error(message)

    def _on_view_queue(self) -> None:
        from src.gui.controllers.video_workspace_handoff import show_queue_view

        if not show_queue_view(getattr(self.app_controller, "main_window", None)):
            self._set_status("The queue view is not available from here; open the Pipeline tab.")

    def _build_form_data(self) -> dict[str, Any]:
        target_width, target_height = self._effective_target_size()
        seed_text = self.seed_var.get().strip()
        seed_value = None if not seed_text else int(seed_text)
        cache_dir = self.cache_dir_var.get().strip()
        return {
            "preprocess": {
                "target_width": target_width,
                "target_height": target_height,
                "resize_mode": self.resize_mode_var.get(),
            },
            "inference": {
                "model_id": self.model_var.get(),
                "num_frames": int(self.frames_var.get()),
                "fps": int(self.fps_var.get()),
                "motion_bucket_id": int(self.motion_bucket_var.get()),
                "noise_aug_strength": float(self.noise_aug_var.get()),
                "num_inference_steps": int(self.inference_steps_var.get()),
                "decode_chunk_size": int(self.decode_chunk_size_var.get()),
                "seed": seed_value,
                "cpu_offload": bool(self.cpu_offload_var.get()),
                "forward_chunking": bool(self.forward_chunking_var.get()),
                "local_files_only": bool(self.local_files_only_var.get()),
                "cache_dir": cache_dir or None,
            },
            "pipeline": {
                "output_route": self.output_route_var.get(),
            },
            "output": {
                "output_format": self.output_format_var.get(),
                "save_frames": bool(self.save_frames_var.get()),
                "save_preview_image": True,
                "loop_mode": self.loop_mode_var.get(),
                "extend_to_seconds": self._extend_seconds_value(),
            },
            "postprocess": {
                "face_restore": {
                    "enabled": bool(self.face_restore_enabled_var.get()),
                    "method": self.face_restore_method_var.get(),
                    "fidelity_weight": float(self.face_restore_fidelity_var.get()),
                },
                "interpolation": {
                    "enabled": bool(self.interpolation_enabled_var.get()),
                    "multiplier": int(self.interpolation_multiplier_var.get()),
                    "executable_path": self.rife_executable_var.get().strip() or None,
                },
                "upscale": {
                    "enabled": bool(self.frame_upscale_enabled_var.get()),
                    "scale": float(self.frame_upscale_factor_var.get()),
                },
            },
        }

    def _effective_target_size(self) -> tuple[int, int]:
        selected = self.target_preset_var.get()
        manual_target = _TARGET_PRESETS.get(selected)
        if selected != _TARGET_AUTO_LABEL and manual_target is not None:
            return manual_target

        source_size = self._read_source_size()
        if source_size is not None:
            return select_svd_target_size(*source_size)
        return (1024, 576)

    def _read_source_size(self) -> tuple[int, int] | None:
        source = self.source_image_var.get().strip()
        if not source:
            return None
        try:
            return read_svd_source_size(source)
        except Exception:
            return None

    def _refresh_capabilities(self) -> None:
        controller = self.app_controller
        getter = getattr(controller, "get_svd_postprocess_capabilities", None)
        if not callable(getter):
            self._capability_text = ""
            self.capabilities_label.configure(text="")
            return
        try:
            source_image_path = self.source_image_var.get().strip() or None
            if self._is_folder_mode():
                source_image_path = self._folder_batch_preview.get("first_source_path") or None
            capabilities = getter(
                self._build_form_data(),
                source_image_path=source_image_path,
            )
        except Exception:
            logger.exception("Failed to load SVD postprocess capabilities from controller")
            self._capability_text = "Capabilities: unavailable"
            self.capabilities_label.configure(text=self._capability_text)
            return
        admission = capabilities.get("admission")
        if isinstance(admission, dict):
            available = bool(admission.get("available"))
            blockers = [str(item) for item in admission.get("blocking_reasons", []) if item]
            warnings = [str(item) for item in admission.get("warnings", []) if item]
            message = (
                "SVD admission: ready"
                if available
                else "SVD admission blocked: " + "; ".join(blockers)
            )
            if warnings:
                message += " | " + "; ".join(warnings)
            self.admission_label.configure(text=message)
            self._sync_admission_visibility(message)
            self.animate_btn.configure(state="normal" if available else "disabled")
        else:
            self.admission_label.configure(text="")
            self._sync_admission_visibility("")
            self.animate_btn.configure(state="normal")
        parts: list[str] = []
        for key in ("codeformer", "realesrgan", "rife"):
            entry = capabilities.get(key)
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or key)
            status = str(entry.get("status") or "unknown")
            detail = str(entry.get("detail") or "").strip()
            parts.append(f"{name}: {status}" + (f" ({detail})" if detail else ""))
        self._capability_text = "Capabilities: " + " | ".join(parts) if parts else ""
        self.capabilities_label.configure(text=self._capability_text)
        self._update_submission_action()

    def _apply_runtime_defaults(self) -> None:
        if self._applied_runtime_defaults:
            return
        builder = getattr(self.app_controller, "build_svd_defaults", None)
        if not callable(builder):
            return
        try:
            defaults = builder()
        except Exception:
            logger.exception("Failed to load SVD defaults from controller")
            return
        if not isinstance(defaults, dict):
            return
        self._apply_default_config_settings(defaults)
        self._applied_runtime_defaults = True

    def _apply_default_config_settings(self, defaults: dict[str, Any]) -> None:
        preprocess = defaults.get("preprocess")
        if isinstance(preprocess, dict):
            resize_mode = str(preprocess.get("resize_mode") or self.resize_mode_var.get())
            if resize_mode in _RESIZE_MODES:
                self.resize_mode_var.set(resize_mode)

        inference = defaults.get("inference")
        if isinstance(inference, dict):
            model_id = str(inference.get("model_id") or self.model_var.get())
            if model_id in list(self.model_combo.cget("values")):
                self.model_var.set(model_id)
            self.frames_var.set(int(inference.get("num_frames", self.frames_var.get())))
            self.fps_var.set(int(inference.get("fps", self.fps_var.get())))
            self.motion_bucket_var.set(
                int(inference.get("motion_bucket_id", self.motion_bucket_var.get()))
            )
            self.noise_aug_var.set(
                float(inference.get("noise_aug_strength", self.noise_aug_var.get()))
            )
            self.inference_steps_var.set(
                int(inference.get("num_inference_steps", self.inference_steps_var.get()))
            )
            self.decode_chunk_size_var.set(
                int(inference.get("decode_chunk_size", self.decode_chunk_size_var.get()))
            )
            self.cpu_offload_var.set(bool(inference.get("cpu_offload", self.cpu_offload_var.get())))
            self.forward_chunking_var.set(
                bool(inference.get("forward_chunking", self.forward_chunking_var.get()))
            )
            self.local_files_only_var.set(
                bool(inference.get("local_files_only", self.local_files_only_var.get()))
            )
            self.cache_dir_var.set(
                str(inference.get("cache_dir") or self.cache_dir_var.get() or "")
            )

        output = defaults.get("output")
        if isinstance(output, dict):
            output_format = str(output.get("output_format") or self.output_format_var.get())
            if output_format in _OUTPUT_FORMATS:
                self.output_format_var.set(output_format)
            self.save_frames_var.set(bool(output.get("save_frames", self.save_frames_var.get())))
            loop_mode = str(output.get("loop_mode") or "none")
            if loop_mode in LOOP_MODES:
                self.loop_mode_var.set(loop_mode)
            self.extend_seconds_var.set(float(output.get("extend_to_seconds") or 0.0))

        postprocess = defaults.get("postprocess")
        if not isinstance(postprocess, dict):
            return

        face_restore = postprocess.get("face_restore")
        if isinstance(face_restore, dict):
            self.face_restore_enabled_var.set(
                bool(face_restore.get("enabled", self.face_restore_enabled_var.get()))
            )
            method = str(face_restore.get("method") or self.face_restore_method_var.get())
            if method in _FACE_RESTORE_METHODS:
                self.face_restore_method_var.set(method)
            self.face_restore_fidelity_var.set(
                float(face_restore.get("fidelity_weight", self.face_restore_fidelity_var.get()))
            )

        interpolation = postprocess.get("interpolation")
        if isinstance(interpolation, dict):
            self.interpolation_enabled_var.set(
                bool(interpolation.get("enabled", self.interpolation_enabled_var.get()))
            )
            self.interpolation_multiplier_var.set(
                int(interpolation.get("multiplier", self.interpolation_multiplier_var.get()))
            )
            self.rife_executable_var.set(
                str(interpolation.get("executable_path") or self.rife_executable_var.get() or "")
            )

        upscale = postprocess.get("upscale")
        if isinstance(upscale, dict):
            self.frame_upscale_enabled_var.set(
                bool(upscale.get("enabled", self.frame_upscale_enabled_var.get()))
            )
            self.frame_upscale_factor_var.set(
                float(upscale.get("scale", self.frame_upscale_factor_var.get()))
            )

    def _refresh_summary(self, source: str | None = None) -> None:
        if self._is_folder_mode():
            folder = self.source_folder_var.get().strip()
            count = int(self._folder_batch_preview.get("compatible_count") or 0)
            ignored = int(self._folder_batch_preview.get("ignored_count") or 0)
            invalid = self._folder_batch_preview.get("invalid_candidates") or []
            target_text = (
                "Match Source Aspect resolves separately for every image"
                if self.target_preset_var.get() == _TARGET_AUTO_LABEL
                else f"Fixed SVD target: {self._effective_target_size()[0]}x{self._effective_target_size()[1]}"
            )
            warning = f" | Invalid candidates: {len(invalid)}" if invalid else ""
            self.summary_label.configure(
                text=(
                    f"Folder Batch: {Path(folder).name if folder else 'No folder selected'}\n"
                    f"Compatible images: {count} | Ignored files: {ignored}{warning}\n"
                    f"{target_text}; current displayed settings will be snapshotted per job."
                )
            )
            self._update_submission_action()
            return
        source_name = Path(source or self.source_image_var.get() or "").name or "No source image"
        cache_dir = self.cache_dir_var.get().strip() or "(default cache)"
        decode_chunk = int(self.decode_chunk_size_var.get())
        frames = int(self.frames_var.get())
        memory_note = ""
        if decode_chunk > 8 and frames > 8:
            memory_note = "\nMemory: decode chunk above 8 may need more than 12 GB; lower Decode chunk if the job runs out of memory."
        target_width, target_height = self._effective_target_size()
        target_text = f"SVD target: {target_width}x{target_height}"
        if self.target_preset_var.get() == _TARGET_AUTO_LABEL:
            source_size = self._read_source_size()
            if source_size is not None:
                resize_description = self.resize_mode_var.get().replace("_", " ")
                target_text += f" (source {source_size[0]}x{source_size[1]}, aspect-preserving {resize_description})"
            else:
                target_text = "SVD target: Match Source Aspect (select a valid source image)"
        self.summary_label.configure(
            text=(
                f"Source: {source_name}\n"
                f"Preset: {self.preset_var.get()} | Frames: {int(self.frames_var.get())} at {int(self.fps_var.get())} fps | Steps: {int(self.inference_steps_var.get())}\n"
                f"{target_text} | Output: {self.output_format_var.get()} | Route: {self.output_route_var.get()} | Resize: {self.resize_mode_var.get()} | Decode chunk: {decode_chunk} | Cache: {cache_dir}\n"
                f"Postprocess: face={bool(self.face_restore_enabled_var.get())} | rife={bool(self.interpolation_enabled_var.get())} | upscale={bool(self.frame_upscale_enabled_var.get())}"
                f"{memory_note}"
            )
        )
        self._update_submission_action()

    def _drop_retired_face_method(self, method: str) -> None:
        """A saved retired method cannot run: turn face cleanup off rather than quietly switching engines."""

        self.face_restore_method_var.set(_FACE_RESTORE_METHODS[0])
        self.face_restore_enabled_var.set(False)
        self._set_status(
            f"The saved face method {method} is retired; face cleanup was turned off. "
            f"Tick Face cleanup to use {_FACE_RESTORE_METHODS[0]}."
        )

    def _set_status(self, message: str) -> None:
        self._status_text = message
        try:
            self.status_label.configure(text=message)
            if message:
                self.status_label.grid()
            else:
                self.status_label.grid_remove()
        except Exception:
            pass

    def _on_preset_selected(self, _event: tk.Event | None = None) -> None:
        self._apply_preset(self.preset_var.get())

    def _install_preset_state_traces(self) -> None:
        for variable in (
            self.model_var,
            self.frames_var,
            self.fps_var,
            self.motion_bucket_var,
            self.noise_aug_var,
            self.inference_steps_var,
            self.target_preset_var,
            self.resize_mode_var,
            self.output_format_var,
            self.save_frames_var,
            self.cpu_offload_var,
            self.forward_chunking_var,
            self.local_files_only_var,
            self.decode_chunk_size_var,
        ):
            variable.trace_add("write", self._on_generation_setting_changed)

    def _apply_model_conditioning_lock(self, *_args: Any) -> None:
        """Show the conditioning a locked checkpoint (XT 1.1) will be admitted with."""

        try:
            spec = resolve_svd_model_spec(self.model_var.get())
        except SVDConfigError:
            return  # not an SVD model id (e.g. an empty selection); nothing is locked
        if spec.locked_motion_bucket_id is not None:
            self.motion_bucket_var.set(int(spec.locked_motion_bucket_id))
        if spec.locked_fps is not None:
            self.fps_var.set(int(spec.locked_fps))
        if int(self.frames_var.get()) > spec.max_num_frames:
            self.frames_var.set(int(spec.max_num_frames))

    def _on_generation_setting_changed(self, *_args: Any) -> None:
        if self._preset_sync_in_progress:
            return
        self._reconcile_preset()
        self._refresh_summary()

    def _generation_preset_state(self) -> dict[str, Any]:
        return {
            "model_id": self.model_var.get(),
            "frames": int(self.frames_var.get()),
            "fps": int(self.fps_var.get()),
            "motion_bucket": int(self.motion_bucket_var.get()),
            "noise_aug": float(self.noise_aug_var.get()),
            "num_inference_steps": int(self.inference_steps_var.get()),
            "decode_chunk_size": int(self.decode_chunk_size_var.get()),
            "output_format": self.output_format_var.get(),
            "save_frames": bool(self.save_frames_var.get()),
            "cpu_offload": bool(self.cpu_offload_var.get()),
            "forward_chunking": bool(self.forward_chunking_var.get()),
            "local_files_only": bool(self.local_files_only_var.get()),
            "resize_mode": self.resize_mode_var.get(),
            "target_preset": self.target_preset_var.get(),
        }

    @staticmethod
    def _preset_matches(payload: dict[str, Any], state: dict[str, Any]) -> bool:
        for key, expected in payload.items():
            actual = state.get(key)
            if isinstance(expected, float):
                if abs(float(actual) - expected) > 1e-9:
                    return False
            elif actual != expected:
                return False
        return True

    def _reconcile_preset(self) -> None:
        state = self._generation_preset_state()
        matching_name = next(
            (
                name
                for name, payload in _SVD_PRESETS.items()
                if self._preset_matches(payload, state)
            ),
            _CUSTOM_SVD_PRESET,
        )
        if self.preset_var.get() != matching_name:
            self.preset_var.set(matching_name)

    def _on_target_selected(self, _event: tk.Event | None = None) -> None:
        self._refresh_summary()
        self._refresh_capabilities()

    def _apply_preset(self, preset_name: str, *, update_status: bool = True) -> None:
        payload = _SVD_PRESETS.get(preset_name)
        if not payload:
            return
        local_files_only_before = bool(self.local_files_only_var.get())
        self._preset_sync_in_progress = True
        try:
            model_id = payload.get("model_id")
            if model_id in list(self.model_combo.cget("values")):
                self.model_var.set(str(model_id))
            self.frames_var.set(int(payload["frames"]))
            self.fps_var.set(int(payload["fps"]))
            self.output_format_var.set(str(payload["output_format"]))
            self.save_frames_var.set(bool(payload["save_frames"]))
            self.inference_steps_var.set(
                int(payload.get("num_inference_steps", self.inference_steps_var.get()))
            )
            self.decode_chunk_size_var.set(int(payload["decode_chunk_size"]))
            self.motion_bucket_var.set(int(payload["motion_bucket"]))
            self.noise_aug_var.set(float(payload["noise_aug"]))
            for key, variable in (
                ("cpu_offload", self.cpu_offload_var),
                ("forward_chunking", self.forward_chunking_var),
                ("local_files_only", self.local_files_only_var),
            ):
                if key in payload:
                    variable.set(bool(payload[key]))
            resize_mode = payload.get("resize_mode")
            if resize_mode in _RESIZE_MODES:
                self.resize_mode_var.set(str(resize_mode))
            target_preset = payload.get("target_preset")
            if target_preset in _TARGET_PRESETS:
                self.target_preset_var.set(str(target_preset))
        finally:
            self._preset_sync_in_progress = False
        if bool(self.local_files_only_var.get()) != local_files_only_before:
            self._refresh_model_options()
        self._reconcile_preset()
        self._refresh_summary()
        if update_status:
            self._set_status(f"Applied preset: {preset_name}")
        self._refresh_capabilities()

    def _on_browse_cache_dir(self) -> None:
        initial_dir = self.cache_dir_var.get().strip() or self._last_folder or None
        path = filedialog.askdirectory(title="Select SVD cache directory", initialdir=initial_dir)
        if path:
            self.cache_dir_var.set(path)
            self._refresh_model_options()
            self._refresh_summary()
            self._set_status(f"SVD cache directory set to {path}")
            self._refresh_capabilities()

    def _extend_seconds_value(self) -> float:
        """The spinbox text as seconds; unreadable text means off rather than an exception in the form."""

        try:
            return max(0.0, float(self.extend_seconds_var.get()))
        except (tk.TclError, ValueError):
            return 0.0

    def _on_browse_rife_executable(self) -> None:
        initial_dir = self._last_folder or None
        path = filedialog.askopenfilename(
            title="Select rife-ncnn-vulkan executable",
            initialdir=initial_dir,
            filetypes=[("Executable", "*.exe"), ("All files", "*.*")],
        )
        if path:
            self.rife_executable_var.set(path)
            self._refresh_summary()
            self._set_status(f"RIFE executable set to {Path(path).name}")
            self._refresh_capabilities()

    def _on_clear_model_cache(self) -> None:
        controller = self.app_controller
        handler = getattr(controller, "clear_svd_model_cache", None)
        if not callable(handler):
            messagebox.showerror("Controller missing", "SVD cache controls are not connected.")
            return
        try:
            handler(model_id=self.model_var.get().strip() or None)
            self._set_status(f"Cleared loaded SVD cache for {self.model_var.get()}")
        except Exception as exc:
            messagebox.showerror("Clear cache failed", str(exc))

    def _on_history_items_changed(self) -> None:
        if not bool(self.winfo_ismapped()):
            self._pending_recent_runs_refresh = True
            return
        self._refresh_recent_runs()

    def _on_map(self, _event: tk.Event | None = None) -> None:
        if not self._pending_recent_runs_refresh:
            return
        self._pending_recent_runs_refresh = False
        self.after_idle(self._refresh_recent_runs)

    def _refresh_recent_runs(self) -> None:
        controller = self.app_controller
        getter = getattr(controller, "get_recent_svd_history", None)
        if callable(getter):
            try:
                records = list(getter())
            except Exception:
                logger.exception("Failed to load recent SVD history from controller")
                records = []
        else:
            records = []
        self._load_recent_runs(records)

    def _load_recent_runs(self, records: list[dict[str, Any]]) -> None:
        for item in self.recent_tree.get_children():
            self.recent_tree.delete(item)
        self._recent_runs_by_item.clear()
        self._recent_selected_item = None

        for record in records:
            output_name = Path(
                record.get("output_path")
                or record.get("video_path")
                or record.get("gif_path")
                or record.get("thumbnail_path")
                or ""
            ).name
            item_id = self.recent_tree.insert(
                "",
                "end",
                values=(
                    self._format_time(
                        record.get("completed_at")
                        or record.get("started_at")
                        or record.get("created_at")
                    ),
                    self._shorten_model(record.get("model_id")),
                    record.get("frame_count") or record.get("count") or "-",
                    self._format_postprocess_compact(record),
                    output_name or "-",
                ),
            )
            self._recent_runs_by_item[item_id] = record

        if self.recent_tree.get_children():
            first = self.recent_tree.get_children()[0]
            self.recent_tree.selection_set(first)
            self.recent_tree.focus(first)
            self._select_recent_item(first)
        else:
            self.recent_preview.clear()
            self.recent_meta_label.configure(text="No recent SVD runs found in history.")
            self.use_recent_btn.configure(state=tk.DISABLED)
            self.open_recent_btn.configure(state=tk.DISABLED)
            self.open_manifest_btn.configure(state=tk.DISABLED)

    def _recent_viewer_position(self) -> tuple[int, int]:
        rows = self.recent_tree.get_children()
        selection = self.recent_tree.selection()
        current = selection[0] if selection else None
        return (rows.index(current) if current in rows else -1), len(rows)

    def _recent_viewer_select(self, index: int) -> None:
        item = self.recent_tree.get_children()[index]
        self.recent_tree.selection_set(item)  # its select event shows the run
        self.recent_tree.focus(item)
        self.recent_tree.see(item)

    def _on_recent_select(self, _event: tk.Event | None = None) -> None:
        selection = self.recent_tree.selection()
        if not selection:
            return
        self._select_recent_item(selection[0])

    def _select_recent_item(self, item_id: str) -> None:
        record = self._recent_runs_by_item.get(item_id)
        self._recent_selected_item = item_id if record else None
        if not record:
            return
        preview_path = record.get("thumbnail_path")
        open_target = (
            record.get("video_path")
            or record.get("gif_path")
            or record.get("output_path")
            or preview_path
        )
        if open_target:
            self.recent_preview.set_media(open_target, subject=record)
            self.recent_preview.set_open_target(open_target)
        else:
            self.recent_preview.clear()
        output_name = Path(record.get("output_path") or "").name or "-"
        source_name = Path(record.get("source_image_path") or "").name or "(unknown source)"
        postprocess_summary = self._format_postprocess_details(record)
        self.recent_meta_label.configure(
            text=(
                f"Source: {source_name}\n"
                f"Output: {output_name}\n"
                f"Model: {record.get('model_id') or '-'}\n"
                f"Frames: {record.get('frame_count') or record.get('count') or '-'} | "
                f"FPS: {record.get('fps') or '-'}\n"
                f"Postprocess: {postprocess_summary}"
            )
        )
        self.use_recent_btn.configure(
            state=tk.NORMAL if record.get("source_image_path") else tk.DISABLED
        )
        self.open_recent_btn.configure(state=tk.NORMAL if record.get("output_dir") else tk.DISABLED)
        self.open_manifest_btn.configure(
            state=tk.NORMAL if record.get("manifest_path") else tk.DISABLED
        )

    def _current_recent_record(self) -> dict[str, Any] | None:
        if self._recent_selected_item is None:
            return None
        return self._recent_runs_by_item.get(self._recent_selected_item)

    @staticmethod
    def _format_postprocess_compact(record: dict[str, Any]) -> str:
        applied = [str(item) for item in record.get("postprocess_applied") or [] if item]
        if not applied:
            return "-"
        return "+".join(
            "interp" if item == "interpolation" else item.replace("_", "") for item in applied
        )

    @classmethod
    def _format_postprocess_details(cls, record: dict[str, Any]) -> str:
        applied = [str(item) for item in record.get("postprocess_applied") or [] if item]
        if not applied:
            return "none"
        parts = [", ".join(item.replace("_", " ") for item in applied)]
        input_frames = record.get("postprocess_input_frame_count")
        output_frames = record.get("postprocess_output_frame_count")
        if input_frames and output_frames and input_frames != output_frames:
            parts.append(f"frames {input_frames}->{output_frames}")
        width = record.get("postprocess_output_width")
        height = record.get("postprocess_output_height")
        if width and height:
            parts.append(f"size {width}x{height}")
        return " | ".join(parts)

    def _on_recent_use_source(self, _event: tk.Event | None = None) -> None:
        record = self._current_recent_record()
        if not record or not record.get("source_image_path"):
            return
        self.set_source_image_path(
            record["source_image_path"],
            status_message=f"Loaded SVD source: {Path(record['source_image_path']).name}",
        )

    def _on_open_recent_output(self) -> None:
        record = self._current_recent_record()
        if not record or not record.get("output_dir"):
            return
        opener = getattr(self.app_controller, "open_path_in_file_browser", None)
        if callable(opener):
            try:
                opener(record["output_dir"])
            except Exception as exc:
                messagebox.showerror("Open output failed", str(exc))

    def _on_open_recent_manifest(self) -> None:
        record = self._current_recent_record()
        if not record or not record.get("manifest_path"):
            return
        opener = getattr(self.app_controller, "open_path_in_file_browser", None)
        if callable(opener):
            try:
                opener(record["manifest_path"])
            except Exception as exc:
                messagebox.showerror("Open manifest failed", str(exc))

    def get_svd_state(self) -> dict[str, Any]:
        return {
            "source_image_path": self.source_image_var.get(),
            "source_mode": self.source_mode_var.get(),
            "source_folder_path": self.source_folder_var.get(),
            "last_folder": self._last_folder,
            "preset_name": self.preset_var.get(),
            "model_id": self.model_var.get(),
            "num_frames": int(self.frames_var.get()),
            "fps": int(self.fps_var.get()),
            "motion_bucket_id": int(self.motion_bucket_var.get()),
            "noise_aug_strength": float(self.noise_aug_var.get()),
            "num_inference_steps": int(self.inference_steps_var.get()),
            "seed": self.seed_var.get(),
            "target_preset": self.target_preset_var.get(),
            "resize_mode": self.resize_mode_var.get(),
            "output_format": self.output_format_var.get(),
            "output_route": self.output_route_var.get(),
            "loop_mode": self.loop_mode_var.get(),
            "extend_to_seconds": self._extend_seconds_value(),
            "save_frames": bool(self.save_frames_var.get()),
            "cpu_offload": bool(self.cpu_offload_var.get()),
            "forward_chunking": bool(self.forward_chunking_var.get()),
            "local_files_only": bool(self.local_files_only_var.get()),
            "decode_chunk_size": int(self.decode_chunk_size_var.get()),
            "cache_dir": self.cache_dir_var.get(),
            "face_restore_enabled": bool(self.face_restore_enabled_var.get()),
            "face_restore_method": self.face_restore_method_var.get(),
            "face_restore_fidelity": float(self.face_restore_fidelity_var.get()),
            "interpolation_enabled": bool(self.interpolation_enabled_var.get()),
            "interpolation_multiplier": int(self.interpolation_multiplier_var.get()),
            "rife_executable_path": self.rife_executable_var.get(),
            "frame_upscale_enabled": bool(self.frame_upscale_enabled_var.get()),
            "frame_upscale_factor": float(self.frame_upscale_factor_var.get()),
        }

    def restore_svd_state(self, payload: dict[str, Any] | None) -> bool:
        if not isinstance(payload, dict):
            return False
        try:
            self._applied_runtime_defaults = True
            source_path = str(payload.get("source_image_path") or "")
            source_mode = str(payload.get("source_mode") or "single")
            source_folder = str(payload.get("source_folder_path") or "")
            if source_path:
                self.source_image_var.set(source_path)
            self.source_mode_var.set("folder" if source_mode == "folder" else "single")
            self.source_folder_var.set(source_folder)
            self._last_folder = str(payload.get("last_folder") or self._last_folder)
            model_id = str(payload.get("model_id") or "")
            if model_id and model_id in list(self.model_combo.cget("values")):
                self.model_var.set(model_id)
            self.frames_var.set(int(payload.get("num_frames", self.frames_var.get())))
            self.fps_var.set(int(payload.get("fps", self.fps_var.get())))
            self.motion_bucket_var.set(
                int(payload.get("motion_bucket_id", self.motion_bucket_var.get()))
            )
            self.noise_aug_var.set(
                float(payload.get("noise_aug_strength", self.noise_aug_var.get()))
            )
            self.inference_steps_var.set(
                int(payload.get("num_inference_steps", self.inference_steps_var.get()))
            )
            seed = payload.get("seed")
            self.seed_var.set("" if seed in (None, "") else str(seed))
            target_preset = str(payload.get("target_preset") or _DEFAULT_TARGET_PRESET)
            if target_preset in _TARGET_PRESETS:
                self.target_preset_var.set(target_preset)
            resize_mode = str(payload.get("resize_mode") or "letterbox")
            if resize_mode in _RESIZE_MODES:
                self.resize_mode_var.set(resize_mode)
            output_format = str(payload.get("output_format") or "mp4")
            if output_format in _OUTPUT_FORMATS:
                self.output_format_var.set(output_format)
            output_route = str(payload.get("output_route") or OUTPUT_ROUTE_SVD)
            if output_route in _SVD_OUTPUT_ROUTES:
                self.output_route_var.set(output_route)
            self.save_frames_var.set(bool(payload.get("save_frames", self.save_frames_var.get())))
            self.cpu_offload_var.set(bool(payload.get("cpu_offload", self.cpu_offload_var.get())))
            self.forward_chunking_var.set(
                bool(payload.get("forward_chunking", self.forward_chunking_var.get()))
            )
            self.local_files_only_var.set(
                bool(payload.get("local_files_only", self.local_files_only_var.get()))
            )
            self.decode_chunk_size_var.set(
                int(payload.get("decode_chunk_size", self.decode_chunk_size_var.get()))
            )
            self.cache_dir_var.set(str(payload.get("cache_dir") or ""))
            self._refresh_model_options()
            self.face_restore_enabled_var.set(
                bool(payload.get("face_restore_enabled", self.face_restore_enabled_var.get()))
            )
            face_restore_method = str(
                payload.get("face_restore_method") or self.face_restore_method_var.get()
            )
            if face_restore_method in _FACE_RESTORE_METHODS:
                self.face_restore_method_var.set(face_restore_method)
            elif face_restore_method in RETIRED_FACE_RESTORE_METHODS:
                self._drop_retired_face_method(face_restore_method)
            self.face_restore_fidelity_var.set(
                float(payload.get("face_restore_fidelity", self.face_restore_fidelity_var.get()))
            )
            self.interpolation_enabled_var.set(
                bool(payload.get("interpolation_enabled", self.interpolation_enabled_var.get()))
            )
            self.interpolation_multiplier_var.set(
                int(
                    payload.get("interpolation_multiplier", self.interpolation_multiplier_var.get())
                )
            )
            self.rife_executable_var.set(str(payload.get("rife_executable_path") or ""))
            saved_loop_mode = str(payload.get("loop_mode") or "none")
            self.loop_mode_var.set(saved_loop_mode if saved_loop_mode in LOOP_MODES else "none")
            self.extend_seconds_var.set(float(payload.get("extend_to_seconds") or 0.0))
            self.frame_upscale_enabled_var.set(
                bool(payload.get("frame_upscale_enabled", self.frame_upscale_enabled_var.get()))
            )
            self.frame_upscale_factor_var.set(
                float(payload.get("frame_upscale_factor", self.frame_upscale_factor_var.get()))
            )
            if self._is_folder_mode():
                self._refresh_folder_batch_preview()
            if payload.get(
                "preset_name"
            ) == _LEGACY_DEFAULT_SVD_PRESET_NAME and self._preset_matches(
                _LEGACY_DEFAULT_SVD_PRESET, self._generation_preset_state()
            ):
                self._apply_preset(_DEFAULT_SVD_PRESET, update_status=False)
            self._refresh_capabilities()
            self._reconcile_preset()
            self._refresh_summary(source_path or None)
            return True
        except Exception as exc:
            logger.warning("Failed to restore SVD tab state: %s", exc)
            return False

    @staticmethod
    def _format_time(value: Any) -> str:
        if value in (None, ""):
            return "-"
        if isinstance(value, datetime):
            dt = value
        else:
            try:
                dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            except Exception:
                return str(value)
        try:
            return dt.astimezone().strftime("%m-%d-%Y %H:%M:%S")
        except Exception:
            return dt.strftime("%m-%d-%Y %H:%M:%S")

    @staticmethod
    def _shorten_model(model_id: Any) -> str:
        text = str(model_id or "-")
        if len(text) <= 36:
            return text
        return f"{text[:33]}..."

    def destroy(self) -> None:
        if (
            self._history_listener_registered
            and self.app_state is not None
            and hasattr(self.app_state, "unsubscribe")
        ):
            try:
                self.app_state.unsubscribe("history_items", self._on_history_items_changed)
            except Exception:
                pass
            self._history_listener_registered = False
        super().destroy()
