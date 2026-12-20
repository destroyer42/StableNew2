"""Lay out Pipeline workspaces and bridge responsive presentation, stage controls, and working settings."""

from __future__ import annotations

import logging
import time
import tkinter as tk
from tkinter import ttk
from typing import Any

from src.controller.batch_operations_service import build_batch_operations_service
from src.controller.runtime_state import PipelineState
from src.gui import design_system_v2 as design_system
from src.gui.batch_operations_panel_v2 import BatchOperationsPanelV2
from src.gui.dropdown_loader_v2 import DropdownLoader
from src.gui.job_history_panel_v2 import JobHistoryPanelV2
from src.gui.layout_v2 import (
    apply_compact_column_minsizes,
    apply_compact_label_wraps,
    apply_compact_layout_hooks,
    measure_horizontal_extent,
)
from src.gui.panels_v2.history_variation_panel import HistoryVariationPanelV2
from src.gui.panels_v2.queue_panel_v2 import QueuePanelV2
from src.gui.panels_v2.running_job_panel_v2 import RunningJobPanelV2
from src.gui.preview_panel_v2 import PreviewPanelV2
from src.gui.sidebar_panel_v2 import SidebarPanelV2
from src.gui.theme_v2 import CARD_FRAME_STYLE, SURFACE_FRAME_STYLE
from src.gui.tooltip import attach_tooltip, install_full_value_tooltips
from src.gui.view_contracts.pipeline_layout_contract import (
    COMPACT_LABEL_WRAPLENGTH_CAP,
    COMPACT_MINSIZE_SCALES,
    PIPELINE_MIN_REALIZED_WIDTH,
    get_compact_minsize,
    get_stage_card_min_width,
    get_visible_stage_order,
    pipeline_layout_fits,
    select_compact_scale,
    should_probe_normal_layout,
    should_refit_compact,
)
from src.gui.views.stage_cards_panel import StageCardsPanel
from src.gui.widgets.disclosure_section_v2 import DisclosureSection
from src.gui.widgets.scrollable_frame_v2 import ScrollableFrame
from src.gui.widgets.tab_overview_panel_v2 import TabOverviewPanel, get_tab_overview_content
from src.gui.zone_map_v2 import get_pipeline_stage_order
from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.services.ui_state_store import get_ui_state_store
from src.utils.config import ADETAILER_DEFAULT_KEY
from src.utils.process_inspector_v2 import format_process_brief, iter_stablenew_like_processes

logger = logging.getLogger(__name__)


