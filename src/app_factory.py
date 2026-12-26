"""Assemble the V2 application stack with injectable runtime components for GUI startup and tests."""

from __future__ import annotations

import tkinter as tk
from typing import TYPE_CHECKING

from src.api.webui_process_manager import WebUIProcessManager
from src.app.bootstrap import build_gui_kernel
from src.controller.app_controller import AppController
from src.gui.app_state_v2 import AppStateV2
from src.gui.main_window_v2 import MainWindowV2
from src.gui.ui_dispatcher import tk_dispatcher_for
from src.utils.config import ConfigManager

if TYPE_CHECKING:
    from src.controller.job_service import JobService


from typing import Any


def build_v2_app(
    *,
    root: tk.Tk | None = None,
    pipeline_runner: Any | None = None,
    webui_manager: WebUIProcessManager | None = None,
    threaded: bool = False,
    config_manager: ConfigManager | None = None,
    job_service: JobService | None = None,
) -> tuple[tk.Tk, AppStateV2, AppController, MainWindowV2]:
    """
    Build the V2 application stack with injectable runner for tests.

    PR-0114C-Ty: Added job_service parameter for DI in tests.
    Tests can pass a JobService with StubRunner/NullHistoryService to avoid
    real pipeline execution.

    Args:
        root: Optional Tk root window.
        pipeline_runner: Optional pipeline runner (usually None for tests).
        webui_manager: Optional WebUI process manager.
        threaded: Whether to use threaded mode.
        config_manager: Optional config manager.
        job_service: Optional JobService. If None, AppController creates a real one.
            Tests should pass a stubbed JobService to avoid real execution.

    Returns (root, app_state, app_controller, window).
    """

    if root is None:
        root = tk.Tk()
    # The one dispatch owner for this root: the controller scheduler, AppStateV2 notifications and the
    # window's presentation actions all deliver through it.
    ui_dispatcher = tk_dispatcher_for(root)
    try:
        app_state = AppStateV2()

        # Create controller first to get gui_log_handler
        config_manager = config_manager or ConfigManager()
        kernel = build_gui_kernel(
            config_manager=config_manager,
            structured_logger=None,
        )
        app_controller = AppController(
            None,  # main_window=None for now
            pipeline_runner=pipeline_runner or kernel.pipeline_runner,
            threaded=threaded,
            ui_scheduler=ui_dispatcher.invoke,
            webui_process_manager=webui_manager,
            config_manager=kernel.config_manager,
            job_service=job_service,  # PR-0114C-Ty: DI for tests
            api_client=kernel.api_client,
            structured_logger=kernel.structured_logger,
            runtime_ports=kernel.runtime_ports,
            optional_dependency_snapshot=kernel.capabilities,
        )
        # Ensure pipeline_controller is set before constructing MainWindowV2
        pipeline_controller = getattr(app_controller, "pipeline_controller", None)
        window = MainWindowV2(
            root=root,
            app_state=app_state,
            webui_manager=webui_manager,
            app_controller=app_controller,
            packs_controller=None,
            pipeline_controller=pipeline_controller,
            gui_log_handler=app_controller.get_gui_log_handler(),
            ui_dispatcher=ui_dispatcher,
        )

        # Now set the main_window on controller
        app_controller.set_main_window(window)

        # DATA-HOLES: a finished re-work records its result against the decision on its source picture.
        from src.review.rework_results import attach_rework_recorder

        attach_rework_recorder(getattr(app_controller, "job_service", None))
        # LEARN-PAIR P1b: a finished clip records which picture it was made from (one id-and-digest row).
        from src.learning.clip_pair_links import attach_clip_pair_recorder

        attach_clip_pair_recorder(getattr(app_controller, "job_service", None))

        # COMFY-INPUT-RETENTION: delete ComfyUI input copies older than 7 days at startup and when idle.
        from src.utils.thread_registry import get_thread_registry
        from src.video.comfy_input_retention import attach_input_retention

        attach_input_retention(
            getattr(app_controller, "job_service", None), get_thread_registry().spawn
        )
        # COMPOSE-SCENE-FORM: a finished setting still queues the clip it was made for.
        from src.controller.scene_clip_service import attach_scene_clips

        attach_scene_clips(
            getattr(app_controller, "job_service", None),
            app_controller.get_video_workflow_controller,
            get_thread_registry().spawn,
            app_controller._append_log,
        )

        # --- BEGIN PR-CORE1-D21A: Diagnostics/Watchdog wiring ---
        # The watchdog observes the Tk heartbeat that MainWindowV2 installs, so it is attached
        # only once the window (and therefore the heartbeat source) exists. Attaching it earlier
        # would monitor a heartbeat nobody is producing yet.
        from pathlib import Path

        from src.services.diagnostics_service_v2 import DiagnosticsServiceV2

        diagnostics_service = DiagnosticsServiceV2(Path("reports") / "diagnostics")
        app_controller.attach_watchdog(diagnostics_service)
        # --- END PR-CORE1-D21A ---
    except BaseException:
        # A partially composed application must not leave a live pump on the root; once the window
        # is attached, window cleanup owns disposal (dispose is idempotent).
        ui_dispatcher.dispose()
        raise

    return root, app_state, app_controller, window
