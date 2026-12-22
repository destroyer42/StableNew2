"""Start a program outside the caller's Windows job object, and log how StableNew itself was started.

A desktop app may keep all programs started from it in a job object; Windows ends them with that app, without a clean
shutdown. ``scripts/launch_stablenew.ps1`` handles that for the app, this module for the live updater.
"""

from __future__ import annotations

import base64
import ctypes
import logging
import os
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


def log_start_route() -> None:
    """Say in the log how StableNew was started, and warn when another program's end would end it."""

    route = os.environ.pop(START_ROUTE_ENV, "")  # not for the programs this one starts
    if route.startswith("inside:"):
        logger.warning("Start route: %s. StableNew is ended when that program closes.", route)
    else:
        logger.info("Start route: %s", route or "not through the launcher; job object not checked")
