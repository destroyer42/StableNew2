"""Own managed ComfyUI startup, health checks, launch flag evidence, and child process shutdown."""

from __future__ import annotations

import logging
import os
import re
import subprocess
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from ipaddress import ip_address
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from src.controller.runtime_state import CancellationError, CancelToken
from src.utils.config import ConfigManager
from src.utils.managed_process import ManagedProcess
from src.utils.process_observation import (
    available_ram_gb,
    listener_identity,
    observe_owned_tcp_listener,
    observe_process_tree,
    observe_tree_activity,
)
from src.utils.thread_registry import get_thread_registry
from src.video.comfy_healthcheck import probe_comfy_endpoint, wait_for_comfy_ready
from src.video.comfy_runtime_setup import ComfyLaunchFacts
from src.video.managed_comfy_runtime import (
    CK_ATTENTION_FLAG,
    missing_required_flags,
    plan_comfy_launch,
    verify_a14b_launch_args,
    workflow_launch_requirements,
)
from src.video.owned_comfy_nodes import install_owned_nodes

logger = logging.getLogger(__name__)

# Anchored to the repository, not the working directory, and size-rotated by ``ManagedProcess``.
_MANAGED_COMFY_LOG_PATH = (
    Path(__file__).resolve().parents[2] / "logs" / "comfy" / "managed_comfy.log"
)


# A cold first launch of the owned runtime (imports, custom-node scan, CUDA init) is slower than the
# 30 s default of ``comfy_health_total_timeout_seconds`` (VID-CLIP-371: three cold starts failed their
# health check at 30 s although ComfyUI was coming up).  The configured value remains the wait for an
# endpoint this process did not launch; for a child StableNew owns, the wait is at least this long and
# ends early if the child exits.  One lifecycle owner: this manager.
OWNED_COLD_START_MIN_SECONDS = 180.0
# Past that, a launch that has not answered yet is given up on only when it did no work (no output, CPU time, disk
# reads or page faults) for STALL seconds, or at MAX seconds in all.  The PC once read its system drive very slowly
# for 12 minutes after a boot, and a start in that window is slow, not broken.
OWNED_START_STALL_SECONDS = 60.0
OWNED_START_MAX_SECONDS = 900.0
_ACTIVITY_SAMPLE_SECONDS = 5.0
# An exited child's last lines may still be in the pipe when its exit is seen.
_EXIT_OUTPUT_DRAIN_SECONDS = 2.0
_ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


@dataclass
class ComfyProcessConfig:
    command: list[str]
    working_dir: str | None = None
    env_overrides: Mapping[str, str] | None = None
    startup_timeout_seconds: float = 60.0
    poll_interval_seconds: float = 0.5
    auto_restart_on_crash: bool = False
    autostart_enabled: bool = False
    base_url: str | None = None
    log_path: Path | None = None

    def build_env(self) -> dict[str, str]:
        env = dict(os.environ)
        env.update(self.env_overrides or {})
        return env


class ComfyStartupError(RuntimeError):
    """Raised when the managed Comfy process fails to start."""


class ComfyLaunchFailed(ComfyStartupError):
    """ComfyUI could not be started or never became ready; not a refusal to run one job."""


class ComfyAutostartOff(ComfyStartupError):
    """The job needs a ComfyUI that StableNew starts, and automatic start is off (typed for the queue's hold)."""


class ComfyProcessExited(RuntimeError):
    """The owned ComfyUI exited under a submitted prompt (typed for the queue's backend containment)."""


# Seconds between looks at the launch tree while the exit watcher waits for the launcher to exit.
_EXIT_WATCH_POLL_SECONDS = 10.0
# A start waiting for another start to end looks at its cancel token this often.
_START_LOCK_SLICE_SECONDS = 0.1
# The watcher wakes this often to see a stop request, so a shutdown never waits out a whole poll.
_EXIT_WATCH_SLICE_SECONDS = 0.5


