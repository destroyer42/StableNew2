"""Manage owned WebUI processes, launch configuration, OS containment, and readiness epochs."""

from __future__ import annotations

import json
import logging
import os
import socket
import subprocess
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.api.forge_model_residency import forget_model_residency
from src.api.process_exit_cause import describe_exit_cause
from src.api.webui_runtime_identity import (
    FORGE_WEBUI_IDENTITY,
    explicit_webui_base_url,
    load_backend_settings,
    resolve_configured_webui_runtime_identity,
    resolve_effective_webui_base_url,
)
from src.utils import LogContext, get_logger, log_with_ctx
from src.utils.atomic_io import atomic_write_json
from src.utils.logging_helpers_v2 import build_run_session_id, format_launch_message
from src.utils.managed_process import (
    ContainmentError,
    RotatingTextLog,
    launch_contained,
    prune_logs,
)
from src.utils.process_container_v2 import (
    NullProcessContainer,
    ProcessContainer,
    ProcessContainerConfig,
    build_process_container,
)


class WebUIStartupError(RuntimeError):
    """Raised when WebUI fails to start.

    IMPORTANT: WebUI start/ensure_running/restart methods now check if the StableNew GUI
    is actually running before starting WebUI. This prevents orphaned processes from
    crashed/improperly-shutdown sessions from auto-restarting WebUI indefinitely.

    The check uses SingleInstanceLock.is_gui_running() to verify the GUI's TCP lock is held.
    If the GUI is not running, WebUI start/restart operations are blocked with a warning.
    """


class WebUIContainmentError(WebUIStartupError):
    """A managed WebUI launch was refused or unwound because OS containment could not be established.

    On Windows a StableNew-launched WebUI is created suspended, placed in an anonymous kill-on-close job object and only
    then resumed; if any step fails the new child is killed and this is raised. It is a different kind of failure from
    a slow or crashing start: retrying cannot succeed until the underlying OS condition changes, so callers must not
    loop on it.
    """


logger = get_logger(__name__)


_WEBUI_CACHE_FILE = Path(__file__).parent.parent.parent / "data" / "webui_cache.json"


def _load_webui_cache() -> dict[str, Any]:
    """Load cached WebUI configuration."""
    try:
        if _WEBUI_CACHE_FILE.exists():
            with _WEBUI_CACHE_FILE.open("r") as f:
                return json.load(f)
    except Exception:
        pass
    return {}


def _save_webui_cache(cache: dict[str, Any]) -> None:
    """Save WebUI configuration to cache."""
    try:
        _WEBUI_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(_WEBUI_CACHE_FILE, cache, indent=2)
    except Exception:
        pass


@dataclass
class WebUIProcessConfig:
    command: list[str]
    working_dir: str | None = None
    env_overrides: Mapping[str, str] | None = None
    launch_profile: str = "standard"
    startup_timeout_seconds: float = 60.0
    poll_interval_seconds: float = 0.5
    auto_restart_on_crash: bool = False
    autostart_enabled: bool = False
    base_url: str | None = None
    #: WebUI-family identity this launch config starts (``a1111_webui`` or ``forge_webui``).
    #: A1111 and Forge share this single manager/slot; there is no second managed owner.
    runtime_identity: str = "a1111_webui"
    #: Concrete launch commands, per logical launch profile, that THIS manager supports. The manager's
    #: own ``command`` stays authoritative: a profile change replaces it only with a command listed here.
    #: ``None`` (the default) means the manager supports only its current profile, so a qualified
    #: isolated A1111, a managed Forge or any explicitly configured runtime can never be switched to a
    #: process-global command by a workload recommendation.
    launch_profile_commands: Mapping[str, Sequence[str]] | None = None

    def build_env(self) -> dict[str, str]:
        env = dict(os.environ)
        env.update(self.env_overrides or {})
        return env


@dataclass(frozen=True)
class WebUIReadyEvent:
    """One proven readiness epoch of the managed WebUI-family runtime (startup or owned restart)."""

    epoch: int
    source: str
    pid: int | None
    runtime_identity: str
    endpoint: str


# Per-launch output logs live under the repository (not the working directory), are size-rotated while a launch
# runs, and only the newest few launches are kept (audit E6: one unbounded file per launch, written relative to cwd).
_WEBUI_LOG_DIR = Path(__file__).resolve().parents[2] / "logs" / "webui"
WEBUI_LOG_MAX_BYTES = 20 * 1024 * 1024
WEBUI_LOG_BACKUPS = 1
WEBUI_LOG_LAUNCHES_KEPT = 8
#: Bounds for the diagnostics reported when the process exits before it becomes ready.
STARTUP_DIAGNOSTIC_TAIL_LINES = 40
STARTUP_DIAGNOSTIC_TAIL_CHARS = 4000
#: One bounded readiness slice while an owned process boots; liveness is re-checked between slices.
STARTUP_PROBE_SLICE_SECONDS = 5.0
#: Total time to let the output readers drain once the process is dead. A descendant that escaped containment can keep
#: a pipe open indefinitely; the reader is then abandoned (never closed under), so shutdown stays bounded.
READER_DRAIN_SECONDS = 2.0


def _best_effort(description: str, action: Callable[[], Any], *, warn: bool = False) -> None:
    """Run one step of a cleanup that must run every step whatever any one of them raises (logged, never propagated)."""
    try:
        action()
    except Exception as exc:  # noqa: BLE001 - an unwind must reach its remaining steps and its state reset
        log = logger.warning if warn else logger.debug
        log("WebUI launch unwind: %s failed: %s", description, exc)


