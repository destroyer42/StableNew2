"""A Forge or ComfyUI that a StableNew which no longer runs left behind (OOM-FIRST-AID).

Looking like ours (a folder, a command line, a port) proves nothing, so the proof is the token StableNew puts in the
environment of each engine it launches: ``<pid of that StableNew>-<unique id>``. An engine is a stray only when it carries
such a token and the StableNew that made the token is gone. An engine of a StableNew that still runs, this one included,
is never a stray, and an engine without a token is never named here.

Finding one stops nothing. ``stop`` is for the operator's confirmed click, and proves everything again first.
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from typing import Any

import psutil  # type: ignore[import-untyped]

from src.utils import process_inspector_v2 as inspector
from src.utils.managed_process import OWNER_TOKEN_ENV

logger = logging.getLogger(__name__)

STOPPED, GONE, FAILED = "stopped", "gone", "failed"
_STOP_WAIT_S = 5.0
_MIB = 1024 * 1024
#: Process start times are compared as read, but two reads may round differently.
_SAME_START_S = 0.01


@dataclass(frozen=True, slots=True)
class StrayEngine:
    engine: str
    pid: int
    #: The process start time: a pid alone may by now belong to another program.
    created: float
    pc_mib: int

    @property
    def label(self) -> str:
        minutes = max(0, round((time.time() - self.created) / 60))
        age = f"{minutes} min" if minutes < 120 else f"{round(minutes / 60)} h"
        return f"{self.engine} left over from an earlier StableNew ({age} old, {self.pc_mib / 1024:.1f} GB PC memory)"


def _engine_of(process: inspector.ProcessInfo) -> str:
    if process.pid == os.getpid() or inspector._is_stablenew_main_process(process.cmdline):
        return ""
    if inspector._is_comfyui_process(process.cmdline, process.cwd):
        return "ComfyUI"
    return "Forge" if inspector._is_webui_process(process.cmdline, process.cwd) else ""


def _token(pid: int) -> str:
    try:
        return str(psutil.Process(pid).environ().get(OWNER_TOKEN_ENV) or "")
    except (psutil.Error, OSError):
        return ""  # unreadable: not proven


def _launcher_is_gone(token: str, created: float) -> bool:
    pid_text, _, unique = token.partition("-")
    if not unique or not pid_text.isdigit() or int(pid_text) == os.getpid():
        return False
    try:
        # A process that started after the engine did not launch it: the pid was used again.
        return float(psutil.Process(int(pid_text)).create_time()) > created + _SAME_START_S
    except psutil.NoSuchProcess:
        return True
    except (psutil.Error, OSError):
        return False


def _groups() -> dict[str, list[tuple[inspector.ProcessInfo, str]]]:
    """Every proven stray engine: launch token -> its processes (a launcher and its child carry the same token)."""

    found: dict[str, list[tuple[inspector.ProcessInfo, str]]] = {}
    for process in inspector.iter_python_processes():
        engine = _engine_of(process)
        if not engine or process.create_time is None:
            continue
        token = _token(process.pid)
        if token and _launcher_is_gone(token, process.create_time):
            found.setdefault(token, []).append((process, engine))
    return found


def _stray(group: list[tuple[inspector.ProcessInfo, str]]) -> StrayEngine:
    process, engine = min(group, key=lambda row: (row[0].create_time or 0.0, row[0].pid))
    size = round(sum(member.rss_mb or 0.0 for member, _engine in group))
    return StrayEngine(engine, process.pid, float(process.create_time or 0.0), size)


def find() -> StrayEngine | None:
    """The largest stray engine, or ``None``. Reads the process list, so never call it from the GUI thread."""

    strays = [_stray(group) for group in _groups().values()]
    return max(strays, key=lambda stray: stray.pc_mib, default=None)


def _open(process: inspector.ProcessInfo) -> Any | None:
    try:
        handle = psutil.Process(process.pid)
        same = abs(float(handle.create_time()) - float(process.create_time or 0.0)) <= _SAME_START_S
        return handle if same else None
    except (psutil.Error, OSError):
        return None


def stop(stray: StrayEngine) -> str:
    """Stop exactly this stray. Pid, start time, token and the launcher's end are all read again first."""

    for group in _groups().values():
        now = _stray(group)
        if now.pid != stray.pid or abs(now.created - stray.created) > _SAME_START_S:
            continue
        handles = [handle for process, _engine in group if (handle := _open(process)) is not None]
        for action in ("terminate", "kill"):
            for handle in handles:
                try:
                    getattr(handle, action)()  # psutil refuses when the pid was used again
                except psutil.NoSuchProcess:
                    continue
                except (psutil.Error, OSError):
                    logger.warning("Stray engine: pid %s could not be stopped", handle.pid)
            _ended, handles = psutil.wait_procs(handles, timeout=_STOP_WAIT_S)
            if not handles:
                break
        logger.warning(
            "STRAY_ENGINE | %s pid=%s: %s",
            stray.engine,
            stray.pid,
            "still running" if handles else "stopped",
        )
        return FAILED if handles else STOPPED
    return GONE


__all__ = ["FAILED", "GONE", "STOPPED", "StrayEngine", "find", "stop"]
