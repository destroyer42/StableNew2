"""OUTPUT-AND-BACKUP-GAPS: say that the off-PC copy fails, and that the output drive is filling up.

``src/app/job_database_care.py`` calls both on its half-hour pass. They only warn: nothing here holds the queue, deletes
or copies. The texts go to the phone, so they name no path and no drive letter; the app log on the PC has the details.
"""

from __future__ import annotations

import logging

from src.app.backup_notice import OFF_PC, OUTPUT_DRIVE, current_notice, set_notice
from src.utils import disk_floor

logger = logging.getLogger(__name__)

# The outcomes of an off-PC part that mean no copy was made and something is wrong.
_FAILING = {
    "missing": "the folder cannot be reached",
    "low_disk": "too little free space there",
    "limit": "its size limit is reached",
    "failed": "copying failed",
    "no_backup": "no verified backup yet",
}
_UNVERIFIED = "the database failed its check"
# "waiting": the folder is there, but there is nothing to copy yet.
_WORKING = ("made", "recent", "waiting")


class OffPcNotice:
    """Which parts of the off-PC copy fail now. Used from the Tk thread only."""

    def __init__(self) -> None:
        self._failing: dict[str, str] = {}
        self._filling_up = ""

    def note(self, part: str, status: str, *, source_damaged: bool = False) -> None:
        """Take one outcome in. Busy and cancelled say nothing new, so they leave the notice as it is.

        ``source_damaged``: the live file failed its check, so an older copy off the PC does not count as working.
        """

        if status == "off":  # no folder is set: that is a choice, not a failure
            self._failing.clear()
            self._filling_up = ""
        elif status in _FAILING:
            self._failing[part] = _FAILING[status]
        elif status in _WORKING and source_damaged:
            self._failing[part] = _UNVERIFIED
        elif status in _WORKING:
            self._failing.pop(part, None)
        set_notice(self._text(), OFF_PC)

    def note_room(self, filling_up: str) -> None:
        """Warn that the off-PC folder is filling up, or stop warning when the text is empty."""

        self._filling_up = filling_up
        set_notice(self._text(), OFF_PC)

    def _text(self) -> str | None:
        if not self._failing:
            return self._filling_up or None
        parts = "; ".join(f"{part}: {why}" for part, why in self._failing.items())
        text = f"The off-PC copy is failing ({parts}). It is tried again by itself; the app log on the PC says more."
        return f"{text} {self._filling_up}".rstrip()


def check_output_drive(output_dir: str) -> tuple[str, str] | None:
    """Update the output drive's notice; returns what the PC should say when that changed: ``(kind, text)``.

    ``kind`` is ``output_low`` or ``output_ok``. A drive that cannot be read leaves the notice as it was.
    """

    before = current_notice(OUTPUT_DRIVE)
    try:
        text = disk_floor.filling_up(output_dir, warned=bool(before))
    except OSError as exc:
        logger.warning("The free space of the output drive could not be read: %s", exc)
        return None
    set_notice(text, OUTPUT_DRIVE)
    if text and not before:
        return ("output_low", text)
    if before and not text:
        return ("output_ok", "")
    return None