class WebUIProcessManager:
    """Owns the lifecycle of the external WebUI process."""

    def __init__(self, config: WebUIProcessConfig) -> None:
        self._config = config
        self._ready_epoch = 0
        self._last_ready_event: WebUIReadyEvent | None = None
        self._ready_listeners: list[Callable[[WebUIReadyEvent], None]] = []
        self._ready_lock = threading.Lock()
        # Serializes launches: bootstrap, Launch and Retry can race, but only one process is ever started.
        self._start_lock = threading.RLock()
        # False from launch until a readiness proof for that launch; bounds the no-restart startup window.
        self._proven_ready_since_launch = False
        self._process: subprocess.Popen | None = None
        self._owns_process = False
        self._launch_session_command: tuple[str, ...] | None = None
        self._last_exit_code: int | None = None
        # N11: why the last owned process ended on its own (None after a deliberate stop or while it runs), and the
        # structured record of that exit; reported once per process.
        self._last_exit_cause: str | None = None
        self._unexpected_exit: dict[str, Any] | None = None
        self._exit_reported_pid: int | None = None
        # True while stop_webui is ending the process, so its exit is a stop and not a crash.
        self._stopping = False
        # Counts stop_webui calls that terminated a live owned process, so a startup wait can tell a deliberate
        # release (e.g. a runtime transition ahead of a ComfyUI job) from a crash or a slow boot.
        self._deliberate_stop_count = 0
        # BACKEND-STATUS-TRUE (display facts only; nothing here decides when WebUI starts or stops): the reason the
        # next deliberate stop was announced with (``note_planned_stop``), why the last owned process ended
        # deliberately, and a one-line note when it ended on its own. Cleared by the next launch.
        self._planned_stop_reason: str | None = None
        self._last_stop_reason: str | None = None
        self._last_crash_note: str | None = None
        self._start_time: float | None = None
        self._health_cache: bool | None = None
        self._pid: int | None = None
        self._stdout_tail: deque[str] = deque(maxlen=200)
        self._stderr_tail: deque[str] = deque(maxlen=200)
        self._stdout_log_path: Path | None = None
        self._stderr_log_path: Path | None = None
        self._stdout_log_file = None
        self._stderr_log_file = None
        self._stdout_thread: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None
        self._stopped: bool = False
        self._orphan_monitor_thread: threading.Thread | None = None
        self._orphan_monitor_stop = threading.Event()
        # One container per launch, created in ``_start_locked`` and released with the launch (never reused).
        self._process_container: ProcessContainer | None = None
        self._abandoned_streams: list[Any] = []
        # The child whose adoption completed (set last in ``_adopt_launch``); see ``_launch_survived``.
        self._adopted_process: subprocess.Popen[Any] | None = None
        self._last_startup_failure: str | None = None
        self._claim_global_registration()

    def _claim_global_registration(self) -> None:
        """Become the active manager unless another manager already owns a live process.

        An unrelated or unowned manager must never displace the registration of the manager that owns the
        running WebUI process; that would split lifecycle observation across two managers.
        """

        global _GLOBAL_WEBUI_PROCESS_MANAGER
        current = _GLOBAL_WEBUI_PROCESS_MANAGER
        if current is None or current is self or not _manager_owns_live_process(current):
            _GLOBAL_WEBUI_PROCESS_MANAGER = self

    @property
    def ready_epoch(self) -> int:
        """How many times this manager has proven the runtime ready (0 until the first proof)."""
        return self._ready_epoch

    def add_ready_listener(self, listener: Callable[[WebUIReadyEvent], None]) -> None:
        """Observe readiness epochs. A listener added after a proof receives the current epoch once."""

        with self._ready_lock:
            if listener in self._ready_listeners:
                return
            self._ready_listeners.append(listener)
            catch_up = self._last_ready_event
        if catch_up is not None:
            self._deliver_ready(listener, catch_up)

    def remove_ready_listener(self, listener: Callable[[WebUIReadyEvent], None]) -> None:
        with self._ready_lock:
            if listener in self._ready_listeners:
                self._ready_listeners.remove(listener)

    def mark_ready(self, *, source: str) -> WebUIReadyEvent:
        """Record one proven-ready epoch: drop stale readiness backoff for the endpoint, then notify listeners.

        Only callers that have actually proven readiness (startup probe, TRUE-READY after an owned restart)
        may call this. It never touches process ownership, and a later real failure is recorded normally.
        """

        endpoint = self._configured_base_url()
        try:
            from src.api.healthcheck import clear_readiness_failure_state

            clear_readiness_failure_state(endpoint)
        except Exception:
            logger.debug("Failed to clear stale readiness failure state", exc_info=True)
        with self._ready_lock:
            self._ready_epoch += 1
            self._proven_ready_since_launch = True
            event = WebUIReadyEvent(
                epoch=self._ready_epoch,
                source=source,
                pid=self._pid,
                runtime_identity=self.runtime_identity,
                endpoint=endpoint,
            )
            self._last_ready_event = event
            listeners = list(self._ready_listeners)
        for listener in listeners:
            self._deliver_ready(listener, event)
        return event

    @staticmethod
    def _deliver_ready(listener: Callable[[WebUIReadyEvent], None], event: WebUIReadyEvent) -> None:
        try:
            listener(event)
        except Exception:
            logger.debug("WebUI ready listener failed", exc_info=True)

    def exit_diagnostics(self) -> dict[str, Any] | None:
        """Truthful facts about a process that exited (``None`` while it is alive or was never started)."""

        process = self._process
        if process is None:
            return None
        try:
            exit_code = process.poll()
        except Exception:
            return None
        if exit_code is None:
            return None
        tails = self.get_recent_output_tail(max_lines=STARTUP_DIAGNOSTIC_TAIL_LINES)
        return {
            "pid": getattr(process, "pid", None),
            "exit_code": exit_code,
            "exit_cause": describe_exit_cause(
                exit_code,
                stderr_tail=str(tails.get("stderr_tail") or ""),
                stdout_tail=str(tails.get("stdout_tail") or ""),
            ),
            "runtime_identity": self.runtime_identity,
            "launch_profile": self.get_launch_profile(),
            "endpoint": self._configured_base_url(),
            "stdout_tail": str(tails.get("stdout_tail") or "")[-STARTUP_DIAGNOSTIC_TAIL_CHARS:],
            "stderr_tail": str(tails.get("stderr_tail") or "")[-STARTUP_DIAGNOSTIC_TAIL_CHARS:],
        }

    def observe_unexpected_exit(self) -> dict[str, Any] | None:
        """Record, once, why the owned process ended on its own; ``None`` while it runs or when StableNew stopped it.

        The record goes to the log at ERROR as a structured ``webui_process_exited`` event, and stays readable through
        ``get_status()["last_exit_cause"]`` and ``unexpected_exit_since`` until the next launch.
        """

        process = self._process
        if process is None or self._stopping or not self._owns_process:
            return None
        try:
            exit_code = process.poll()
        except OSError:
            return None
        if exit_code is None:
            return None
        pid = getattr(process, "pid", None)
        if self._exit_reported_pid == pid and self._unexpected_exit is not None:
            return self._unexpected_exit
        tails = self.get_recent_output_tail(max_lines=STARTUP_DIAGNOSTIC_TAIL_LINES)
        cause = describe_exit_cause(
            exit_code,
            stderr_tail=str(tails.get("stderr_tail") or ""),
            stdout_tail=str(tails.get("stdout_tail") or ""),
        )
        record = {
            "pid": pid,
            "exit_code": exit_code,
            "exit_cause": cause,
            "runtime_identity": self.runtime_identity,
            "launch_profile": self.get_launch_profile(),
            "observed_at_monotonic": time.monotonic(),
            "stderr_log_path": str(self._stderr_log_path) if self._stderr_log_path else "",
        }
        self._exit_reported_pid = pid
        self._unexpected_exit = record
        self._last_exit_cause = cause
        log_with_ctx(
            logger,
            logging.ERROR,
            f"Managed WebUI process exited unexpectedly (pid {pid}): {cause}",
            ctx=LogContext(subsystem="webui_process"),
            extra_fields={"event": "webui_process_exited", **record},
        )
        return record

    def unexpected_exit_since(self, started_monotonic: float) -> dict[str, Any] | None:
        """The unexpected exit observed at or after ``started_monotonic`` (a job's start), if any."""

        self.observe_unexpected_exit()
        record = self._unexpected_exit
        if record is None or float(record.get("observed_at_monotonic", 0.0)) < started_monotonic:
            return None
        return record

    def _build_launch_container(self, *, required: bool) -> ProcessContainer:
        """A fresh, anonymous container for exactly one launch.

        Where containment is required a construction failure is a containment failure (the child is never started);
        elsewhere it degrades to an explicit no-op container, as before."""
        job_id = f"webui_process_manager-{uuid.uuid4().hex}"
        config = ProcessContainerConfig(enabled=True)
        try:
            return build_process_container(job_id, config)
        except Exception as exc:
            if required:
                raise WebUIContainmentError(
                    f"WebUI containment failed: the process container could not be created ({exc}). "
                    "StableNew will not run uncontained WebUI; no process was started."
                ) from exc
            logger.warning("Failed to initialize WebUI process container: %s", exc)
            return NullProcessContainer(job_id, config, f"construction_failed: {exc}")

    def _teardown_process_container(self, *, terminate_owned: bool) -> None:
        container = self._process_container
        if container is None:
            return
        self._process_container = None
        if terminate_owned:
            try:
                container.kill_all()
            except Exception:
                logger.warning("WebUI process container kill_all failed", exc_info=True)
        try:
            container.teardown()
        except Exception:
            logger.warning("WebUI process container teardown failed", exc_info=True)

    @property
    def process(self) -> subprocess.Popen | None:
        return self._process

    @property
    def deliberate_stop_count(self) -> int:
        """How many times ``stop_webui`` has terminated a live owned process (monotonic)."""
        return self._deliberate_stop_count

    def note_planned_stop(self, reason: str | None) -> None:
        """Record why StableNew is about to stop the owned process (e.g. ``comfy``): display evidence only."""
        self._planned_stop_reason = str(reason) if reason else None

    @property
    def last_stop_reason(self) -> str | None:
        """Why StableNew last stopped the owned process on purpose (``stablenew`` when no reason was given)."""
        if self._last_stop_reason is None and self._stopping:
            return (
                self._planned_stop_reason or "stablenew"
            )  # the stop is under way: still a stop, not a crash
        return self._last_stop_reason

    @property
    def last_crash_note(self) -> str | None:
        """A one-line note when the owned process last ended on its own (cleared by the next launch)."""
        return self._last_crash_note

    @property
    def runtime_identity(self) -> str:
        """WebUI-family identity this manager's configuration launches (never inferred)."""
        return str(getattr(self._config, "runtime_identity", "") or "a1111_webui")

    @property
    def owns_process(self) -> bool:
        """Whether this manager owns the process created by its current launch session."""
        return bool(
            self._owns_process
            and self._process is not None
            and self._pid is not None
            and getattr(self._process, "pid", None) == self._pid
        )

    @property
    def endpoint(self) -> str:
        """The base URL this manager is configured to serve (read-only; never inferred from health or ports)."""
        return self._configured_base_url()

    @property
    def launch_session_command(self) -> list[str] | None:
        """The exact command of the live process this manager launched, or ``None`` without ownership.

        Recorded when the process is created, so a later configuration or launch-profile change never
        rewrites what the current session actually runs.
        """
        if not self.owns_process or self._launch_session_command is None:
            return None
        return list(self._launch_session_command)

    def _configured_endpoint_is_occupied(self) -> bool:
        """Return whether the explicitly configured endpoint already accepts connections."""
        if not self._config.base_url:
            return False
        try:
            from urllib.parse import urlparse

            parsed = urlparse(self._config.base_url)
            host = parsed.hostname
            port = parsed.port
            if not host or port is None:
                return False
            with socket.create_connection((host, port), timeout=0.2):
                return True
        except OSError:
            return False

    def get_launch_profile(self) -> str:
        return str(self._config.launch_profile or "standard")

    @staticmethod
    def _normalize_launch_profile(profile: str | None) -> str:
        return str(profile or "standard").strip() or "standard"

    def supported_launch_profiles(self) -> tuple[str, ...]:
        """Logical launch profiles this manager can apply (its current one plus any it declares)."""
        declared = tuple(self._config.launch_profile_commands or ())
        current = self.get_launch_profile()
        return declared if current in declared else (current, *declared)

    def supports_launch_profile(self, profile: str | None) -> bool:
        """Whether ``profile`` is the current profile or one this manager explicitly declares."""
        return self._normalize_launch_profile(profile) in self.supported_launch_profiles()

    def set_launch_profile(self, profile: str) -> bool:
        """Apply a logical launch profile; return whether it was applied.

        Only a profile this manager declares (``WebUIProcessConfig.launch_profile_commands``) replaces the
        concrete command. Anything else is refused WITHOUT touching the command, working directory,
        environment or runtime identity, and never falls back to a process-global command.
        """
        from src.config import app_config

        normalized = self._normalize_launch_profile(profile)
        commands = self._config.launch_profile_commands or {}
        if normalized not in commands:
            if normalized == self.get_launch_profile():
                return True  # already the current profile; nothing to change
            log_with_ctx(
                logger,
                logging.WARNING,
                "WebUI launch profile not supported by this manager; runtime command left unchanged",
                ctx=LogContext(subsystem="api"),
                extra_fields={
                    "event": "webui_launch_profile_unsupported",
                    "requested_profile": normalized,
                    "current_profile": self.get_launch_profile(),
                    "runtime_identity": self.runtime_identity,
                    "supported_profiles": list(self.supported_launch_profiles()),
                },
            )
            return False
        self._config.launch_profile = normalized
        self._config.command = list(commands[normalized])
        app_config.set_webui_launch_profile(normalized)
        return True

    def ensure_running(self) -> bool:
        """Ensure one healthy owned process (serialized with ``start``: concurrent callers converge on one outcome)."""

        with self._start_lock:
            return self._ensure_running_locked()

    def _ensure_running_locked(self) -> bool:
        # Note: The orphan monitor thread now handles preventing orphaned processes.
        # We don't need to check SingleInstanceLock here during normal startup,
        # as it would block legitimate WebUI launches during app initialization.

        ctx = LogContext(subsystem="api")
        logger.debug("WebUI ensure_running check requested")
        if self.is_running():
            logger.debug("WebUI process already running; verifying health")
            try:
                healthy = self.check_health()
                if healthy:
                    log_with_ctx(logger, logging.DEBUG, "WebUI already healthy", ctx=ctx)
                    return True
                if self._within_startup_window():
                    # A process still inside its normal startup window is not unhealthy yet: wait for it (bounded)
                    # instead of killing and relaunching it.
                    logger.info(
                        "Owned WebUI is still inside its startup window; waiting instead of restarting"
                    )
                    try:
                        wait_for_managed_startup(
                            self,
                            self._configured_base_url(),
                            timeout_s=self._startup_window_remaining(),
                        )
                        return True
                    except Exception:
                        logger.warning("Owned WebUI did not become ready within its startup window")
                logger.warning("Existing WebUI process unhealthy; restarting")
            except Exception:
                logger.warning("Health check failed while WebUI claimed running")
            self.stop()

        try:
            self.start()
        except Exception as exc:
            log_with_ctx(
                logger,
                logging.ERROR,
                "Failed to start WebUI process",
                ctx=ctx,
                extra_fields={"error": str(exc), "containment": isinstance(exc, WebUIContainmentError)},
            )
            return False

        try:
            healthy = self.check_health()
        except Exception:
            healthy = False
        log_with_ctx(
            logger,
            logging.INFO if healthy else logging.ERROR,
            "WebUI health check",
            ctx=ctx,
            extra_fields={"healthy": healthy},
        )
        return healthy

    def check_health(self) -> bool:
        if self._config.base_url:
            url = self._config.base_url
        else:
            url = os.environ.get("STABLENEW_WEBUI_BASE_URL", "http://127.0.0.1:7860")
        from src.api.healthcheck import wait_for_webui_ready

        try:
            return wait_for_webui_ready(url, timeout=15.0, poll_interval=3.0)
        except Exception as exc:
            # The configured endpoint is authoritative for every runtime. Scanning other ports and rebinding to
            # whatever answers would adopt an external process, which StableNew never does.
            log_with_ctx(
                logger,
                logging.WARNING,
                "WebUI health check failed at its configured endpoint; alternate ports are never probed or adopted",
                ctx=LogContext(subsystem="api"),
                extra_fields={
                    "event": "webui_port_discovery_refused",
                    "configured_endpoint": url,
                    "runtime_identity": self.runtime_identity,
                    "owned_pid": self._pid if self.owns_process else None,
                    "error": str(exc),
                },
            )
            return False

    @property
    def autostart_enabled(self) -> bool:
        """Whether this manager's configuration permits StableNew to launch the runtime (read-only)."""

        return bool(getattr(self._config, "autostart_enabled", False))

    @property
    def startup_timeout_seconds(self) -> float:
        """The bounded window a legitimate startup may take before it is treated as failed."""

        value = getattr(self._config, "startup_timeout_seconds", None)
        return float(value) if isinstance(value, (int, float)) and value > 0 else 60.0

    def _startup_window_remaining(self) -> float:
        started = self._start_time
        if started is None:
            return 0.0
        return max(self.startup_timeout_seconds - (time.time() - started), 0.0)

    def is_starting_up(self) -> bool:
        """Whether the owned process is still booting inside its bounded window (read-only: no network)."""

        return self._within_startup_window()

    def _within_startup_window(self) -> bool:
        """An owned, live process that has not yet proven readiness and is inside its startup window."""

        try:
            return bool(
                self.owns_process
                and self.is_running()
                and not self._proven_ready_since_launch
                and self._startup_window_remaining() > 0.0
            )
        except Exception:
            return False

    def start(self) -> subprocess.Popen:
        """Start the WebUI process if not already running (concurrent callers get the one process)."""

        with self._start_lock:
            return self._start_locked()

    def _start_locked(self) -> subprocess.Popen:

        # CRITICAL: Don't start WebUI if StableNew GUI is not running
        # This prevents orphaned processes from crashed sessions from spawning WebUI
        from src.utils.single_instance import SingleInstanceLock

        if not SingleInstanceLock.is_gui_running():
            error_msg = (
                "WebUI start requested but StableNew GUI is not running. "
                "Refusing to start WebUI to prevent orphaned process. "
                "This may indicate an orphaned queue runner or background process from a crashed session."
            )
            logger.error(error_msg)
            raise RuntimeError(error_msg)

        if self._process and self.is_running():
            if self.owns_process:
                return self._process
            raise WebUIStartupError(
                "A running WebUI process is present without launch-session ownership; "
                "refusing to adopt or replace it"
            )

        active = _GLOBAL_WEBUI_PROCESS_MANAGER
        if active is not None and active is not self and _manager_owns_live_process(active):
            raise WebUIStartupError(
                f"Another WebUI process manager already owns a live managed WebUI process "
                f"(pid={active.pid}); refusing to launch a duplicate"
            )

        import logging

        ctx = LogContext(subsystem="api")
        log_with_ctx(
            logger,
            logging.DEBUG,
            "Starting WebUI process",
            ctx=ctx,
            extra_fields={
                "command": self._config.command,
                "working_dir": self._config.working_dir,
                "launch_profile": self._config.launch_profile,
                "event": "webui_process_start",
            },
        )
        run_session_id = build_run_session_id()

        try:
            if self._configured_endpoint_is_occupied():
                raise WebUIStartupError(
                    "Configured WebUI endpoint is already occupied. StableNew will not kill or "
                    "adopt that external process; use the existing external connection or stop it "
                    "explicitly before managed startup."
                )

            # Prevention-first launch policy:
            # - Never use shell=True (detaches child trees and complicates ownership).
            # - For .bat/.cmd on Windows, invoke through cmd.exe explicitly so we can keep
            #   shell=False and retain deterministic process/container ownership.
            launch_command = list(self._config.command)
            if (
                os.name == "nt"
                and launch_command
                and launch_command[0].lower().endswith((".bat", ".cmd"))
            ):
                launch_command = ["cmd.exe", "/d", "/s", "/c", *launch_command]

            launch_in_new_console = False
            if os.name == "nt":
                launch_in_new_console = os.environ.get(
                    "STABLENEW_WEBUI_NEW_CONSOLE", ""
                ).strip().lower() in {"1", "true", "yes", "on"}

            # On Windows, use CREATE_NEW_PROCESS_GROUP only (no BREAKAWAY):
            # keeping the process in our job/container avoids detached orphan trees.
            creationflags = 0
            if os.name == "nt":
                # CREATE_NEW_PROCESS_GROUP = 0x00000200
                creationflags = 0x00000200
                if launch_in_new_console:
                    # CREATE_NEW_CONSOLE = 0x00000010
                    creationflags |= 0x00000010

            # Optional debug mode: launch WebUI in its own console window so users can
            # observe native startup/runtime logs directly.
            popen_stdout = subprocess.PIPE
            popen_stderr = subprocess.PIPE
            if launch_in_new_console:
                popen_stdout = None
                popen_stderr = None

            # A previous launch that ended on its own must not leave its container, streams or PID behind.
            self._reap_previous_launch()

            # Windows: containment is mandatory and fail-closed. The child is created suspended, placed in this
            # launch's own anonymous kill-on-close job object and only then resumed, so it can neither run nor create a
            # descendant outside the job. Elsewhere containment stays best-effort.
            required = os.name == "nt"
            container = self._build_launch_container(required=required)
            self._adopted_process = None
            try:
                spawned = launch_contained(
                    launch_command,
                    label="WebUI",
                    required=required,
                    container=container,
                    creationflags=creationflags,
                    require_suspended=True,
                    # launch_contained owns the child and its container until adoption completes: a failure or an
                    # interrupt anywhere up to and including adoption kills and releases them there, exactly once.
                    adopt=lambda process, owned: self._adopt_launch(process, owned, run_session_id, ctx),
                    cwd=self._config.working_dir or None,
                    env=self._config.build_env(),
                    stdout=popen_stdout,
                    stderr=popen_stderr,
                    shell=False,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                )
            except BaseException as exc:
                if self._launch_survived():
                    # Adoption completed and the child is alive: the exception came after the hand-over (an interrupt
                    # between ``launch_contained`` returning and this frame storing the result). The manager owns a live,
                    # contained child; resetting would orphan it. Nothing failed, so nothing is torn down.
                    raise
                # Otherwise launch_contained already killed the child and released the container; reset only what this
                # manager published or started.
                self._reset_failed_launch()
                if isinstance(exc, ContainmentError):
                    raise WebUIContainmentError(
                        f"WebUI containment failed: {exc}. StableNew will not run uncontained WebUI; the new "
                        "process was stopped and nothing was left running. Retrying cannot succeed until the "
                        "underlying Windows job-object condition changes."
                    ) from exc
                raise
        except WebUIContainmentError as exc:
            self._last_startup_failure = str(exc)
            logger.error("%s", exc)  # visible even to callers that swallow the exception
            raise
        except Exception as exc:  # noqa: BLE001 - surface structured error
            self._last_startup_failure = str(exc)
            raise WebUIStartupError(f"Failed to start WebUI: {exc}") from exc

        self._last_startup_failure = None
        return spawned.process

    def _adopt_launch(
        self,
        process: subprocess.Popen[Any],
        container: ProcessContainer,
        run_session_id: str,
        ctx: LogContext,
    ) -> None:
        """Publish a contained, running child as this manager's session (called by ``launch_contained``).

        Runs only once the OS has confirmed containment and the child is running, and still inside
        ``launch_contained``'s cleanup ownership: if this raises, or is interrupted at any point, the child is killed
        and the container released there, and ``_reset_failed_launch`` resets the state set here. This method therefore
        never kills the child or tears the container down itself.
        """
        self._process_container = container
        self._process = process
        self._pid = process.pid
        self._owns_process = True
        self._launch_session_command = tuple(self._config.command)
        self._claim_global_registration()
        self._start_time = time.time()
        self._proven_ready_since_launch = False
        self._last_stop_reason = None
        self._last_crash_note = None
        self._planned_stop_reason = None
        forget_model_residency()  # a fresh process: what it has loaded is unknown until a job or option read says
        launch_msg = format_launch_message(
            run_session_id=run_session_id,
            pid=self._pid,
            command=self._config.command,
            cwd=self._config.working_dir,
        )
        logger.debug(launch_msg)
        log_with_ctx(
            logger,
            logging.INFO,
            "WebUI launch profile resolved",
            ctx=ctx,
            extra_fields={
                "event": "webui_launch_profile_resolved",
                "launch_profile": self._config.launch_profile,
                "pid": self._pid,
            },
        )
        # Fresh tails per launch: a reader abandoned by an earlier launch keeps its own (old) deques.
        self._stdout_tail = deque(maxlen=200)
        self._stderr_tail = deque(maxlen=200)
        self._start_output_capture(run_session_id)

        # Start orphan monitor thread to kill WebUI if StableNew GUI exits
        self._start_orphan_monitor()
        self._adopted_process = process  # last: the launch is now fully this manager's

    def _launch_survived(self) -> bool:
        """Whether the child of this launch was fully adopted and is still alive (so a late exception must not reset it).

        Adoption sets the marker as its last statement. If ``launch_contained`` killed the child because adoption was
        interrupted afterwards, the child is dead and this is False, so the state is reset."""
        process = self._process
        try:
            return (
                process is not None
                and self._adopted_process is process
                and self._owns_process
                and process.poll() is None
            )
        except Exception:  # noqa: BLE001 - an unreadable child is treated as not surviving
            return False

    def _reset_failed_launch(self) -> None:
        """Reset the manager state of a launch that failed (bounded; the state reset itself is in a ``finally``).

        The child and its container were already killed and released by ``launch_contained``, so nothing here terminates
        a process or tears a container down: that would be a second termination. The readers get EOF from the dead
        child, are drained within their bound and are abandoned if a descendant still holds a pipe."""
        process = self._process
        try:
            _best_effort("stop orphan monitor", self._stop_orphan_monitor)
            _best_effort("stop output capture", self._stop_output_capture)
            for stream in (getattr(process, "stdout", None), getattr(process, "stderr", None)):
                if stream is not None and not any(stream is item for item in self._abandoned_streams):
                    _best_effort("close output stream", stream.close)
        finally:
            self._abandoned_streams = []
            self._adopted_process = None
            self._process = None
            self._pid = None
            self._owns_process = False
            self._launch_session_command = None
            self._process_container = None
            self._start_time = None
            self._proven_ready_since_launch = False

    def _reap_previous_launch(self) -> None:
        """Release what an earlier launch left behind (it ended on its own): its container, readers and PID.

        Anything still alive inside that launch's job object is this manager's own descendant and is terminated with
        it; a later launch can never inherit, capture or be killed through the old container."""
        process = self._process
        if process is not None and process.poll() is not None:
            self.observe_unexpected_exit()
        self._teardown_process_container(terminate_owned=True)
        if process is not None and process.poll() is not None:
            self._stop_output_capture()
            self._finalize_process(process)

    def _start_output_capture(self, run_session_id: str) -> None:
        process = self._process
        if process is None:
            return
        if process.stdout is None or process.stderr is None:
            logger.warning("WebUI stdout/stderr capture unavailable (no pipes attached)")
            return

        log_dir = _WEBUI_LOG_DIR
        log_dir.mkdir(parents=True, exist_ok=True)
        # Leave room for the launch about to start; rotated siblings (".log.1") are pruned on their own pattern.
        for pattern in ("webui_stdout_*.log", "webui_stderr_*.log"):
            prune_logs(log_dir, pattern, keep=WEBUI_LOG_LAUNCHES_KEPT - 1)
            prune_logs(
                log_dir, pattern + ".*", keep=(WEBUI_LOG_LAUNCHES_KEPT - 1) * WEBUI_LOG_BACKUPS
            )
        self._stdout_log_path = log_dir / f"webui_stdout_{run_session_id}.log"
        self._stderr_log_path = log_dir / f"webui_stderr_{run_session_id}.log"
        self._stdout_log_file = RotatingTextLog(
            self._stdout_log_path, max_bytes=WEBUI_LOG_MAX_BYTES, backups=WEBUI_LOG_BACKUPS
        )
        self._stderr_log_file = RotatingTextLog(
            self._stderr_log_path, max_bytes=WEBUI_LOG_MAX_BYTES, backups=WEBUI_LOG_BACKUPS
        )

        def _read_stream(stream, sink, tail, label: str) -> None:
            try:
                for line in iter(stream.readline, ""):
                    if not line:
                        break
                    tail.append(line.rstrip("\n"))
                    try:
                        sink.write(line)
                        sink.flush()
                    except Exception:
                        pass
            except Exception as exc:  # pragma: no cover - best effort
                logger.debug("WebUI %s reader stopped: %s", label, exc)
            finally:
                try:
                    stream.close()
                except Exception:
                    pass

        # PR-THREAD-001: Use ThreadRegistry for stream readers
        from src.utils.thread_registry import get_thread_registry

        registry = get_thread_registry()

        self._stdout_thread = registry.spawn(
            target=_read_stream,
            args=(process.stdout, self._stdout_log_file, self._stdout_tail, "stdout"),
            name="WebUI-stdout-reader",
            daemon=True,
            purpose="Read WebUI process stdout stream",
            suppress_daemon_warning=True,
        )
        self._stderr_thread = registry.spawn(
            target=_read_stream,
            args=(process.stderr, self._stderr_log_file, self._stderr_tail, "stderr"),
            name="WebUI-stderr-reader",
            daemon=True,
            purpose="Read WebUI process stderr stream",
            suppress_daemon_warning=True,
        )
        # Threads already started by ThreadRegistry.spawn()
        logger.debug(
            "WebUI stdout/stderr captured to %s and %s",
            str(self._stdout_log_path),
            str(self._stderr_log_path),
        )

    def _stop_output_capture(self) -> None:
        from src.utils.thread_registry import get_thread_registry

        registry = get_thread_registry()
        # The process is dead (or being unwound), so a reader normally sees EOF at once. Wait for it within one shared
        # bound; a reader still blocked after that is held open by a descendant that escaped containment. It is
        # abandoned, and its stream is never closed under it: close() takes the buffer lock the blocked read holds, so
        # it would block here for as long as the descendant lives.
        deadline = time.monotonic() + READER_DRAIN_SECONDS
        readers = (
            ("_stdout_thread", getattr(self._process, "stdout", None)),
            ("_stderr_thread", getattr(self._process, "stderr", None)),
        )
        for attr_name, stream in readers:
            thread = getattr(self, attr_name, None)
            if thread is not None and thread.is_alive():
                thread.join(timeout=max(0.0, deadline - time.monotonic()))
            if thread is not None and thread.is_alive():
                logger.warning(
                    "WebUI %s reader is still blocked after the process ended (a descendant holds the pipe); "
                    "abandoning it",
                    attr_name.strip("_"),
                )
                if stream is not None:
                    self._abandoned_streams.append(stream)
            elif stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
            if thread is not None:
                registry.unregister(thread)
            setattr(self, attr_name, None)
        for handle in (self._stdout_log_file, self._stderr_log_file):
            try:
                if handle is not None:
                    handle.flush()
                    handle.close()
            except Exception:
                pass
        self._stdout_log_file = None
        self._stderr_log_file = None

    def stop(self) -> None:
        """Attempt to terminate the process if running (idempotent)."""
        if self._stopped:
            return
        self._stopped = True
        # Stop orphan monitor first
        self._stop_orphan_monitor()
        try:
            self.stop_webui()
        except Exception:
            logger.exception("Error calling stop_webui during stop()")
        finally:
            # Clear the global reference only if it is this manager's own registration
            self._teardown_process_container(terminate_owned=False)
            clear_global_webui_process_manager(self)

    def is_running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def shutdown(self, grace_seconds: float = 10.0) -> bool:
        return self.stop_webui(grace_seconds)

    def stop_webui(self, grace_seconds: float = 10.0) -> bool:
        """Attempt to stop (gracefully then forcefully) the WebUI process."""

        logger.info("=" * 72)
        logger.info("STOP_WEBUI CALLED (grace_seconds=%.1f)", grace_seconds)
        logger.info("=" * 72)

        process = self._process
        if not self.owns_process:
            logger.info("stop_webui called without an owned WebUI process; no OS action taken")
            return True
        # PR-CORE1-D15: Ensure .terminated attribute exists for test doubles
        if not hasattr(process, "terminated"):
            process.terminated = False
        if process.poll() is not None:
            logger.info("stop_webui called but process already exited")
            self.observe_unexpected_exit()
            self._teardown_process_container(terminate_owned=True)
            self._stop_output_capture()
            self._finalize_process(process)
            # Already exited; terminated remains False
            return True
        pid = getattr(process, "pid", None)
        logger.info("Initiating WebUI shutdown (pid=%s, grace=%.1fs)", pid, grace_seconds)

        owned_descendants = self._owned_descendants(pid)
        self._deliberate_stop_count += 1
        self._stopping = True
        try:
            return self._stop_live_process(process, pid, owned_descendants, grace_seconds)
        finally:
            self._stopping = False

    def _stop_live_process(
        self, process: subprocess.Popen, pid: int | None, owned_descendants: list[Any], grace_seconds: float
    ) -> bool:
        """The deliberate part of stop_webui: terminate, wait, kill, release; its exit is logged as a stop."""
        # Try graceful termination first
        try:
            process.terminate()
            process.terminated = True
            logger.info("Sent terminate signal to PID %s", pid)
        except Exception as exc:
            logger.warning("Failed to terminate PID %s: %s", pid, exc)

        # Wait for graceful shutdown
        elapsed = 0.0
        interval = min(0.25, max(0.05, grace_seconds / 40.0))
        while elapsed < grace_seconds:
            if process.poll() is not None:
                logger.info("Process %s exited gracefully after %.1fs", pid, elapsed)
                break
            time.sleep(interval)
            elapsed += interval

        # If still running, force kill
        if process.poll() is None:
            logger.warning("Process %s did not exit gracefully, forcing kill", pid)
            try:
                process.kill()
                logger.info("Sent kill signal to PID %s", pid)
            except Exception as exc:
                logger.warning("Failed to kill PID %s: %s", pid, exc)
            try:
                process.wait(timeout=2.0)
                logger.info("Process %s exited after kill signal", pid)
            except Exception as exc:
                logger.warning("Owned process %s did not exit after kill: %s", pid, exc)

            # Last resort: kill entire process tree
            if process.poll() is None:
                self._kill_process_tree(getattr(process, "pid", None))

        self._terminate_owned_descendants(owned_descendants)
        self._teardown_process_container(terminate_owned=True)

        self._stop_output_capture()
        if process is not None and process.poll() is None:
            logger.error("Owned WebUI PID %s is still running after shutdown", pid)
            return False  # Retain the launched handle for the existing exit fallback.
        self._finalize_process(process)
        exit_code = self._last_exit_code
        running = self.is_running()
        logger.info(
            "WebUI shutdown complete (pid=%s, exit_code=%s, running=%s)",
            getattr(process, "pid", None),
            exit_code,
            running,
        )

        # Final verification
        if running:
            logger.error(
                "WebUI process %s is STILL RUNNING after shutdown attempt! Check Task Manager.",
                pid,
            )

        return not self.is_running()

    def restart_webui(
        self,
        *,
        wait_ready: bool = True,
        max_attempts: int = 6,
        base_delay: float = 1.0,
        max_delay: float = 8.0,
        profile_override: str | None = None,
    ) -> bool:
        """Restart the WebUI process and wait for its API to become available.

        Serialized with ``start()``/``ensure_running()`` on the launch lock, so a runner recovery, an executor
        recovery and Launch/Retry can never run overlapping process actions.
        """

        with self._start_lock:
            return self._restart_webui_locked(
                wait_ready=wait_ready,
                max_attempts=max_attempts,
                base_delay=base_delay,
                max_delay=max_delay,
                profile_override=profile_override,
            )

    def _restart_webui_locked(
        self,
        *,
        wait_ready: bool,
        max_attempts: int,
        base_delay: float,
        max_delay: float,
        profile_override: str | None,
    ) -> bool:
        if not self.owns_process:
            logger.warning(
                "WebUI restart requested without a manager-owned process; refusing to mutate an "
                "external or ambiguous runtime"
            )
            return False

        # CRITICAL: Don't restart WebUI if StableNew GUI is not running
        from src.utils.single_instance import SingleInstanceLock

        if not SingleInstanceLock.is_gui_running():
            logger.warning(
                "WebUI restart requested but StableNew GUI is not running. "
                "Refusing to restart WebUI to prevent orphaned process."
            )
            return False

        ctx = LogContext(subsystem="api")
        log_with_ctx(logger, logging.INFO, "Restarting WebUI process", ctx=ctx)
        if profile_override:
            try:
                if not self.set_launch_profile(profile_override):
                    # Refused before anything is stopped: the running qualified runtime is untouched.
                    return False
            except Exception as exc:
                log_with_ctx(
                    logger,
                    logging.ERROR,
                    "Failed to apply WebUI launch profile override",
                    ctx=ctx,
                    extra_fields={"profile_override": profile_override, "error": str(exc)},
                )
                return False
        base_url = self._configured_base_url()
        try:
            from src.api.healthcheck import clear_readiness_failure_state

            clear_readiness_failure_state(base_url)
        except Exception:
            logger.debug("Failed to clear readiness failure state before restart", exc_info=True)
        attempts = max(1, int(max_attempts))
        base_delay_s = max(0.0, float(base_delay))
        max_delay_s = max(0.0, float(max_delay))

        for attempt_index in range(1, attempts + 1):
            ready = False
            proven_ready = False
            try:
                self.stop_webui()
            except Exception as exc:
                log_with_ctx(
                    logger,
                    logging.WARNING,
                    "Failed to stop WebUI before restart attempt",
                    ctx=ctx,
                    extra_fields={
                        "attempt": attempt_index,
                        "max_attempts": attempts,
                        "error": str(exc),
                        "launch_profile": self.get_launch_profile(),
                    },
                )

            try:
                self.start()
            except Exception as exc:
                log_with_ctx(
                    logger,
                    logging.ERROR,
                    "Failed to restart WebUI process",
                    ctx=ctx,
                    extra_fields={
                        "attempt": attempt_index,
                        "max_attempts": attempts,
                        "error": str(exc),
                        "launch_profile": self.get_launch_profile(),
                    },
                )
                if isinstance(exc, WebUIContainmentError):
                    # Containment cannot succeed again until the OS condition changes: do not loop on it.
                    return False
                ready = False
            else:
                if not wait_ready:
                    ready = True
                else:
                    client = None
                    try:
                        from src.api.client import SDWebUIClient
                        from src.api.webui_api import WebUIAPI, WebUIReadinessTimeout

                        client = SDWebUIClient(base_url=base_url)
                        helper = WebUIAPI(client=client)
                        helper.wait_until_true_ready(
                            timeout_s=60.0,
                            poll_interval_s=2.0,
                            get_stdout_tail=self.get_stdout_tail_text,
                        )
                        ready = True
                        proven_ready = True
                        log_with_ctx(
                            logger,
                            logging.INFO,
                            "WebUI TRUE-READY confirmed after restart",
                            ctx=ctx,
                            extra_fields={
                                "attempt": attempt_index,
                                "max_attempts": attempts,
                                "launch_profile": self.get_launch_profile(),
                            },
                        )
                    except WebUIReadinessTimeout as exc:
                        log_with_ctx(
                            logger,
                            logging.ERROR,
                            "WebUI true-readiness timeout after restart",
                            ctx=ctx,
                            extra_fields={
                                "attempt": attempt_index,
                                "max_attempts": attempts,
                                "total_waited_s": exc.total_waited,
                                "checks": str(exc.checks_status),
                                "stdout_tail_snippet": exc.stdout_tail[:500]
                                if exc.stdout_tail
                                else "",
                                "launch_profile": self.get_launch_profile(),
                            },
                        )
                        ready = False
                    except Exception as exc:  # pragma: no cover - best effort
                        log_with_ctx(
                            logger,
                            logging.ERROR,
                            "WebUI readiness check failed after restart",
                            ctx=ctx,
                            extra_fields={
                                "attempt": attempt_index,
                                "max_attempts": attempts,
                                "error": str(exc),
                                "base_url": base_url,
                                "launch_profile": self.get_launch_profile(),
                            },
                        )
                        ready = False
                    finally:
                        if client is not None:
                            try:
                                client.close()
                            except Exception:
                                pass

            log_with_ctx(
                logger,
                logging.INFO if ready else logging.WARNING,
                "WebUI restart attempt result",
                ctx=ctx,
                extra_fields={
                    "attempt": attempt_index,
                    "max_attempts": attempts,
                    "ready": ready,
                    "base_url": base_url,
                    "launch_profile": self.get_launch_profile(),
                },
            )
            if ready:
                if proven_ready:
                    self.mark_ready(source="restart")
                return True
            if attempt_index < attempts:
                delay_s = base_delay_s * (2 ** (attempt_index - 1)) if base_delay_s > 0 else 0.0
                if max_delay_s > 0:
                    delay_s = min(delay_s, max_delay_s)
                if delay_s > 0:
                    time.sleep(delay_s)

        return False

    def _finalize_process(self, process: subprocess.Popen) -> None:
        abandoned = self._abandoned_streams
        self._abandoned_streams = []
        for stream in (getattr(process, "stdout", None), getattr(process, "stderr", None)):
            if stream is None or any(stream is item for item in abandoned):
                continue  # a stream whose reader was abandoned is never closed under it
            try:
                stream.close()
            except Exception:
                pass
        try:
            self._last_exit_code = process.poll()
        except Exception:
            self._last_exit_code = None
        finally:
            forget_model_residency()  # the process is gone, and so is whatever it had loaded
            if self._stopping:
                self._last_exit_cause = None
                self._last_stop_reason = self._planned_stop_reason or "stablenew"
                self._last_crash_note = None
                logger.info(
                    "WebUI process stopped by StableNew (exit code %s)", self._last_exit_code
                )
            else:
                self._last_stop_reason = None
                self._last_crash_note = (
                    f"the process exited on its own (exit code {self._last_exit_code})"
                )
                self._log_process_crash_tail(self._last_exit_code)
            self._planned_stop_reason = None
            self._process = None
            self._pid = None
            self._owns_process = False

    def get_status(self) -> dict[str, Any]:
        return {
            "running": self.is_running(),
            "owns_process": self.owns_process,
            "runtime_identity": self.runtime_identity,
            "pid": getattr(self._process, "pid", None) if self._process else None,
            "start_time": self._start_time,
            "last_exit_code": self._last_exit_code
            if self._process is None
            else self._process.poll(),
            "command": list(self._config.command),
            "working_dir": self._config.working_dir,
            "last_startup_failure": self._last_startup_failure,
            "last_exit_cause": self._last_exit_cause,
        }

    def _configured_base_url(self) -> str:
        if self._config.base_url:
            return self._config.base_url
        return os.environ.get("STABLENEW_WEBUI_BASE_URL", "http://127.0.0.1:7860")

    @property
    def pid(self) -> int | None:
        return self._pid

    def _owned_descendants(self, pid: int | None) -> list[Any]:
        """Snapshot descendants whose ownership is proven by the current parent tree."""
        if not self.owns_process or pid is None or pid != self._pid:
            return []
        try:
            import psutil

            return list(psutil.Process(pid).children(recursive=True))
        except Exception:
            return []

    def _terminate_owned_descendants(self, descendants: list[Any]) -> None:
        for child in reversed(descendants):
            try:
                child.kill()
            except Exception:
                logger.debug("Owned WebUI descendant termination failed", exc_info=True)

    def _kill_process_tree(self, pid: int | None) -> None:
        """Force-stop only the root and descendants owned by this launch session."""
        if not self.owns_process or pid is None or pid != self._pid:
            logger.warning("Refusing process-tree kill without matching WebUI ownership")
            return

        descendants = self._owned_descendants(pid)
        self._terminate_owned_descendants(descendants)
        process = self._process
        if process is not None and process.poll() is None:
            try:
                process.kill()
                process.wait(timeout=2.0)
            except Exception:
                logger.debug("Owned WebUI root termination failed", exc_info=True)

    def _log_process_crash_tail(self, exit_code: int | None) -> None:
        if exit_code is None:
            return
        stdout_tail = "\n".join(self._stdout_tail) if self._stdout_tail else "<empty>"
        stderr_tail = "\n".join(self._stderr_tail) if self._stderr_tail else "<empty>"
        log_fn = logger.error if exit_code != 0 else logger.info
        cause = self._last_exit_cause or describe_exit_cause(
            exit_code, stderr_tail=stderr_tail, stdout_tail=stdout_tail
        )
        log_fn(
            "WebUI process exited (code=%s; %s). Recent stdout:\n%s\nRecent stderr:\n%s",
            exit_code,
            cause,
            stdout_tail,
            stderr_tail,
        )

    def get_recent_output_tail(self, max_lines: int = 200) -> dict[str, Any]:
        """Return the latest stdout/stderr tail plus process metadata."""

        def _join_tail(buffer: deque[str]) -> str:
            if not buffer:
                return ""
            lines = list(buffer)
            if max_lines > 0 and len(lines) > max_lines:
                lines = lines[-max_lines:]
            return "\n".join(lines)

        return {
            "stdout_tail": _join_tail(self._stdout_tail),
            "stderr_tail": _join_tail(self._stderr_tail),
            "stdout_log_path": str(self._stdout_log_path) if self._stdout_log_path else "",
            "stderr_log_path": str(self._stderr_log_path) if self._stderr_log_path else "",
            "pid": self.pid,
            "running": self.is_running(),
            "launch_profile": self._config.launch_profile,
            "command": list(self._config.command),
            "working_dir": self._config.working_dir or "",
        }

    def get_stdout_tail_text(self, max_lines: int = 200) -> str:
        """Get stdout tail as plain text (for readiness checking)."""
        if not self._stdout_tail:
            return ""
        lines = list(self._stdout_tail)
        if max_lines > 0 and len(lines) > max_lines:
            lines = lines[-max_lines:]
        return "\n".join(lines)

    def _start_orphan_monitor(self) -> None:
        """Start background thread to monitor if GUI is still running."""
        if os.environ.get("STABLENEW_NO_WEBUI") == "1":
            logger.debug("[Orphan Monitor] Skipping monitor startup because STABLENEW_NO_WEBUI=1")
            return

        if self._orphan_monitor_thread and self._orphan_monitor_thread.is_alive():
            return

        self._orphan_monitor_stop.clear()
        # PR-THREAD-001: Use ThreadRegistry for orphan monitor
        from src.utils.thread_registry import get_thread_registry

        registry = get_thread_registry()
        remove_listener = registry.add_shutdown_listener(self._orphan_monitor_stop.set)

        def monitor() -> None:
            try:
                self._orphan_monitor_loop()
            finally:
                remove_listener()

        try:
            self._orphan_monitor_thread = registry.spawn(
                target=monitor,
                name="WebUI-Orphan-Monitor",
                daemon=False,
                purpose="Monitor and cleanup orphaned WebUI processes",
            )
        except RuntimeError:
            remove_listener()
            if not registry.is_shutdown_requested():
                raise
            return
        logger.info(
            "[Orphan Monitor] Started monitoring thread to prevent orphaned WebUI processes"
        )

    def _stop_orphan_monitor(self) -> None:
        """Stop the orphan monitor thread."""
        from src.utils.thread_registry import get_thread_registry

        registry = get_thread_registry()
        self._orphan_monitor_stop.set()
        if self._orphan_monitor_thread and self._orphan_monitor_thread.is_alive():
            self._orphan_monitor_thread.join(timeout=2.0)
        if self._orphan_monitor_thread is not None:
            registry.unregister(self._orphan_monitor_thread)
        self._orphan_monitor_thread = None

    def _orphan_monitor_loop(self) -> None:
        """Monitor the owning GUI and stop only this manager's owned process."""
        from src.utils.single_instance import SingleInstanceLock

        gui_pid = os.getpid()
        check_interval = 2.0  # Check every 2 seconds (increased from 5s for faster detection)

        logger.info(
            "[Orphan Monitor] Started: GUI_PID=%s, WebUI_PID=%s, check_interval=%.1fs",
            gui_pid,
            self.pid,
            check_interval,
        )

        while not self._orphan_monitor_stop.is_set():
            try:
                # Check 1: GUI process still alive?
                if not SingleInstanceLock.is_gui_running():
                    logger.error(
                        "[Orphan Monitor] StableNew GUI has exited! "
                        "Terminating WebUI to prevent orphaned process (PID=%s)",
                        self._pid,
                    )
                    self.stop_webui(grace_seconds=2.0)
                    break

                # Check 2: WebUI process still running?
                if not self.is_running():
                    self.observe_unexpected_exit()
                    logger.debug("[Orphan Monitor] WebUI process has exited, stopping monitor")
                    break

            except Exception as exc:
                logger.exception("[Orphan Monitor] Error in monitor loop: %s", exc)

            # Wait for next check or stop signal
            self._orphan_monitor_stop.wait(check_interval)

        logger.info("[Orphan Monitor] Stopped")

    def cleanup_orphaned_webui_processes(self) -> list[int]:
        """Compatibility no-op: ambiguous orphan processes are never ownership targets."""
        logger.warning(
            "Automatic orphan cleanup is disabled; external or ambiguous WebUI processes "
            "require explicit operator action"
        )
        return []

    def _kill_all_webui_processes(self) -> None:
        """
        Kill all WebUI-related processes (used by orphan monitor).

        PR-PROCESS-001: Calls _kill_process_tree() which now includes
        CMD/shell wrapper cleanup.
        """
        if self.owns_process and self.pid:
            self._kill_process_tree(self.pid)
        else:
            logger.info("[Orphan Monitor] No owned WebUI process; no OS action taken")

        logger.debug("[Orphan Monitor] Monitor thread exiting")


