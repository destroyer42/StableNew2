"""The free space every model download must leave on its drive, checked before the first byte.

Call ``require_room`` (or ``refusal``) wherever this repository's own code starts a model download. ``filling_up`` uses
the same floor to warn about the output drive; it refuses nothing. Standard library only.
"""

from __future__ import annotations

import logging
import shutil
from collections.abc import Callable
from pathlib import Path

logger = logging.getLogger(__name__)

GIB = 1024**3
#: Why 100: the models drive was down to 115 GB free on 17 December 2026 with about 112 GB of downloads planned, and
#: rendering, job output and the Hugging Face cache all need room on it too. Counted as Windows shows GB (1024^3 bytes).
FLOOR_BYTES = 100 * GIB
#: A drive that was warned about must have this much more than the floor before the warning goes, so it does not flicker.
CLEAR_BYTES = 5 * GIB


class DiskFloorRefused(RuntimeError):
    """A download was not started; the message is the plain reason."""


def _free_bytes(folder: Path) -> int:
    return shutil.disk_usage(folder).free


def _gb(size: int) -> str:
    return f"{size / GIB:.1f} GB"


def _drive_and_free(
    target: str | Path, free_bytes: Callable[[Path], int] | None
) -> tuple[Path, int]:
    # resolve() follows junctions, so the drive measured is the one the bytes really land on.
    path = Path(target).expanduser().resolve()
    existing = next((folder for folder in (path, *path.parents) if folder.is_dir()), path)
    return path, (free_bytes or _free_bytes)(existing)


def filling_up(
    target: str | Path,
    *,
    warned: bool = False,
    free_bytes: Callable[[Path], int] | None = None,
) -> str:
    """The warning that the drive of the output folder ``target`` is under the floor, or ``""``.

    ``warned`` says the warning is up already. The text names no drive and no path: it also goes to the phone.
    """

    _path, free = _drive_and_free(target, free_bytes)
    if free >= FLOOR_BYTES + (CLEAR_BYTES if warned else 0):
        return ""
    return (
        f"The drive for the output files is filling up: {_gb(free)} free. Free some space so that at least "
        f"{(FLOOR_BYTES + CLEAR_BYTES) // GIB} GB is free; new results cannot be saved once it is full."
    )


def refusal(
    target: str | Path,
    size_bytes: int | None = None,
    *,
    free_bytes: Callable[[Path], int] | None = None,
) -> str:
    """Why a download into ``target`` must not start, or ``""`` when it may.

    ``size_bytes`` is what is still to be fetched; ``None`` when unknown, so only the free space is checked.
    """

    path, free = _drive_and_free(target, free_bytes)
    needed = size_bytes or 0
    if free - needed >= FLOOR_BYTES:
        if size_bytes is None:
            logger.info(
                "Download size unknown; only the free space was checked (%s free).", _gb(free)
            )
        return ""
    need = (
        "the download size is unknown, so only the free space was checked"
        if size_bytes is None
        else f"this download needs {_gb(size_bytes)}"
    )
    return (
        f"Download not started: drive {path.drive or path.anchor} has {_gb(free)} free, {need}, "
        f"and {FLOOR_BYTES // GIB} GB must stay free. Free at least "
        f"{_gb(FLOOR_BYTES + needed - free)} and try again."
    )


def require_room(target: str | Path, size_bytes: int | None = None) -> None:
    """Raise ``DiskFloorRefused`` when a download into ``target`` would leave less than the floor."""

    reason = refusal(target, size_bytes)
    if reason:
        raise DiskFloorRefused(reason)
