# --- Standard library imports ---
"""Start the desktop application and coordinate GUI bootstrap, managed WebUI readiness, and shutdown."""

import atexit
import builtins
import importlib
import logging
import os
import socket
import sys
import time
import traceback
import webbrowser
from collections.abc import Callable
from pathlib import Path
from typing import Any

# --- Third-party imports ---
try:
    import tkinter as tk
    from tkinter import messagebox
except Exception:  # pragma: no cover - Tk not ready
    tk = None
    messagebox = None

# --- Local imports ---


from src.gui import main_window
from src.utils.gpu_survivor_telemetry import start_gpu_session_telemetry_in_background
from src.utils.graceful_exit import graceful_exit
from src.utils.instance_guard import focus_running_instance
from src.utils.single_instance import SingleInstanceLock

from .api.webui_process_manager import (
    WebUIProcessConfig,
    WebUIProcessManager,
    active_owned_webui_process_manager,
    build_default_webui_process_config,
    wait_for_managed_startup,
)
from .api.webui_runtime_identity import effective_webui_base_url
from .app_factory import build_v2_app
from .config.app_config import get_jsonl_log_config
from .controller.job_service_outage import arm_runtime_handoff
from .controller.webui_start_policy import (
    StartDecision,
    announce_webui_not_needed,
    decide_webui_start,
)
from .services.runtime_transition_service import webui_endpoint_present
from .utils import attach_jsonl_log_handler, resolve_log_path, setup_logging
from .utils.file_access_log_v2_5_2025_11_26 import FileAccessLogger
from .utils.start_outside_job import log_start_route
from .utils.startup_timing import log_startup_timings
from .video.comfy_process_manager import get_global_comfy_process_manager

# Used by tests and entrypoint contract
ENTRYPOINT_GUI_CLASS = main_window.ENTRYPOINT_GUI_CLASS


# PR-PROCESS-001: Emergency cleanup for WebUI processes
# Global reference for emergency cleanup (last-resort safety net)
_webui_manager_global: WebUIProcessManager | None = None
_emergency_cleanup_registered = False


def _emergency_webui_cleanup() -> None:
    """
    Emergency cleanup for WebUI processes.

    Runs via atexit if app crashes before normal shutdown completes.
    This is a last-resort safety net — normal shutdown should handle cleanup.

    PR-PROCESS-001: Ensures WebUI is killed even if GUI crashes during startup
    before graceful_exit() can run.
    """
    manager = _webui_manager_global
    if manager is None or not bool(getattr(manager, "owns_process", False)):
        return

    logger = logging.getLogger(__name__)
    try:
        logger.warning("EMERGENCY CLEANUP: Killing WebUI processes via atexit handler")
        if manager.stop_webui(grace_seconds=1.0):
            logger.warning("EMERGENCY CLEANUP: WebUI stopped")
        else:
            logger.error("EMERGENCY CLEANUP: Owned WebUI did not stop")
    except Exception as exc:
        logger.error("EMERGENCY CLEANUP: Failed - %s", exc, exc_info=True)


def _emergency_comfy_cleanup() -> None:
    manager = get_global_comfy_process_manager()
    if manager is None or not bool(getattr(manager, "owns_process", False)):
        return

    logger = logging.getLogger(__name__)
    try:
        logger.warning("EMERGENCY CLEANUP: Stopping ComfyUI via atexit handler")
        if manager.stop(grace_seconds=1.0, reason="app exit handler"):
            logger.warning("EMERGENCY CLEANUP: ComfyUI stopped")
        else:
            logger.error("EMERGENCY CLEANUP: Owned ComfyUI did not stop")
    except Exception as exc:
        logger.error("EMERGENCY CLEANUP: ComfyUI cleanup failed - %s", exc, exc_info=True)


def _register_emergency_cleanup(window) -> None:
    """
    Register emergency cleanup handler once WebUI manager is available.

    PR-PROCESS-001: Called asynchronously after WebUI bootstrap completes.
    """
    global _webui_manager_global, _emergency_cleanup_registered

    if _emergency_cleanup_registered:
        return

    webui_mgr = getattr(window, "webui_process_manager", None)
    if webui_mgr:
        _webui_manager_global = webui_mgr
        atexit.register(_emergency_webui_cleanup)
        _emergency_cleanup_registered = True
        logging.getLogger(__name__).debug(
            "Emergency cleanup handler registered for managed runtimes"
        )