def kill_orphaned_webui_processes_blocking_port(
    port: int = 7860, working_dir: str | None = None
) -> list[int]:
    """Deprecated non-destructive compatibility shim.

    Port occupancy and working-directory resemblance do not prove StableNew ownership.
    """
    logger.warning(
        "Refusing heuristic WebUI cleanup on port %s (working_dir=%s); explicit ownership required",
        port,
        working_dir,
    )
    return []


def detect_default_webui_workdir(base_dir: str | None = None) -> str | None:
    """Attempt to locate a stable-diffusion-webui folder near the repo."""

    root = Path(base_dir or os.getcwd()).resolve()
    candidates = [root, root.parent, root.parent.parent]
    for candidate in candidates:
        target = candidate / "stable-diffusion-webui"
        if not target.exists() or not target.is_dir():
            continue
        if os.name == "nt":
            if (target / "webui-user.bat").exists():
                return str(target)
        else:
            if (target / "webui.sh").exists():
                return str(target)
    return None


def load_managed_forge_runtime_profile(path: str | Path) -> dict[str, Any]:
    """Validate a managed-Forge launch profile (printed by ``tools/runtime/verify_managed_forge.py``).

    The profile is the runbook's single source of the launch command; StableNew only reads it.
    """

    profile = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    command = profile.get("command")
    if not isinstance(command, list) or not command or not all(isinstance(c, str) and c for c in command):
        raise ValueError("Managed Forge profile needs a non-empty string 'command' list")
    if str(profile.get("runtime_identity") or "forge_webui") != "forge_webui":
        raise ValueError("Managed Forge profile must declare runtime_identity forge_webui")
    endpoint = str(profile.get("endpoint") or "")
    if not endpoint.startswith("http://127.0.0.1:"):
        raise ValueError("Managed Forge profile endpoint must be an explicit loopback http://127.0.0.1:<port>")
    if not str(profile.get("working_dir") or "").strip():
        raise ValueError("Managed Forge profile needs a working_dir")
    return profile


