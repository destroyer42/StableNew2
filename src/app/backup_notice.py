"""The short warning lines the PC sets and the phone's status line shows, one per subject.

``src/app/job_database_care.py`` and ``src/app/storage_notices.py`` set them: the backup has stayed on C: only for 48
hours (BACKUP-C-ONLY-NOTICE), the off-PC copy fails, the output drive is filling up (OUTPUT-AND-BACKUP-GAPS).
``src/app/live_update_remote.py`` puts them in ``pc_status``. Plain module-level values behind a lock: set from the care
worker or the Tk thread, read from the sync thread.
"""

from __future__ import annotations

import threading

C_ONLY = "c_only"
OFF_PC = "off_pc"
OUTPUT_DRIVE = "output_drive"
#: The order they are shown in. The phone contract takes at most three lines (``pc_status.notices``).
SUBJECTS = (C_ONLY, OFF_PC, OUTPUT_DRIVE)

_lock = threading.Lock()
_notices: dict[str, str] = {}


def set_notice(text: str | None, subject: str = C_ONLY) -> None:
    if subject not in SUBJECTS:
        raise ValueError(f"unknown notice subject: {subject}")
    with _lock:
        if text:
            _notices[subject] = text
        else:
            _notices.pop(subject, None)


def current_notice(subject: str = C_ONLY) -> str | None:
    with _lock:
        return _notices.get(subject)


def current_notices() -> list[str]:
    with _lock:
        return [_notices[subject] for subject in SUBJECTS if subject in _notices]