_GLOBAL_COMFY_PROCESS_MANAGER: ComfyProcessManager | None = None
# The newest registered manager, kept after ``stop()`` unregistered it: the one the next job relaunches through.
_LAST_COMFY_PROCESS_MANAGER: ComfyProcessManager | None = None
# Evidence only: the launch configuration of the newest manager this process created. ``stop()`` unregisters a manager
# (so a released runtime has no owner), but the manager the workflow backend keeps relaunches from this same
# configuration until StableNew restarts, so a settings change made afterwards is still "not applied".
_LAST_LAUNCH_CONFIG: ComfyProcessConfig | None = None


class ComfyProcessManager:
    """Owns the lifecycle of a managed local ComfyUI process.

    The child runs inside a ``ManagedProcess``: it is placed in its own OS container at launch (so a hard crash of this
    application cannot orphan it, and ``stop`` reaps its whole tree), its output is drained and decoded safely on
    bounded readers, and its log rotates.  Nothing outside this launch session is ever adopted or stopped.

    Two re-entrant locks, always taken in this order.  ``_start_lock`` lets one start run at a time and is held through
    the readiness wait, which can take minutes.  ``_process_lock`` covers only the moments in which the child is created
    or stopped.  ``stop`` takes just the second one, so a cancel or the application's close never waits for a start; a
    start that was overtaken by a ``stop`` gives up instead of launching again.
    """

    def __init__(
        self,
        config: ComfyProcessConfig,
        *,
        process_factory: Callable[..., ManagedProcess] = ManagedProcess,
    ) -> None:
        global _GLOBAL_COMFY_PROCESS_MANAGER, _LAST_COMFY_PROCESS_MANAGER, _LAST_LAUNCH_CONFIG
        self._config = config
        self._start_lock = threading.RLock()
        self._process_lock = threading.RLock()
        self._stop_calls = 0
        # The running ``ensure_running``: the stop count it began with, and its cancel token.
        self._start_began_at: int | None = None
        self._start_token: CancelToken | None = None
        _LAST_LAUNCH_CONFIG = config
        self._process_factory = process_factory
        self._managed: ManagedProcess | None = None
        self._running_command: tuple[str, ...] = ()
        self._verified_launch_flags: tuple[str, ...] = ()
        self._owned_nodes: dict[str, str] = {}
        self._launch_attention_profile: str | None = None
        self._verified_attention_profile: str | None = None
        self._last_tails: tuple[list[str], list[str]] = ([], [])
        self._stopped = False
        self._launched_at: float | None = None
        self._became_ready = False
        self._stop_requested_by: str | None = None
        self._observe_tree = observe_process_tree
        self._observe_activity = observe_tree_activity
        self.available_ram_gb = available_ram_gb
        self._exit_poll_seconds = _EXIT_WATCH_POLL_SECONDS
        self._exit_watch_stop = threading.Event()
        _GLOBAL_COMFY_PROCESS_MANAGER = _LAST_COMFY_PROCESS_MANAGER = self

    @property
    def config(self) -> ComfyProcessConfig:
        """The launch configuration this manager was created with (read-only evidence of what is active)."""
        return self._config

    @property
    def process(self) -> subprocess.Popen | None:
        return None if self._managed is None else self._managed.process

    @property
    def owns_process(self) -> bool:
        """Whether this manager owns the process created by its current launch session."""
        return self.process is not None

    @property
    def pid(self) -> int | None:
        return None if self._managed is None else self._managed.pid

    @property
    def contained(self) -> bool:
        """Whether the OS accepted the child into its own container (kill-on-close)."""
        return bool(self._managed is not None and self._managed.contained)

    def get_stdout_tail(self) -> list[str]:
        return self._last_tails[0] if self._managed is None else self._managed.stdout_tail()

    def get_stderr_tail(self) -> list[str]:
        return self._last_tails[1] if self._managed is None else self._managed.stderr_tail()

    def is_running(self) -> bool:
        return self._managed is not None and self._managed.is_running()

    @property
    def running_command(self) -> tuple[str, ...]:
        return self._running_command if self.is_running() else ()

    @property
    def verified_launch_flags(self) -> tuple[str, ...]:
        return self._verified_launch_flags if self.is_running() else ()

    @property
    def launched_owned_nodes(self) -> dict[str, str]:
        """StableNew node files (and SHA-256) verified in the install just before this process started."""

        return dict(self._owned_nodes) if self.is_running() else {}

    @property
    def launch_attention_profile(self) -> str | None:
        """The attention profile the running child was launched for; ``None`` when none or not running."""
        return self._launch_attention_profile if self.is_running() else None

    def serves_launch(
        self, *, required_flags: Sequence[str] = (), attention_profile: str | None = None
    ) -> bool:
        """Whether the running child can serve these launch requirements as is: the same checks ``start`` applies
        before it reuses a running child, without raising.  ``False`` when nothing is running."""

        if not self.is_running():
            return False
        try:
            self._check_running_flags(
                workflow_launch_requirements(self.config.command, required_flags)
            )
            self._check_a14b_running_args(attention_profile)
        except ComfyStartupError:
            return False
        return True

    def serves_ready(self, *, required_flags: Sequence[str] = ()) -> bool:
        """The owned child already passed the full health check and still serves this launch. Sends no request."""

        return (
            self._became_ready
            and self.owns_process
            and self.serves_launch(required_flags=required_flags)
        )

    def _check_running_flags(self, required: Sequence[str]) -> None:
        missing = missing_required_flags(self.verified_launch_flags, required)
        if missing:
            raise ComfyStartupError(
                f"The running StableNew-owned ComfyUI lacks verified launch flags {' '.join(missing)}. "
                "Wait for the current runtime to be released, then retry."
            )

    def verified_a14b_endpoint(self, base_url: str) -> str:
        """Use a numeric local endpoint served exclusively by this live launch tree."""

        pid = self.pid
        if pid is None or not self.is_running():
            raise ComfyStartupError(
                "Attention-profile launches require a live StableNew-owned ComfyUI process."
            )
        try:
            url = urlsplit(base_url)
            host = url.hostname
            if (
                url.scheme not in {"http", "https"}
                or host is None
                or url.username is not None
                or url.path.rstrip("/")
                or url.query
                or url.fragment
            ):
                raise ValueError("expected a direct local ComfyUI URL")
            port = url.port or (443 if url.scheme == "https" else 80)
            addresses = (
                [ip_address("127.0.0.1"), ip_address("::1")]
                if host == "localhost"
                else [ip_address(host)]
            )
            address = observe_owned_tcp_listener(
                pid, addresses, port, include_descendants=self.contained
            )
            if address is not None and self.pid == pid and self.is_running():
                host = str(address) if address.version == 4 else f"[{address}]"
                return f"{url.scheme}://{host}:{port}"
        except (ValueError, OSError) as exc:
            raise ComfyStartupError(
                "Could not verify the owned attention-profile ComfyUI listener."
            ) from exc
        raise ComfyStartupError(
            "The configured attention-profile ComfyUI endpoint is not served by the owned launch."
        )

    def verify_a14b_attention(
        self, profile: str, system_stats: Mapping[str, Any]
    ) -> dict[str, Any]:
        """Match serving argv to our live child and verify its startup report once per launch."""

        pid = self.pid
        if pid is None or not self.owns_process or not self.is_running():
            raise ComfyStartupError(
                "Attention-profile launches require a live StableNew-owned ComfyUI process."
            )
        command = self.running_command
        system = system_stats.get("system")
        argv = system.get("argv") if isinstance(system, Mapping) else None
        if (
            not isinstance(argv, list)
            or not argv
            or len(argv) >= len(command)
            or tuple(argv) != command[-len(argv) :]
            or not isinstance(argv[0], str)
            or Path(argv[0]).name != "main.py"
        ):
            raise ComfyStartupError(
                "The serving ComfyUI did not report the owned launch arguments."
            )
        try:
            verify_a14b_launch_args(argv, profile)
        except ValueError as exc:
            raise ComfyStartupError(str(exc)) from exc
        if self._verified_attention_profile != profile:
            lines = [
                re.sub(r"\x1b\[[0-9;]*m", "", line).strip()
                for line in (*self.get_stdout_tail(), *self.get_stderr_tail())
            ]
            # These are emitted by ComfyUI after selecting the attention implementation and
            # successfully initializing DynamicVRAM. Only this child's bounded output is read.
            ck_enabled = any(line.endswith("Using Comfy Kitchen attention") for line in lines)
            dynamic_vram = any(
                line.endswith("DynamicVRAM support detected and enabled") for line in lines
            )
            if ck_enabled != (profile == "ck") or not dynamic_vram:
                raise ComfyStartupError(
                    f"ComfyUI startup did not verify attention profile '{profile}' "
                    "with dynamic VRAM enabled. Check the managed ComfyUI startup log."
                )
            self._verified_attention_profile = profile
        flags = list(self.verified_launch_flags)
        if profile == "ck":
            flags.append(CK_ATTENTION_FLAG)
        return {"profile": profile, "pid": pid, "flags": flags, "dynamic_vram": True}

    def _check_a14b_running_args(self, profile: str | None) -> None:
        if profile is None and self._launch_attention_profile == "ck":
            raise ComfyStartupError(
                "Release the job-specific CK ComfyUI before running this workflow."
            )
        if profile is not None:
            try:
                verify_a14b_launch_args(self.running_command, profile)
            except ValueError as exc:
                raise ComfyStartupError(
                    f"{exc} Wait for the owned runtime to be released."
                ) from exc

    @contextmanager
    def _starting(self, cancel_token: CancelToken | None) -> Iterator[None]:
        """Hold the start lock; a cancelled caller stops waiting for it."""

        while not self._start_lock.acquire(timeout=_START_LOCK_SLICE_SECONDS):
            if cancel_token is not None:
                cancel_token.check_cancelled()
        try:
            yield
        finally:
            self._start_lock.release()

    def _check_start_wanted(self, began_at: int) -> None:
        """Refuse to launch after a stop or cancel that came during this start. The caller holds the process lock."""

        if self._start_token is not None:
            self._start_token.check_cancelled()
        if self._stop_calls != began_at:
            raise ComfyLaunchFailed("ComfyUI was stopped while it was starting")

    def start(
        self,
        *,
        required_flags: Sequence[str] = (),
        attention_profile: str | None = None,
    ) -> subprocess.Popen:
        with self._starting(None):
            began_at = self._stop_calls if self._start_began_at is None else self._start_began_at
            return self._start_locked(required_flags, attention_profile, began_at)

    def _start_locked(
        self, required_flags: Sequence[str], attention_profile: str | None, began_at: int
    ) -> subprocess.Popen:
        global _GLOBAL_COMFY_PROCESS_MANAGER, _LAST_COMFY_PROCESS_MANAGER
        required = workflow_launch_requirements(self.config.command, required_flags)
        if self._managed is not None and self.is_running():
            process = self._managed.process
            if process is not None:
                self._check_running_flags(required)
                self._check_a14b_running_args(attention_profile)
                return process
        if self._config.base_url or attention_profile is not None:
            endpoint_state = probe_comfy_endpoint(self._configured_base_url(), timeout=0.5)
            if endpoint_state != "free":
                detail = (
                    "a healthy external ComfyUI is already serving"
                    if endpoint_state == "healthy"
                    else "the configured endpoint is occupied but is not valid ComfyUI"
                )
                raise ComfyStartupError(
                    f"Cannot launch managed ComfyUI: {detail}; refusing to adopt, stop, or replace it"
                )
        try:
            command = plan_comfy_launch(
                self.config.command,
                self.config.working_dir,
                required,
                attention_profile=attention_profile,
            )
        except ValueError as exc:
            raise ComfyStartupError(str(exc)) from exc
        owned_nodes = install_owned_nodes(command, self._config.working_dir)
        managed = self._process_factory(
            list(command),
            cwd=self._config.working_dir,
            env=self._config.build_env(),
            label="comfy",
            log_path=self._config.log_path,
        )
        with self._process_lock:
            self._check_start_wanted(began_at)
            try:
                process = managed.start()
            except Exception as exc:  # noqa: BLE001
                managed.stop(grace_seconds=0.0)
                raise ComfyLaunchFailed(str(exc)) from exc

            self._managed = managed
            self._running_command = command
            self._verified_launch_flags = required
            self._owned_nodes = owned_nodes
            self._launch_attention_profile = attention_profile
            self._verified_attention_profile = None
            self._stopped = False
            self._stop_requested_by = None
            self._launched_at = time.monotonic()
            self._became_ready = False
            logger.info(
                "ComfyUI launched: pid=%s contained=%s available_ram_gb=%s",
                process.pid,
                getattr(managed, "contained", None),
                self.available_ram_gb(),
            )
            self._start_exit_watch(managed, process)
            # stop() unregisters this manager; a relaunch must re-register it, or the owned process
            # it just started would be invisible to runtime transitions (PR-RUNTIME-100) that look
            # the Comfy owner up through get_global_comfy_process_manager().
            _GLOBAL_COMFY_PROCESS_MANAGER = _LAST_COMFY_PROCESS_MANAGER = self
            return process

    def serving_identity(self) -> str | None:
        """``pid:start-time`` of the process that answers on this launch's port, or ``None`` when nothing healthy does.

        The pid StableNew tracks is the (contained) venv launcher; the serving interpreter is its child and can be
        replaced while the launcher stays alive, so a warm claim compares this, not the launcher pid.  Raises
        ``OSError`` when the listener cannot be observed at all (no verdict).
        """

        root = self.pid
        if root is None or not self.is_running():
            return None
        base_url = self._configured_base_url()
        if probe_comfy_endpoint(base_url, timeout=0.5) != "healthy":
            return None
        port = urlsplit(base_url).port
        if port is None:
            raise OSError("the ComfyUI endpoint has no explicit port")
        found = listener_identity(root, port, include_descendants=self.contained)
        if found is None:
            raise OSError("no listener of the owned launch tree was found")
        return found

    def _start_exit_watch(self, managed: ManagedProcess, process: Any) -> None:
        """Log every exit of this launch and every replacement of its serving child (who asked, code, uptime, RAM)."""

        launched_at = self._launched_at or time.monotonic()
        pid = process.pid

        stop_event = threading.Event()
        self._exit_watch_stop = stop_event
        slice_seconds = min(self._exit_poll_seconds, _EXIT_WATCH_SLICE_SECONDS)

        def watch() -> None:
            known = self._observe_tree(pid)
            last_observed = time.monotonic()
            while True:
                if (
                    stop_event.is_set() or not threading.main_thread().is_alive()
                ) and process.poll() is None:
                    # stop, registry shutdown, or interpreter exit (the main thread is gone while non-daemon
                    # threads are joined): nothing left to log, and a live process must not hold the interpreter
                    return
                try:
                    code = process.wait(timeout=slice_seconds)
                except subprocess.TimeoutExpired:
                    code = None
                except (
                    AttributeError,
                    ValueError,
                    OSError,
                ):  # a closed handle: fall back to polling
                    code = process.poll()
                    stop_event.wait(slice_seconds)
                if code is None and process.poll() is None:
                    if time.monotonic() - last_observed < self._exit_poll_seconds:
                        continue
                    last_observed = time.monotonic()
                if code is None and process.poll() is None:
                    now = self._observe_tree(pid)
                    if known is not None and now is not None and now != known:
                        gone = sorted(set(known) - set(now))
                        new = sorted(set(now) - set(known))
                        if gone:
                            logger.warning(
                                "ComfyUI serving process replaced under the launcher: launcher_pid=%s gone=%s new=%s "
                                "uptime_s=%.0f available_ram_gb=%s stop_requested_by=%s",
                                pid,
                                gone,
                                new,
                                time.monotonic() - launched_at,
                                self.available_ram_gb(),
                                self._stop_requested_by or "nobody",
                            )
                    if now is not None:
                        known = now
                    continue
                requested = self._stop_requested_by
                (logger.info if requested else logger.warning)(
                    "ComfyUI process exited: pid=%s exit_code=%s uptime_s=%.0f available_ram_gb=%s requested_by=%s",
                    pid,
                    code if code is not None else process.poll(),
                    time.monotonic() - launched_at,
                    self.available_ram_gb(),
                    requested or "unexpected (not asked by StableNew)",
                )
                return

        try:
            registry = get_thread_registry()
            registry.spawn(
                target=watch,
                name=f"ComfyExitWatch-{pid}",
                purpose=f"Log the exit of the managed ComfyUI launcher pid {pid}",
            )
            registry.add_shutdown_listener(stop_event.set)
        except (RuntimeError, OSError, ValueError):  # evidence only; never block a launch
            logger.debug("Could not start the ComfyUI exit watcher", exc_info=True)

    def stop(self, *, grace_seconds: float = 5.0, reason: str = "requested") -> bool:
        """Stop the owned child; never waits for a start in progress, which gives up instead."""

        with self._process_lock:
            self._stop_calls += 1
            return self._stop_locked(grace_seconds, reason)

    def _stop_locked(self, grace_seconds: float, reason: str) -> bool:
        global _GLOBAL_COMFY_PROCESS_MANAGER
        if self._stopped:
            return True
        managed = self._managed
        if managed is not None:
            self._stop_requested_by = f"StableNew ({reason})"
            process = managed.process
            managed.stop(grace_seconds=grace_seconds)
            self._last_tails = (managed.stdout_tail(), managed.stderr_tail())
            if process is not None and process.poll() is None:
                return False
            self._exit_watch_stop.set()  # after the exit, so the watcher still logs it
        self._stopped = True
        self._managed = None
        self._running_command = ()
        self._verified_launch_flags = ()
        self._owned_nodes = {}
        self._launch_attention_profile = None
        self._verified_attention_profile = None
        if _GLOBAL_COMFY_PROCESS_MANAGER is self:
            _GLOBAL_COMFY_PROCESS_MANAGER = None
        return True

    @property
    def readiness_timeout_seconds(self) -> float:
        """The wait for ``check_health``: the configured value, raised to the cold-start floor for an owned child."""

        configured = float(self._config.startup_timeout_seconds)
        return max(configured, OWNED_COLD_START_MIN_SECONDS) if self.owns_process else configured

    def _owned_child_exited(self) -> str | None:
        if self.is_running():
            return None
        process = self.process
        code = process.poll() if process is not None else None
        return f"the ComfyUI process StableNew launched exited (return code {code})"

    def _start_progress(self) -> Callable[[], bool]:
        """A check, for one wait, that says whether this launch did any work in the last stall window."""

        pid = self.pid
        previous: Any = None
        changed_at = sampled_at = float("-inf")

        def progressing() -> bool:
            nonlocal previous, changed_at, sampled_at
            now = time.monotonic()
            if now - sampled_at >= _ACTIVITY_SAMPLE_SECONDS:
                sampled_at = now
                activity = None if pid is None else self._observe_activity(pid)
                current = (self.get_stdout_tail(), self.get_stderr_tail(), activity)
                if current != previous:
                    previous, changed_at = current, now
            return now - changed_at < OWNED_START_STALL_SECONDS

        return progressing

    def check_health(self, *, cancel_token: CancelToken | None = None) -> bool:
        base_url = self._configured_base_url()
        options: dict[str, Any] = {}
        if cancel_token is not None:
            options["cancel_token"] = cancel_token
        if self.owns_process:
            options["abort_if"] = self._owned_child_exited
            if not self._became_ready:  # a runtime that already served is warm: the normal limit
                options["still_starting"] = self._start_progress()
                options["max_timeout"] = OWNED_START_MAX_SECONDS
        waiting_since = time.monotonic()
        try:
            ready = wait_for_comfy_ready(
                base_url,
                timeout=self.readiness_timeout_seconds,
                poll_interval=self._config.poll_interval_seconds,
                **options,
            )
        except CancellationError:
            raise
        except Exception as exc:
            if self.owns_process:
                waited = time.monotonic() - waiting_since
                raise ComfyLaunchFailed(
                    self._startup_failure_detail(base_url, exc, waited_seconds=waited)
                ) from exc
            raise
        self._became_ready = self._became_ready or (ready and self.owns_process)
        return ready

    def ensure_running(
        self,
        *,
        required_flags: Sequence[str] = (),
        attention_profile: str | None = None,
        cancel_token: CancelToken | None = None,
    ) -> bool:
        with self._starting(cancel_token):
            previous = self._start_began_at, self._start_token
            self._start_began_at, self._start_token = self._stop_calls, cancel_token
            try:
                return self._ensure_running_locked(required_flags, attention_profile, cancel_token)
            finally:
                self._start_began_at, self._start_token = previous

    def _ensure_running_locked(
        self,
        required_flags: Sequence[str],
        attention_profile: str | None,
        cancel_token: CancelToken | None,
    ) -> bool:
        options = {} if cancel_token is None else {"cancel_token": cancel_token}
        required = workflow_launch_requirements(self.config.command, required_flags)
        if cancel_token is not None:
            cancel_token.check_cancelled()
        if self.is_running():
            self._check_running_flags(required)
            self._check_a14b_running_args(attention_profile)
            if required or attention_profile is not None:
                return self.check_health(**options) and self.is_running()
            try:
                if self.check_health(**options):
                    return True
            except CancellationError:
                raise
            except Exception:
                logger.warning(
                    "Comfy health check raised before start; starting the runtime",
                    exc_info=True,
                )
            if cancel_token is not None:
                cancel_token.check_cancelled()
            with self._process_lock:
                self._check_start_wanted(self._start_began_at or 0)
                self.stop(reason="health check failed")
                self._start_began_at = self._stop_calls  # this start's own stop
        if cancel_token is not None:
            cancel_token.check_cancelled()
        self.start(required_flags=required_flags, attention_profile=attention_profile)
        return self.check_health(**options) and (
            (not required and attention_profile is None) or self.is_running()
        )

    def restart(
        self,
        *,
        wait_ready: bool = True,
    ) -> bool:
        if not self.owns_process:
            return False
        with self._starting(None):
            self.stop(reason="restart")
            self.start()
        if not wait_ready:
            return True
        try:
            return self.check_health()
        except Exception:
            return False

    def _configured_base_url(self) -> str:
        if self._config.base_url:
            return self._config.base_url
        return os.environ.get("STABLENEW_COMFY_BASE_URL", "http://127.0.0.1:8188")

    def _startup_failure_detail(
        self, base_url: str, error: Exception, *, waited_seconds: float
    ) -> str:
        """Return bounded diagnostics for a failed process this manager owns.

        The manager already retains bounded output tails.  Including them here
        preserves the state available at readiness failure before an owner
        releases its process, without discovering or inspecting any external
        runtime.
        """

        process = self.process
        pid = getattr(process, "pid", None)
        return_code = process.poll() if process is not None else None
        if return_code is not None and self._managed is not None:
            self._managed.wait_output_drained(_EXIT_OUTPUT_DRAIN_SECONDS)
        process_state = "alive" if return_code is None else f"exited (return code {return_code})"
        return (
            "Managed ComfyUI did not become ready "
            f"(pid={pid}, process={process_state}, endpoint={base_url}, "
            f"timeout_seconds={self.readiness_timeout_seconds}, waited_seconds={waited_seconds:.0f}): {error}; "
            f"stdout_tail={self._bounded_output_tail(self.get_stdout_tail())!r}; "
            f"stderr_tail={self._bounded_output_tail(self.get_stderr_tail())!r}"
        )

    @staticmethod
    def _bounded_output_tail(lines: list[str]) -> list[str]:
        useful = [text for line in lines if (text := _ANSI_ESCAPE.sub("", line).rstrip())]
        return [line[:240] for line in useful[-10:]]


