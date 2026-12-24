"""What a managed ComfyUI start needs: its launch configuration, its typed failures and its locks."""

from __future__ import annotations

import os
import re
import threading
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.controller.runtime_state import CancelToken
from src.video.comfy_runtime_setup import ComfyLaunchFacts

# A start waiting for another start to end looks at its cancel token this often.
_START_LOCK_SLICE_SECONDS = 0.1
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

    def __init__(
        self,
        message: str = "This workflow requires a StableNew-owned ComfyUI, but automatic start is off.",
    ) -> None:
        super().__init__(message)


class ComfyProcessExited(RuntimeError):
    """The owned ComfyUI exited under a submitted prompt (typed for the queue's backend containment)."""


def saved_and_environment_launch(settings: Mapping[str, Any]) -> ComfyLaunchFacts:
    """Saved + environment launch evidence; the environment override wins at startup (documented behaviour)."""

    saved = tuple(str(part) for part in settings.get("comfy_command") or [])
    env_command = tuple(
        part for part in os.environ.get("STABLENEW_COMFY_COMMAND", "").split() if part
    )
    return ComfyLaunchFacts(saved_command=saved, environment_command=env_command)


def bounded_output_tail(lines: list[str]) -> list[str]:
    """The last useful lines of a child's output, without colour codes."""

    useful = [text for line in lines if (text := _ANSI_ESCAPE.sub("", line).rstrip())]
    return [line[:240] for line in useful[-10:]]


def startup_failure_detail(
    manager: Any, managed: Any, base_url: str, error: Exception, *, waited_seconds: float
) -> str:
    """Bounded diagnostics for a ComfyUI ``manager`` owns that failed to get ready.

    Read before the manager releases ``managed``, its process, whose output tails end with it. Nothing outside that
    launch is looked for or inspected.
    """

    process = manager.process
    pid = getattr(process, "pid", None)
    return_code = process.poll() if process is not None else None
    if return_code is not None and managed is not None:
        managed.wait_output_drained(_EXIT_OUTPUT_DRAIN_SECONDS)
    process_state = "alive" if return_code is None else f"exited (return code {return_code})"
    return (
        "Managed ComfyUI did not become ready "
        f"(pid={pid}, process={process_state}, endpoint={base_url}, "
        f"timeout_seconds={manager.readiness_timeout_seconds}, waited_seconds={waited_seconds:.0f}): {error}; "
        f"stdout_tail={bounded_output_tail(manager.get_stdout_tail())!r}; "
        f"stderr_tail={bounded_output_tail(manager.get_stderr_tail())!r}"
    )


def manager_base_url(manager: Any) -> str:
    """The address the manager's ComfyUI answers on, or an empty string."""

    config = getattr(manager, "config", None) or getattr(manager, "_config", None)
    return str(getattr(config, "base_url", "") or "").strip()


def attach_only(manager: Any, required_flags: Sequence[str]) -> bool:
    """Whether StableNew may only use a ComfyUI started by hand: automatic start is off and none of its own runs.

    A job that needs launch flags cannot use that one and is refused (``ComfyAutostartOff``).
    """

    config = getattr(manager, "config", None)
    if (
        not isinstance(config, ComfyProcessConfig)
        or config.autostart_enabled
        or manager.is_running()
    ):
        return False
    if required_flags:
        raise ComfyAutostartOff()
    return True


class StartControl:
    """Two re-entrant locks, always taken in this order.

    The start lock lets one start run at a time and is held through the readiness wait, which can take minutes.
    ``process_lock`` covers only the moments in which the child is created or stopped. A stop takes just the second one,
    so a cancel or the application's close never waits for a start; a start that was overtaken by a stop gives up
    instead of launching again.
    """

    def __init__(self) -> None:
        self._start_lock = threading.RLock()
        self.process_lock = threading.RLock()
        self._stop_calls = 0
        # The start in progress: the stop count it began with, and its cancel token.
        self._began_at: int | None = None
        self._token: CancelToken | None = None

    @contextmanager
    def starting(self, cancel_token: CancelToken | None = None) -> Iterator[None]:
        """Hold the start lock; a cancelled caller stops waiting for it. A nested start belongs to the outer one."""

        while not self._start_lock.acquire(timeout=_START_LOCK_SLICE_SECONDS):
            if cancel_token is not None:
                cancel_token.check_cancelled()
        try:
            outermost = self._began_at is None
            if outermost:
                self._began_at, self._token = self._stop_calls, cancel_token
            try:
                yield
            finally:
                if outermost:
                    self._began_at, self._token = None, None
        finally:
            self._start_lock.release()

    def note_stop(self) -> None:
        """A stop was asked for. The caller holds the process lock."""

        self._stop_calls += 1

    def own_stop_done(self) -> None:
        """The last stop was this start's own, so the start goes on. The caller holds both locks."""

        self._began_at = self._stop_calls

    def check_wanted(self) -> None:
        """Refuse to launch after a stop or cancel that came during this start. The caller holds both locks."""

        if self._token is not None:
            self._token.check_cancelled()
        if self._stop_calls != self._began_at:
            raise ComfyLaunchFailed("ComfyUI was stopped while it was starting")


__all__ = [
    "ComfyAutostartOff",
    "ComfyLaunchFailed",
    "ComfyProcessConfig",
    "ComfyProcessExited",
    "ComfyStartupError",
    "StartControl",
    "attach_only",
    "bounded_output_tail",
    "manager_base_url",
    "saved_and_environment_launch",
    "startup_failure_detail",
]