# --- Thin wrapper for healthcheck ---
def wait_for_webui_ready(
    base_url: str,
    timeout: float = 30.0,
    poll_interval: float = 0.5,
) -> bool:
    """
    Thin wrapper around src.api.healthcheck.wait_for_webui_ready.

    This exists so:
    - Production code uses a single canonical healthcheck implementation.
    - Tests can monkeypatch main.wait_for_webui_ready without touching the
      global src.api.healthcheck function.
    """
    from .api.healthcheck import wait_for_webui_ready as _healthcheck_wait_for_webui_ready

    return _healthcheck_wait_for_webui_ready(
        base_url,
        timeout=timeout,
        poll_interval=poll_interval,
    )


ENTRYPOINT_GUI_CLASS = main_window.ENTRYPOINT_GUI_CLASS

# --- Thin wrapper for healthcheck ---

_INSTANCE_PORT = 47631


def _acquire_single_instance_lock() -> socket.socket | None:
    """Attempt to bind a localhost TCP port as a simple process lock."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if os.name == "nt":
        sock.setsockopt(
            socket.SOL_SOCKET, getattr(socket, "SO_EXCLUSIVEADDRUSE", socket.SO_REUSEADDR), 1
        )
    else:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("127.0.0.1", _INSTANCE_PORT))
        sock.listen(1)
    except OSError:
        return None
    return sock


def _refuse_second_instance() -> None:
    """Another StableNew holds the single-instance lock: say so, bring it forward, and let this process end."""

    msg = "StableNew is already running.\n\nUse the existing window; this second copy was not started."
    logging.getLogger(__name__).warning(
        "StableNew is already running; this instance (pid %s) exits without starting.", os.getpid()
    )
    focus_running_instance()
    if tk is not None and messagebox is not None:
        try:
            owner = tk.Tk()
            owner.withdraw()
            try:
                messagebox.showinfo("StableNew", msg, parent=owner)
            finally:
                owner.destroy()
            return
        except Exception:
            logging.getLogger(__name__).debug("Could not show the already-running message", exc_info=True)
    print(msg, file=sys.stderr)


def bootstrap_webui(
    config: dict[str, Any],
    on_manager: Callable[[WebUIProcessManager], None] | None = None,
    *,
    start_now: bool = True,
) -> WebUIProcessManager | None:
    """Bootstrap the managed WebUI lifecycle on the one active manager.

    ``start_now=False`` only creates and announces the manager, so a job or the Launch button can start it later.

    ``on_manager`` receives the manager as soon as it exists (before the process is started and before readiness is
    awaited), so connection/status machinery observes it even if startup is slow, times out or the process exits.
    """

    proc_config: WebUIProcessConfig | None = config.get("process_config")
    if proc_config is None and config.get("webui_command"):
        proc_config = WebUIProcessConfig(
            command=list(config.get("webui_command") or []),
            working_dir=config.get("webui_workdir"),
            startup_timeout_seconds=float(config.get("webui_startup_timeout_seconds") or 60.0),
            autostart_enabled=bool(config.get("webui_autostart_enabled")),
            base_url=config.get("webui_base_url"),
        )

    if proc_config is None:
        logging.info("No WebUI configuration available")
        # Still call healthcheck if base_url is present (for test compatibility)
        base_url = config.get("webui_base_url")
        if base_url:
            wait_for_webui_ready(base_url)
        return None

    manager = active_owned_webui_process_manager() or WebUIProcessManager(proc_config)
    if on_manager is not None:
        on_manager(manager)
    if not start_now:
        return manager
    if proc_config.autostart_enabled:
        manager.start()
    wait_for_managed_startup(
        manager,
        config.get("webui_base_url"),
        timeout_s=proc_config.startup_timeout_seconds,
        probe=wait_for_webui_ready,
    )
    return manager


def _load_webui_config() -> dict[str, Any]:
    cfg = {"webui_base_url": effective_webui_base_url()}

    proc_config = build_default_webui_process_config()
    if proc_config:
        env_override_cmd = os.getenv("STABLENEW_WEBUI_COMMAND", "").split()
        if env_override_cmd:
            proc_config.command = env_override_cmd
        workdir_override = os.getenv("STABLENEW_WEBUI_WORKDIR")
        if workdir_override:
            proc_config.working_dir = workdir_override
        autostart_env = os.getenv("STABLENEW_WEBUI_AUTOSTART")
        if autostart_env is not None:
            proc_config.autostart_enabled = autostart_env.lower() in {"1", "true", "yes"}
        timeout_override = os.getenv("STABLENEW_WEBUI_TIMEOUT")
        if timeout_override:
            try:
                proc_config.startup_timeout_seconds = float(timeout_override)
            except Exception:
                pass
        cfg["webui_base_url"] = str(proc_config.base_url or cfg["webui_base_url"])
        cfg["process_config"] = proc_config
    return cfg


def _webui_start_decision(config: dict[str, Any], controller: Any, *, armed: bool) -> StartDecision:
    """Whether Forge starts with the application (probes the configured endpoint: never on the Tk thread)."""

    return decide_webui_start(
        autostart_enabled=bool(getattr(config.get("process_config"), "autostart_enabled", False)),
        handoff_armed=armed,
        queue=getattr(getattr(controller, "job_service", None), "job_queue", None),
        saved_lists=getattr(getattr(controller, "resource_service", None), "saved_lists", None),
        endpoint_present=webui_endpoint_present,
    )


def _async_bootstrap_webui(root: Any, app_state, window) -> None:
    """Asynchronously bootstrap WebUI after GUI is loaded."""

    def _bootstrap_worker():
        try:
            config = _load_webui_config()
            controller = getattr(window, "app_controller", None)
            service = getattr(controller, "job_service", None)
            armed = False
            if service is not None:
                # PR-RUNTIME-HANDOFF: the real application only. While the startup hold is in force this does
                # nothing; afterwards a queued image job gets its managed runtime launched on demand.
                armed = arm_runtime_handoff(service)
            decision = _webui_start_decision(config, controller, armed=armed)
            logging.info(
                "[STARTUP] Forge %s with the application (%s)",
                "starts" if decision.start else "is not started",
                decision.reason,
            )
            client = getattr(controller, "_api_client", None) if controller is not None else None
            if decision.start and client is not None and hasattr(client, "set_startup_probe_grace"):
                try:
                    startup_timeout = float(config.get("webui_startup_timeout_seconds") or 60.0)
                except Exception:
                    startup_timeout = 60.0
                client.set_startup_probe_grace(min(max(startup_timeout / 3.0, 20.0), 30.0))
            bootstrap_webui(
                config,
                on_manager=lambda manager: root.after(
                    0, lambda: _update_window_webui_manager(window, manager)
                ),
                start_now=decision.start,
            )
            if not decision.start:
                announce_webui_not_needed(controller)
            logging.debug("WebUI bootstrap completed asynchronously")
        except Exception as e:
            logging.warning(f"Async WebUI bootstrap failed: {e}")

    # Start bootstrap in background thread (PR-THREAD-001)
    from src.utils.thread_registry import get_thread_registry

    registry = get_thread_registry()
    registry.spawn(
        target=_bootstrap_worker,
        name="WebUI-Bootstrap",
        daemon=True,
        purpose="Async WebUI bootstrap during startup",
        suppress_daemon_warning=True,
    )


def _run_webui_connection_off_tk(window, *, name: str, work, on_done) -> None:
    """Run blocking WebUI connection work on a tracked thread; deliver the result on Tk.

    ``WebUIConnectionController.ensure_connected``/``reconnect`` may legitimately take far longer
    than the UI-heartbeat stall threshold (bounded warm-up, retries and alternate-port discovery),
    so a GUI callback must never run them on the Tk thread. ``on_done(result, error)`` is always
    invoked on the Tk thread (the same marshalling the async Run submission uses).
    """

    def _post(fn) -> None:
        run_in_main_thread = getattr(window, "run_in_main_thread", None)
        if callable(run_in_main_thread):
            run_in_main_thread(fn)
        else:
            window.after(0, fn)

    def _worker() -> None:
        result = None
        error: Exception | None = None
        try:
            result = work()
        except Exception as exc:  # noqa: BLE001 - reported to the Tk-thread handler
            error = exc
        _post(lambda: on_done(result, error))

    from src.utils.thread_registry import get_thread_registry

    get_thread_registry().spawn(
        target=_worker,
        name=name,
        daemon=True,
        purpose="Bounded WebUI connection/readiness work requested from the GUI",
        suppress_daemon_warning=True,
    )


def _update_window_webui_manager(window, webui_manager: WebUIProcessManager) -> None:
    """Update the window with the WebUI manager (called from main thread)."""
    window.webui_process_manager = webui_manager
    controller = getattr(window, "app_controller", None)
    if controller:
        controller.webui_process_manager = webui_manager
        attach = getattr(
            getattr(controller, "webui_connection_controller", None), "attach_process_manager", None
        )
        if callable(attach):
            attach(webui_manager)  # startup/recovery readiness epochs now reach the connection controller

    # Set up WebUI status monitoring using the proper framework
    if hasattr(window, "status_bar_v2") and window.status_bar_v2:
        try:
            webui_panel = getattr(window.status_bar_v2, "webui_panel", None)
            if webui_panel:
                status_bar = window.status_bar_v2
                from src.controller.webui_connection_controller import (
                    WebUIConnectionState,
                )

                # Reuse the controller already owned by AppController/PipelineController.
                # Readiness and status must observe one WebUI authority.
                connection_controller = getattr(controller, "webui_connection_controller", None)
                if connection_controller is None:
                    connection_controller = getattr(status_bar, "_webui_controller", None)
                if connection_controller is None:
                    logging.warning("WebUI connection authority is not available for status wiring")
                    return

                # Connect the status panel to the controller
                if hasattr(status_bar, "attach_webui_connection_controller"):
                    try:
                        status_bar.attach_webui_connection_controller(connection_controller)
                    except Exception:
                        pass
                bind_readiness = getattr(window, "bind_operator_readiness_webui", None)
                if callable(bind_readiness):
                    bind_readiness(connection_controller)
                last_logged_state = None
                error_logged = False
                refreshed_epoch = -1
                # Single-flight guard. Only ever read or written on the Tk thread (operations start
                # from Tk callbacks and finish through Tk-thread delivery), so no lock is needed.
                connection_op_in_flight = False
                outage = getattr(getattr(controller, "job_service", None), "webui_outage", None)
                set_outage = getattr(connection_controller, "set_outage_provider", None)
                if outage is not None and callable(set_outage):
                    set_outage(outage.snapshot)

                # BACKEND-STATUS-TRUE: the bar shows the real Forge/ComfyUI state, read from what the app holds.
                if hasattr(status_bar, "attach_backend_status_source"):
                    from src.controller.backend_status import BackendStatusSource

                    status_source = BackendStatusSource(
                        connection_controller=connection_controller,
                        webui_manager_getter=lambda: getattr(
                            controller, "webui_process_manager", None
                        ),
                        outage_snapshot_getter=getattr(outage, "snapshot", None),
                    )
                    status_bar.attach_backend_status_source(status_source)
                    if controller is not None:
                        controller.backend_status_source = status_source  # the phone reads it too

                def start_connection_op(
                    op_name: str, work, on_result, on_error, on_started=None
                ) -> bool:
                    """Start one bounded WebUI connection operation off Tk, unless one is running."""
                    nonlocal connection_op_in_flight
                    if connection_op_in_flight:
                        logging.info(
                            "WebUI connection operation already in progress; ignoring %s", op_name
                        )
                        return False
                    connection_op_in_flight = True
                    if on_started is not None:
                        # Project CONNECTING before the work starts so a fast completion can
                        # never be overwritten by this intermediate state.
                        on_started()

                    def _done(result, error) -> None:
                        nonlocal connection_op_in_flight
                        connection_op_in_flight = False
                        if error is not None:
                            on_error(error)
                        else:
                            on_result(result)

                    try:
                        _run_webui_connection_off_tk(
                            window, name=f"WebUI-{op_name}", work=work, on_done=_done
                        )
                    except Exception:
                        connection_op_in_flight = False
                        raise
                    return True

                def trigger_sidebar_refresh() -> None:
                    sidebar = getattr(window, "sidebar_panel_v2", None)
                    if sidebar is None:
                        return
                    refresh = getattr(sidebar, "refresh_base_generation_from_webui", None)
                    if callable(refresh):
                        try:
                            refresh()
                        except Exception:
                            pass

                def sync_state(state: WebUIConnectionState) -> None:
                    if status_bar and hasattr(status_bar, "update_webui_state"):
                        try:
                            status_bar.update_webui_state(state)
                            return
                        except Exception:
                            pass
                    try:
                        webui_panel.set_webui_state(state)
                    except Exception:
                        pass

                def update_status(log_changes: bool = True) -> None:
                    """Update the status panel with current connection state."""
                    nonlocal last_logged_state, error_logged, refreshed_epoch
                    try:
                        state = connection_controller.get_state()
                        if state != last_logged_state and log_changes:
                            logging.debug(f"WebUI status update: state = {state}")
                            last_logged_state = state

                        sync_state(state)
                        last_logged_state = state
                        ready_epoch = getattr(connection_controller, "ready_epoch", 0)
                        if state == WebUIConnectionState.READY and ready_epoch != refreshed_epoch:
                            # One sidebar refresh per readiness epoch. The AppController resource refresh is the
                            # controller's own ready callback, so it is never triggered a second time here.
                            trigger_sidebar_refresh()
                            refreshed_epoch = ready_epoch
                    except Exception as e:
                        if not error_logged:
                            logging.warning(f"Status update failed: {e}")
                            error_logged = True
                        sync_state(WebUIConnectionState.ERROR)

                # Set up callbacks for the buttons
                def launch_callback() -> None:
                    logging.info("Launch WebUI button clicked")

                    def _launched(new_state) -> None:
                        nonlocal error_logged, last_logged_state
                        sync_state(new_state)
                        if new_state == WebUIConnectionState.READY:
                            try:
                                base_url = connection_controller.get_base_url()
                                logging.info("Opening WebUI in browser at %s", base_url)
                                webbrowser.open_new_tab(base_url)
                            except Exception as exc:
                                logging.warning("Failed to open WebUI browser tab: %s", exc)
                        error_logged = False
                        last_logged_state = None

                    def _launch_failed(exc: Exception) -> None:
                        logging.warning(f"Failed to launch WebUI: {exc}")
                        note_failure = getattr(connection_controller, "note_start_failure", None)
                        if callable(note_failure):
                            note_failure(str(exc))
                        sync_state(WebUIConnectionState.ERROR)

                    try:
                        start_connection_op(
                            "launch",
                            lambda: connection_controller.ensure_connected(autostart=True),
                            _launched,
                            _launch_failed,
                            on_started=lambda: sync_state(WebUIConnectionState.CONNECTING),
                        )
                    except Exception as e:
                        logging.warning(f"Failed to launch WebUI: {e}")

                def retry_callback() -> None:
                    logging.info("Retry WebUI connection button clicked")

                    def _retried(new_state) -> None:
                        nonlocal error_logged, last_logged_state
                        sync_state(new_state)
                        error_logged = False
                        last_logged_state = None

                    def _retry_failed(exc: Exception) -> None:
                        logging.warning(f"Failed to retry WebUI connection: {exc}")
                        note_failure = getattr(connection_controller, "note_start_failure", None)
                        if callable(note_failure):
                            note_failure(str(exc))
                        sync_state(WebUIConnectionState.ERROR)

                    try:
                        start_connection_op(
                            "retry",
                            connection_controller.reconnect,
                            _retried,
                            _retry_failed,
                            on_started=lambda: sync_state(WebUIConnectionState.CONNECTING),
                        )
                    except Exception as e:
                        logging.warning(f"Failed to retry WebUI connection: {e}")

                webui_panel.set_launch_callback(launch_callback)
                webui_panel.set_retry_callback(retry_callback)

                # Initial status check
                update_status()

                # Set up periodic status checking
                def periodic_check() -> None:
                    update_status(log_changes=True)
                    refresh = getattr(connection_controller, "refresh_health", None)
                    if callable(refresh) and not connection_op_in_flight:
                        start_connection_op(
                            "health",
                            refresh,
                            lambda _state: update_status(),
                            lambda _error: sync_state(WebUIConnectionState.ERROR),
                        )
                    window.after(5000, periodic_check)  # Check every 5 seconds

                window.after(1000, periodic_check)  # Start checking after 1 second

        except Exception as e:
            logging.debug(f"Failed to set up WebUI status monitoring: {e}")


# --- File Access Logger V2.5 hooks ---
def _install_file_access_hooks(logger: FileAccessLogger) -> None:
    """
    Monkeypatch open / Path.open / importlib.import_module so that we can
    record which files are touched at runtime.

    This should only be called when STABLENEW_FILE_ACCESS_LOG=1.
    """
    # 1) Wrap builtins.open
    _orig_open = builtins.open

    def tracking_open(file, *args, **kwargs):
        try:
            p = Path(file)
        except TypeError:
            # not a path-like object, just call original
            return _orig_open(file, *args, **kwargs)

        try:
            if getattr(logger, "_is_writing", False):
                return _orig_open(file, *args, **kwargs)
            if p.resolve() == logger.log_path.resolve():
                return _orig_open(file, *args, **kwargs)
        except Exception:
            # If anything goes wrong in checks, fall back to logging
            pass

        logger.record(p, reason="open", stack="".join(traceback.format_stack(limit=8)))
        return _orig_open(file, *args, **kwargs)

    builtins.open = tracking_open  # type: ignore[assignment]

    # 2) Wrap Path.open
    _orig_path_open = Path.open

    def tracking_path_open(self, *args, **kwargs):
        try:
            if getattr(logger, "_is_writing", False):
                return _orig_path_open(self, *args, **kwargs)
            if self.resolve() == logger.log_path.resolve():
                return _orig_path_open(self, *args, **kwargs)
        except Exception:
            # If resolution fails for any reason, just continue and log
            pass

        logger.record(self, reason="path_open", stack="".join(traceback.format_stack(limit=8)))
        return _orig_path_open(self, *args, **kwargs)

    Path.open = tracking_path_open  # type: ignore[assignment]

    # 3) Wrap importlib.import_module
    _orig_import_module = importlib.import_module

    def tracking_import_module(name, package=None):
        module = _orig_import_module(name, package)
        file = getattr(module, "__file__", None)
        if file:
            try:
                logger.record(Path(file), reason="import", stack=None)
            except Exception:
                # Logging must never break imports
                pass
        return module

    importlib.import_module = tracking_import_module  # type: ignore[assignment]


# --- logging bypass ---


def _install_image_family_lookups() -> None:
    """Supply new work with local checkpoint evidence without hashing model files."""

    from src.assets import AssetRegistry
    from src.assets.compatibility import CompatibilityStatus, ModelFamily
    from src.image_backends.comfy_image_readiness import has_structural_qwen_checkpoint
    from src.image_backends.comfy_qwen_image_profile import (
        install_qwen_structure_lookup,
        qwen_transformer_loader_name,
    )
    from src.image_backends.forge_flux1_profile import install_variant_lookup
    from src.image_backends.forge_model_files import ForgeModelFiles, install_forge_model_files
    from src.image_backends.model_policy import RegistryFamilyLookup, registry_variant_lookup

    registry = AssetRegistry()
    family_lookup = RegistryFamilyLookup(registry)

    def is_qwen_20b(model_name: str) -> bool:
        profile = family_lookup(model_name)
        if profile is not None and profile.status is CompatibilityStatus.CONFLICTING:
            return False
        architecture = getattr(profile, "checkpoint_architecture", None)
        if profile is not None and architecture not in (None, "unrecognized"):
            return profile.family is ModelFamily.QWEN_IMAGE and architecture == "qwen_image_20b_fp8"
        relative = qwen_transformer_loader_name(model_name)
        if not relative:
            return False
        if registry.webui_root is None:
            return has_structural_qwen_checkpoint(model_name)
        candidate = registry.webui_root / "models" / "Stable-diffusion" / relative
        try:
            if not candidate.is_file():
                return has_structural_qwen_checkpoint(model_name)
            inspection = registry.inspect_checkpoint(candidate)
        except (OSError, ValueError):
            return False
        return (
            inspection.compatibility.status is CompatibilityStatus.RESOLVED
            and inspection.compatibility.family is ModelFamily.QWEN_IMAGE
            and inspection.compatibility.checkpoint_architecture == "qwen_image_20b_fp8"
        )

    registry_variant = registry_variant_lookup(family_lookup)
    files = (
        ForgeModelFiles(registry.webui_root, registry.locate_checkpoint)
        if registry.webui_root is not None
        else None
    )

    def flux_variant(model_name: str) -> tuple[str, bool] | None:
        """The registry's layout, or the file's own header when the registry has no current row for it."""

        profile = family_lookup(model_name)
        if profile is not None and (
            profile.status is CompatibilityStatus.CONFLICTING
            or profile.checkpoint_architecture not in (None, "unrecognized")
        ):
            return registry_variant(model_name)
        return None if files is None else files.flux_variant(model_name)

    install_forge_model_files(files)
    install_variant_lookup(flux_variant)
    install_qwen_structure_lookup(is_qwen_20b)


def main() -> None:
    """Main function"""

    log_file = os.environ.get("STABLENEW_LOG_FILE")
    debug_shutdown_enabled = os.environ.get("STABLENEW_DEBUG_SHUTDOWN") == "1"
    if log_file is None and debug_shutdown_enabled:
        diag_dir = resolve_log_path(Path("logs") / "gui-shutdown")
        diag_dir.mkdir(parents=True, exist_ok=True)
        timestamp = time.strftime("%Y%m%d-%H%M%S")
        log_file = str(diag_dir / f"gui-shutdown-{timestamp}.log")

    # Allow user to control log verbosity via environment variable
    # Default to INFO (shows stage progress, VRAM clearing, job status)
    # Use WARNING for quiet mode, DEBUG for verbose troubleshooting
    log_level = os.environ.get("STABLENEW_LOG_LEVEL", "INFO").upper()
    setup_logging(log_level, log_file=log_file)

    # Optional V2.5 file-access logging, controlled by env var
    file_access_logger = None
    if os.environ.get("STABLENEW_FILE_ACCESS_LOG") == "1":
        logs_dir = resolve_log_path(Path("logs") / "file_access")
        logs_dir.mkdir(parents=True, exist_ok=True)
        log_path = logs_dir / f"file_access-{int(time.time())}.jsonl"
        file_access_logger = FileAccessLogger(log_path)
        logging.getLogger(__name__).info("File access tracing enabled at %s", log_path)
        _install_file_access_hooks(file_access_logger)

    logging.info("Starting StableNew V2 GUI (MainWindowV2)")
    # APP-SINGLE: the first thing that can refuse is the single-instance lock, before any lookup, queue, runner,
    # persistence worker or gateway publisher exists.
    single_instance_lock = SingleInstanceLock()

    if not single_instance_lock.acquire():
        _refuse_second_instance()
        return
    # START-ROUTE-LOG: the file log is attached here, ahead of the controller, so that it holds the start route. Only
    # after the lock: a second handle on the file would stop the running app from rotating it.
    attach_jsonl_log_handler(get_jsonl_log_config(), level=logging.INFO)
    log_start_route()

    _install_image_family_lookups()
    # Don't bootstrap WebUI synchronously - do it asynchronously after GUI loads
    webui_manager = None

    if tk is None:
        print("Tkinter is not available; cannot start StableNew GUI.", file=sys.stderr)
        single_instance_lock.release()
        return

    # Register before the runtime and persistence fallbacks, which run in LIFO order.
    atexit.register(single_instance_lock.release)
    auto_exit_seconds = 0.0
    auto_exit_env = os.environ.get("STABLENEW_AUTO_EXIT_SECONDS")
    if auto_exit_env:
        try:
            auto_exit_seconds = float(auto_exit_env)
        except Exception:
            auto_exit_seconds = 0.0

    root, app_state, app_controller, window = build_v2_app(
        root=tk.Tk(),
        webui_manager=webui_manager,
        threaded=True,
    )
    log_startup_timings(root)

    # AUDIT-23B: the scans below start one after another after first paint instead of together during startup.
    from .gui.startup_scheduler import StartupScheduler
    from .utils.thread_registry import get_thread_registry

    scheduler = StartupScheduler(root)
    get_thread_registry().add_shutdown_listener(scheduler.cancel)

    site_connection = None
    review_gateway = None
    live_update = None
    if sys.platform == "win32":
        from src.gui.review_gateway_dialog import install_review_gateway_control
        from src.gui.site_connection_dialog import install_site_connection_control

        site_connection = install_site_connection_control(
            root, app_controller, window.header_zone, deferred=True
        )
        # Video Workflow > Evaluate > Rate & review raises this; the GUI only expresses the intent.
        root.bind("<<OpenOperatorSite>>", lambda _event: site_connection.open(), add="+")
        review_gateway = install_review_gateway_control(
            root, app_controller, window.header_zone, deferred=True
        )
        from src.gui.live_update_dialog import install_live_update_control

        try:
            live_update = install_live_update_control(root, app_controller, window)
        except OSError:
            logging.getLogger(__name__).warning("Live update is unavailable (no local application data folder)")
        if live_update is not None:
            # LAUNCH-UPDATE-2: admin phones request the same update through the gateway; the worker starts later.
            try:
                from src.app.runtime_stack import build_remote_update

                review_gateway.sync.attach_remote_update(
                    build_remote_update(app_controller, live_update.service)
                )
            except Exception:  # noqa: BLE001 - remote update is optional; the app must still start
                logging.getLogger(__name__).exception("Remote update from the phone is unavailable")

    # Fixed order: LoRA discovery, phone gateway publish, then GPU telemetry (added below). SITE-OFF-DEFAULT: the Site
    # connection is no step here; it starts when it is opened.
    lora_picker = getattr(getattr(window, "prompt_tab", None), "lora_picker", None)
    if lora_picker is not None:
        scheduler.add("lora-discovery", lora_picker.start_initial_scan)
    if review_gateway is not None:
        scheduler.add("gateway-publish", review_gateway.start)

    # VID-FRAME: day-old video PNG frames are removed in the background while the queue is empty.
    from src.app.frame_retention_service import schedule_frame_retention
    from src.gui.frame_cleanup_dialog import ask_with_dialog

    stop_frame_retention = schedule_frame_retention(root, app_controller, ask=ask_with_dialog(root))

    # AUDIT-02: the job database is checked once the window is up, then backed up while no job is running.
    from src.app.job_database_care import schedule_job_database_care
    from src.app.kept_output_copy import kept_records_path

    # USER-DATA-BACKUP: the user data is copied in the same pass.
    from src.app.user_data_backup import default_sources, off_pc_folder
    from src.video.motion_library.config import load_library_root

    stop_database_care = schedule_job_database_care(
        root,
        app_controller,
        warn=lambda title, text: messagebox.showwarning(title, text, parent=root),
        user_data=default_sources,
        off_pc=off_pc_folder,
        library_root=load_library_root,
        output_dir=lambda: app_controller.output_dir or "output",
        kept_records=kept_records_path,
    )

    # IDLE-GPU-100 IG-3: the idle-batch inbox runs only when its per-user setting is on (off by default).
    from src.app.runtime_stack import start_batch_inbox

    start_batch_inbox(app_controller)

    # NIGHTLY-REAL-RUN: six small real jobs on an empty queue, once a night and once per app version.
    from src.app.nightly_check.compose import start_nightly_check

    start_nightly_check(app_controller)

    # VIDEO-ADAPT-150I: the Mac pilot is off by default; off builds no connector and contacts nothing.
    from src.services.mac_pilot_desk import start_mac_pilot

    start_mac_pilot(app_controller)

    # QUEUE-API: a local, token-protected endpoint so sessions on this PC can check idle, pause, resume and reorder.
    from src.app.queue_control_api import start_queue_control

    stop_queue_control = start_queue_control(app_controller)

    # SMART-REVIEW-200: the worker's vision model looks at new pictures while its per-user switch is on (the default).
    from src.controller.app_controller_services.auto_look import start_auto_look

    start_auto_look(app_controller)

    # REFPACK-FACE-SCREEN: how alike a result's face is to its reference, made while no job runs; information only.
    from src.app.face_match.service import start_face_match

    face_match = start_face_match(app_controller)

    # ASSET-REGISTRY-STALE: new or moved model files get their hash while no job runs.
    from src.app.asset_catch_up import start_asset_catch_up

    start_asset_catch_up(app_controller)

    # CONTROL-USE-COUNT: which controls are used, by name only, kept on this PC.
    from src.gui.control_use_hook import start_control_use

    start_control_use(root)

    window.set_graceful_exit_handler(
        lambda reason=None: graceful_exit(
            app_controller,
            root,
            single_instance_lock,
            logging.getLogger(__name__),
            window=window,
            reason=reason,
        )
    )

    if auto_exit_seconds > 0:
        try:
            window.schedule_auto_exit(auto_exit_seconds)
        except Exception:
            pass

    # PR-PROCESS-001: Register emergency cleanup after WebUI bootstrap
    # Delayed by 1000ms to allow WebUI manager to initialize
    root.after(1000, lambda: _register_emergency_cleanup(window))

    root.after(500, lambda: _async_bootstrap_webui(root, app_state, window))
    # Managed Comfy launches from the queue after its workflow requirements are known.
    atexit.register(_emergency_comfy_cleanup)
    # A timed-out shutdown leaves the persistence writer available. Once all
    # non-daemon producers have exited, drain any acknowledged writes.
    from .services.persistence_worker import shutdown_persistence_worker

    atexit.register(shutdown_persistence_worker, timeout=None)

    # Observation-only GPU state record for the whole app session, stopped by the coordinator. Started off
    # this (Tk) thread: its first record inspects every process and froze the window at startup.
    scheduler.add("gpu-telemetry", start_gpu_session_telemetry_in_background)
    scheduler.start()

    try:
        root.mainloop()
    except BaseException as exc:
        logger = logging.getLogger(__name__)
        logger.exception("Fatal exception in main loop", exc_info=exc)
        graceful_exit(
            app_controller, root, single_instance_lock, logger, window=window, reason="fatal-error"
        )
    finally:
        graceful_exit(
            app_controller,
            root,
            single_instance_lock,
            logging.getLogger(__name__),
            window=window,
            reason="mainloop-exit",
        )
        if site_connection is not None:
            site_connection.shutdown()
        scheduler.stop()
        stop_frame_retention()
        stop_database_care()
        stop_queue_control()
        if face_match is not None:
            face_match.shutdown()
        if review_gateway is not None:
            review_gateway.shutdown()
        if live_update is not None:
            live_update.shutdown()


if __name__ == "__main__":
    main()
