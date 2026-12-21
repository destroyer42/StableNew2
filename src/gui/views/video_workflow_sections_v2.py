"""Section builders for the Video Workflow tab's left pane (VID-UX-384).

Mechanical extraction from the tab so the tab file shrinks: each function builds one section and attaches the same
attributes to ``tab`` that the tab always had.  VUX-2 (decision D7) removes the controls no production engine uses from
the form: "Keyframes and conditioning", "Motion profile", the raw frame-count "Length", "Use native SVD instead",
"Output Route" and the raw "Effective settings" are still built (their code, specs and tests stay) but never shown.
Presentation only; no controller access.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any, cast

from src.gui.help_text.stage_setting_help_v2 import VIDEO_WORKFLOW_SETTING_HELP
from src.gui.help_text.workflow_guidance_v2 import build_video_workflow_guidance
from src.gui.layout_v2 import configure_grid_columns
from src.gui.theme_v2 import style_text_widget
from src.gui.tooltip import attach_tooltip
from src.gui.views.video_workflow_controls_panel_v2 import WorkflowControlsPanel
from src.gui.views.video_workflow_finish_panel_v2 import FinishOptionsPanel
from src.gui.views.video_workflow_helper_loras_v2 import HelperLorasPanel
from src.gui.views.video_workflow_ltx_lora_v2 import LtxLoraPanel
from src.gui.views.video_workflow_motion_intent_v2 import MotionIntentPanel
from src.gui.widgets.action_explainer_panel_v2 import ActionExplainerPanel
from src.gui.widgets.disclosure_section_v2 import DisclosureSection
from src.gui.widgets.responsive_wrap_v2 import bind_wraplength
from src.gui.widgets.tab_overview_panel_v2 import TabOverviewPanel, get_tab_overview_content
from src.state.output_routing import (
    OUTPUT_ROUTE_MOVIE_CLIPS,
    OUTPUT_ROUTE_REPROCESS,
    OUTPUT_ROUTE_TESTING,
)
from src.video.library_file_picks import library_choices
from src.video.motion_library.store import LibraryError
from src.video.motion_presets import MOTION_PROMPT_CONTROL

_MOTION_PROFILES = ("gentle", "balanced", "dynamic")
_OUTPUT_ROUTES = (OUTPUT_ROUTE_REPROCESS, OUTPUT_ROUTE_MOVIE_CLIPS, OUTPUT_ROUTE_TESTING)
_CAMERA_PRESETS = (
    "none",
    "dolly_in",
    "dolly_out",
    "truck_left",
    "truck_right",
    "orbit_left",
    "orbit_right",
    "tilt_up",
    "tilt_down",
)
_DEPTH_INPUT_MODES = ("none", "auto", "upload")


def build_settings_section(tab: Any, what_card: tk.Misc, length_card: tk.Misc) -> None:
    """Row 1 of the What happens card: the motion words and Movement chips.  The Length and size card: the length,
    Smooth playback, the notes, the Finish fold and Advanced (engine, seed, things to avoid, engine settings)."""

    visible = ttk.Frame(what_card, style="Panel.TFrame")
    visible.grid(row=1, column=0, columnspan=4, sticky="ew", pady=(0, 6))
    tab.settings_block = visible
    tab._settings_frame = visible
    configure_grid_columns(visible, tab._form_columns)
    tab.motion_intent_panel = MotionIntentPanel(
        visible,
        on_preset=tab._on_preset_chosen,
        on_reset=tab._reset_to_suggested,
        duration_master=length_card,
        on_duration=tab._on_duration_entered,
        on_suggest=lambda: tab.motion_ai_host.suggest(),
        on_undo_suggestion=lambda: tab.motion_ai_host.undo(),
        on_ideas=lambda: tab.motion_ideas_host.open(),
        on_star=lambda: tab.motion_ideas_host.star(),
    )
    tab.motion_intent_panel.grid(row=0, column=0, columnspan=4, sticky="ew")
    tab.smooth_check = ttk.Checkbutton(
        length_card,
        text="Smooth playback",
        variable=tab.smooth_var,
        style="Dark.TCheckbutton",
    )
    tab.smooth_check.grid(row=1, column=1, sticky="w", pady=(0, 4))
    ttk.Label(length_card, text="Doubles the frame rate.", style="Muted.TLabel").grid(
        row=1, column=2, columnspan=2, sticky="w", padx=(8, 0), pady=(0, 4)
    )
    tab._attach_setting_help(
        "rife_smooth", VIDEO_WORKFLOW_SETTING_HELP["rife_smooth"], tab.smooth_check
    )
    # What the suggestions want the operator to know; hidden while there is nothing to say.
    tab.settings_notes_var = tk.StringVar(value="")
    tab.settings_notes_label = ttk.Label(
        length_card, textvariable=tab.settings_notes_var, style="Muted.TLabel", justify="left"
    )
    tab.settings_notes_label.grid(row=2, column=0, columnspan=4, sticky="ew", pady=(0, 4))
    bind_wraplength(tab.settings_notes_label)
    tab.settings_notes_label.grid_remove()
    # VID-FINISH: optional trim, loop and upscale of this clip, off by default.  Its own fold, not inside Advanced.
    tab.finish_section = DisclosureSection(length_card, title="Finish")
    tab.finish_section.grid(row=3, column=0, columnspan=4, sticky="ew", pady=(0, 6))
    tab.finish_section.body.columnconfigure(0, weight=1)
    tab.finish_panel = FinishOptionsPanel(
        tab.finish_section.body, on_change=tab._on_finishing_changed
    )
    tab.finish_panel.grid(row=0, column=0, sticky="ew", pady=(0, 6))
    tab._attach_setting_help(
        "finishing",
        VIDEO_WORKFLOW_SETTING_HELP["finishing"],
        tab.finish_panel.loop_combo,
        tab.finish_panel.upscale_check,
    )
    # Advanced (today's More settings): the section keeps its ``advanced_section`` name; it opens by itself for a
    # required control or an experimental engine (see _apply_workflow_visibility).
    tab.advanced_section = DisclosureSection(length_card, title="Advanced")
    tab.advanced_section.grid(row=4, column=0, columnspan=4, sticky="ew", pady=(0, 6))
    tab.advanced_section.toggle_button.configure(command=tab._toggle_settings)
    adv = tab.advanced_section.body
    tab._advanced_frame = adv
    configure_grid_columns(adv, tab._form_columns)
    # N13 (beside the engine picker, under Advanced since V1-1): unrated speed arms and superseded arms are listed only when this is on.
    tab.show_experimental_check = ttk.Checkbutton(
        adv,
        text="Show experimental",
        variable=tab.show_experimental_var,
        style="Dark.TCheckbutton",
    )
    tab.show_experimental_check.grid(
        row=0, column=2, columnspan=2, sticky="w", padx=(8, 0), pady=(0, 6)
    )
    attach_tooltip(
        tab.show_experimental_check,
        "Also list unrated and superseded engines: A14B CK attention (480×832 only), A14B SVI and "
        "LTX-2.5 with audio. They stay experimental: Queue warns and records your opt-in.",
    )
    tab.workflow_combo = cast(
        ttk.Combobox,
        tab._add_labeled_entry(
            adv,
            0,
            "Engine",
            combo=True,
            variable=tab.workflow_label_var,
            help_key="workflow",
        ),
    )
    # Only the picker's selection event is evidence that the operator chose this engine (consent for an
    # experimental one); task choices and restores write the variable without it.
    tab.workflow_combo.bind("<<ComboboxSelected>>", tab._on_workflow_selected, add="+")
    ttk.Label(
        adv,
        textvariable=tab.workflow_detail_var,
        style="Muted.TLabel",
        wraplength=640,
        justify="left",
    ).grid(row=1, column=1, columnspan=3, sticky="w", pady=(0, 6))
    tab.motion_combo = tab._add_labeled_entry(
        adv,
        2,
        "Motion profile",
        combo=True,
        variable=tab.motion_profile_var,
        values=_MOTION_PROFILES,
        help_key="motion",
    )
    tab.motion_label = tab.motion_combo.master.grid_slaves(row=2, column=0)[0]
    # D7: no production engine binds a motion profile, so the picker is not on the form.
    tab.motion_label.grid_remove()
    tab.motion_combo.grid_remove()
    # The raw generation length (the Duration above resolves to one of these), only for a declared frame-count policy.
    tab.frame_count_frame = ttk.Frame(adv, style="Panel.TFrame")
    tab.frame_count_frame.grid(row=2, column=2, columnspan=2, sticky="w", padx=(6, 0))
    tab.frame_count_frame.grid_remove()  # VUX-2: Length is chosen in seconds only (the Duration above)
    frame_count_label = ttk.Label(tab.frame_count_frame, text="Length", style="Dark.TLabel")
    frame_count_label.pack(side="left", padx=(0, 6))
    tab.frame_count_combo = ttk.Combobox(
        tab.frame_count_frame,
        textvariable=tab.frame_count_var,
        values=[],
        state="readonly",
        style="Dark.TCombobox",
        width=22,
    )
    tab.frame_count_combo.pack(side="left")
    tab.frame_count_advisory_label = ttk.Label(
        tab.frame_count_frame,
        textvariable=tab.frame_count_advisory_var,
        style="Dark.TLabel",
        wraplength=320,
        justify="left",
    )
    tab.frame_count_advisory_label.pack(side="left", padx=(8, 0))
    tab._attach_setting_help(
        "frame_count",
        VIDEO_WORKFLOW_SETTING_HELP["frame_count"],
        frame_count_label,
        tab.frame_count_combo,
    )
    tab.seed_label = ttk.Label(adv, text="Seed", style="Dark.TLabel")
    tab.seed_label.grid(row=3, column=0, sticky="w", padx=(0, 8))
    tab.seed_entry = ttk.Entry(adv, textvariable=tab.seed_var, style="Dark.TEntry", width=40)
    tab.seed_entry.grid(row=3, column=1, sticky="ew")
    tab._attach_setting_help(
        "seed", VIDEO_WORKFLOW_SETTING_HELP["seed"], tab.seed_label, tab.seed_entry
    )
    ttk.Label(adv, text="Empty: a new seed for each clip.", style="Muted.TLabel").grid(
        row=4, column=1, columnspan=3, sticky="w", pady=(0, 6)
    )
    negative_label = ttk.Label(adv, text="Avoid", style="Dark.TLabel")
    negative_label.grid(row=5, column=0, sticky="nw", padx=(0, 8))
    tab.negative_label = negative_label  # shown only for an engine that reads it (VUX-2)
    tab.negative_prompt_text = tk.Text(
        adv,
        height=4,
        wrap="word",
    )
    style_text_widget(tab.negative_prompt_text, elevated=True)
    tab.negative_prompt_text.grid(row=5, column=1, columnspan=3, sticky="nsew")
    tab.negative_hint_label = ttk.Label(
        adv, text="Things that should not appear in the clip.", style="Muted.TLabel"
    )
    tab.negative_hint_label.grid(row=6, column=1, columnspan=3, sticky="w", pady=(0, 6))
    tab._attach_setting_help(
        "negative",
        VIDEO_WORKFLOW_SETTING_HELP["negative"],
        negative_label,
        tab.negative_prompt_text,
    )
    # Controls the selected workflow declares (Animate-2 follow and likeness strength); the Motion words are
    # bound to the field above, so they are not listed twice.
    tab.workflow_controls_panel = WorkflowControlsPanel(
        adv, on_change=tab._refresh_workspace_summary
    )
    tab.workflow_controls_panel.bind_control(
        MOTION_PROMPT_CONTROL, tab.motion_intent_panel.phrase_var
    )
    tab.workflow_controls_panel.library_choices = lambda name: _library_files(tab, name)
    tab.workflow_controls_panel.grid(row=7, column=0, columnspan=4, sticky="ew", pady=(0, 6))
    tab.workflow_controls_panel.grid_remove()
    # WAN-LORA: up to two pinned helper LoRAs; shown only for a workflow that takes them.
    tab.helper_loras_panel = HelperLorasPanel(adv, on_change=tab._refresh_workspace_summary)
    tab.helper_loras_panel.grid(row=8, column=0, columnspan=4, sticky="ew", pady=(0, 6))
    tab.helper_loras_panel.grid_remove()
    # VIDEO-LORA-LTX25: one LTX-2 LoRA; shown only for a workflow version that takes it.
    tab.ltx_lora_panel = LtxLoraPanel(adv, on_change=tab._refresh_workspace_summary)
    tab.ltx_lora_panel.grid(row=10, column=0, columnspan=4, sticky="ew", pady=(0, 6))
    tab.ltx_lora_panel.grid_remove()
    svd_row = ttk.Frame(adv, style="Panel.TFrame")
    svd_row.grid(row=9, column=0, columnspan=4, sticky="ew", pady=(0, 6))
    svd_row.grid_remove()  # D7: SVD keeps its own tab
    tab.use_svd_row = svd_row
    tab.use_svd_button = ttk.Button(
        svd_row, text="Use native SVD instead", style="Dark.TButton", command=tab._on_use_svd
    )
    tab.use_svd_button.pack(side="left")
    ttk.Label(
        svd_row,
        text="Opens the Stable Video Diffusion tab with this source image.",
        style="Muted.TLabel",
    ).pack(side="left", padx=(8, 0))


def build_keyframes_section(tab: Any, body: tk.Misc) -> None:
    """Anchors and camera/depth conditioning.  D7: no production engine uses them, so the section is never shown."""

    tab.keyframes_section = DisclosureSection(body, title="Keyframes and conditioning")
    tab.keyframes_section.grid(row=7, column=0, columnspan=4, sticky="ew", pady=(0, 6))
    tab.keyframes_section.grid_remove()
    keyframes = tab.keyframes_section.body
    configure_grid_columns(keyframes, tab._form_columns)
    tab.end_anchor_entry = tab._add_labeled_entry(
        keyframes,
        0,
        "End Anchor",
        variable=tab.end_anchor_var,
        help_key="end_anchor",
    )
    tab.end_anchor_browse = ttk.Button(
        keyframes, text="Browse...", style="Dark.TButton", command=tab._on_browse_end_anchor
    )
    tab.end_anchor_browse.grid(row=0, column=2, sticky="ew", padx=(6, 0))

    tab.mid_anchors_entry = tab._add_labeled_entry(
        keyframes,
        1,
        "Mid Anchors",
        variable=tab.mid_anchors_var,
        width=60,
        helper="Optional, separated by ';'",
        help_key="mid_anchors",
    )
    tab.mid_anchors_browse = ttk.Button(
        keyframes, text="Browse...", style="Dark.TButton", command=tab._on_browse_mid_anchors
    )
    tab.mid_anchors_browse.grid(row=1, column=2, sticky="ew", padx=(6, 0))
    # PR-GUI-110: collapsible; every control and value stays alive while collapsed, and a collapsed header
    # that hides non-default values says so (see _refresh_conditioning_status).  PR-VID-UX-313: the whole
    # section is hidden for a workflow that declares neither camera nor depth conditioning.
    tab.conditioning_section = DisclosureSection(keyframes, title="Advanced Conditioning")
    tab.conditioning_section.grid(row=2, column=0, columnspan=4, sticky="ew", pady=(6, 6))
    conditioning_frame = tab.conditioning_section.body
    tab.conditioning_frame = conditioning_frame
    configure_grid_columns(conditioning_frame, tab._form_columns)
    tab._add_labeled_entry(
        conditioning_frame,
        0,
        "Camera Preset",
        combo=True,
        variable=tab.camera_preset_var,
        values=_CAMERA_PRESETS,
        help_key="camera_preset",
    )
    tab._add_labeled_entry(
        conditioning_frame,
        1,
        "Camera Strength",
        variable=tab.camera_strength_var,
        help_key="camera_strength",
    )
    # CAM-343: no shipped workflow declares camera_intent, so these rows have no effect; the tab shows them
    # only for a workflow that declares it.  The stored key stays readable (old jobs and replays still load).
    tab._camera_rows = [
        *conditioning_frame.grid_slaves(row=0),
        *conditioning_frame.grid_slaves(row=1),
    ]
    tab._add_labeled_entry(
        conditioning_frame,
        2,
        "Depth Source",
        combo=True,
        variable=tab.depth_mode_var,
        values=_DEPTH_INPUT_MODES,
        help_key="depth_mode",
    )
    tab.depth_path_entry = cast(
        ttk.Entry,
        tab._add_labeled_entry(
            conditioning_frame,
            3,
            "Depth Map",
            variable=tab.depth_path_var,
            help_key="depth_path",
        ),
    )
    tab.depth_browse_button = ttk.Button(
        conditioning_frame,
        text="Browse...",
        style="Dark.TButton",
        command=tab._on_browse_depth_map,
    )
    tab.depth_browse_button.grid(row=3, column=2, sticky="ew", padx=(6, 0), pady=(0, 6))
    tab._add_labeled_entry(
        conditioning_frame,
        4,
        "ControlNet Model",
        variable=tab.controlnet_model_var,
        help_key="controlnet_model",
    )
    tab._add_labeled_entry(
        conditioning_frame,
        5,
        "Control Weight",
        variable=tab.controlnet_weight_var,
        help_key="controlnet_weight",
    )
    tab._add_labeled_entry(
        conditioning_frame,
        6,
        "Guidance Start",
        variable=tab.controlnet_guidance_start_var,
        help_key="controlnet_guidance_start",
    )
    tab._add_labeled_entry(
        conditioning_frame,
        7,
        "Guidance End",
        variable=tab.controlnet_guidance_end_var,
        help_key="controlnet_guidance_end",
    )


def build_details_section(tab: Any, body: tk.Misc) -> None:
    """Row 8: the reference text for the tab.  D7: Output Route and the raw Effective settings are not shown (Preview
    plan shows the frozen settings; a changed route is named on the Run summary)."""

    tab.details_section = DisclosureSection(body, title="Details")
    tab.details_section.grid(row=8, column=0, columnspan=4, sticky="ew", pady=(0, 6))
    details = tab.details_section.body
    configure_grid_columns(details, tab._form_columns)
    # The effective-settings string repeats what the form shows, so it is disclosed on demand.
    tab.effective_settings_section = DisclosureSection(details, title="Effective settings")
    tab.effective_settings_section.grid(row=1, column=0, columnspan=4, sticky="ew", pady=(0, 6))
    tab.effective_settings_section.grid_remove()
    tab.effective_settings_section.body.columnconfigure(0, weight=1)
    tab.effective_settings_label = ttk.Label(
        tab.effective_settings_section.body,
        textvariable=tab.effective_settings_var,
        style="Muted.TLabel",
        justify="left",
    )
    tab.effective_settings_label.grid(row=0, column=0, sticky="ew")
    bind_wraplength(tab.effective_settings_label)
    tab.output_route_combo = tab._add_labeled_entry(
        details,
        2,
        "Output Route",
        combo=True,
        variable=tab.output_route_var,
        values=_OUTPUT_ROUTES,
        help_key="output_route",
    )
    for widget in details.grid_slaves(row=2):
        widget.grid_remove()
    tab.workflow_help_panel = ActionExplainerPanel(
        details,
        content=build_video_workflow_guidance(),
        app_state=tab.app_state,
        wraplength=900,
    )
    tab.workflow_help_panel.grid(row=3, column=0, columnspan=4, sticky="ew", pady=(8, 6))
    tab.overview_panel = TabOverviewPanel(
        details,
        content=get_tab_overview_content("video_workflow"),
        app_state=tab.app_state,
    )
    tab.overview_panel.grid(row=4, column=0, columnspan=4, sticky="ew", pady=(0, 6))


def _library_files(tab: Any, name: str) -> list[tuple[str, str]]:
    """VIDEO-10A-PHONE-2: the Motion Library clips tagged for a file control (the phone offers the same ones)."""

    try:
        return library_choices(tab._library_controller().motion_library(), name)
    except (
        LibraryError,
        OSError,
        RuntimeError,
    ):  # no library configured: the field stays a typed path
        return []
