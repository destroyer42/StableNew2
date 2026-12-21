# Used by tests and entrypoint contract
"""Compose the V2 Tk window, workspace tabs, runtime wiring, and operator status controls."""

from __future__ import annotations

import logging
import os
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any

from src.api.webui_process_manager import WebUIProcessManager
from src.app.clip_recipe_library import library_of
from src.controller.ports.presentation_actions import PresentationActions
from src.gui.app_state_v2 import AppStateV2
from src.gui.dropdown_loader_v2 import DropdownLoader as DropdownLoaderV2
from src.gui.engine_settings_dialog import EngineSettingsDialog
from src.gui.layout_v2 import configure_root_grid
from src.gui.lazy_tabs_v2 import LazyTab, add_lazy_tabs, build_tab
from src.gui.log_trace_panel_v2 import LogTracePanelV2
from src.gui.panels_v2.operator_readiness_panel_v2 import (
    OperatorReadinessPanelV2,
    format_product_support_label,
    is_intro_dismissed,
)
from src.gui.presentation_actions import TkPresentationActions
from src.gui.status_bar_v2 import StatusBarV2
from src.gui.theme_v2 import (
    BACKGROUND_ELEVATED,
    SUBMISSION_ERROR_LABEL_STYLE,
    TEXT_PRIMARY,
    apply_theme,
)
from src.gui.ui_dispatcher import TkUiDispatcher, release_tk_dispatcher, tk_dispatcher_for
from src.gui.view_contracts.task_navigation_contract import (
    DEFAULT_TAB_ID,
    all_tab_ids,
    default_tab_for_mode,
    merge_tabs_state,
    resolve_startup_tab_id,
    visible_tab_ids,
)
from src.gui.view_contracts.window_layout_contract import (
    WINDOW_SENTINEL_OFFSCREEN,
    WindowLayout,
    compute_window_layout,
    normalize_saved_geometry,
    parse_geometry,
)
from src.gui.view_contracts.workspace_mode_contract import (
    WORKSPACE_ADVANCED,
    WORKSPACE_STATE_KEY,
    normalize_workspace_mode,
    workspace_mode_from_state,
    workspace_state_payload,
)
from src.gui.views.generate_tab_frame_v2 import GenerateTabFrameV2
from src.gui.views.learning_tab_frame_v2 import LearningTabFrame
from src.gui.views.motion_library_tab_v2 import MotionLibraryTabFrameV2
from src.gui.views.prompt_tab_frame_v2 import PromptTabFrame
from src.gui.views.recipes_tab_v2 import RecipesTabFrameV2
from src.gui.views.review_tab_frame_v2 import ReviewTabFrame
from src.gui.views.storyboard_tab_frame_v2 import StoryboardTabFrameV2
from src.gui.views.video_workflow_tab_frame_v2 import VideoWorkflowTabFrameV2
from src.gui.widgets.queue_status_chip_v2 import install_queue_chip
from src.gui.widgets.task_navigation_bar_v2 import (
    TaskNavigationBar,
    hide_notebook_tab_strip,
    select_notebook_tab,
    selected_notebook_path,
)
from src.gui.zone_map_v2 import get_root_zone_config
from src.services.operator_readiness_service import (
    OperatorReadinessService,
    configured_comfy_command,
    product_support_surfaces,
)
from src.services.ui_state_store import get_ui_state_store
from src.state.content_visibility import ContentVisibilitySettings
from src.utils import InMemoryLogHandler
from src.utils.app_version import app_version
from src.utils.config import ConfigManager

logger = logging.getLogger(__name__)

_WINDOW_SENTINEL_OFFSCREEN = WINDOW_SENTINEL_OFFSCREEN


class HeaderZone(ttk.Frame):
    def __init__(self, master: tk.Misc):
        super().__init__(master, style="Panel.TFrame")
        self.run_button = ttk.Button(self, text="Run", style="Primary.TButton")
        self.stop_button = ttk.Button(self, text="Stop", style="Secondary.TButton")
        self.settings_button = ttk.Button(self, text="Settings", style="Secondary.TButton")
        self.refresh_button = ttk.Button(self, text="Refresh", style="Secondary.TButton")
        self.help_button = ttk.Button(self, text="Help Mode: Off", style="Secondary.TButton")
        self.debug_button = ttk.Button(self, text="Debug", style="Secondary.TButton")
        self.readiness_button = ttk.Button(self, text="Readiness", style="Secondary.TButton")
        self.about_button = ttk.Button(self, text="About", style="Secondary.TButton")

        for idx, btn in enumerate(
            [
                self.run_button,
                self.stop_button,
                self.settings_button,
                self.refresh_button,
                self.help_button,
                self.debug_button,
                self.readiness_button,
                self.about_button,
            ]
        ):
            btn.grid(row=0, column=idx, padx=4, pady=4)

        # DESK-QUICK: a Queue refusal is shown under the header so it is seen from whichever tab queued.
        self._app_state: Any = None
        self.queue_refusal_label = ttk.Label(
            self,
            text="",
            wraplength=900,
            justify="left",
            cursor="hand2",
            style=SUBMISSION_ERROR_LABEL_STYLE,
        )
        self.queue_refusal_label.bind("<Button-1>", lambda _event: self.dismiss_queue_refusal())

    def bind_queue_refusal(self, app_state: Any) -> None:
        subscribe = getattr(app_state, "subscribe", None)
        if callable(subscribe):
            self._app_state = app_state
            subscribe("queue_refusal", self._show_queue_refusal)
            self._show_queue_refusal()

    def dismiss_queue_refusal(self) -> None:
        if self._app_state is not None:
            self._app_state.set_queue_refusal(None)

    def _show_queue_refusal(self) -> None:
        text = str(getattr(self._app_state, "queue_refusal", None) or "")
        try:
            if text:
                self.queue_refusal_label.configure(text=f"{text} (click to dismiss)")
                self.queue_refusal_label.grid(
                    row=1, column=0, columnspan=12, sticky="w", padx=4, pady=(0, 4)
                )
            else:
                self.queue_refusal_label.grid_remove()
        except tk.TclError:
            return


class LeftZone(ttk.Frame):
    def __init__(self, master: tk.Misc):
        super().__init__(master, style="Panel.TFrame")
        self.load_pack_button = ttk.Button(self, text="Load Pack")
        self.edit_pack_button = ttk.Button(self, text="Edit Pack")
        self.packs_list = tk.Listbox(self, exportselection=False)

        self.load_pack_button.pack(fill="x", padx=4, pady=2)
        self.edit_pack_button.pack(fill="x", padx=4, pady=2)
        self.packs_list.pack(fill="both", expand=True, padx=4, pady=4)


class BottomZone(ttk.Frame):
    def __init__(self, master: tk.Misc, *, controller=None, app_state=None):
        super().__init__(master, style="StatusBar.TFrame")
        self._app_state = app_state
        self._rendered_operator_log_snapshot: tuple[str, ...] = ()
        self._force_operator_log_projection = bool(os.environ.get("PYTEST_CURRENT_TEST")) or (
            os.environ.get("STABLENEW_TEST_MODE") == "1"
        )
        self.status_bar_v2 = StatusBarV2(self, controller=controller, app_state=app_state)
        self.status_bar_v2.grid(row=1, column=0, sticky="ew")

        # Compatibility aliases expected by AppController-based tests.
        self.api_status_label = getattr(
            getattr(self.status_bar_v2, "webui_panel", None), "status_label", None
        )
        if self.api_status_label is None:
            self.api_status_label = ttk.Label(self, text="API: Unknown", style="StatusBar.TLabel")
        self.status_label = getattr(
            self.status_bar_v2, "status_label", ttk.Label(self, text="Status: Idle")
        )

        log_style_kwargs = {
            "bg": BACKGROUND_ELEVATED,
            "fg": TEXT_PRIMARY,
            "insertbackground": TEXT_PRIMARY,
        }
        self.log_text = tk.Text(self, height=10, **log_style_kwargs)
        self.log_text.grid_forget()

        # Configure grid weights
        self.rowconfigure(0, weight=1)  # log panel
        self.rowconfigure(1, weight=0)  # status bar
        self.columnconfigure(0, weight=1)

        if app_state is not None:
            try:
                app_state.subscribe("operator_log", self._on_operator_log_changed)
            except Exception:
                pass
            if self._should_project_operator_log():
                self._on_operator_log_changed()

    def _should_project_operator_log(self) -> bool:
        if self._force_operator_log_projection:
            return True
        try:
            return bool(self.log_text.winfo_manager())
        except Exception:
            return False

    @staticmethod
    def _find_overlap(previous_lines: tuple[str, ...], current_lines: tuple[str, ...]) -> int:
        limit = min(len(previous_lines), len(current_lines))
        for overlap in range(limit, 0, -1):
            if previous_lines[-overlap:] == current_lines[:overlap]:
                return overlap
        return 0

    def _on_operator_log_changed(self) -> None:
        state = getattr(self, "_app_state", None)
        if state is None:
            return
        if not self._should_project_operator_log():
            return
        current_snapshot = tuple(getattr(state, "operator_log", []) or [])
        if current_snapshot == self._rendered_operator_log_snapshot:
            return

        try:
            self.log_text.config(state=tk.NORMAL)
            if (
                self._rendered_operator_log_snapshot
                and len(current_snapshot) >= len(self._rendered_operator_log_snapshot)
                and current_snapshot[: len(self._rendered_operator_log_snapshot)]
                == self._rendered_operator_log_snapshot
            ):
                for line in current_snapshot[len(self._rendered_operator_log_snapshot) :]:
                    self.log_text.insert("end", line + "\n")
            elif (
                self._rendered_operator_log_snapshot
                and len(current_snapshot) == len(self._rendered_operator_log_snapshot)
                and current_snapshot[:-1] == self._rendered_operator_log_snapshot[:-1]
            ):
                self.log_text.delete(f"{len(self._rendered_operator_log_snapshot)}.0", "end")
                self.log_text.insert("end", current_snapshot[-1] + "\n")
            elif self._rendered_operator_log_snapshot:
                overlap = self._find_overlap(self._rendered_operator_log_snapshot, current_snapshot)
                if overlap > 0:
                    drop_count = len(self._rendered_operator_log_snapshot) - overlap
                    if drop_count > 0:
                        self.log_text.delete("1.0", f"{drop_count + 1}.0")
                    for line in current_snapshot[overlap:]:
                        self.log_text.insert("end", line + "\n")
                else:
                    self.log_text.delete("1.0", "end")
                    if current_snapshot:
                        self.log_text.insert("1.0", "\n".join(current_snapshot) + "\n")
            else:
                self.log_text.delete("1.0", "end")
                if current_snapshot:
                    self.log_text.insert("1.0", "\n".join(current_snapshot) + "\n")
            if current_snapshot:
                self.log_text.see("end")
            self.log_text.config(state=tk.DISABLED)
            self._rendered_operator_log_snapshot = current_snapshot
        except Exception:
            pass


