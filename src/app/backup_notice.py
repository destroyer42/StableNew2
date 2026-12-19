"""BACKUP-C-ONLY-NOTICE: the one line the PC and the phone show while the backup has stayed on C: only for 48 hours.

``src/app/job_database_care.py`` sets it after every pass; ``src/app/live_update_remote.py`` puts it in ``pc_status``
(the phone's status line) and the desktop reads it from here. A plain module-level value behind a lock: set from the
care worker thread, read from the sync thread.
"""

from __future__ import annotations

import threading

_lock = threading.Lock()
_notice: str | None = None


def set_notice(text: str | None) -> None:
    global _notice
    with _lock:
        _notice = text or None


def current_notice() -> str | None:
    with _lock:
        return _notice
