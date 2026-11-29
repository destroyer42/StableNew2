"""Resource telemetry for the PR-VID-160B probe: host-RAM / swap near-maximum observations.

Extends the PR-VID-110/150 GPU-sampler concept (``tools/qualification/vid110/monitor.py``) with
closer host-memory observation, since host RAM is this probe's principal identified risk
(PR-VID-160A Gate D). Samples roughly every 0.5s and flushes each row immediately so a hard
failure still leaves a telemetry trail.

Near-maximum observation marks (owner rule 2026-11-28: recorded, never a stop). The historical
PR-VID-160B and first PR-VID-160C runs used these same marks as a frozen safety-stop rule:

- available physical RAM < ``LOW_RAM_MARK_GB`` for ``LOW_RAM_MARK_CONSECUTIVE`` consecutive
  samples; OR
- swap/pagefile usage >= ``HIGH_SWAP_MARK_PERCENT`` while available RAM is also below
  ``LOW_RAM_MARK_GB``.

The sampler now only counts how many samples / seconds each reading spent past its mark (and the
longest streak), and notes the first time the old rule's condition was met. A run fails only on a
real failure: CUDA OOM / Comfy allocation failure or another Comfy error (surfaced by the Comfy
HTTP client), the wall-clock timeout, a process crash/exit, or GPU loss. ``abort_reason()`` is kept
for the ``ComfyClient.wait`` hook and never fires on a resource reading.
"""

from __future__ import annotations

import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from tools.qualification.vid110.monitor import NearMaxCounter

LOW_RAM_MARK_GB = 1.0  # near-maximum observation mark (historically a stop)
LOW_RAM_MARK_CONSECUTIVE = 2  # streak at which the historical rule would have stopped
HIGH_SWAP_MARK_PERCENT = 90.0  # near-maximum observation mark, together with low RAM

GPU_QUERY = "memory.used,temperature.gpu,power.draw,utilization.gpu"
TELEMETRY_HEADER = (
    "elapsed_s,vram_mib,temp_c,power_w,util_pct,ram_available_gb,swap_used_gb,swap_percent"
)


@dataclass
class ProbePeaks:
    samples: int = 0
    vram_baseline_mib: int = 0
    vram_peak_mib: int = 0
    ram_available_min_gb: float = 0.0
    swap_used_max_gb: float = 0.0
    swap_percent_max: float = 0.0
    temp_peak_c: int = 0
    power_peak_w: float = 0.0
    sample_interval_s: float = 0.5
    ram_near_max: NearMaxCounter = field(default_factory=NearMaxCounter)
    swap_near_max: NearMaxCounter = field(default_factory=NearMaxCounter)
    near_max_first_seen: str = ""  # first time a historical stop condition held (recorded only)

    @property
    def low_ram_consecutive(self) -> int:
        return self.ram_near_max.streak

    def as_dict(self) -> dict[str, float | int | str]:
        return {
            "samples": self.samples,
            "vram_baseline_mib": self.vram_baseline_mib,
            "vram_peak_mib": self.vram_peak_mib,
            "ram_available_min_gb": self.ram_available_min_gb,
            "swap_used_max_gb": self.swap_used_max_gb,
            "swap_percent_max": self.swap_percent_max,
            "temp_peak_c": self.temp_peak_c,
            "power_peak_w": self.power_peak_w,
            "ram_near_max_mark_gb": LOW_RAM_MARK_GB,
            **self.ram_near_max.as_dict("ram_near_max"),
            "swap_near_max_mark_percent": HIGH_SWAP_MARK_PERCENT,
            **self.swap_near_max.as_dict("swap_near_max"),
            "near_max_first_seen": self.near_max_first_seen,
        }


def _gpu_sample() -> tuple[int, int, float, int]:
    out = subprocess.check_output(
        ["nvidia-smi", f"--query-gpu={GPU_QUERY}", "--format=csv,noheader,nounits"],
        text=True,
        timeout=10,
    )
    vram, temp, power, util = (part.strip() for part in out.strip().splitlines()[0].split(","))
    return int(vram), int(temp), float(power), int(util)


