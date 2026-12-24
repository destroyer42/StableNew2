"""Keep a long test process far below 1,024 open files (AUDIT-25).

Tcl's Unix notifier waits with ``select()``, whose set ends at descriptor 1,023. Tk opens its display socket and notifier
pipe once, at the first test that runs an event loop; if they get a higher number, the C library aborts the whole
process ("bit out of range 0 - FD_SETSIZE on fd_set").

Many tests leave a job database for the garbage collector to close. ``pytest-cov`` turns the "unclosed database"
``ResourceWarning`` on; the warning carries the connection, and pytest keeps the arguments of every recorded warning for
the whole session. So under ``--cov`` no such database was ever closed.
"""

from __future__ import annotations

import os
import warnings

import pytest

#: Well above what a healthy process holds, well below the 1,024 that ``select()`` can take.
MAX_OPEN_DESCRIPTORS = 800


@pytest.hookimpl(trylast=True)
def pytest_warning_recorded(warning_message: warnings.WarningMessage) -> None:
    """Let go of the object a ``ResourceWarning`` is about. Runs last, after pytest has written the warning's text."""

    warning_message.source = None


def too_many_descriptors(limit: int = MAX_OPEN_DESCRIPTORS) -> str:
    """What to report when this process holds more than ``limit`` open files; empty when fine or not on Linux."""

    try:
        names = sorted(os.listdir("/proc/self/fd"), key=int)
    except OSError:
        return ""
    if len(names) <= limit:
        return ""
    targets = []
    for name in names[-10:]:
        try:
            targets.append(os.readlink(f"/proc/self/fd/{name}"))
        except OSError:
            continue
    return (
        f"the test process holds {len(names)} open files (limit {limit}); Tk aborts the process near 1,024. "
        "Earlier tests left them open, for example:\n  " + "\n  ".join(targets)
    )
