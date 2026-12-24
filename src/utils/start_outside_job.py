"""Start a program outside the caller's Windows job object, and log how StableNew itself was started.

A desktop app may keep all programs started from it in a job object; Windows ends them with that app, without a clean
shutdown. ``scripts/launch_stablenew.ps1`` handles that for the app, this module for the live updater.
"""

from __future__ import annotations

import base64
import ctypes
import logging
import os
import re
import subprocess
import sys
from collections.abc import Sequence
from ctypes import wintypes
from pathlib import Path
from typing import Any, Protocol

import psutil

logger = logging.getLogger(__name__)

HELPER_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "start_outside_job.ps1"
#: Set by the launcher: "outside: <how>" or "inside: <why>".
START_ROUTE_ENV = "STABLENEW_START_ROUTE"
#: Set to "update" by scripts/update_and_restart.ps1 for the app it starts.
STARTED_BY_ENV = "STABLENEW_STARTED_BY"
#: Every start writes one line with this prefix to the app's log.
START_ROUTE_PREFIX = "Start route: "
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_PYTHON_NAME = re.compile(r"pythonw?(\d+(\.\d+)*)?(\.exe)?$", re.IGNORECASE)
#: A drive, share or home path inside a message from Windows: it can hold the user's name.
_PATH = re.compile(r"""(?:[A-Za-z]:[\\/]|\\\\|/(?:home|Users)/)[^'"]*""")
_route_logged = False
_HELPER_TIMEOUT = 60.0
_CREATE_SUSPENDED = 0x00000004
_CREATE_NO_WINDOW = 0x08000000
_CREATE_BREAKAWAY_FROM_JOB = 0x01000000


class StartedProcess(Protocol):
    def poll(self) -> int | None: ...

    def kill(self) -> None: ...


class _OutsideProcess:
    """A process that is not our child: held through psutil, which never mistakes a reused id for it."""

    def __init__(self, pid: int) -> None:
        self.pid = pid
        self._process: psutil.Process | None
        try:
            self._process = psutil.Process(pid)
        except psutil.NoSuchProcess:
            self._process = None

    def poll(self) -> int | None:
        if self._process is None:
            return -1
        try:
            code = self._process.wait(timeout=0)
        except psutil.TimeoutExpired:
            return None
        return -1 if code is None else int(code)

    def kill(self) -> None:
        if self._process is not None:
            try:
                self._process.kill()
            except psutil.NoSuchProcess:
                pass


def _release_if_outside(process: Any) -> bool:
    """Resume a suspended child that is in no job object; False leaves it suspended."""

    from src.utils.win_jobobject import kernel32, ntdll

    handle = int(process._handle)
    inside = wintypes.BOOL()
    if not kernel32.IsProcessInJob(handle, None, ctypes.byref(inside)) or inside.value:
        return False
    return bool(ntdll.NtResumeProcess(handle) == 0)


def _start_through_windows(argv: Sequence[str], cwd: Path) -> _OutsideProcess:
    command = base64.b64encode(subprocess.list2cmdline(argv).encode("utf-8")).decode("ascii")
    helper = [argv[0], "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass"]
    helper += [
        "-File",
        str(HELPER_SCRIPT),
        "-CommandBase64",
        command,
        "-CommandDirectory",
        str(cwd),
    ]
    try:
        done = subprocess.run(
            helper,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=_HELPER_TIMEOUT,
            creationflags=_CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired as exc:
        raise OSError(f"Windows did not answer within {_HELPER_TIMEOUT:.0f} s") from exc
    answer = done.stdout.strip()
    if done.returncode != 0 or not answer.startswith("pid="):
        raise OSError(
            " ".join((answer or done.stderr).split())[:300] or "no answer from the helper"
        )
    return _OutsideProcess(int(answer.removeprefix("pid=")))


def start_outside_job(
    argv: Sequence[str], *, creationflags: int, cwd: Path
) -> tuple[StartedProcess, str]:
    """Start a hidden PowerShell script (``argv[0]`` is PowerShell) outside every job of this process.

    Returns the process and "", or the process and why it is still in the caller's job. An attempt is created
    suspended and checked before it runs, so a failed one never ran.
    """

    if sys.platform != "win32":
        raise OSError("job objects exist on Windows only")
    try:
        process = subprocess.Popen(
            argv,
            creationflags=creationflags | _CREATE_SUSPENDED | _CREATE_BREAKAWAY_FROM_JOB,
            close_fds=True,
            cwd=str(cwd),
        )
    except PermissionError:
        pass  # the job forbids leaving it
    else:
        if _release_if_outside(process):
            return process, ""
        process.kill()  # it never ran an instruction
        process.wait()
    try:
        return _start_through_windows(argv, cwd), ""
    except OSError as exc:
        reason = str(exc)
    inside = subprocess.Popen(argv, creationflags=creationflags, close_fds=True, cwd=str(cwd))
    return inside, reason


def _process_in_job(pid: int) -> bool | None:
    """Whether the process is in any job object; None when Windows cannot be asked."""

    if sys.platform != "win32":
        return None
    from src.utils.win_jobobject import kernel32

    handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        inside = wintypes.BOOL()
        if not kernel32.IsProcessInJob(handle, None, ctypes.byref(inside)):
            return None
        return bool(inside.value)
    finally:
        kernel32.CloseHandle(handle)


def _start_facts() -> tuple[str, bool | None]:
    """The name of the program that started Python, and whether that start is inside a job object.

    A Windows ``.venv`` starts the real interpreter as a child of its own ``python.exe`` and puts it in a job, so
    both are read from the outermost Python process.
    """

    parent_name = ""
    pid = os.getpid()
    try:
        process = psutil.Process(pid)
        parent = process.parent()
        while parent is not None and _PYTHON_NAME.match(parent.name()):
            process, parent = parent, parent.parent()
        pid = process.pid
        parent_name = parent.name() if parent is not None else ""
    except (psutil.Error, OSError):
        pass
    try:
        inside = _process_in_job(pid)
    except OSError:
        inside = None
    return parent_name, inside


def start_route_line(route: str, started_by: str, parent: str, in_job: bool | None) -> str:
    """The one log line about this start: no user name and no path."""

    if started_by == "update":
        by = "update tool"
    elif route:
        by = "launch script"
    else:
        by = "other"
    route = " ".join(_PATH.sub("<path>", route).split())[:300] or "not through the launcher"
    job = {True: "yes", False: "no", None: "unknown"}[in_job]
    parent = parent.replace("\\", "/").rsplit("/", 1)[-1] or "unknown"
    return f"{START_ROUTE_PREFIX}{route}; started by={by}; parent={parent}; in job object={job}"


def log_start_route() -> None:
    """Say once in the log how StableNew was started, and warn when another program's end would end it."""

    global _route_logged
    # Taken out of the environment: not for the programs this one starts.
    route = os.environ.pop(START_ROUTE_ENV, "")
    started_by = os.environ.pop(STARTED_BY_ENV, "")
    if _route_logged:
        return
    _route_logged = True
    line = start_route_line(route, started_by, *_start_facts())
    if route.startswith("inside:"):
        logger.warning("%s. StableNew is ended when that program closes.", line)
    else:
        logger.info("%s", line)