def get_global_comfy_process_manager() -> ComfyProcessManager | None:
    return _GLOBAL_COMFY_PROCESS_MANAGER


def get_last_comfy_process_manager() -> ComfyProcessManager | None:
    """The registered manager, else the one registered last (its process stopped, able to start again)."""

    return _GLOBAL_COMFY_PROCESS_MANAGER or _LAST_COMFY_PROCESS_MANAGER


def clear_global_comfy_process_manager() -> None:
    global _GLOBAL_COMFY_PROCESS_MANAGER, _LAST_COMFY_PROCESS_MANAGER, _LAST_LAUNCH_CONFIG
    _GLOBAL_COMFY_PROCESS_MANAGER = None
    _LAST_COMFY_PROCESS_MANAGER = None
    _LAST_LAUNCH_CONFIG = None


def _saved_and_environment_launch(settings: Mapping[str, Any]) -> ComfyLaunchFacts:
    """Saved + environment launch evidence; the environment override wins at startup (documented behaviour)."""

    saved = tuple(str(part) for part in settings.get("comfy_command") or [])
    env_command = tuple(
        part for part in os.environ.get("STABLENEW_COMFY_COMMAND", "").split() if part
    )
    return ComfyLaunchFacts(saved_command=saved, environment_command=env_command)