def _forge_process_config(
    profile: Mapping[str, Any],
    *,
    base_url: str,
    autostart_enabled: bool,
    fallback_timeout: float,
) -> WebUIProcessConfig:
    """The ``WebUIProcessConfig`` of a managed Forge launch profile: its command is the only command, never A1111's."""

    return WebUIProcessConfig(
        command=list(profile["command"]),
        working_dir=str(profile["working_dir"]),
        env_overrides=dict(profile.get("env_overrides") or {}),
        startup_timeout_seconds=float(profile.get("startup_timeout_seconds") or fallback_timeout),
        autostart_enabled=autostart_enabled,
        base_url=base_url,
        runtime_identity=FORGE_WEBUI_IDENTITY,
    )


def _resolve_model_reference_home(settings: Mapping[str, Any]) -> str | None:
    """The existing A1111 home managed Forge references for models (never copied, never modified).

    The configured ``webui_workdir`` first, then the supported app-config default, then the supported detection near
    the repository. Only its location is used: no A1111 command, launch profile, cache or process is involved.
    """

    from src.config import app_config

    configured = str(settings.get("webui_workdir") or "").strip()
    if configured:
        return configured
    return str(app_config.get_webui_workdir() or "").strip() or detect_default_webui_workdir()


def _build_forge_process_config(
    settings: Mapping[str, Any], *, autostart_enabled: bool, configured_timeout: float
) -> WebUIProcessConfig:
    """Production Forge: the managed runtime's launch profile is authoritative; there is no fall-through to A1111.

    An explicit ``forge_runtime_profile_path`` (advanced override) is loaded as before. Otherwise the canonical managed
    install named by ``config/managed_forge_runtime.json`` is resolved through the same launch-profile authority the
    verifier uses (``src.utils.managed_forge_runtime``). A missing install raises ``ManagedForgeUnavailable`` with setup
    guidance: StableNew never installs Forge and never substitutes A1111.
    """

    from src.utils.managed_forge_runtime import resolve_default_launch_profile

    explicit_url = explicit_webui_base_url(settings, identity=FORGE_WEBUI_IDENTITY)
    profile_path = str(settings.get("forge_runtime_profile_path") or "").strip()
    if profile_path:
        profile = load_managed_forge_runtime_profile(profile_path)
        endpoint = str(profile["endpoint"])
        if explicit_url and explicit_url.rstrip("/") != endpoint.rstrip("/"):
            raise ValueError(
                f"webui_base_url {explicit_url!r} must equal the managed Forge endpoint {endpoint!r}"
            )
    else:
        profile = resolve_default_launch_profile(
            model_home=_resolve_model_reference_home(settings), base_url=explicit_url
        )
        endpoint = str(profile["endpoint"])
        if explicit_url and explicit_url.rstrip("/") != endpoint.rstrip("/"):
            raise ValueError(
                f"webui_base_url {explicit_url!r} must equal the managed Forge endpoint {endpoint!r}"
            )
    return _forge_process_config(
        profile, base_url=endpoint, autostart_enabled=autostart_enabled, fallback_timeout=configured_timeout
    )