def _vram_used_mib() -> int:
    return _gpu_sample()[0]


class ProbeResourceSampler:
    """Background sampler recording host-RAM/swap use and time spent near maximum.

    ``abort_reason`` can still be passed to ``ComfyClient.wait``; it returns ``""`` for every
    resource reading (owner rule 2026-11-28), so a run at maximum usage keeps going.
    """

    def __init__(self, interval: float = 0.5, *, log_path: Path | None = None) -> None:
        self.interval = interval
        self._log_path = log_path
        self._log = None
        self._t0 = time.monotonic()
        self.peaks = ProbePeaks(sample_interval_s=interval)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def _sample(self) -> None:
        import psutil

        try:
            vram, temp, power, _util = _gpu_sample()
        except (OSError, subprocess.SubprocessError, ValueError, IndexError):
            return
        vmem = psutil.virtual_memory()
        smem = psutil.swap_memory()
        available_gb = vmem.available / 1e9
        swap_used_gb = smem.used / 1e9
        swap_percent = float(smem.percent)

        with self._lock:
            peaks = self.peaks
            dt = peaks.sample_interval_s
            peaks.samples += 1
            peaks.vram_peak_mib = max(peaks.vram_peak_mib, vram)
            peaks.temp_peak_c = max(peaks.temp_peak_c, temp)
            peaks.power_peak_w = max(peaks.power_peak_w, power)
            peaks.swap_used_max_gb = max(peaks.swap_used_max_gb, round(swap_used_gb, 2))
            peaks.swap_percent_max = max(peaks.swap_percent_max, swap_percent)
            if peaks.ram_available_min_gb == 0.0 or available_gb < peaks.ram_available_min_gb:
                peaks.ram_available_min_gb = round(available_gb, 2)
            ram_low = available_gb < LOW_RAM_MARK_GB
            ram_streak = peaks.ram_near_max.observe(ram_low, dt)
            swap_streak = peaks.swap_near_max.observe(
                ram_low and swap_percent >= HIGH_SWAP_MARK_PERCENT, dt
            )
            if not peaks.near_max_first_seen:
                if ram_streak >= LOW_RAM_MARK_CONSECUTIVE:
                    peaks.near_max_first_seen = (
                        f"available RAM < {LOW_RAM_MARK_GB} GB for {ram_streak} consecutive "
                        f"samples (last={available_gb:.2f} GB) at sample {peaks.samples}"
                    )
                elif swap_streak:
                    peaks.near_max_first_seen = (
                        f"swap {swap_percent:.0f}% (>= {HIGH_SWAP_MARK_PERCENT}%) while available "
                        f"RAM {available_gb:.2f} GB (< {LOW_RAM_MARK_GB} GB) at sample "
                        f"{peaks.samples}"
                    )
        if self._log is not None:
            self._log.write(
                f"{time.monotonic() - self._t0:.1f},{vram},{temp},{power},{_util},"
                f"{available_gb:.2f},{swap_used_gb:.2f},{swap_percent:.1f}\n"
            )
            self._log.flush()

    def abort_reason(self) -> str:
        """Always ``""``: resource readings are recorded, never a stop (owner rule 2026-11-28)."""

        return ""

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            self._sample()
        if self._log is not None:
            self._log.close()
            self._log = None

    def __enter__(self) -> ProbeResourceSampler:
        try:
            self.peaks.vram_baseline_mib = _vram_used_mib()
        except (OSError, subprocess.SubprocessError, ValueError):
            self.peaks.vram_baseline_mib = 0
        self.peaks.vram_peak_mib = self.peaks.vram_baseline_mib
        if self._log_path is not None:
            self._log_path.parent.mkdir(parents=True, exist_ok=True)
            self._log = self._log_path.open("w", encoding="utf-8")
            self._log.write(TELEMETRY_HEADER + "\n")
        self._t0 = time.monotonic()
        self._thread = threading.Thread(target=self._run, name="vid160b-sampler", daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        self._sample()