def read_comfy_launch_facts(config_manager: ConfigManager | None = None) -> ComfyLaunchFacts:
    """Saved, environment and active launch evidence for ``src/video/comfy_runtime_setup.py``; reads only.

    The active command and ownership come from the manager this process registered (``ComfyProcessManager`` stays the
    only lifecycle authority); nothing is started, stopped or adopted.
    """

    manager = config_manager or ConfigManager()
    facts = _saved_and_environment_launch(manager.load_settings())
    active = get_global_comfy_process_manager()
    launch_config = active.config if active is not None else _LAST_LAUNCH_CONFIG
    if launch_config is None:
        return facts
    try:
        owns = bool(active is not None and active.owns_process and active.is_running())
        command = tuple(str(part) for part in launch_config.command)
    except Exception:  # noqa: BLE001 - an unreadable launcher is "unknown", never "matches"
        return facts
    return ComfyLaunchFacts(
        saved_command=facts.saved_command,
        environment_command=facts.environment_command,
        active_command=command,
        owns_runtime=owns,
        verified_launch_flags=active.verified_launch_flags if active is not None and owns else (),
        owned_nodes=tuple(active.launched_owned_nodes.items())
        if active is not None and owns
        else (),
    )


def get_registered_comfy_launch_config() -> ComfyProcessConfig | None:
    """The registered launcher's base config, including after its owned child is released."""

    return _LAST_LAUNCH_CONFIG