def build_default_webui_process_config() -> WebUIProcessConfig | None:
    """Build the WebUIProcessConfig of the configured WebUI-family runtime (managed Forge unless A1111 is explicit).

    An unrecognized identity or unreadable settings raise before anything is selected; there is no silent fallback
    between Forge and A1111.
    """

    try:
        from src.config import app_config
    except Exception:
        return None

    launch_profile = app_config.get_webui_launch_profile()

    settings = load_backend_settings()
    configured_workdir = str(settings.get("webui_workdir") or "").strip()
    configured_identity = resolve_configured_webui_runtime_identity(settings)
    configured_base_url = resolve_effective_webui_base_url(settings, identity=configured_identity)
    configured_autostart = bool(
        settings.get("webui_autostart_enabled", app_config.is_webui_autostart_enabled())
    )
    configured_timeout = float(
        settings.get("webui_health_total_timeout_seconds")
        or app_config.get_webui_health_total_timeout_seconds()
    )
    if configured_identity == FORGE_WEBUI_IDENTITY:
        return _build_forge_process_config(
            settings, autostart_enabled=configured_autostart, configured_timeout=configured_timeout
        )
    # Explicit A1111 rollback (the only identity that reaches here): the StableNew-managed A1111 configuration declares
    # the canonical A1111 profile commands. No Forge profile is read or required on this path.
    profile_commands = app_config.get_webui_launch_profile_commands()
    if configured_workdir:
        workdir_path = Path(configured_workdir)
        if workdir_path.exists() and workdir_path.is_dir():
            command = list(app_config.resolve_webui_launch_command(launch_profile))
            command_path = workdir_path / command[0]
            if command_path.exists():
                _save_webui_cache(
                    {"workdir": configured_workdir, "command": command, "timestamp": time.time()}
                )
                return WebUIProcessConfig(
                    command=command,
                    working_dir=configured_workdir,
                    launch_profile=launch_profile,
                    startup_timeout_seconds=configured_timeout,
                    autostart_enabled=configured_autostart,
                    base_url=configured_base_url,
                    runtime_identity=configured_identity,
                    launch_profile_commands=profile_commands,
                )

    # First try cached location
    cache = _load_webui_cache()
    cached_workdir = cache.get("workdir")
    cached_command = cache.get("command")

    if cached_workdir and cached_command:
        workdir_path = Path(cached_workdir)
        if workdir_path.exists() and workdir_path.is_dir():
            # Verify the cached command still exists
            command_path = workdir_path / cached_command[0] if cached_command else None
            if command_path and command_path.exists():
                logger.debug(f"Using cached WebUI location: {cached_workdir}")
                config = WebUIProcessConfig(
                    command=cached_command,
                    working_dir=cached_workdir,
                    launch_profile=launch_profile,
                    startup_timeout_seconds=configured_timeout,
                    autostart_enabled=configured_autostart,
                    base_url=configured_base_url,
                    runtime_identity=configured_identity,
                    launch_profile_commands=profile_commands,
                )
                return config

    # Fall back to app config
    workdir = app_config.get_webui_workdir()
    command = app_config.get_webui_command()

    if workdir and command:
        # Cache this valid configuration
        logger.debug(f"Caching WebUI location: {workdir}")
        _save_webui_cache({"workdir": workdir, "command": command, "timestamp": time.time()})
        return WebUIProcessConfig(
            command=command,
            working_dir=workdir,
            launch_profile=launch_profile,
            startup_timeout_seconds=configured_timeout,
            autostart_enabled=configured_autostart,
            base_url=configured_base_url,
            runtime_identity=configured_identity,
            launch_profile_commands=profile_commands,
        )

    # Last resort: detect automatically (expensive)
    logger.debug("No cached or configured WebUI location found, performing auto-detection...")
    workdir = detect_default_webui_workdir()
    if workdir:
        workdir_path = Path(workdir)
        # Determine command based on platform
        if os.name == "nt":
            command = list(app_config.resolve_webui_launch_command(launch_profile))
        else:
            command = ["bash", "webui.sh", "--api"]

        # Verify command exists
        command_path = workdir_path / command[0]
        if command_path.exists():
            # Cache the detected configuration
            logger.debug(f"Caching detected WebUI location: {workdir}")
            _save_webui_cache({"workdir": workdir, "command": command, "timestamp": time.time()})
            return WebUIProcessConfig(
                command=command,
                working_dir=workdir,
                launch_profile=launch_profile,
                startup_timeout_seconds=configured_timeout,
                autostart_enabled=configured_autostart,
                base_url=configured_base_url,
                runtime_identity=configured_identity,
                launch_profile_commands=profile_commands,
            )

    return None


