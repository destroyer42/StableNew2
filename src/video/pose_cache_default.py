"""Whether the Animate-2 "Pose cache" choice starts on, for the desktop and the phone alike.

On when this PC has room for it: the RAM class declared in ``config/declared_host.json`` is 64 GB, or, with
no readable declaration, the machine measures at least 56 GiB. A choice already recorded on a job or a
phone draft wins over this default. The file is read when asked for, never at import.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Final

import psutil

RAM_CLASS_64GB: Final = "ram_64gb"
UNKNOWN: Final = "unknown"
#: What a 64 GB PC measures is a little under 64 GiB (63.8 here); 48 GB PCs stay well below this.
MIN_MEASURED_GIB: Final = 56


def declared_ram_class(host_file: Path | None = None) -> str:
    """The declared ``ram.host_class``, or "unknown" for a missing or unreadable file or class."""

    path = host_file or Path(__file__).resolve().parents[2] / "config" / "declared_host.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8"))["ram"]["host_class"]
    except (OSError, ValueError, KeyError, TypeError):
        return UNKNOWN
    return value if isinstance(value, str) and value else UNKNOWN


def pose_cache_default(
    *, host_file: Path | None = None, total_ram_bytes: int | None = None
) -> bool:
    """The starting value of the Pose cache choice on this host."""

    declared = declared_ram_class(host_file)
    if declared != UNKNOWN:
        return declared == RAM_CLASS_64GB
    if total_ram_bytes is None:
        total_ram_bytes = psutil.virtual_memory().total
    return total_ram_bytes >= MIN_MEASURED_GIB * 1024**3
