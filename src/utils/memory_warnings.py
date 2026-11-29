"""Warn, don't block, for VRAM and RAM numbers (owner decision 2026-11-28).

A production job is never refused or stopped because a GPU-memory or host-RAM figure is below a threshold: the
figure and the old threshold are shown as a warning and the job runs. If it then really runs out of memory, it fails
with that error as it would anyway; ``append_memory_warning`` adds the earlier warning to the failure's message so the
likely cause is clear.
"""

from __future__ import annotations

from collections.abc import Iterable

#: The phrase a failure message gains after a low-memory warning (tests and docs quote it).
FAILURE_PREFIX = "Before it ran, StableNew had warned:"


def memory_failure_note(warnings: Iterable[str]) -> str:
    """The sentence a failure gains, or ``""`` when nothing was warned."""

    unique = tuple(dict.fromkeys(str(text).strip() for text in warnings if str(text or "").strip()))
    return f"{FAILURE_PREFIX} {' '.join(unique)}" if unique else ""


def append_memory_warning(exc: BaseException, warnings: Iterable[str]) -> None:
    """Add the low-memory warning to ``exc``'s message in place; its type and traceback are kept.

    The caller leaves cancellations alone. A ``BaseException`` that is not an ``Exception`` (an interrupt) is never
    touched, and a message that already carries the note is not changed twice."""

    note = memory_failure_note(warnings)
    if not note or not isinstance(exc, Exception):
        return
    if exc.args and isinstance(exc.args[0], str):
        if note not in exc.args[0]:
            exc.args = (f"{exc.args[0]} {note}", *exc.args[1:])
    elif note not in getattr(exc, "__notes__", ()):
        exc.add_note(note)


__all__ = ["FAILURE_PREFIX", "append_memory_warning", "memory_failure_note"]