_GLOBAL_WEBUI_PROCESS_MANAGER: WebUIProcessManager | None = None


def get_global_webui_process_manager() -> WebUIProcessManager | None:
    return _GLOBAL_WEBUI_PROCESS_MANAGER


def clear_global_webui_process_manager(manager: WebUIProcessManager | None = None) -> None:
    """Clear the global WebUI process manager reference (idempotent).

    With ``manager`` the reference is cleared only if it is that manager's own registration, so stopping an
    unrelated manager can never drop the registration of the manager that owns the running process.
    """
    global _GLOBAL_WEBUI_PROCESS_MANAGER
    if manager is None or _GLOBAL_WEBUI_PROCESS_MANAGER is manager:
        _GLOBAL_WEBUI_PROCESS_MANAGER = None


def _manager_owns_live_process(manager: Any) -> bool:
    try:
        return bool(manager.owns_process and manager.is_running())
    except Exception:
        return False


def active_owned_webui_process_manager() -> WebUIProcessManager | None:
    """The registered manager if it owns a live process, else ``None`` (never a stale or unowned manager)."""

    manager = _GLOBAL_WEBUI_PROCESS_MANAGER
    return manager if manager is not None and _manager_owns_live_process(manager) else None


def describe_startup_exit(diagnostics: Mapping[str, Any]) -> str:
    """One bounded, operator-readable account of a process that exited before it became ready."""

    parts = [
        f"WebUI exited before it became ready (pid {diagnostics.get('pid')}, "
        f"exit code {diagnostics.get('exit_code')}, runtime {diagnostics.get('runtime_identity')}, "
        f"launch profile {diagnostics.get('launch_profile')}, endpoint {diagnostics.get('endpoint')})"
    ]
    if diagnostics.get("exit_cause"):
        parts.append(f"cause: {diagnostics.get('exit_cause')}")
    for label, key in (("stderr", "stderr_tail"), ("stdout", "stdout_tail")):
        tail = str(diagnostics.get(key) or "").strip()
        if tail:
            parts.append(f"{label} tail:\n{tail}")
    return "\n".join(parts)