class PipelineTabFrame(ttk.Frame):
    """Layout scaffold for the Pipeline tab."""

    #: The Pipeline's fit-driven compact presentation (PR-GUI-100) caps and restores label wraps exactly, so
    #: width-following wraps (``bind_wraplength``) must not alter labels inside it.
    manages_label_wraps = True

    DEFAULT_COLUMN_WIDTH = design_system.Spacing.XL * 40  # ~640
    MIN_COLUMN_WIDTH = design_system.Spacing.XL * 25  # ~400
    LOGGING_ROW_MIN_HEIGHT = design_system.Spacing.XL * 10
    LOGGING_ROW_WEIGHT = 1
    SLOW_UPDATE_THRESHOLD_MS = 20.0
    HOT_SURFACE_FLUSH_DELAY_MS = 1
    HOT_SURFACE_DEFERRED_RETRY_DELAY_MS = 50
    HOT_SURFACE_DEFERRED_RETRY_LIMIT = 3

    def __init__(
        self,
        master: tk.Misc,
        *,
        prompt_workspace_state: Any = None,
        app_state: Any = None,
        app_controller: Any = None,
        pipeline_controller: Any = None,
        theme: Any = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(master, **kwargs)
        self.prompt_workspace_state = prompt_workspace_state
        self.app_state = app_state
        self.app_controller = app_controller
        self.pipeline_controller = pipeline_controller
        self.theme = theme
        self.state_manager = getattr(self.pipeline_controller, "state_manager", None)
        self._callback_metrics: dict[str, dict[str, float | int]] = {}
        self._hot_surface_dirty: set[str] = set()
        self._hot_surface_flush_scheduled = False
        self._hot_surface_deferred_retry_count = 0
        self._hot_surface_flush_metrics: dict[str, float | int] = {
            "count": 0,
            "total_ms": 0.0,
            "max_ms": 0.0,
            "last_ms": 0.0,
            "slow_count": 0,
        }

        # Initialize pipeline state and enable variables for test compatibility
        self.pipeline_state = PipelineState()
        if self.pipeline_controller and self.app_state:
            try:
                self.pipeline_controller.bind_app_state(self.app_state)
            except Exception:
                pass

        self.rowconfigure(0, weight=0)
        self.rowconfigure(1, weight=1)
        for idx in range(3):
            self.columnconfigure(idx, weight=1, minsize=self.MIN_COLUMN_WIDTH)

        self.overview_panel = TabOverviewPanel(
            self,
            content=get_tab_overview_content("pipeline"),
            app_state=self.app_state,
        )
        self.overview_panel.grid(row=0, column=0, columnspan=3, sticky="ew", padx=8, pady=(8, 0))

        def _create_card(parent: ttk.Frame) -> ttk.Frame:
            card = ttk.Frame(parent, padding=12, style=CARD_FRAME_STYLE)
            card.columnconfigure(0, weight=1)
            return card

        self.left_column = ttk.Frame(self, padding=8, style=SURFACE_FRAME_STYLE)
        self.left_column.grid(row=1, column=0, sticky="nsew")
        self.left_column.rowconfigure(0, weight=1)
        self.left_column.columnconfigure(0, weight=1, minsize=self.MIN_COLUMN_WIDTH - 16)
        self.left_scroll = ScrollableFrame(self.left_column, style=CARD_FRAME_STYLE)
        self.left_scroll.grid(row=0, column=0, sticky="nsew")
        self.left_scroll.columnconfigure(0, weight=1, minsize=self.MIN_COLUMN_WIDTH - 32)
        self.left_scroll.inner.columnconfigure(0, weight=1, minsize=self.MIN_COLUMN_WIDTH - 32)
        self.left_inner = self.left_scroll.inner

        # PR-GUI-H: Remove redundant sidebar_card wrapper - SidebarPanelV2 directly in scroll inner
        self.sidebar = SidebarPanelV2(
            self.left_inner,
            controller=self.app_controller or self.pipeline_controller,
            app_state=self.app_state,
            theme=self.theme,
            on_change=lambda: self._handle_sidebar_change(),
        )
        self.sidebar.pack(fill="both", pady=(0, 12), expand=True)
        # PR-HISTORY-610A: the editor for "Regenerate with Changes"; empty (zero height) unless a variation is the draft.
        self.history_variation_panel = HistoryVariationPanelV2(
            self.left_inner, app_state=self.app_state
        )
        self.history_variation_panel.pack(fill="x", pady=(0, 12), before=self.sidebar)

        # PR-GUI-H: prompt_text and refresh_packs_button moved to sidebar Pack Selector card
        # Keep references for compatibility
        self.prompt_text = getattr(self.sidebar, "prompt_text", tk.Entry(self.left_inner))
        self.refresh_packs_button = getattr(self.sidebar, "refresh_packs_button", None)
        if self.prompt_text:
            attach_tooltip(self.prompt_text, "Primary text prompt for the active pipeline.")
        # JT05-friendly attribute for tracking the img2img/upscale input image path
        self.input_image_path: str = ""

        self.center_column = ttk.Frame(self, padding=8, style=SURFACE_FRAME_STYLE)
        self.center_column.grid(row=1, column=1, sticky="nsew")
        self.center_column.rowconfigure(0, weight=1)
        self.center_column.columnconfigure(0, weight=1, minsize=self.MIN_COLUMN_WIDTH - 16)
        self.stage_scroll = ScrollableFrame(self.center_column, style=CARD_FRAME_STYLE)
        self.stage_scroll.grid(row=0, column=0, sticky="nsew")
        self.stage_scroll.columnconfigure(0, weight=1, minsize=get_stage_card_min_width())
        self.stage_scroll.inner.columnconfigure(0, weight=1, minsize=get_stage_card_min_width())
        self.stage_cards_frame = self.stage_scroll.inner

        self.right_column = ttk.Frame(self, padding=8, style=SURFACE_FRAME_STYLE)
        self.right_column.grid(row=1, column=2, sticky="nsew")
        self.right_column.rowconfigure(0, weight=1)
        self.right_column.columnconfigure(0, weight=1, minsize=self.MIN_COLUMN_WIDTH - 16)
        queue_controller = self.app_controller or self.pipeline_controller

        self.right_scroll = ScrollableFrame(self.right_column, style=CARD_FRAME_STYLE)
        self.right_scroll.grid(row=0, column=0, sticky="nsew")
        self.right_scroll.columnconfigure(0, weight=1, minsize=self.MIN_COLUMN_WIDTH - 32)
        self.right_scroll.inner.columnconfigure(0, weight=1, minsize=self.MIN_COLUMN_WIDTH - 32)
        self.right_scroll.inner.rowconfigure(0, weight=1)
        self.right_scroll.inner.rowconfigure(3, weight=1)  # History row gets weight

        preview_card = _create_card(self.right_scroll.inner)
        preview_card.grid(row=0, column=0, sticky="nsew", padx=(0, 12), pady=(0, 8))
        preview_card.rowconfigure(0, weight=1)
        self.preview_panel = PreviewPanelV2(
            preview_card,
            controller=queue_controller,
            app_state=self.app_state,
            theme=self.theme,
            manage_app_state_subscriptions=False,
        )
        self.preview_panel.grid(row=0, column=0, sticky="nsew")

        # PR-GUI-F1: Run Controls panel removed - controls moved to QueuePanelV2

        queue_card = _create_card(self.right_scroll.inner)
        queue_card.grid(row=1, column=0, sticky="ew", padx=(0, 12), pady=(0, 8))
        self.queue_panel = QueuePanelV2(
            queue_card,
            controller=queue_controller,
            app_state=self.app_state,
            manage_app_state_subscriptions=False,
        )
        self.queue_panel.grid(row=0, column=0, sticky="ew")

        running_job_card = _create_card(self.right_scroll.inner)
        running_job_card.grid(row=2, column=0, sticky="ew", padx=(0, 12), pady=(0, 8))
        self.running_job_panel = RunningJobPanelV2(
            running_job_card,
            controller=queue_controller,
            app_state=self.app_state,
        )
        self.running_job_panel.grid(row=0, column=0, sticky="ew")

        history_card = _create_card(self.right_scroll.inner)
        history_card.grid(row=3, column=0, sticky="nsew", padx=(0, 12), pady=(0, 0))
        history_card.rowconfigure(0, weight=1)
        self.history_panel = JobHistoryPanelV2(
            history_card,
            controller=queue_controller,
            app_state=self.app_state,
            theme=self.theme,
            manage_app_state_subscriptions=False,
        )
        self.history_panel.grid(row=0, column=0, sticky="nsew")
        self._bind_hot_surface_map_events()

        # PR-BATCH-OPS-201: unified Review / Video Workflow batch operations, a collapsed disclosure that reads
        # the repository only while open. It adds no controller or queue authority of its own.
        batches_card = _create_card(self.right_scroll.inner)
        batches_card.grid(row=4, column=0, sticky="ew", padx=(0, 12), pady=(8, 0))
        batches_card.columnconfigure(0, weight=1)
        self.batches_section = DisclosureSection(batches_card, title="Batches", expanded=False)
        self.batches_section.grid(row=0, column=0, sticky="ew")
        self.batches_panel = BatchOperationsPanelV2(
            self.batches_section.body,
            service=build_batch_operations_service(queue_controller),
            main_window_provider=lambda: getattr(queue_controller, "main_window", None),
            visibility_mode=lambda: getattr(self.app_state, "content_visibility_mode", "nsfw"),
        )
        self.batches_panel.grid(row=0, column=0, sticky="nsew")
        self.batches_section.body.columnconfigure(0, weight=1)

        self.right_scroll.inner.rowconfigure(4, weight=0)

        self.stage_cards_panel = StageCardsPanel(
            self.stage_cards_frame,
            controller=self.pipeline_controller,
            theme=self.theme,
            app_state=self.app_state,
            base_generation_panel=getattr(self.sidebar, "base_generation_panel", None),
            on_change=lambda: self._sync_state_overrides(),
        )
        self.stage_cards_panel.pack(fill="both", expand=True)
        base_generation_panel = getattr(self.sidebar, "base_generation_panel", None)
        img2img_card = getattr(self.stage_cards_panel, "img2img_card", None)
        upscale_card = getattr(self.stage_cards_panel, "upscale_card", None)
        self.txt2img_width = getattr(base_generation_panel, "width_var", tk.IntVar(value=512))
        self.txt2img_height = getattr(base_generation_panel, "height_var", tk.IntVar(value=512))
        self.txt2img_steps = getattr(base_generation_panel, "steps_var", tk.IntVar(value=20))
        self.txt2img_cfg_scale = getattr(base_generation_panel, "cfg_var", tk.DoubleVar(value=7.0))
        self.img2img_width = getattr(img2img_card, "width_var", tk.IntVar(value=512))
        self.img2img_height = getattr(img2img_card, "height_var", tk.IntVar(value=512))
        self.img2img_strength = getattr(img2img_card, "denoise_var", tk.DoubleVar(value=0.3))
        self.upscale_scale = getattr(upscale_card, "factor_var", tk.DoubleVar(value=2.0))
        self.upscale_steps = getattr(upscale_card, "steps_var", tk.IntVar(value=20))
        self.upscale_tile_size = getattr(upscale_card, "tile_size_var", tk.IntVar(value=512))
        self.upscale_denoise = getattr(upscale_card, "denoise_var", tk.DoubleVar(value=0.35))

        # Stage toggle vars and upscale proxies (JT05 compatibility)
        # CRITICAL: These are read by controller when applying config - defaults must be correct
        self.txt2img_enabled = tk.BooleanVar(value=True)  # Only txt2img should default to True
        self.img2img_enabled = tk.BooleanVar(value=False)
        self.adetailer_enabled = tk.BooleanVar(
            value=True
        )  # PR-DEFAULT-ADETAILER: Default to True for visibility
        self.upscale_enabled = tk.BooleanVar(value=False)

        self.upscale_factor = tk.DoubleVar(value=2.0)
        self.upscale_model = tk.StringVar()
        self.upscale_tile_size = tk.IntVar(value=512)

        upscale_card = getattr(self.stage_cards_panel, "upscale_card", None)
        if upscale_card is not None:
            try:
                self.upscale_factor = upscale_card.factor_var
            except Exception:
                pass
            try:
                self.upscale_model = upscale_card.upscaler_var
            except Exception:
                pass
            try:
                self.upscale_tile_size = upscale_card.tile_size_var
            except Exception:
                pass

        try:
            self.txt2img_enabled.trace_add(
                "write",
                lambda *_: self._on_stage_toggle_var("txt2img", self.txt2img_enabled),
            )
            self.img2img_enabled.trace_add(
                "write",
                lambda *_: self._on_stage_toggle_var("img2img", self.img2img_enabled),
            )
            self.upscale_enabled.trace_add(
                "write",
                lambda *_: self._on_stage_toggle_var("upscale", self.upscale_enabled),
            )
            self.adetailer_enabled.trace_add(
                "write",
                lambda *_: self._on_stage_toggle_var("adetailer", self.adetailer_enabled),
            )
        except Exception:
            pass
        self._publish_pipeline_stage_flags()

        self._sync_state_overrides()
        self._handle_sidebar_change()

        if self.app_state is not None:
            try:
                self.app_state.add_resource_listener(self._on_app_state_resources_changed)
                self.app_state.subscribe("job_draft", self._on_job_draft_changed)
                self.app_state.subscribe("queue_jobs", self._on_queue_jobs_changed)
                self.app_state.subscribe("running_job", self._on_running_job_changed)
                self.app_state.subscribe("runtime_status", self._on_runtime_status_changed)
                self.app_state.subscribe("queue_status", self._on_queue_status_changed)
                self.app_state.subscribe("is_queue_paused", self._on_queue_control_changed)
                self.app_state.subscribe("auto_run_queue", self._on_queue_control_changed)
                self.app_state.subscribe("history_items", self._on_history_items_changed)
                self.app_state.subscribe("preview_jobs", self._on_preview_jobs_changed)
                self.app_state.subscribe(
                    "pipeline_stage_enabled", self._on_app_state_pipeline_stage_enabled_changed
                )
                self.app_state.subscribe(
                    "content_visibility_mode", lambda *_: self.batches_panel.on_visibility_changed()
                )
            except Exception:
                pass
            self._on_app_state_resources_changed(self.app_state.resources)
            self._on_job_draft_changed()
            self._on_queue_jobs_changed()
            self._on_running_job_changed()
            self._on_queue_status_changed()
            self._on_history_items_changed()
            self._on_preview_jobs_changed()
            if hasattr(self, "run_controls"):
                self.run_controls.update_from_app_state(self.app_state)
        # PR-GUI-D: ScrollableFrame already handles mouse wheel; remove redundant calls
        attach_tooltip(self.sidebar, "Pipeline controls and prompt packs.")

        self.pack_loader_compat = self.sidebar
        self.left_compat = self.sidebar

        # PR-GUI-100: the root window size is owned by the shared screen-aware window layout contract
        # (view_contracts/window_layout_contract.py); this tab never resizes the root.
        self._hot_surfaces_flushed_on_map = False
        # Responsive presentation state (PR-GUI-100): presentation only, never a second state authority.
        self._compact_layout = False
        self._compact_scale: float | None = None
        self._normal_unfit_width: int | None = (
            None  # widest width at which the normal layout was measured not to fit
        )
        self._compact_search_width = 0
        self._responsive_eval_width = 0
        self._responsive_after_id: str | None = None
        self.bind("<Map>", self._on_first_map)
        self.bind("<Configure>", self._on_layout_configure, add="+")
        self._bind_process_inspector_shortcut()

    def restore_working_settings(self, controller: Any) -> None:
        """Restore once, after the controller can reach the constructed stage cards."""
        if getattr(self, "_working_settings_restored", False):
            return
        self._working_settings_restored = True
        adetailer_card = getattr(self.stage_cards_panel, "adetailer_card", None)
        manager = getattr(controller, "_config_manager", None)
        if adetailer_card is not None:
            listener = getattr(controller, "on_adetailer_config_changed", None)
            if callable(listener):
                self.stage_cards_panel.add_adetailer_listener(listener)
            update_settings = getattr(manager, "update_settings", None)
            if callable(update_settings):
                adetailer_card.set_default_saver(
                    lambda config: update_settings({ADETAILER_DEFAULT_KEY: config})
                )
            get_setting = getattr(manager, "get_setting", None)
            defaults = get_setting(ADETAILER_DEFAULT_KEY) if callable(get_setting) else None
            if isinstance(defaults, dict):
                self.stage_cards_panel.load_adetailer_config(defaults)
        if controller:
            try:
                controller.restore_last_run()
            except Exception:
                pass
            # Saved startup defaults win over the last run; they only fill the working controls (no scan, no launch).
            restore_startup = getattr(controller, "restore_startup_defaults", None)
            if callable(restore_startup):
                try:
                    restore_startup()
                except (
                    AttributeError,
                    KeyError,
                    OSError,
                    RuntimeError,
                    TypeError,
                    ValueError,
                    tk.TclError,
                ):
                    logger.warning("startup defaults could not be restored", exc_info=True)

        if adetailer_card is not None:
            adetailer_card.restore_working_draft(get_ui_state_store())

    def _on_first_map(self, event: tk.Event | None = None) -> None:
        """Called when the Pipeline tab becomes visible: flush deferred hot surfaces (never resizes the root)."""
        self._hot_surfaces_flushed_on_map = True
        self._schedule_hot_surface_flush_if_needed()
        self._schedule_responsive_layout()

    # -- responsive presentation (PR-GUI-100) ---------------------------------------------------------------------------
    #
    # The Pipeline shows its normal three-column presentation when the rendered layout fits and otherwise a reversible
    # compact presentation, decided from measured geometry (no fixed pixel breakpoint): fonts, display scaling and the Tk
    # build all change how much width the forms need. Only grid-column minimums, label wraps and a few grid cells change;
    # no widget is moved to another parent, recreated or rebound, so no state, controller or scroll ownership is involved.

    def flush_adetailer_draft(self) -> bool:
        card = getattr(self.stage_cards_panel, "adetailer_card", None)
        return card is None or card.flush_working_draft()

    def _on_layout_configure(self, event: tk.Event | None = None) -> None:
        if event is not None and event.widget is not self:
            return
        self._schedule_responsive_layout()

    def _schedule_responsive_layout(self) -> None:
        """Coalesce resize events: evaluate once the geometry has settled."""
        if self._responsive_after_id is not None:
            return
        try:
            self._responsive_after_id = self.after_idle(self._run_responsive_layout)
        except tk.TclError:
            self._responsive_after_id = None

    def _run_responsive_layout(self) -> None:
        self._responsive_after_id = None
        try:
            if not self.winfo_exists() or not self.winfo_viewable():
                return  # a hidden tab is evaluated when it maps
            self._apply_responsive_layout(self.winfo_width())
            install_full_value_tooltips(
                self
            )  # narrow comboboxes keep their selected model/checkpoint inspectable
        except tk.TclError:
            return

    def _apply_responsive_layout(self, width: int) -> None:
        """Pick normal or compact presentation for ``width`` from the measured fit (deterministic, no oscillation)."""
        if width < PIPELINE_MIN_REALIZED_WIDTH or width == self._responsive_eval_width:
            return  # unrealized geometry, or nothing changed since the last evaluation
        self._responsive_eval_width = width
        if self._compact_layout:
            if should_probe_normal_layout(width, self._normal_unfit_width):
                self._set_presentation(compact=False)
                if self._layout_fits():
                    return
                self._normal_unfit_width = width
                self._fit_compact_presentation()
            elif not self._layout_fits() or should_refit_compact(width, self._compact_search_width):
                self._fit_compact_presentation()
            return
        if self._layout_fits():
            return
        self._normal_unfit_width = width
        self._fit_compact_presentation()

    def normal_layout_fits(self) -> bool:
        """Whether the normal presentation fits right now; leaves the current presentation unchanged."""
        compact, scale = self._compact_layout, self._compact_scale
        self._set_presentation(compact=False)
        fits = self._layout_fits()
        self._set_presentation(compact=compact, scale=scale)
        return fits

    def _fit_compact_presentation(self) -> None:
        """Enter compact presentation at the least aggressive scale that fits (the smallest if none does)."""

        def fits_at(scale: float) -> bool:
            self._set_presentation(compact=True, scale=scale)
            return self._layout_fits()

        scale, _fits = select_compact_scale(fits_at)
        if self._compact_scale != scale:
            self._set_presentation(compact=True, scale=scale)
        self._compact_search_width = self.winfo_width()
        self.update_idletasks()  # captions wrap to their final slots
        for scroll in (self.left_scroll, self.stage_scroll, self.right_scroll):
            apply_compact_label_wraps(scroll, True, COMPACT_LABEL_WRAPLENGTH_CAP)

    def _set_presentation(self, *, compact: bool, scale: float | None = None) -> None:
        if compact:
            scale = COMPACT_MINSIZE_SCALES[0] if scale is None else scale
            for scroll in (self.left_scroll, self.stage_scroll):
                apply_compact_column_minsizes(
                    scroll, True, lambda minsize, _scale=scale: get_compact_minsize(minsize, _scale)
                )
        else:
            scale = None
            for scroll in (self.left_scroll, self.stage_scroll):
                apply_compact_column_minsizes(scroll, False, lambda minsize: minsize)
        if compact != self._compact_layout:
            for scroll in (self.left_scroll, self.stage_scroll):
                apply_compact_layout_hooks(scroll, compact)
            if not compact:
                for scroll in (self.left_scroll, self.stage_scroll, self.right_scroll):
                    apply_compact_label_wraps(scroll, False, COMPACT_LABEL_WRAPLENGTH_CAP)
            else:
                self.update_idletasks()
                for scroll in (self.left_scroll, self.stage_scroll, self.right_scroll):
                    apply_compact_label_wraps(scroll, True, COMPACT_LABEL_WRAPLENGTH_CAP)
        self._compact_layout = compact
        self._compact_scale = scale

    def _layout_fits(self) -> bool:
        """Whether every actionable control in the left and stage surfaces fits its viewport as rendered now."""
        self.update_idletasks()
        return pipeline_layout_fits(
            [
                measure_horizontal_extent(scroll.inner, scroll.viewport_width())
                for scroll in (self.left_scroll, self.stage_scroll)
            ]
        )

    def update_pack_list(self, pack_names: list[str]) -> None:
        """Update the pack list in the pack loader compat."""
        self.pack_loader_compat.set_pack_names(pack_names)

    def _sync_state_overrides(self) -> None:
        self._publish_pipeline_presentation_values()
        if not self.state_manager:
            return
        # Guard against early callback before stage_cards_panel is assigned
        if not hasattr(self, "stage_cards_panel") or self.stage_cards_panel is None:
            return
        prompt_text = ""
        try:
            if self.prompt_workspace_state is not None:
                prompt_text = self.prompt_workspace_state.get_current_prompt_text() or ""
        except Exception:
            prompt_text = ""

        if not prompt_text and hasattr(self, "prompt_text"):
            try:
                prompt_text = self.prompt_text.get() or ""
            except Exception:
                pass

        overrides: dict[str, Any] = {}
        sidebar = getattr(self, "sidebar", None)
        if sidebar is not None and hasattr(sidebar, "get_base_generation_overrides"):
            try:
                overrides.update(sidebar.get_base_generation_overrides())
            except Exception:
                pass
        stage_overrides = self.stage_cards_panel.to_overrides(prompt_text=prompt_text)
        overrides.update(stage_overrides)
        flags = getattr(self.app_state, "get_pipeline_stage_flags", None)
        if callable(flags):
            pipeline = dict(overrides.get("pipeline") or {})
            pipeline["adetailer_enabled"] = bool(flags().get("adetailer", False))
            overrides["pipeline"] = pipeline
        try:
            self.state_manager.pipeline_overrides = overrides
        except Exception:
            setter = getattr(self.state_manager, "set_pipeline_overrides", None)
            if callable(setter):
                try:
                    setter(overrides)
                except Exception:
                    pass

    def _on_stage_toggle_var(self, stage_name: str, var: tk.BooleanVar) -> None:
        if not hasattr(self, "stage_cards_panel") or self.stage_cards_panel is None:
            return
        try:
            enabled = bool(var.get())
            self.stage_cards_panel.set_stage_enabled(stage_name, enabled)
        except Exception:
            pass
        self._publish_pipeline_stage_flags(only=stage_name)
        if stage_name == "adetailer":
            self._sync_state_overrides()

    _PIPELINE_STAGES = ("txt2img", "img2img", "adetailer", "upscale")
    _VARIABLE_ERRORS = (tk.TclError, ValueError, TypeError, AttributeError)

    def _publish_pipeline_stage_flags(self, only: str | None = None) -> None:
        """Project the Tk stage variables into AppStateV2 (the controller reads the projection)."""
        setter = getattr(self.app_state, "set_pipeline_stage_enabled", None)
        if not callable(setter):
            return
        for stage_name in (only,) if only else self._PIPELINE_STAGES:
            variable = getattr(self, f"{stage_name}_enabled", None)
            if variable is None:
                continue
            try:
                value = bool(variable.get())
            except self._VARIABLE_ERRORS:
                continue
            setter(stage_name, value)

    def _publish_pipeline_presentation_values(self) -> None:
        """Publish the prompt and upscale control values for the controller's legacy readers."""
        state = getattr(self, "app_state", None)
        set_prompt = getattr(state, "set_pipeline_prompt_text", None)
        if callable(set_prompt):
            try:
                prompt = self.prompt_text.get() or ""
            except self._VARIABLE_ERRORS:
                prompt = ""
            set_prompt(prompt)
        set_upscale = getattr(state, "set_pipeline_upscale_params", None)
        if callable(set_upscale):
            try:
                factor = float(self.upscale_factor.get())
            except self._VARIABLE_ERRORS:
                factor = 2.0
            try:
                model = str(self.upscale_model.get() or "").strip()
            except self._VARIABLE_ERRORS:
                model = ""
            try:
                tile_size = int(self.upscale_tile_size.get())
            except self._VARIABLE_ERRORS:
                tile_size = 0
            set_upscale(factor=factor, model=model, tile_size=tile_size)

    def _on_app_state_pipeline_stage_enabled_changed(self) -> None:
        getter = getattr(self.app_state, "get_pipeline_stage_flags", None)
        if not callable(getter):
            return
        flags = getter()
        for stage_name in self._PIPELINE_STAGES:
            variable = getattr(self, f"{stage_name}_enabled", None)
            if variable is None or stage_name not in flags:
                continue
            target = bool(flags[stage_name])
            try:
                if bool(variable.get()) != target:
                    variable.set(target)
            except self._VARIABLE_ERRORS:
                continue

    def _apply_stage_visibility(self) -> None:
        stage_order = get_pipeline_stage_order() or ["txt2img", "img2img", "ADetailer", "upscale"]
        enabled = (
            self.sidebar.get_enabled_stages()
            if hasattr(self, "sidebar")
            else ["txt2img", "img2img", "ADetailer", "upscale"]
        )
        mapping = {
            stage_name: getattr(self.stage_cards_panel, f"{stage_name}_card", None)
            for stage_name in stage_order
        }
        visible_stage_names = get_visible_stage_order(stage_order, enabled)
        ordered_cards = [mapping[name] for name in visible_stage_names if mapping.get(name)]

        for idx, card in enumerate(ordered_cards):
            is_last = idx == len(ordered_cards) - 1
            card.grid(row=idx, column=0, sticky="nsew", pady=(0, 0) if is_last else (0, 6))

        for card in mapping.values():
            if card and card not in ordered_cards:
                card.grid_remove()

    def _bind_process_inspector_shortcut(self) -> None:
        """Register the hidden Ctrl+Alt+P shortcut for the diagnostic helper."""
        try:
            self.bind_all("<Control-Alt-P>", self._on_process_inspector_shortcut, add="+")
        except Exception:
            pass

    def _on_process_inspector_shortcut(self, event: tk.Event | None = None) -> None:
        """Invoke the process-inspection helper when the shortcut fires."""
        self._run_process_inspector()

    def _run_process_inspector(self) -> None:
        processes = list(iter_stablenew_like_processes())
        if not processes:
            self._log_process_inspector_message(
                "[PROC] inspector: no StableNew-like python processes found."
            )
            return
        for proc in processes:
            self._log_process_inspector_message(format_process_brief(proc))

    def _log_process_inspector_message(self, message: str) -> None:
        """Write the given message to the GUI log panel and trace handler."""
        controller = self.app_controller
        if controller is not None:
            append = getattr(controller, "_append_log", None)
            if callable(append):
                try:
                    append(message)
                except Exception:
                    pass
        logger.info(message)

    def _handle_sidebar_change(self) -> None:
        def _run() -> None:
            self._apply_stage_visibility()
            self._sync_state_overrides()
            if hasattr(self, "preview_panel"):
                try:
                    self.preview_panel.update_from_controls(self.sidebar)
                except Exception:
                    pass
            controller = self.app_controller or self.pipeline_controller
            request_preview_refresh = getattr(controller, "request_preview_refresh", None)
            if callable(request_preview_refresh):
                request_preview_refresh()
            else:
                self._refresh_preview_from_pipeline_jobs()

        self._measure_callback("_handle_sidebar_change", _run)

    def _on_restore_last_run_clicked(self) -> None:
        controller = self.app_controller or self.pipeline_controller
        if not controller:
            return
        try:
            controller.restore_last_run(force=True)
        except Exception:
            pass

    def _on_app_state_resources_changed(
        self, resources: dict[str, list[Any]] | None = None
    ) -> None:
        def _run() -> None:
            if resources:
                # Keep all WebUI resource widget updates on the shared loader path.
                DropdownLoader().apply(resources, pipeline_tab=self)

        self._measure_callback("_on_app_state_resources_changed", _run)

    def _on_job_draft_changed(self) -> None:
        def _run() -> None:
            if self.app_state is None:
                return
            controller = self.app_controller or self.pipeline_controller
            request_preview_refresh = getattr(controller, "request_preview_refresh", None)
            if callable(request_preview_refresh):
                try:
                    request_preview_refresh()
                except Exception:
                    pass
            else:
                try:
                    self._refresh_preview_from_pipeline_jobs()
                except Exception:
                    pass
            self._mark_hot_surface_dirty("preview")

        self._measure_callback("_on_job_draft_changed", _run)

    def _refresh_preview_from_pipeline_jobs(self) -> bool:
        """Attempt to render JobUiSummary data before falling back to draft text."""

        def _run() -> bool:
            records = self._get_pipeline_preview_jobs()
            if self.app_state and hasattr(self.app_state, "set_preview_jobs"):
                try:
                    self.app_state.set_preview_jobs(records)
                except Exception:
                    pass
            return bool(records)

        return bool(self._measure_callback("_refresh_preview_from_pipeline_jobs", _run))

    def _get_pipeline_preview_jobs(self) -> list[NormalizedJobRecord]:
        controller = self.pipeline_controller or getattr(
            self.app_controller, "pipeline_controller", None
        )
        if controller is None:
            return []
        getter = getattr(controller, "get_preview_jobs", None)
        if not callable(getter):
            return []
        try:
            return getter()
        except Exception:
            return []

    def _on_queue_items_changed(self) -> None:
        def _run() -> None:
            self._mark_hot_surface_dirty("queue")

        self._measure_callback("_on_queue_items_changed", _run)

    def _on_queue_jobs_changed(self) -> None:
        def _run() -> None:
            self._mark_hot_surface_dirty("queue")

        self._measure_callback("_on_queue_jobs_changed", _run)

    def _on_running_job_changed(self) -> None:
        def _run() -> None:
            self._mark_hot_surface_dirty("running", "queue")

        self._measure_callback("_on_running_job_changed", _run)

    def _on_runtime_status_changed(self) -> None:
        def _run() -> None:
            self._mark_hot_surface_dirty("running")

        self._measure_callback("_on_runtime_status_changed", _run)

    def _on_queue_status_changed(self) -> None:
        def _run() -> None:
            self._mark_hot_surface_dirty("queue")

        self._measure_callback("_on_queue_status_changed", _run)

    def _on_queue_control_changed(self) -> None:
        """Pause/auto-run changes alter the Queue panel's controls even when queue membership is unchanged."""

        def _run() -> None:
            self._mark_hot_surface_dirty("queue")

        self._measure_callback("_on_queue_control_changed", _run)

    def _on_history_items_changed(self) -> None:
        def _run() -> None:
            self._mark_hot_surface_dirty("history")

        self._measure_callback("_on_history_items_changed", _run)

    def _on_preview_jobs_changed(self) -> None:
        def _run() -> None:
            self._mark_hot_surface_dirty("preview")

        self._measure_callback("_on_preview_jobs_changed", _run)

    def _ensure_hot_surface_state(self) -> None:
        if not hasattr(self, "_hot_surface_dirty"):
            self._hot_surface_dirty = set()
        if not hasattr(self, "_hot_surface_flush_scheduled"):
            self._hot_surface_flush_scheduled = False
        if not hasattr(self, "_hot_surface_deferred_retry_count"):
            self._hot_surface_deferred_retry_count = 0
        if not hasattr(self, "_hot_surface_flush_metrics"):
            self._hot_surface_flush_metrics = {
                "count": 0,
                "total_ms": 0.0,
                "max_ms": 0.0,
                "last_ms": 0.0,
                "slow_count": 0,
            }

    def _bind_hot_surface_map_events(self) -> None:
        """Resume deferred projections when a previously hidden surface maps."""
        for surface_name in ("preview", "queue", "running", "history"):
            widget = getattr(self, f"{surface_name}_panel", None)
            if widget is None or not hasattr(widget, "bind"):
                continue
            try:
                widget.bind(
                    "<Map>",
                    lambda _event, name=surface_name: self._on_hot_surface_mapped(name),
                    add="+",
                )
            except Exception:
                continue

    def _on_hot_surface_mapped(self, surface_name: str) -> None:
        self._ensure_hot_surface_state()
        if surface_name in self._hot_surface_dirty:
            self._hot_surface_deferred_retry_count = 0
            self._schedule_hot_surface_flush_if_needed()

    def _ensure_callback_metrics_state(self) -> None:
        if not hasattr(self, "_callback_metrics"):
            self._callback_metrics = {}

    def _mark_hot_surface_dirty(self, *surfaces: str) -> None:
        if not surfaces:
            return
        self._ensure_hot_surface_state()
        self._hot_surface_dirty.update(surface for surface in surfaces if surface)
        self._hot_surface_deferred_retry_count = 0
        self._schedule_hot_surface_flush_if_needed()

    def _schedule_hot_surface_flush_if_needed(self, *, delay_ms: int | None = None) -> None:
        self._ensure_hot_surface_state()
        if self._hot_surface_flush_scheduled:
            return
        if not self._hot_surface_dirty:
            return
        self._hot_surface_flush_scheduled = True
        try:
            delay = self.HOT_SURFACE_FLUSH_DELAY_MS if delay_ms is None else max(0, int(delay_ms))
            self.after(delay, self._flush_hot_surfaces)
        except Exception:
            self._hot_surface_flush_scheduled = False
            self._flush_hot_surfaces()

    @staticmethod
    def _surface_is_visible(widget: Any) -> bool:
        try:
            return bool(widget.winfo_ismapped())
        except Exception:
            return True

    def _flush_hot_surfaces(self) -> None:
        self._ensure_hot_surface_state()
        dirty = set(self._hot_surface_dirty)
        self._hot_surface_dirty.clear()
        self._hot_surface_flush_scheduled = False
        if not dirty:
            return

        start = time.perf_counter()
        app_state = self.app_state
        deferred: set[str] = set()
        if app_state is not None:
            if "queue" in dirty and hasattr(self, "queue_panel"):
                if self._surface_is_visible(self.queue_panel):
                    try:
                        self.queue_panel.update_from_app_state(app_state)
                    except Exception as exc:
                        logger.warning("Queue projection refresh failed: %s", exc)
                else:
                    deferred.add("queue")
            if "running" in dirty and hasattr(self, "running_job_panel"):
                if self._surface_is_visible(self.running_job_panel):
                    try:
                        self.running_job_panel.update_from_app_state(app_state)
                    except Exception:
                        pass
                else:
                    deferred.add("running")
            if "history" in dirty and hasattr(self, "history_panel"):
                if self._surface_is_visible(self.history_panel):
                    try:
                        self.history_panel.update_from_app_state(app_state)
                    except Exception:
                        pass
                else:
                    deferred.add("history")
            if "preview" in dirty and hasattr(self, "preview_panel"):
                if self._surface_is_visible(self.preview_panel):
                    try:
                        preview_jobs = list(getattr(app_state, "preview_jobs", None) or [])
                        if preview_jobs:
                            self.preview_panel.set_preview_jobs(preview_jobs)
                        else:
                            self.preview_panel.update_from_job_draft(
                                getattr(app_state, "job_draft", None)
                            )
                        self.preview_panel.update_from_app_state(app_state)
                    except Exception as exc:
                        logger.warning("Preview projection refresh failed: %s", exc)
                else:
                    deferred.add("preview")

        if dirty & {"queue", "history"} and hasattr(self, "batches_panel"):
            # Debounced, and only while the Batches view is open and on screen.
            self.batches_panel.request_refresh_if_visible()

        if deferred:
            self._hot_surface_dirty.update(deferred)
            if self._hot_surface_deferred_retry_count < self.HOT_SURFACE_DEFERRED_RETRY_LIMIT:
                self._hot_surface_deferred_retry_count += 1
                self._schedule_hot_surface_flush_if_needed(
                    delay_ms=self.HOT_SURFACE_DEFERRED_RETRY_DELAY_MS
                )
        else:
            self._hot_surface_deferred_retry_count = 0

        elapsed_ms = (time.perf_counter() - start) * 1000.0
        metrics = self._hot_surface_flush_metrics
        metrics["count"] = int(metrics["count"]) + 1
        metrics["total_ms"] = float(metrics["total_ms"]) + float(elapsed_ms)
        metrics["last_ms"] = float(elapsed_ms)
        metrics["max_ms"] = max(float(metrics["max_ms"]), float(elapsed_ms))
        if elapsed_ms >= float(self.SLOW_UPDATE_THRESHOLD_MS):
            metrics["slow_count"] = int(metrics["slow_count"]) + 1

    def _measure_callback(self, name: str, fn: Any) -> Any:
        start = time.perf_counter()
        try:
            return fn()
        finally:
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            self._record_callback_metric(name, elapsed_ms)

    def _record_callback_metric(self, name: str, elapsed_ms: float) -> None:
        self._ensure_callback_metrics_state()
        metrics = self._callback_metrics.setdefault(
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
        if elapsed_ms >= float(self.SLOW_UPDATE_THRESHOLD_MS):
            metrics["slow_count"] = int(metrics["slow_count"]) + 1

    def get_diagnostics_snapshot(self) -> dict[str, Any]:
        self._ensure_callback_metrics_state()
        self._ensure_hot_surface_state()
        callback_metrics: dict[str, dict[str, float | int]] = {}
        for name, metrics in sorted(self._callback_metrics.items()):
            count = int(metrics.get("count", 0) or 0)
            total_ms = float(metrics.get("total_ms", 0.0) or 0.0)
            callback_metrics[name] = {
                "count": count,
                "avg_ms": round(total_ms / count, 3) if count else 0.0,
                "max_ms": round(float(metrics.get("max_ms", 0.0) or 0.0), 3),
                "last_ms": round(float(metrics.get("last_ms", 0.0) or 0.0), 3),
                "slow_count": int(metrics.get("slow_count", 0) or 0),
            }
        hot_surface_flush_count = int(self._hot_surface_flush_metrics.get("count", 0) or 0)
        hot_surface_flush_total = float(self._hot_surface_flush_metrics.get("total_ms", 0.0) or 0.0)
        return {
            "slow_threshold_ms": float(self.SLOW_UPDATE_THRESHOLD_MS),
            "callback_metrics": callback_metrics,
            "hot_surface_scheduler": {
                "count": hot_surface_flush_count,
                "avg_ms": round(hot_surface_flush_total / hot_surface_flush_count, 3)
                if hot_surface_flush_count
                else 0.0,
                "max_ms": round(
                    float(self._hot_surface_flush_metrics.get("max_ms", 0.0) or 0.0), 3
                ),
                "last_ms": round(
                    float(self._hot_surface_flush_metrics.get("last_ms", 0.0) or 0.0), 3
                ),
                "slow_count": int(self._hot_surface_flush_metrics.get("slow_count", 0) or 0),
                "dirty_pending": sorted(self._hot_surface_dirty),
                "scheduled": bool(self._hot_surface_flush_scheduled),
            },
            "running_job_panel": self.running_job_panel.get_diagnostics_snapshot()
            if hasattr(self, "running_job_panel")
            else {},
            "queue_panel": self.queue_panel.get_diagnostics_snapshot()
            if hasattr(self, "queue_panel")
            else {},
            "history_panel": self.history_panel.get_diagnostics_snapshot()
            if hasattr(self, "history_panel")
            else {},
            "preview_panel": self.preview_panel.get_diagnostics_snapshot()
            if hasattr(self, "preview_panel")
            else {},
        }


PipelineTabFrame = PipelineTabFrame
