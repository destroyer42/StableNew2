"""Conservative host-memory readiness for the FLUX.2 Klein profile (PR-IMG-116).

PR-IMG-115 proved the GPU fit but severe host-memory pressure on the only qualified machine: the
Forge process tree's private memory peaked near 26 GiB and available RAM fell to ~0 during the lazy
model load. The *total* physical RAM of the qualified machine class (32e9 bytes) was a hard failure
until the owner's 2026-11-28 decision ("remove all RAM blocking effects, only warn and run anyway",
superseding the earlier Q3 choice to keep it a block): below it the job is warned about at Queue and
dispatch, then runs, and a real out-of-memory failure names the warning. Currently available RAM is
recorded as evidence only: no floor exists because IMG-115 captured no trustworthy pre-dispatch
baseline to derive one from.

This is a read-only probe. It does not schedule, lease, free or kill anything, and it is not a
generic resource manager (PR-IMG-130 / scheduler work is out of scope).
"""

from __future__ import annotations

import ctypes
import logging
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from src.image_backends.exact_model_profile import ForgeExactModelProfile

logger = logging.getLogger(__name__)

_GB = 1e9


@dataclass(frozen=True, slots=True)
class HostMemorySnapshot:
    total_bytes: int
    available_bytes: int
    #: Windows commit headroom (commit limit - commit total); ``None`` where unsupported.
    commit_headroom_bytes: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "total_physical_gb": round(self.total_bytes / _GB, 2),
            "available_physical_gb": round(self.available_bytes / _GB, 2),
            "commit_headroom_gb": (
                None
                if self.commit_headroom_bytes is None
                else round(self.commit_headroom_bytes / _GB, 2)
            ),
        }


@dataclass(frozen=True, slots=True)
class KleinReadiness:
    snapshot: HostMemorySnapshot
    min_total_ram_bytes: int = 0
    #: Total RAM below the qualified host class: a warning the job runs anyway with, never a refusal.
    warnings: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            **self.snapshot.as_dict(),
            "available_ram_policy": "observational only; no floor",
            "total_ram_threshold_gb": round(self.min_total_ram_bytes / _GB, 2),
            "total_ram_policy": "warn and run (owner decision 2026-11-28)",
            "warnings": list(self.warnings),
        }


class _PerformanceInformation(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_ulong),
        ("CommitTotal", ctypes.c_size_t),
        ("CommitLimit", ctypes.c_size_t),
        ("CommitPeak", ctypes.c_size_t),
        ("PhysicalTotal", ctypes.c_size_t),
        ("PhysicalAvailable", ctypes.c_size_t),
        ("SystemCache", ctypes.c_size_t),
        ("KernelTotal", ctypes.c_size_t),
        ("KernelPaged", ctypes.c_size_t),
        ("KernelNonpaged", ctypes.c_size_t),
        ("PageSize", ctypes.c_size_t),
        ("HandleCount", ctypes.c_ulong),
        ("ProcessCount", ctypes.c_ulong),
        ("ThreadCount", ctypes.c_ulong),
    ]


def _commit_headroom_bytes() -> int | None:
    if sys.platform != "win32":
        return None
    try:
        info = _PerformanceInformation()
        info.cb = ctypes.sizeof(info)
        if not ctypes.windll.psapi.GetPerformanceInfo(ctypes.byref(info), info.cb):  # type: ignore[attr-defined,unused-ignore]
            return None
        return int(max(0, info.CommitLimit - info.CommitTotal) * info.PageSize)
    except Exception:
        logger.debug("Commit headroom is unavailable", exc_info=True)
        return None


def read_host_memory() -> HostMemorySnapshot:
    import psutil

    memory = psutil.virtual_memory()
    return HostMemorySnapshot(
        total_bytes=int(memory.total),
        available_bytes=int(memory.available),
        commit_headroom_bytes=_commit_headroom_bytes(),
    )


def check_klein_host_memory(
    profile: ForgeExactModelProfile,
    *,
    probe: Callable[[], HostMemorySnapshot] = read_host_memory,
) -> KleinReadiness:
    """The host readings, with a warning (never a refusal) below the 32-GB-class total RAM."""

    snapshot = probe()
    warnings: tuple[str, ...] = ()
    if snapshot.total_bytes < profile.min_total_ram_bytes:
        warnings = (klein_host_memory_warning(profile, snapshot.total_bytes),)
        logger.warning("%s Host memory readings: %s", warnings[0], snapshot.as_dict())
    return KleinReadiness(
        snapshot=snapshot, min_total_ram_bytes=profile.min_total_ram_bytes, warnings=warnings
    )


def klein_host_memory_warning(profile: ForgeExactModelProfile, total_bytes: int) -> str:
    """Operator text: what is low, the old threshold, and that the job runs anyway."""

    return (
        f"Low host RAM: this PC has {total_bytes / _GB:.1f} GB of physical RAM, below the "
        f"{profile.min_total_ram_bytes / _GB:.0f} GB host class {profile.display_name} was qualified on "
        "(the old threshold). The job runs anyway; loading may be slow, and if it runs out of memory, "
        "close other programs or choose another model."
    )


__all__ = [
    "HostMemorySnapshot",
    "KleinReadiness",
    "check_klein_host_memory",
    "klein_host_memory_warning",
    "read_host_memory",
]