def _read_deliberate_stop_count(manager: WebUIProcessManager) -> int:
    count = getattr(manager, "deliberate_stop_count", 0)
    return count if type(count) is int else 0


def wait_for_managed_startup(
    manager: WebUIProcessManager,
    base_url: str,
    *,
    timeout_s: float,
    probe: Callable[..., Any] | None = None,
    slice_s: float = STARTUP_PROBE_SLICE_SECONDS,
    poll_interval_s: float = 0.5,
) -> None:
    """Wait (bounded) for an owned runtime to become ready, then publish the readiness epoch.

    The wait runs in short slices so a process that exits before readiness is reported with its PID, exit
    code and output tail instead of after the full timeout. Connection refusals while the owned process boots
    are expected, not failures, so readiness backoff recorded by a slice is cleared before the next one. A
    slow startup is allowed up to ``timeout_s``; on timeout the manager keeps its truthful ownership.

    If StableNew itself stops the process during the wait (a runtime transition releasing WebUI ahead of a
    ComfyUI job dispatched while WebUI was still booting), the wait ends quietly without marking readiness:
    that is a deliberate release, not a startup failure, and whatever needs WebUI next relaunches it.
    """

    if probe is None:
        from src.api.healthcheck import wait_for_webui_ready as probe
    from src.api.healthcheck import clear_readiness_failure_state

    stops_at_start = _read_deliberate_stop_count(manager)
    budget = max(float(timeout_s), 0.0)
    deadline = time.monotonic() + budget
    first = True
    while True:
        remaining = max(deadline - time.monotonic(), 0.0)
        attempt_timeout = min(slice_s, budget if first else remaining)
        first = False
        try:
            probe(base_url, timeout=attempt_timeout, poll_interval=poll_interval_s)
        except Exception as exc:
            if _read_deliberate_stop_count(manager) != stops_at_start:
                clear_readiness_failure_state(base_url)
                logger.info(
                    "WebUI startup wait ended: StableNew released the starting WebUI process deliberately"
                )
                return
            diagnostics = manager.exit_diagnostics()
            if diagnostics is not None:
                raise WebUIStartupError(describe_startup_exit(diagnostics)) from exc
            if time.monotonic() >= deadline:
                raise
            clear_readiness_failure_state(base_url)
            continue
        manager.mark_ready(source="startup")
        return