class MainWindowV2:
    """Minimal V2 spine used by legacy controllers and new app entrypoint."""

    photo_optimize_tab = LazyTab("photo_optimize")
    movie_clips_tab = LazyTab("movie_clips")
    character_training_tab = LazyTab("character_training")
    svd_tab = LazyTab("svd")

    def __init__(
        self,
        root: tk.Tk,
        app_state: AppStateV2 | None = None,
        webui_manager: WebUIProcessManager | None = None,
        app_controller=None,
        packs_controller=None,
        pipeline_controller=None,
        gui_log_handler: InMemoryLogHandler | None = None,
        ui_dispatcher: TkUiDispatcher | None = None,
    ) -> None:
        self.root = root
        self._disposed = False
        self._close_in_progress = False
        self._graceful_exit_handler: Callable[[str], None] | None = None
        self._last_visible_window_geometry: str | None = None
        self.app_state = app_state or AppStateV2()
        self.webui_process_manager = webui_manager
        self.app_controller = app_controller
        self.packs_controller = packs_controller
        self.pipeline_controller = pipeline_controller
        self.gui_log_handler = gui_log_handler
        # The composition path injects the root's dispatcher; a standalone window resolves the same
        # per-root owner (so a Tk root never has a second pump), owns it and releases it on cleanup.
        self._owns_ui_dispatcher = ui_dispatcher is None
        self._invoker: TkUiDispatcher = (
            ui_dispatcher if ui_dispatcher is not None else tk_dispatcher_for(self.root)
        )
        self._presentation_actions: TkPresentationActions | None = None
        self._structured_error_modal: Any | None = None
        self.app_state.set_invoker(self._invoker)

        self.root.title(f"StableNew {app_version()}")
        self._window_layout = self._current_window_layout()
        self._ensure_window_geometry()

        apply_theme(self.root)
        configure_root_grid(self.root)

        # --- Create and grid all V2 zones ---
        self.header_zone = HeaderZone(self.root)
        self.header_zone.bind_queue_refusal(self.app_state)
        self.header_zone.grid(**get_root_zone_config("header"))

        self.center_notebook = ttk.Notebook(self.root)
        self.center_notebook.grid(**get_root_zone_config("main"))
        # Registry to ensure a single authoritative tab instance per id
        self._tab_registry: dict[str, tk.Widget] = {}
        # Tabs that failed to build or to be added to the notebook, by tab id (see tab_failures()).
        self._tab_failures: dict[str, str] = {}
        self.task_navigation: TaskNavigationBar | None = None

        # Prompt tab (compatibility for journey tests / prompt workspace access)
        self.prompt_tab = PromptTabFrame(
            self.center_notebook,
            app_state=self.app_state,
            packs_dir=getattr(self.app_controller, "_packs_dir", None),
        )
        self.add_tab("prompt", self._support_tab_title("prompt", "Prompt"), self.prompt_tab)

        # PR-CORE1-D14: Always create and assign pipeline_tab for test/compat
        from src.gui.views.pipeline_tab_frame_v2 import PipelineTabFrame

        # Use the registry to prevent duplicate pipeline tabs
        def _make_pipeline(parent):
            # Construct the richer PipelineTabFrame with available context so dropdowns and panels populate
            try:
                tab = PipelineTabFrame(
                    parent,
                    prompt_workspace_state=getattr(self, "prompt_workspace_state", None),
                    app_state=self.app_state,
                    app_controller=self.app_controller,
                    pipeline_controller=self.pipeline_controller,
                    theme=getattr(self, "theme", None),
                )
            except Exception:
                # Fallback to minimal constructor
                tab = PipelineTabFrame(parent)
            # Also ensure pipeline_controller attribute is set if present
            if (
                hasattr(tab, "pipeline_controller")
                and getattr(tab, "pipeline_controller", None) is None
            ):
                try:
                    tab.pipeline_controller = self.pipeline_controller
                except Exception:
                    pass
            return tab

        existing_pipeline_tab = self._tab_registry.get("pipeline")
        if existing_pipeline_tab is not None:
            self.pipeline_tab = existing_pipeline_tab
        else:
            self.pipeline_tab = self.add_tab(
                "pipeline", self._support_tab_title("pipeline", "Pipeline"), _make_pipeline
            )

        # Learning tab (optional; attach via registry)
        def _make_learning(parent):
            import logging

            logger = logging.getLogger(__name__)
            logger.info("[MainWindow] Creating LearningTabFrame")

            # Create with full parameters - no fallback, fail fast on errors
            tab = LearningTabFrame(
                parent,
                app_state=self.app_state,
                pipeline_controller=self.pipeline_controller,
                app_controller=self.app_controller,
            )

            logger.info("[MainWindow] LearningTabFrame created successfully")
            return tab
            # Wire controller if present
            if hasattr(tab, "controller"):
                try:
                    tab.controller = self.app_controller or self.pipeline_controller
                except Exception:
                    pass
            return tab

        self.learning_tab = self.add_tab(
            "learning", self._support_tab_title("learning", "Learning"), _make_learning
        )
        self._restore_learning_tab_state()

        def _make_review(parent):
            return ReviewTabFrame(
                parent,
                app_controller=self.app_controller,
                app_state=self.app_state,
            )

        self.review_tab = self.add_tab(
            "review", self._support_tab_title("review", "Review"), _make_review
        )

        add_lazy_tabs(self)

        def _make_video_workflow(parent):
            return VideoWorkflowTabFrameV2(
                parent,
                app_controller=self.app_controller,
                app_state=self.app_state,
            )

        self.video_workflow_tab = self.add_tab(
            "video_workflow",
            self._support_tab_title("video_workflow", "Video Workflow"),
            _make_video_workflow,
        )
        self._restore_video_workflow_tab_state()

        def _make_storyboard(parent: tk.Misc) -> StoryboardTabFrameV2:
            return StoryboardTabFrameV2(
                parent,
                app_controller=self.app_controller,
                app_state=self.app_state,
            )

        self.storyboard_tab = self.add_tab(
            "storyboard", self._support_tab_title("storyboard", "Storyboard"), _make_storyboard
        )

        # N6: the simple Generate workspace (Packs x Models builder, Queue, Recent outputs); appended last so the
        # historic notebook indices keep their meaning.
        def _make_generate(parent: tk.Misc) -> GenerateTabFrameV2:
            return GenerateTabFrameV2(
                parent,
                app_state=self.app_state,
                app_controller=self.app_controller,
                sidebar_provider=lambda: getattr(
                    getattr(self, "pipeline_tab", None), "sidebar", None
                ),
            )

        self.generate_tab = self.add_tab("generate", "Generate", _make_generate)

        # VUX-4 (D3): the Motion Library's own page in the Motion group. It hosts the library browser the Video
        # Workflow tab used to show inline and asks that tab to do the work; appended last so the historic notebook
        # indices keep their meaning.
        def _make_motion_library(parent: tk.Misc) -> MotionLibraryTabFrameV2:
            return MotionLibraryTabFrameV2(
                parent,
                video_tab=self.video_workflow_tab,
                select_tab=self.select_tab,
                app_state=self.app_state,
            )

        self.motion_library_tab = self.add_tab(
            "motion_library",
            self._support_tab_title("motion_library", "Motion Library"),
            _make_motion_library,
        )

        # RECIPES-3 RC-1: Create > Recipes, the desktop list and editor of the clip recipe library (appended last so
        # the historic notebook indices keep their meaning).
        def _make_recipes(parent: tk.Misc) -> RecipesTabFrameV2:
            return RecipesTabFrameV2(
                parent,
                library_provider=lambda: library_of(self.app_controller),
                app_state=self.app_state,
                use_in_video=self.use_recipe_in_video,
            )

        self.recipes_tab = self.add_tab("recipes", "Recipes", _make_recipes)

        # PR-GUI-410: task-first navigation over the one notebook (the stored tab is restored after the panels attach)
        self.workspace_mode = workspace_mode_from_state(get_ui_state_store().load_state())
        self._install_task_navigation()
        self._apply_workspace_mode_to_tabs()

        self.left_zone = None
        self.right_zone = None

        self.bottom_zone = BottomZone(
            self.root, controller=self.app_controller, app_state=self.app_state
        )
        self.bottom_zone.grid(**get_root_zone_config("status"))
        self.status_bar_v2 = getattr(self.bottom_zone, "status_bar_v2", None)

        gui_log_handler = getattr(self, "gui_log_handler", None)
        self.log_trace_panel_v2: LogTracePanelV2 | None = None
        if self.gui_log_handler is not None:
            bundle_cmd = getattr(self.app_controller, "generate_diagnostics_bundle_manual", None)
            self.log_trace_panel_v2 = LogTracePanelV2(
                self.bottom_zone,
                log_handler=self.gui_log_handler,
                on_generate_bundle=bundle_cmd,
                audience="operator",
            )
            self.log_trace_panel_v2.grid(row=0, column=0, sticky="nsew")

        # --- Attach panels to zones ---
        import os

        self._is_test_mode = (
            bool(os.environ.get("PYTEST_CURRENT_TEST"))
            or os.environ.get("STABLENEW_TEST_MODE") == "1"
        )
        from src.gui.panels_v2.layout_manager_v2 import LayoutManagerV2

        self.layout_manager_v2 = LayoutManagerV2(self)
        # In tests we still attach panels so UI smoke tests can assert existence
        # of standard tabs. Always attach panels here for test harnesses.
        try:
            self.layout_manager_v2.attach_panels()
        except Exception:
            # Protect tests from attachment errors
            pass

        # PR-PERSIST-001: Restore selected tab (attach_panels raises Pipeline, so this must follow it)
        self._restore_tab_selection()

        self.left_zone = getattr(self.pipeline_tab, "pack_loader_compat", None)
        self.right_zone = getattr(self.pipeline_tab, "preview_panel", None)
        self.sidebar_panel_v2 = getattr(self.pipeline_tab, "sidebar", None)
        self._wire_klein_lora_projection()
        self._wire_prompt_model_target()
        from src.gui.prompt_ai_plan_sources import build_plan_snapshot
        from src.gui.prompt_ai_targets import prompt_ai_targets

        ai_owner = getattr(self.app_controller, "ai_assist", None)
        if ai_owner is not None and self._invoker is not None:
            ai_owner.set_dispatcher(self._invoker.invoke)
            self.prompt_tab.ai_suggestions.bind(
                ai_owner,
                targets=lambda: prompt_ai_targets(
                    getattr(self.sidebar_panel_v2, "base_generation_panel", None),
                    self.prompt_tab._content_visibility_mode,
                ),
                plan=lambda: build_plan_snapshot(
                    getattr(self.sidebar_panel_v2, "base_generation_panel", None),
                    self.app_controller,
                    self.prompt_tab._content_visibility_mode,
                    getattr(self.prompt_tab, "_model_projection", None),
                ),
            )
        self._wire_learning_model_target()
        self.operator_readiness_service = self._build_operator_readiness_service()
        self._operator_readiness_window: tk.Toplevel | None = None
        self._watch_gpu_quarantine()

        self._dropdown_loader_v2 = DropdownLoaderV2(
            getattr(self.app_controller, "_config_manager", None)
        )
        if not hasattr(self.pipeline_tab, "apply_webui_resources"):

            def _apply_pipeline_resources(resources: dict[str, list[Any]] | None) -> None:
                self._dropdown_loader_v2.apply(resources, pipeline_tab=self.pipeline_tab)

            try:
                self.pipeline_tab.apply_webui_resources = _apply_pipeline_resources
            except Exception:
                pass

        # Provide delegation helpers expected by controllers/tests
        self.after = self.root.after  # type: ignore[attr-defined]

        if self.app_controller is not None:
            self.app_controller.presentation_actions = self.attach_controller_actions(
                self.app_controller
            )
        self._wire_toolbar_callbacks()
        self._wire_status_bar()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        try:
            self.root.bind("<Destroy>", self._on_destroy, add="+")
        except Exception:
            pass
        try:
            self.root.bind("<Configure>", self._on_window_configure, add="+")
            self.root.bind("<Map>", self._on_window_map, add="+")
        except Exception:
            pass
        if not self._is_test_mode:
            try:
                self.root.after_idle(self._maybe_show_operator_readiness)
            except Exception:
                pass

        # --- UI Heartbeat: Tk thread liveness signal ---
        self._install_ui_heartbeat()

        # Trigger deferred queue autostart after the GUI renders so restored
        # queued jobs actually resume when auto-run was enabled before shutdown.
        self.root.after(100, self._trigger_deferred_queue_autostart)

    def _trigger_deferred_queue_autostart(self) -> None:
        """Trigger deferred queue autostart after GUI is fully rendered."""
        logger.info("[STARTUP-PERF] Attempting to trigger deferred queue autostart...")
        try:
            controller = getattr(self, "app_controller", None)
            callback = getattr(controller, "on_gui_ready", None)
            if callable(callback):
                callback()
        except Exception:
            # Log but don't crash GUI if autostart fails
            logger.exception("[STARTUP-PERF] Failed to trigger deferred queue autostart")

    def run_in_main_thread(self, cb: Callable[[], None]) -> None:
        """Schedule the callback on the Tk main thread (safe from any thread)."""
        invoker = getattr(self, "_invoker", None)
        invoke = getattr(invoker, "invoke", None)
        if callable(invoke):
            try:
                invoke(cb)
                return
            except Exception:
                pass
        if getattr(self, "root", None) is not None:
            try:
                self.root.after(0, cb)
                return
            except Exception:
                pass
        cb()

    def run_in_main_thread_later(self, delay_ms: int, cb: Callable[[], None]) -> None:
        """Schedule the callback on the Tk main thread after a delay."""
        invoker = getattr(self, "_invoker", None)
        invoke_later = getattr(invoker, "invoke_later", None)
        if callable(invoke_later):
            try:
                invoke_later(delay_ms, cb)
                return
            except Exception:
                pass
        if getattr(self, "root", None) is not None:
            try:
                self.root.after(max(0, int(delay_ms or 0)), cb)
                return
            except Exception:
                pass
        cb()

    @staticmethod
    def _support_tab_title(surface_id: str, default_title: str) -> str:
        support = {surface.id: surface for surface in product_support_surfaces()}.get(surface_id)
        if support is None:
            return default_title
        return format_product_support_label(default_title, support.state)

    def _wire_klein_lora_projection(self) -> None:
        """PR-IMG-117: connect the Prompt tab's LoRA picker to the model-policy projection (a no-op for unconstrained models).

        The projection reads the selected LoRAs and annotates them with the same compatibility decision the
        backend makes at admission, using the registry's persisted snapshot only (no scan, no hashing on the
        Tk thread). A selection is never removed or rewritten.
        """

        try:
            base_panel = getattr(self.sidebar_panel_v2, "base_generation_panel", None)
            projection = getattr(base_panel, "_model_policy_projection", None)
            picker = getattr(getattr(self, "prompt_tab", None), "lora_picker", None)
            if projection is None or picker is None:
                return
            from src.image_backends.forge_klein_lora import RegistryLoraResolver

            projection.set_lora_integration(
                provider=picker.get_loras,
                sink=picker.set_annotations,
                resolver=RegistryLoraResolver(cache_only=True),
            )
            picker.selection_listener = projection.refresh
            projection.refresh()
        except Exception:
            logger.debug("Klein LoRA projection wiring skipped", exc_info=True)

    def _wire_prompt_model_target(self) -> None:
        """PR-IMG-130B: let the Prompt tab observe the selected model's policy projection (read-only; thin wiring)."""

        try:
            base_panel = getattr(self.sidebar_panel_v2, "base_generation_panel", None)
            projection = getattr(base_panel, "_model_policy_projection", None)
            prompt_tab = getattr(self, "prompt_tab", None)
            if projection is None or prompt_tab is None:
                return
            projection.add_listener(prompt_tab.on_model_projection)
            prompt_tab.on_model_projection(projection.last_projection)
            from src.gui.zimage_optional_control_projection import ZImageOptionalControlProjection

            optional = ZImageOptionalControlProjection(
                self.pipeline_tab, prompt_tab, self.sidebar_panel_v2
            )
            projection.add_listener(optional.apply)
            optional.apply(projection.last_projection)
            from src.gui.sampling_lock_stage_projection import SamplingLockStageProjection

            locked = SamplingLockStageProjection(self.pipeline_tab)
            projection.add_listener(locked.apply)
            locked.apply(projection.last_projection)
            self._wire_prompt_target_size(base_panel, prompt_tab)
        except Exception:
            logger.debug("Prompt model-target wiring skipped", exc_info=True)

    @staticmethod
    def _wire_prompt_target_size(base_panel: Any, prompt_tab: Any) -> None:
        """CN-UX: tell the ControlNet editor the Base Generation image size (read-only; Preview checks the real job)."""

        width_var = getattr(base_panel, "width_var", None)
        height_var = getattr(base_panel, "height_var", None)
        if width_var is None or height_var is None:
            return

        def push(*_args: object) -> None:
            picker = getattr(prompt_tab, "controlnet_picker", None)
            if picker is None:
                return
            try:
                picker.set_target_size((int(width_var.get()), int(height_var.get())))
            except (TypeError, ValueError):
                picker.set_target_size(None)

        for variable in (width_var, height_var):
            variable.trace_add("write", push)
        push()

    def _wire_learning_model_target(self) -> None:
        base = getattr(self.sidebar_panel_v2, "base_generation_panel", None)
        projection = getattr(base, "_model_policy_projection", None)
        panel = getattr(getattr(self, "learning_tab", None), "experiment_panel", None)
        if projection is None or panel is None:
            return
        panel.learning_controller._learning_prompt_snapshot = self.prompt_tab._snapshot_prompt_state
        projection.add_listener(panel.on_model_projection)
        panel.on_model_projection(projection.last_projection)

    def _build_operator_readiness_service(self) -> OperatorReadinessService:
        controller = getattr(self, "app_controller", None)
        job_service = getattr(controller, "job_service", None)
        repository = getattr(job_service, "history_store", None)
        if repository is None:
            queue = getattr(job_service, "job_queue", None)
            repository = getattr(queue, "repository", None)

        config_manager = getattr(controller, "_config_manager", None)

        def output_dir_provider() -> Path:
            load_settings = getattr(config_manager, "load_settings", None)
            settings = load_settings() if callable(load_settings) else {}
            if not isinstance(settings, dict):
                settings = {}
            configured = (
                settings.get("output_dir") or getattr(controller, "output_dir", None) or "output"
            )
            return Path(str(configured)).expanduser()

        def prompt_pack_dir_provider() -> Path:
            configured = getattr(controller, "_packs_dir", None)
            return Path(configured) if configured is not None else Path("packs")

        def webui_outage_provider() -> dict[str, Any] | None:
            coordinator = getattr(job_service, "webui_outage", None)
            return coordinator.snapshot() if coordinator is not None else None

        def gpu_loss_provider() -> dict[str, Any] | None:
            coordinator = getattr(job_service, "gpu_loss", None)
            return coordinator.snapshot() if coordinator is not None else None

        def comfy_command_provider() -> tuple[str, ...]:
            return configured_comfy_command(getattr(controller, "_config_manager", None))

        return OperatorReadinessService(
            repository=repository,
            webui_connection=getattr(controller, "webui_connection_controller", None),
            prompt_pack_dir_provider=prompt_pack_dir_provider,
            output_dir_provider=output_dir_provider,
            webui_outage_provider=webui_outage_provider,
            gpu_loss_provider=gpu_loss_provider,
            comfy_command_provider=comfy_command_provider,
            ai_assist_status_provider=getattr(
                getattr(controller, "ai_assist", None), "operator_status", None
            ),
        )

    def _watch_gpu_quarantine(self) -> None:
        """Surface a GPU device-loss quarantine (PR-QUEUE-GPU-180) in Operator Readiness when it is applied.

        Observation only, through the application controller: each incident is announced once on the queue's
        thread, so the window is opened via the Tk-thread marshal. A quarantine restored from a previous session is
        announced as soon as the GUI registers (not under test).
        """

        add = getattr(getattr(self, "app_controller", None), "add_gpu_quarantine_listener", None)
        if not callable(add):
            return
        try:
            add(
                lambda _snapshot: self.run_in_main_thread(self.open_operator_readiness),
                replay_active=not self._is_test_mode,
            )
        except Exception:
            logger.debug("GPU quarantine watch could not be registered", exc_info=True)

    def _release_gpu_quarantine_async(self, done: Callable[[dict[str, Any]], None]) -> None:
        """Run the operator-confirmed GPU release off the Tk thread; ``done`` is delivered on the Tk thread."""

        confirm = getattr(getattr(self, "app_controller", None), "confirm_gpu_recovery", None)

        def work() -> None:
            try:
                outcome = confirm()
            except Exception:
                logger.exception("GPU quarantine release failed")
                outcome = {"released": False, "reason": "release_error"}
            self.run_in_main_thread(lambda: done(outcome))

        if not callable(confirm):
            done({"released": False, "reason": "not_quarantined"})
            return
        from src.utils.thread_registry import get_thread_registry

        get_thread_registry().spawn(
            target=work,
            name="GpuQuarantineRelease",
            daemon=False,
            purpose="Operator-confirmed, read-only GPU recovery check and quarantine release",
        )

    def _readiness_source_image_path(self) -> str | None:
        # A tab not opened yet answers with the state it will restore: this runs at startup and must not build it.
        tab = vars(self).get("svd_tab")
        try:
            if tab is None:
                state = (get_ui_state_store().load_state() or {}).get("svd")
            else:
                state = tab.get_svd_state()
        except Exception:
            return None
        if not isinstance(state, dict):
            return None
        return str(state.get("source_image_path") or "").strip() or None

    def bind_operator_readiness_webui(self, connection_controller: Any | None) -> None:
        """Bind readiness to the same WebUI connection authority used by status UI."""
        service = getattr(self, "operator_readiness_service", None)
        binder = getattr(service, "bind_webui_connection", None)
        if callable(binder):
            binder(connection_controller)
        panel = getattr(self, "_operator_readiness_panel", None)
        if panel is not None:
            panel.refresh()

    def _maybe_show_operator_readiness(self) -> None:
        if not is_intro_dismissed():
            self.open_operator_readiness()

    def open_operator_readiness(self) -> None:
        existing = getattr(self, "_operator_readiness_window", None)
        try:
            if existing is not None and existing.winfo_exists():
                existing.lift()
                existing.focus_force()
                panel = getattr(self, "_operator_readiness_panel", None)
                if panel is not None:
                    panel.refresh()
                return
        except Exception:
            pass

        dialog = tk.Toplevel(self.root)
        dialog.title("Operator Readiness")
        dialog.geometry("780x720")
        dialog.minsize(640, 520)

        def close() -> None:
            self._operator_readiness_window = None
            self._operator_readiness_panel = None
            try:
                dialog.destroy()
            except Exception:
                pass

        controller = getattr(self, "app_controller", None)
        diagnostics = getattr(controller, "open_debug_hub", None)
        panel = OperatorReadinessPanelV2(
            dialog,
            service=self.operator_readiness_service,
            source_image_path_provider=self._readiness_source_image_path,
            on_close=close,
            on_open_diagnostics=diagnostics if callable(diagnostics) else None,
            on_confirm_gpu_recovery=self._release_gpu_quarantine_async,
        )
        panel.pack(fill=tk.BOTH, expand=True)
        self._operator_readiness_window = dialog
        self._operator_readiness_panel = panel
        dialog.protocol("WM_DELETE_WINDOW", close)

    def add_tab(self, tab_id: str, title: str, frame_or_factory: Any) -> tk.Widget:
        """Add a tab only if not already present. Accepts a frame instance or a factory(parent)->frame."""
        if tab_id in self._tab_registry:
            return self._tab_registry[tab_id]
        frame = self._build_tab_frame(tab_id, title, frame_or_factory)
        try:
            self.center_notebook.add(frame, text=title)
        except tk.TclError as exc:
            # Not in the notebook, so not registered: get_tab() must not report a tab the operator cannot reach.
            logger.exception("Tab %r could not be added to the notebook", tab_id)
            self._record_tab_failure(tab_id, exc)
            return frame
        self._tab_registry[tab_id] = frame
        return frame

    def _build_tab_frame(self, tab_id: str, title: str, frame_or_factory: Any) -> tk.Widget:
        """The frame (or what the factory builds); a failed build gives a placeholder that says so."""
        try:
            if callable(frame_or_factory):
                frame = frame_or_factory(self.center_notebook)
            else:
                frame = frame_or_factory
        except Exception as exc:
            # A failed tab must be visible: log the traceback and show a placeholder that names the tab and the error
            # (a silently empty tab looks like dead buttons and leaves nothing in the log).
            logger.exception("Tab %r failed to build", tab_id)
            self._record_tab_failure(tab_id, exc)
            try:
                frame = ttk.Frame(self.center_notebook)
                ttk.Label(
                    frame,
                    text=f"The {title} tab failed to load: {type(exc).__name__}: {exc}\nSee the log for the full traceback.",
                    justify="left",
                    wraplength=600,
                ).pack(anchor="nw", padx=16, pady=16)
            except Exception:
                frame = tk.Frame(self.center_notebook)
        return frame

    def get_tab(self, tab_id: str) -> Any:
        return build_tab(self, tab_id) or self._tab_registry.get(tab_id)

    def _record_tab_failure(self, tab_id: str, exc: BaseException) -> None:
        failures = getattr(self, "_tab_failures", None)
        if failures is None:
            failures = self._tab_failures = {}
        failures[tab_id] = f"{type(exc).__name__}: {exc}"

    def tab_failures(self) -> dict[str, str]:
        """Tabs that failed to build (a placeholder is shown) or to be added (unreachable), keyed by tab id."""

        return dict(getattr(self, "_tab_failures", {}))

    # PR-GUI-410: task-first navigation. The notebook stays the selection authority; the bar only drives and mirrors it.
    def _install_task_navigation(self) -> None:
        try:
            bar = TaskNavigationBar(
                self.root,
                on_select=self.select_tab,
                is_available=self._tab_registry.__contains__,
                mode=self.workspace_mode,
                on_mode_change=self.set_workspace_mode,
            )
        except tk.TclError:
            logger.exception("Task navigation could not be built; the notebook tabs stay visible")
            return
        bar.grid(**get_root_zone_config("nav"))
        self.task_navigation = bar
        self.queue_status_chip = install_queue_chip(self, bar)
        self.center_notebook.bind("<<NotebookTabChanged>>", self._on_notebook_tab_changed, add="+")
        # Ctrl+Tab / Ctrl+Shift+Tab / Ctrl+PageUp/Down cycle the notebook even with its tab strip hidden.
        self.center_notebook.enable_traversal()
        if not hide_notebook_tab_strip(self.center_notebook):
            logger.warning(
                "Native notebook tabs could not be hidden; both navigation surfaces are visible"
            )

    def select_tab(self, tab_id: str) -> bool:
        """Show the registered tab ``tab_id`` in the notebook; False when it is unknown or cannot be selected."""

        widget = self.get_tab(tab_id)
        if widget is None:
            return False
        try:
            select_notebook_tab(self.center_notebook, widget)
        except tk.TclError:
            logger.warning("Tab %r could not be selected", tab_id)
            return False
        finally:
            self._sync_task_navigation()
        return True

    def use_recipe_in_video(self, recipe_id: str) -> None:
        """RECIPES-3 RC-2 "Use in Video": show Video Workflow with ``recipe_id`` applied to its form (never queued)."""

        tab = getattr(self, "video_workflow_tab", None)
        if tab is None or not self.select_tab("video_workflow"):
            return
        tab.use_recipe(recipe_id)

    def show_recipe(self, recipe_id: str = "") -> None:
        """RECIPES-3 RC-2 "Manage recipes...": show the Recipes tab, on ``recipe_id`` when one is named."""

        tab = getattr(self, "recipes_tab", None)
        if tab is None or not self.select_tab("recipes"):
            return
        tab.show_recipe(recipe_id)

    def _current_tab_id(self) -> str | None:
        try:
            current = selected_notebook_path(self.center_notebook)
        except tk.TclError:
            return None
        for tab_id, widget in getattr(self, "_tab_registry", {}).items():
            if str(widget) == current:
                return tab_id
        return None

    def _on_notebook_tab_changed(self, event: tk.Event) -> None:
        if event.widget is self.center_notebook:
            build_tab(self, self._current_tab_id())  # selected directly on the notebook
            self._sync_task_navigation()

    def _sync_task_navigation(self) -> None:
        bar = getattr(self, "task_navigation", None)
        tab_id = self._current_tab_id()
        if bar is not None and tab_id is not None:
            bar.show_selected(tab_id)

    # N6: Simple / Advanced workspace. Presentation only: hidden tabs stay registered and selectable.
    def set_workspace_mode(self, mode: str) -> None:
        """Show the Simple or Advanced workspace, persist the choice and leave a tab the mode no longer shows."""

        self.workspace_mode = normalize_workspace_mode(mode)
        bar = getattr(self, "task_navigation", None)
        if bar is not None:
            bar.set_mode(self.workspace_mode)
        self._apply_workspace_mode_to_tabs()
        store = get_ui_state_store()
        existing = (store.load_state() or {}).get(WORKSPACE_STATE_KEY)
        store.update_state(
            {WORKSPACE_STATE_KEY: workspace_state_payload(existing, self.workspace_mode)}
        )
        current = self._current_tab_id()
        if current not in visible_tab_ids(self.workspace_mode):
            self.select_tab(default_tab_for_mode(self.workspace_mode))
        else:
            self._sync_task_navigation()

    def _apply_workspace_mode_to_tabs(self) -> None:
        apply = getattr(getattr(self, "learning_tab", None), "set_workspace_mode", None)
        if callable(apply):
            try:
                apply(self.workspace_mode)
            except tk.TclError:
                logger.warning("Learning could not apply the %s workspace", self.workspace_mode)

    def _install_ui_heartbeat(self):
        """Install UI heartbeat ticker that runs every 250ms.

        PR-HB-003: Enhanced with diagnostic logging and operation tracking.
        """
        tick_count = 0
        last_operation = None

        def _tick():
            nonlocal tick_count, last_operation
            tick_count += 1

            # Update controller heartbeat timestamp
            if self.app_controller and hasattr(self.app_controller, "update_ui_heartbeat"):
                self.app_controller.update_ui_heartbeat()

            # PR-HB-003: Log heartbeat diagnostics periodically or when operation changes
            if self.app_controller:
                current_op = getattr(self.app_controller, "current_operation_label", None)

                # Log every 20 ticks (5 seconds) or when operation changes
                should_log = (tick_count % 20 == 0) or (
                    current_op != last_operation and current_op is not None
                )

                if should_log:
                    import logging

                    logger = logging.getLogger(__name__)
                    op_text = current_op if current_op else "idle"
                    logger.debug(f"[UI] heartbeat tick #{tick_count} op={op_text}")
                    last_operation = current_op

            self.root.after(250, _tick)

        self.root.after(250, _tick)

    def attach_controller_actions(self, controller: Any) -> PresentationActions | None:
        """Attach selected commands before connect_controller's existing toolbar wiring."""
        if (
            self._disposed
            or self._close_in_progress
            or any(not hasattr(self, zone) for zone in ("header_zone", "left_zone", "bottom_zone"))
        ):
            return None
        actions = self._presentation_actions
        if actions is None or not actions.is_attached_to(controller):
            if actions is not None:
                actions.detach()
            actions = self._presentation_actions = TkPresentationActions(
                self, controller, self._invoker
            )
        actions.bind_commands()
        return actions

    def _detach_presentation_actions(self) -> None:
        actions = getattr(self, "_presentation_actions", None)
        if actions is not None:
            actions.detach()

    # Compatibility hook for controllers
    def connect_controller(self, controller) -> None:
        actions = self._presentation_actions
        if actions is None or not actions.is_attached_to(controller):
            controller.presentation_actions = self.attach_controller_actions(controller)
        self.controller = controller
        if self.app_controller is None:
            self.app_controller = controller
            self._wire_toolbar_callbacks()
        if getattr(self, "status_bar_v2", None):
            try:
                self.status_bar_v2.controller = controller
            except Exception:
                pass
        try:
            self.app_state.controller = controller
        except Exception:
            pass

        if hasattr(self, "pipeline_tab") and hasattr(self.pipeline_tab, "sidebar"):
            try:
                self.pipeline_tab.sidebar.controller = controller
                sync_override = getattr(
                    self.pipeline_tab.sidebar, "sync_override_to_controller", None
                )
                if callable(sync_override):
                    sync_override()
                base_generation_panel = getattr(
                    self.pipeline_tab.sidebar, "base_generation_panel", None
                )
                if base_generation_panel and hasattr(base_generation_panel, "_controller"):
                    base_generation_panel._controller = controller
            except Exception:
                pass
        restore = getattr(getattr(self, "pipeline_tab", None), "restore_working_settings", None)
        if callable(restore):
            restore(controller)
        # Update run_controls with the controller
        if hasattr(self, "pipeline_tab") and hasattr(self.pipeline_tab, "run_controls"):
            try:
                self.pipeline_tab.run_controls.controller = controller
            except Exception:
                pass
        # Update preview_panel with the controller
        if hasattr(self, "pipeline_tab") and hasattr(self.pipeline_tab, "preview_panel"):
            try:
                self.pipeline_tab.preview_panel.controller = controller
            except Exception:
                pass
        if hasattr(self, "review_tab"):
            try:
                self.review_tab.app_controller = controller
            except Exception:
                pass
        if "photo_optimize_tab" in vars(self):
            try:
                self.photo_optimize_tab.app_controller = controller
                bind_app_state = getattr(self.photo_optimize_tab, "bind_app_state", None)
                if callable(bind_app_state):
                    bind_app_state(self.app_state)
                else:
                    self.photo_optimize_tab.app_state = self.app_state
            except Exception:
                pass
        if "character_training_tab" in vars(self):
            try:
                self.character_training_tab.app_controller = controller
                self.character_training_tab.app_state = self.app_state
                apply_defaults = getattr(
                    self.character_training_tab, "apply_controller_defaults", None
                )
                if callable(apply_defaults):
                    apply_defaults()
            except Exception:
                pass
        if hasattr(self, "video_workflow_tab"):
            try:
                self.video_workflow_tab.app_controller = controller
                self.video_workflow_tab.app_state = self.app_state
            except Exception:
                pass
        storyboard_tab = getattr(self, "storyboard_tab", None)
        if isinstance(storyboard_tab, StoryboardTabFrameV2):
            storyboard_tab.app_controller = controller
            storyboard_tab.app_state = self.app_state
        if "movie_clips_tab" in vars(self):
            try:
                self.movie_clips_tab.app_controller = controller
                self.movie_clips_tab.app_state = self.app_state
            except Exception:
                pass

    def _layout(self) -> WindowLayout:
        layout = getattr(self, "_window_layout", None)
        if layout is None:
            layout = self._window_layout = self._current_window_layout()
        return layout

    def _current_window_layout(self) -> WindowLayout:
        """Screen-aware default/minimum window size (PR-GUI-100); never larger than the display."""

        try:
            screen_width = int(self.root.winfo_screenwidth() or 0)
            screen_height = int(self.root.winfo_screenheight() or 0)
        except Exception:
            screen_width = screen_height = 0
        if screen_width <= 0 or screen_height <= 0:
            screen_width, screen_height = 1920, 1080
        return compute_window_layout(screen_width, screen_height)

    def _ensure_window_geometry(self) -> None:
        """Apply screen-aware default geometry/minimums; long workspaces scroll instead of growing the window."""
        # PR-PERSIST-001: Try to restore saved window geometry
        ui_store = get_ui_state_store()
        state = ui_store.load_state()
        restored = False

        if state:
            window_state = state.get("window", {})
            saved_geometry = window_state.get("geometry")
            saved_state = window_state.get("state")
            learning_state = state.get("learning", {})
            if isinstance(learning_state, dict):
                try:
                    self.app_state.set_learning_enabled(bool(learning_state.get("enabled", True)))
                except Exception:
                    pass
            try:
                visibility = ContentVisibilitySettings.from_payload(state.get("content_visibility"))
                self.app_state.set_content_visibility_mode(visibility.mode)
            except Exception:
                pass

            if saved_geometry:
                try:
                    normalized_geometry = normalize_saved_geometry(
                        str(saved_geometry), self._layout()
                    )
                    if normalized_geometry and self._is_window_geometry_visible(
                        normalized_geometry
                    ):
                        self.root.geometry(normalized_geometry)
                        restored = True
                        logger.debug(
                            "Restored window geometry: %s (saved %s)",
                            normalized_geometry,
                            saved_geometry,
                        )
                    else:
                        logger.warning(
                            "Ignoring saved off-screen window geometry: %s",
                            saved_geometry,
                        )
                except Exception as e:
                    logger.warning(f"Failed to restore window geometry: {e}")

            if saved_state == "zoomed":
                try:
                    self.root.state("zoomed")
                except Exception:
                    pass

        # If not restored, check current size and apply defaults if needed
        if not restored:
            try:
                geom = self.root.geometry()
                width_str, rest = geom.split("x", 1)
                width = int(width_str)
                height_str = rest.split("+", 1)[0]
                height = int(height_str)
            except Exception:
                width = 0
                height = 0

            layout = self._layout()
            if (
                width < layout.min_width
                or height < layout.min_height
                or width > layout.screen_width
                or height > layout.screen_height
            ):
                self.root.geometry(layout.default_geometry)

        self.root.minsize(self._layout().min_width, self._layout().min_height)
        try:
            self.root.deiconify()
        except Exception:
            pass
        self._capture_visible_window_geometry()

    def _parse_window_geometry(
        self, geometry: str
    ) -> tuple[int, int, int | None, int | None] | None:
        return parse_geometry(geometry)

    def _is_window_geometry_visible(self, geometry: str) -> bool:
        parsed = self._parse_window_geometry(geometry)
        if parsed is None:
            return False
        width, height, x, y = parsed
        if width < self._layout().min_width or height < self._layout().min_height:
            return False
        if x is None or y is None:
            return True
        if x <= _WINDOW_SENTINEL_OFFSCREEN or y <= _WINDOW_SENTINEL_OFFSCREEN:
            return False
        try:
            screen_width = int(self.root.winfo_screenwidth() or 0)
            screen_height = int(self.root.winfo_screenheight() or 0)
        except Exception:
            screen_width = 0
            screen_height = 0
        if screen_width <= 0 or screen_height <= 0:
            return True
        margin_x = 80
        margin_y = 60
        return (
            x < screen_width - margin_x
            and y < screen_height - margin_y
            and (x + width) > margin_x
            and (y + height) > margin_y
        )

    def _capture_visible_window_geometry(self) -> None:
        try:
            state = str(self.root.state() or "").lower()
        except Exception:
            state = "normal"
        if state not in {"normal", "zoomed"}:
            return
        try:
            geometry = str(self.root.geometry() or "").strip()
        except Exception:
            return
        if not geometry:
            return
        if state == "zoomed" or self._is_window_geometry_visible(geometry):
            self._last_visible_window_geometry = geometry

    def _ensure_window_visible_after_restore(self) -> None:
        try:
            state = str(self.root.state() or "").lower()
        except Exception:
            state = "normal"
        if state == "iconic":
            return
        try:
            geometry = str(self.root.geometry() or "").strip()
        except Exception:
            geometry = ""
        if geometry and self._is_window_geometry_visible(geometry):
            self._capture_visible_window_geometry()
            return
        fallback_geometry = self._last_visible_window_geometry
        if fallback_geometry and not self._is_window_geometry_visible(fallback_geometry):
            fallback_geometry = None
        if not fallback_geometry:
            fallback_geometry = self._layout().default_geometry
        try:
            self.root.deiconify()
        except Exception:
            pass
        try:
            self.root.geometry(fallback_geometry)
        except Exception:
            return
        try:
            self.root.lift()
        except Exception:
            pass
        try:
            self.root.focus_force()
        except Exception:
            pass
        self._last_visible_window_geometry = fallback_geometry

    # Tk delivers every descendant's <Configure>/<Map> to these two bindings on the root as well.

    def _on_window_configure(self, event: Any | None = None) -> None:
        # Only the root's own <Configure> can change the root's geometry.
        if event is None or getattr(event, "widget", self.root) is self.root:
            self._capture_visible_window_geometry()

    def _on_window_map(self, _event: Any | None = None) -> None:
        # A widget mapping (a tab switch, say) also re-checks the window: once per idle turn, not once per widget.
        if getattr(self, "_visibility_check_pending", False):
            return
        self._visibility_check_pending = True
        try:
            self.root.after_idle(self._run_visibility_check)
        except Exception:
            self._run_visibility_check()

    def _run_visibility_check(self) -> None:
        self._visibility_check_pending = False
        self._ensure_window_visible_after_restore()

    def update_pack_list(self, packs: list[str]) -> None:
        left = getattr(self, "left_zone", None)
        if hasattr(left, "set_pack_names"):
            try:
                left.set_pack_names(packs)
                return
            except Exception:
                pass
        lb = getattr(left, "packs_list", None)
        if lb is None:
            return
        lb.delete(0, "end")
        for name in packs:
            lb.insert("end", name)

    def _wire_toolbar_callbacks(self) -> None:
        header = getattr(self, "header_zone", None)
        if header is None:
            return
        # Prefer the lightweight AppController wiring if provided
        ctrl = self.app_controller
        if ctrl:
            for attr, btn in [
                ("on_run_clicked", header.run_button),
                ("on_stop_clicked", header.stop_button),
                ("on_open_settings", header.settings_button),
                ("on_refresh_clicked", header.refresh_button),
                ("on_help_clicked", header.help_button),
                ("open_debug_hub", header.debug_button),
            ]:
                callback = getattr(ctrl, attr, None)
                if callable(callback):
                    try:
                        btn.configure(command=callback)
                    except Exception:
                        pass
        else:
            # Best-effort fallback wiring using pipeline/pack controllers
            if self.pipeline_controller:
                start_cb = getattr(self.pipeline_controller, "start_pipeline", None) or getattr(
                    self.pipeline_controller, "start", None
                )
                stop_cb = getattr(self.pipeline_controller, "stop_pipeline", None) or getattr(
                    self.pipeline_controller, "stop", None
                )
                if callable(start_cb):
                    header.run_button.configure(command=start_cb)
                if callable(stop_cb):
                    header.stop_button.configure(command=stop_cb)
            header.help_button.configure(command=self._toggle_help_mode)

        header.about_button.configure(command=self.show_about)
        try:
            header.readiness_button.configure(command=self.open_operator_readiness)
        except Exception:
            pass

        if getattr(self, "app_state", None) and hasattr(self.app_state, "subscribe"):
            try:
                self.app_state.subscribe("preview_jobs", self._update_run_button_state)
            except Exception:
                pass
            try:
                self.app_state.subscribe("current_pack", self._update_run_button_state)
            except Exception:
                pass
            try:
                self.app_state.subscribe("help_mode", self._update_help_button_state)
            except Exception:
                pass
            try:
                self.app_state.subscribe(
                    "content_visibility_mode",
                    self._on_content_visibility_mode_changed,
                )
            except Exception:
                pass
        self._update_run_button_state()
        self._update_help_button_state()

    def _update_run_button_state(self, *_: Any) -> None:
        header = getattr(self, "header_zone", None)
        if header is None:
            return
        button = getattr(header, "run_button", None)
        if button is None or not hasattr(button, "state"):
            return
        app_state = getattr(self, "app_state", None)
        can_run = False
        if app_state is not None:
            has_pack = bool(getattr(app_state, "current_pack", None))
            preview_jobs = getattr(app_state, "preview_jobs", None) or []
            can_run = bool(has_pack and preview_jobs)
        if can_run:
            button.state(["!disabled"])
        else:
            button.state(["disabled"])

    def show_about(self) -> None:
        messagebox.showinfo("About StableNew", f"StableNew {app_version()}", parent=self.root)

    def _toggle_help_mode(self) -> None:
        app_state = getattr(self, "app_state", None)
        if app_state is None:
            return
        toggle = getattr(app_state, "toggle_help_mode", None)
        if callable(toggle):
            toggle()

    def _on_content_visibility_mode_changed(self, *_: Any) -> None:
        mode = str(getattr(self.app_state, "content_visibility_mode", "nsfw") or "nsfw")
        self._notify_content_visibility_targets(mode)

    def _notify_content_visibility_targets(self, mode: str) -> None:
        targets = [
            getattr(self, "prompt_tab", None),
            getattr(self, "review_tab", None),
            getattr(self, "learning_tab", None),
            vars(self).get("photo_optimize_tab"),
            vars(self).get("movie_clips_tab"),
            getattr(self, "video_workflow_tab", None),
            getattr(self, "motion_library_tab", None),
            getattr(self, "recipes_tab", None),
            getattr(self, "generate_tab", None),
        ]
        pipeline_tab = getattr(self, "pipeline_tab", None)
        if pipeline_tab is not None:
            for attr in ("preview_panel", "queue_panel", "running_job_panel", "history_panel"):
                targets.append(getattr(pipeline_tab, attr, None))
        for target in targets:
            callback = getattr(target, "on_content_visibility_mode_changed", None)
            if callable(callback):
                try:
                    callback(mode)
                except Exception:
                    continue

    def _update_help_button_state(self, *_: Any) -> None:
        header = getattr(self, "header_zone", None)
        if header is None:
            return
        button = getattr(header, "help_button", None)
        if button is None:
            return
        enabled = bool(getattr(self.app_state, "help_mode_enabled", False))
        button.configure(text=f"Help Mode: {'On' if enabled else 'Off'}")

    def set_graceful_exit_handler(self, handler: Callable[[str], None] | None) -> None:
        """Register the handler used for canonical shutdown."""

        self._graceful_exit_handler = handler

    def _wire_left_zone_callbacks(self) -> None:
        left = getattr(self, "left_zone", None)
        if left is None:
            return

        ctrl = self.packs_controller or self.app_controller
        if not ctrl:
            return

        if hasattr(left, "load_pack_button"):
            cb = getattr(ctrl, "on_load_pack", None) or getattr(ctrl, "load_pack", None)
            if callable(cb):
                try:
                    left.load_pack_button.configure(command=cb)
                except Exception:
                    pass

        if hasattr(left, "edit_pack_button"):
            cb = getattr(ctrl, "on_edit_pack", None) or getattr(ctrl, "edit_pack", None)
            if callable(cb):
                try:
                    left.edit_pack_button.configure(command=cb)
                except Exception:
                    pass

        if hasattr(left, "packs_list") and callable(getattr(ctrl, "on_pack_selected", None)):
            try:
                left.packs_list.bind(
                    "<<ListboxSelect>>", lambda _e: self._handle_pack_selection(ctrl), add="+"
                )
            except Exception:
                pass

    def _handle_pack_selection(self, ctrl) -> None:
        lb = getattr(getattr(self, "left_zone", None), "packs_list", None)
        if lb is None:
            return
        try:
            selection = lb.curselection()
            if selection:
                ctrl.on_pack_selected(int(selection[0]))
        except Exception:
            pass

    def _on_close(self) -> None:
        self._trigger_graceful_exit("window-close")

    def on_app_close(self) -> None:
        self._trigger_graceful_exit("window-close")

    def _flush_adetailer_draft(self) -> bool:
        flush = getattr(getattr(self, "pipeline_tab", None), "flush_adetailer_draft", None)
        return not callable(flush) or flush()

    def request_graceful_exit(self, reason: str) -> None:
        """Close through the normal graceful exit without asking (LAUNCH-UPDATE-1 restart); drafts are saved first."""

        self._flush_adetailer_draft()
        self._trigger_graceful_exit(reason)

    def close_blocker(self) -> str | None:
        """APP-CLOSE-CLI: why a close nobody is watching must not happen now, or ``None``. GUI thread only.

        An unsaved ADetailer draft or an open dialog is a question for the owner; the unattended close never
        answers it for them.
        """

        if self._close_in_progress or self._disposed:
            return "already_closing"
        if not self._flush_adetailer_draft():
            return "draft_not_saved"
        for child in self.root.winfo_children():
            try:
                if isinstance(child, tk.Toplevel) and child.winfo_viewable():
                    return "dialog_open"
            except tk.TclError:
                continue
        return None

    def schedule_graceful_exit(self, reason: str, delay_ms: int = 500) -> None:
        """Exit from the GUI loop shortly, so the caller's answer is sent first (the exit stops its endpoint)."""

        self.root.after(delay_ms, lambda: self.request_graceful_exit(reason))

    def _trigger_graceful_exit(self, reason: str) -> None:
        if reason == "window-close" and not self._flush_adetailer_draft():
            if not messagebox.askokcancel(
                "ADetailer draft could not be saved",
                "The current ADetailer edits could not be written to ui_state.json. "
                "Close and discard these edits?",
                parent=self.root,
            ):
                return
        self._detach_presentation_actions()
        handler = getattr(self, "_graceful_exit_handler", None)
        if handler:
            try:
                handler(reason)
            except Exception:
                pass
            return
        self._perform_legacy_shutdown(reason)

    def _perform_legacy_shutdown(self, reason: str) -> None:
        if self._close_in_progress:
            return
        self._close_in_progress = True
        controller = getattr(self, "app_controller", None)
        if getattr(self, "_invoker", None):
            try:
                self._invoker.dispose()
            except Exception:
                pass
        if controller:
            try:
                controller.shutdown_app(reason)
            except Exception:
                pass
        try:
            # Exit mainloop promptly to avoid Tk hanging on close.
            self.root.quit()
        except Exception:
            pass
        self.cleanup()
        try:
            self.root.after_idle(self._destroy_root)
        except Exception:
            self._destroy_root()

    def _destroy_root(self) -> None:
        try:
            self.root.destroy()
        except Exception:
            pass

    def _on_destroy(self, event) -> None:
        if event is not None and getattr(event, "widget", None) not in {None, self.root}:
            return
        self._detach_presentation_actions()
        if not self._close_in_progress:
            self._trigger_graceful_exit("destroy")

    def cleanup(self) -> None:
        """Best-effort shutdown to make Tk teardown safe for tests and runtime."""
        if self._disposed:
            return
        self._disposed = True
        self._detach_presentation_actions()

        # PR-PERSIST-001: Save UI state before cleanup
        try:
            if not self._flush_adetailer_draft():
                logger.warning("ADetailer working draft could not be saved during cleanup")
            self._save_ui_state()
        except Exception as e:
            logger.warning(f"Failed to save UI state during cleanup: {e}")

        try:
            self.app_state.disable_notifications()
        except Exception:
            pass

        try:
            if self._invoker:
                self._invoker.dispose()
            if getattr(self, "_owns_ui_dispatcher", False):
                release_tk_dispatcher(self.root)
        except Exception:
            pass

        # Stop background work if controllers expose hooks.
        try:
            if self.pipeline_controller:
                stop = getattr(self.pipeline_controller, "stop_all", None) or getattr(
                    self.pipeline_controller, "shutdown", None
                )
                if callable(stop):
                    stop()
        except Exception:
            pass

        try:
            if self.app_controller:
                stop = getattr(self.app_controller, "stop_all_background_work", None) or getattr(
                    self.app_controller, "stop_all", None
                )
                if callable(stop):
                    stop()
        except Exception:
            pass

        controller_owns_shutdown = bool(getattr(self, "app_controller", None))
        try:
            if self.webui_process_manager and not controller_owns_shutdown:
                stop = getattr(self.webui_process_manager, "shutdown", None) or getattr(
                    self.webui_process_manager, "stop", None
                )
                if callable(stop):
                    stop()
        except Exception:
            pass

        if not controller_owns_shutdown:
            try:
                from src.video.comfy_process_manager import get_global_comfy_process_manager

                comfy_manager = get_global_comfy_process_manager()
                if comfy_manager is not None and comfy_manager.owns_process:
                    comfy_manager.stop()
            except Exception:
                pass

    def _wire_status_bar(self) -> None:
        if not getattr(self, "status_bar_v2", None):
            return
        try:
            self.status_bar_v2.app_state = self.app_state
            if hasattr(self.app_state, "subscribe"):
                self.app_state.subscribe("status_text", self.status_bar_v2._sync_status_text)
                self.app_state.subscribe(
                    "webui_state",
                    lambda: self.status_bar_v2.update_webui_state(
                        getattr(self.app_state, "webui_state", None)
                    ),
                )
            try:
                self.status_bar_v2._sync_status_text()
                self.status_bar_v2.update_webui_state(getattr(self.app_state, "webui_state", None))
            except Exception:
                pass
        except Exception:
            pass

    def schedule_auto_exit(self, seconds: float) -> None:
        """Schedule the same close path used by the window-close button."""

        if seconds is None:
            return
        try:
            timeout_ms = int(max(0, float(seconds)) * 1000)
        except Exception:
            return
        if timeout_ms <= 0:
            return
        try:
            self.root.after(timeout_ms, lambda: self._trigger_graceful_exit("auto-exit"))
        except Exception:
            pass

    def _handle_apply_pack(self, prompt_text: str, summary) -> None:
        if getattr(self, "pipeline_panel", None) and hasattr(self.pipeline_panel, "set_prompt"):
            try:
                self.pipeline_panel.set_prompt(prompt_text or "")
            except Exception:
                pass
        if getattr(self, "app_state", None):
            try:
                pack_name = getattr(summary, "name", None)
                if pack_name:
                    self.app_state.set_current_pack(pack_name)
                    self.app_state.set_status_text(f"Pack applied: {pack_name}")
            except Exception:
                pass

    def apply_prompt_text(self, prompt: str, negative_prompt: str | None = None) -> None:
        text = prompt or ""
        if getattr(self, "app_state", None):
            try:
                self.app_state.set_prompt(text)
            except Exception:
                pass
            if negative_prompt is not None:
                try:
                    self.app_state.set_negative_prompt(negative_prompt)
                except Exception:
                    pass

        prompt_tab = getattr(self, "prompt_tab", None)
        if prompt_tab and hasattr(prompt_tab, "apply_prompt_text"):
            try:
                prompt_tab.apply_prompt_text(text)
            except Exception:
                pass

    def open_engine_settings_dialog(
        self,
        *,
        config_manager: ConfigManager,
        focus_video_runtime: bool = False,
        comfy_repair_reason: str = "",
        on_closed: Callable[[], None] | None = None,
    ) -> None:
        if not getattr(self, "root", None):
            return

        dialog = tk.Toplevel(self.root)
        dialog.title("Engine Settings")
        dialog.transient(self.root)

        status = getattr(self.app_state, "webui_state", None)
        # What is actually running (the active manager's identity); the dialog compares the selection to it.
        running_identity = getattr(
            getattr(self, "webui_process_manager", None), "runtime_identity", None
        )
        panel = EngineSettingsDialog(
            dialog,
            config_manager=config_manager,
            status_text=status,
            running_runtime_identity=running_identity
            if isinstance(running_identity, str)
            else None,
            content_visibility_mode=str(
                getattr(getattr(self, "app_state", None), "content_visibility_mode", "nsfw")
                or "nsfw"
            ),
            on_content_visibility_mode_change=self._apply_content_visibility_mode_from_settings,
            on_save=lambda values: self._handle_settings_saved(values, dialog),
            on_cancel=lambda: dialog.destroy(),
        )
        panel.pack(fill=tk.BOTH, expand=True)
        if focus_video_runtime:
            panel.focus_video_runtime(comfy_repair_reason)
        if on_closed is not None:
            dialog.bind(
                "<Destroy>",
                lambda event: on_closed() if event.widget is dialog else None,
                add="+",
            )
        try:
            dialog.grab_set()
        except Exception:
            pass

    def _apply_content_visibility_mode_from_settings(self, mode: str) -> None:
        app_state = getattr(self, "app_state", None)
        if app_state is None:
            return
        setter = getattr(app_state, "set_content_visibility_mode", None)
        if callable(setter):
            setter(mode)

    def _handle_settings_saved(self, values: dict[str, Any], dialog: tk.Toplevel) -> None:
        controller = getattr(self.app_state, "controller", None)
        if controller and hasattr(controller, "on_settings_saved"):
            controller.on_settings_saved(
                values
            )  # a failure propagates: the dialog stays open and says so
        try:
            dialog.destroy()
        except Exception:
            pass

    # PR-PERSIST-001: UI state persistence methods
    def _save_ui_state(self) -> None:
        """Save window geometry and tab selection to disk."""
        try:
            ui_store = get_ui_state_store()
            existing_state = ui_store.load_state() or {}

            # Get window geometry and state
            geometry = self.root.geometry()
            window_state = "normal"
            try:
                if self.root.state() == "zoomed":
                    window_state = "zoomed"
            except Exception:
                pass
            if window_state == "normal" and not self._is_window_geometry_visible(geometry):
                logger.warning(
                    "Skipping save of off-screen window geometry: %s",
                    geometry,
                )
                existing_window_state = existing_state.get("window", {})
                if isinstance(existing_window_state, dict):
                    preserved_geometry = existing_window_state.get("geometry")
                    if self._is_window_geometry_visible(str(preserved_geometry or "")):
                        geometry = str(preserved_geometry)
                    else:
                        geometry = self._layout().default_geometry
                else:
                    geometry = self._layout().default_geometry

            # Get selected tab index
            selected_tab_index = 0
            try:
                selected_tab_index = self.center_notebook.index(self.center_notebook.select())
            except Exception:
                pass

            state = {
                "window": {"geometry": geometry, "state": window_state},
                "tabs": merge_tabs_state(
                    existing_state.get("tabs"),
                    selected_tab_id=self._current_tab_id(),
                    selected_index=selected_tab_index,
                ),
                "content_visibility": ContentVisibilitySettings.from_payload(
                    {"mode": getattr(self.app_state, "content_visibility_mode", "nsfw")}
                ).to_payload(),
                WORKSPACE_STATE_KEY: workspace_state_payload(
                    existing_state.get(WORKSPACE_STATE_KEY),
                    getattr(self, "workspace_mode", workspace_mode_from_state(existing_state)),
                ),
            }
            try:
                learning_tab = getattr(self, "learning_tab", None)
                getter = getattr(learning_tab, "get_learning_session_state", None)
                if callable(getter):
                    learning_state = getter()
                    if isinstance(learning_state, dict):
                        state["learning"] = learning_state
                    elif "learning" not in existing_state:
                        state["learning"] = {}
            except Exception:
                if "learning" not in existing_state:
                    state["learning"] = {}
            try:
                photo_tab = vars(self).get(
                    "photo_optimize_tab"
                )  # never opened: its saved state stays
                photo_getter = getattr(photo_tab, "get_photo_optimize_state", None)
                if callable(photo_getter):
                    photo_state = photo_getter()
                    if isinstance(photo_state, dict):
                        state["photo_optimize"] = photo_state
                    elif "photo_optimize" not in existing_state:
                        state["photo_optimize"] = {}
            except Exception:
                if "photo_optimize" not in existing_state:
                    state["photo_optimize"] = {}
            try:
                clips_tab = vars(self).get("movie_clips_tab")  # never opened: its saved state stays
                clips_getter = getattr(clips_tab, "get_movie_clips_state", None)
                if callable(clips_getter):
                    clips_state = clips_getter()
                    if isinstance(clips_state, dict):
                        state["movie_clips"] = clips_state
                    elif "movie_clips" not in existing_state:
                        state["movie_clips"] = {}
            except Exception:
                if "movie_clips" not in existing_state:
                    state["movie_clips"] = {}
            try:
                svd_tab = vars(self).get("svd_tab")  # never opened: its saved state stays
                svd_getter = getattr(svd_tab, "get_svd_state", None)
                if callable(svd_getter):
                    svd_state = svd_getter()
                    if isinstance(svd_state, dict):
                        state["svd"] = svd_state
                    elif "svd" not in existing_state:
                        state["svd"] = {}
            except Exception:
                if "svd" not in existing_state:
                    state["svd"] = {}
            try:
                video_tab = getattr(self, "video_workflow_tab", None)
                video_getter = getattr(video_tab, "get_video_workflow_state", None)
                if callable(video_getter):
                    video_state = video_getter()
                    if isinstance(video_state, dict):
                        state["video_workflow"] = video_state
                    elif "video_workflow" not in existing_state:
                        state["video_workflow"] = {}
            except Exception:
                if "video_workflow" not in existing_state:
                    state["video_workflow"] = {}

            if not ui_store.update_state(state):
                return
            logger.debug(f"Saved UI state: geometry={geometry}, tab={selected_tab_index}")
        except Exception as e:
            logger.warning(f"Failed to save UI state: {e}")

    def _restore_tab_selection(self) -> None:
        """Show the stored tab: by stable id, else by the historic index; an unusable choice (or, in the Simple
        workspace, a tab it does not show) falls back to the mode's default (Generate, or Pipeline in Advanced)."""

        state = get_ui_state_store().load_state() or {}
        mode = getattr(self, "workspace_mode", WORKSPACE_ADVANCED)
        stored = resolve_startup_tab_id(state.get("tabs"), self._tab_registry.keys(), mode=mode)
        for tab_id in (stored, default_tab_for_mode(mode), DEFAULT_TAB_ID, *all_tab_ids()):
            if tab_id and self.select_tab(tab_id):
                logger.debug("Restored tab selection: %s", tab_id)
                return
        logger.warning("No tab could be selected at startup")

    def _restore_learning_tab_state(self) -> None:
        """Restore persisted learning tab state."""
        try:
            ui_store = get_ui_state_store()
            state = ui_store.load_state() or {}
            learning_state = state.get("learning")
            learning_tab = getattr(self, "learning_tab", None)
            restore = getattr(learning_tab, "restore_learning_session_state", None)
            if callable(restore):
                restore(learning_state)
        except Exception as e:
            logger.warning(f"Failed to restore learning tab state: {e}")

    def _restore_photo_optimize_tab_state(self) -> None:
        """Restore persisted Photo Optimize tab state."""
        try:
            ui_store = get_ui_state_store()
            state = ui_store.load_state() or {}
            photo_state = state.get("photo_optimize")
            photo_tab = getattr(self, "photo_optimize_tab", None)
            restore = getattr(photo_tab, "restore_photo_optimize_state", None)
            if callable(restore):
                restore(photo_state)
        except Exception as e:
            logger.warning(f"Failed to restore Photo Optimize tab state: {e}")

    def _restore_movie_clips_tab_state(self) -> None:
        """Restore persisted Movie Clips tab state."""
        try:
            ui_store = get_ui_state_store()
            state = ui_store.load_state() or {}
            clips_state = state.get("movie_clips")
            tab = getattr(self, "movie_clips_tab", None)
            restore = getattr(tab, "restore_movie_clips_state", None)
            if callable(restore):
                restore(clips_state)
        except Exception as e:
            logger.warning(f"Failed to restore Movie Clips tab state: {e}")

    def _restore_svd_tab_state(self) -> None:
        """Restore persisted SVD tab state."""
        try:
            ui_store = get_ui_state_store()
            state = ui_store.load_state() or {}
            svd_state = state.get("svd")
            tab = getattr(self, "svd_tab", None)
            restore = getattr(tab, "restore_svd_state", None)
            if callable(restore):
                restore(svd_state)
        except Exception as e:
            logger.warning(f"Failed to restore SVD tab state: {e}")

    def _restore_video_workflow_tab_state(self) -> None:
        """Restore persisted Video Workflow tab state."""
        try:
            ui_store = get_ui_state_store()
            state = ui_store.load_state() or {}
            video_state = state.get("video_workflow")
            tab = getattr(self, "video_workflow_tab", None)
            restore = getattr(tab, "restore_video_workflow_state", None)
            if callable(restore):
                restore(video_state)
        except Exception as e:
            logger.warning(f"Failed to restore Video Workflow tab state: {e}")


# Backward-compatible alias expected by controllers/tests
MainWindow = MainWindowV2
ENTRYPOINT_GUI_CLASS = MainWindowV2
