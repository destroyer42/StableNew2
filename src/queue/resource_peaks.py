# Subsystem: Queue
# Role: Observe peak GPU memory and system RAM while one job runs (IDLE-GPU-100 slice IG-3). Observation only.

"""Peak VRAM and RAM of a job, recorded on its result; never a decision input.

``ResourcePeakObserver.watch()`` samples on a daemon thread while the runner's callable runs and yields a
``ResourcePeaks`` that holds the highest values seen. The runner writes them to the job's result metadata as
``resource_peaks``. Nothing reads them to admit, hold or refuse work: a failed reading is simply absent.

The default VRAM reader asks ``nvidia-smi`` for ``memory.used`` (all GPUs, summed), bounded and windowless; the default
RAM reader is ``psutil``'s used system memory. Both are whole-machine figures, because the work runs in the backend's
process, not the app's. Readers are injectable for tests.
"""

from __future__ import annotations

import logging
import subprocess
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from shutil import which
from typing import Any

logger = logging.getLogger(__name__)

RESULT_KEY = "resource_peaks"
DEFAULT_INTERVAL_S = 2.0
_QUERY_TIMEOUT_S = 3.0

Reader = Callable[[], float | None]


def read_vram_used_mib() -> float | None:
    """GPU memory in use now, in MiB, summed over GPUs; ``None`` when ``nvidia-smi`` cannot answer."""

    executable = which("nvidia-smi")
    if not executable:
        return None
    try:
        completed = subprocess.run(
            [executable, "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=_QUERY_TIMEOUT_S,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    try:
        values = [float(line.strip()) for line in completed.stdout.splitlines() if line.strip()]
    except ValueError:
        return None
    return sum(values) if values else None


def read_ram_used_mib() -> float | None:
    """System memory in use now, in MiB; ``None`` without ``psutil``."""

    try:
        import psutil  # type: ignore[import-untyped]
    except ImportError:
        return None
    try:
        return float(psutil.virtual_memory().used) / (1024 * 1024)
    except Exception:  # noqa: BLE001 - an observation; a failed reading is absent
        return None


class ResourcePeaks:
    """The highest readings seen so far; safe to update from the sampling thread."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.peak_vram_mib: float | None = None
        self.peak_ram_mib: float | None = None
        self.samples = 0

    def record(self, vram_mib: float | None, ram_mib: float | None) -> None:
        with self._lock:
            self.samples += 1
            if vram_mib is not None and (
                self.peak_vram_mib is None or vram_mib > self.peak_vram_mib
            ):
                self.peak_vram_mib = vram_mib
            if ram_mib is not None and (self.peak_ram_mib is None or ram_mib > self.peak_ram_mib):
                self.peak_ram_mib = ram_mib

    def to_dict(self) -> dict[str, Any]:
        with self._lock:
            return {
                "peak_vram_mib": None if self.peak_vram_mib is None else round(self.peak_vram_mib),
                "peak_ram_mib": None if self.peak_ram_mib is None else round(self.peak_ram_mib),
                "samples": self.samples,
                "scope": "machine",
                "observation_only": True,
            }


@dataclass
class ResourcePeakObserver:
    read_vram_mib: Reader = read_vram_used_mib
    read_ram_mib: Reader = read_ram_used_mib
    interval_s: float = DEFAULT_INTERVAL_S

    def _sample(self, peaks: ResourcePeaks) -> None:
        def safe(reader: Reader) -> float | None:
            try:
                return reader()
            except Exception:  # noqa: BLE001 - observation only
                return None

        peaks.record(safe(self.read_vram_mib), safe(self.read_ram_mib))

    @contextmanager
    def watch(self) -> Iterator[ResourcePeaks]:
        """Sample once at the start, then every ``interval_s`` and once more at the end."""

        peaks = ResourcePeaks()
        stop = threading.Event()

        def loop() -> None:
            while not stop.wait(self.interval_s):
                self._sample(peaks)

        self._sample(peaks)
        thread = threading.Thread(target=loop, name="resource-peaks", daemon=True)
        thread.start()
        try:
            yield peaks
        finally:
            stop.set()
            thread.join(timeout=max(1.0, self.interval_s + _QUERY_TIMEOUT_S))
            self._sample(peaks)


__all__ = [
    "RESULT_KEY",
    "ResourcePeakObserver",
    "ResourcePeaks",
    "read_ram_used_mib",
    "read_vram_used_mib",
]