def build_default_comfy_process_config(
    config_manager: ConfigManager | None = None,
) -> ComfyProcessConfig | None:
    manager = config_manager or ConfigManager()
    raw_settings = manager._load_settings()
    settings = manager.load_settings()
    command = list(_saved_and_environment_launch(settings).effective_command)
    if not command:
        return None
    working_dir = (
        str(os.getenv("STABLENEW_COMFY_WORKDIR") or settings.get("comfy_workdir") or "").strip()
        or None
    )
    if working_dir:
        working_dir = str(Path(working_dir))
    autostart_enabled = raw_settings.get("comfy_autostart_enabled")
    if autostart_enabled is None:
        autostart_enabled = bool(command)
    autostart_env = os.getenv("STABLENEW_COMFY_AUTOSTART")
    if autostart_env is not None:
        autostart_enabled = autostart_env.lower() in {"1", "true", "yes"}
    timeout = float(settings.get("comfy_health_total_timeout_seconds") or 30.0)
    try:
        timeout = float(os.getenv("STABLENEW_COMFY_TIMEOUT", str(timeout)))
    except ValueError:
        pass
    return ComfyProcessConfig(
        command=command,
        working_dir=working_dir,
        autostart_enabled=bool(autostart_enabled),
        base_url=str(
            settings.get("comfy_base_url")
            or os.getenv("STABLENEW_COMFY_BASE_URL")
            or "http://127.0.0.1:8188"
        ),
        startup_timeout_seconds=timeout,
        log_path=_MANAGED_COMFY_LOG_PATH,
    )


__all__ = [
    "ComfyAutostartOff",
    "ComfyProcessConfig",
    "ComfyProcessManager",
    "ComfyStartupError",
    "build_default_comfy_process_config",
    "clear_global_comfy_process_manager",
    "get_global_comfy_process_manager",
    "get_last_comfy_process_manager",
    "read_comfy_launch_facts",
]
