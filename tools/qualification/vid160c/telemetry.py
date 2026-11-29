"""Commit-aware resource telemetry and near-maximum observations for PR-VID-160C adjudication.

Extends ``tools.qualification.vid160b.telemetry``'s GPU/RAM/swap sampling (the sampler that
produced the original PR-VID-160B and first-160C evidence; its own stop rule is likewise now
record-only) with Windows-native system commit-charge and owned-process memory
telemetry (``tools.qualification.vid160c.win_memory``), because ``psutil``-reported "available
physical RAM" is reclaimable-cache-aware and is not the same signal as actual Windows
virtual-memory (commit) exhaustion.

Near-maximum observation marks (owner rule 2026-11-28: recorded, never a stop). The historical
adjudication, PR-VID-170/181 and PR-VID-184R runs used marks 1-3 as a frozen "revised stop rule"
(``CONSECUTIVE_SAMPLES`` samples in a row):

1. system commit >= ``COMMIT_PERCENT_MARK`` of commit limit;
2. system commit headroom < ``COMMIT_HEADROOM_MARK_GB``;
3. available physical RAM < ``RAM_FLOOR_MARK_GB`` (formerly the "emergency responsiveness
   floor" that stopped the run to keep the PC responsive);
4. available physical RAM < ``WARN_RAM_GB`` (the original PR-VID-160B/first-160C threshold,
   already a warning only).

For each mark the sampler records samples / approximate seconds spent past it and the longest
streak, and notes the first time a historical stop condition held. A run fails only on a real
failure: CUDA OOM / Comfy allocation failure or another Comfy error (surfaced by the Comfy HTTP
client), the wall-clock timeout, a process crash/exit, or GPU loss. ``abort_reason()`` is kept for
the ``ComfyClient.wait`` hook and never fires on a resource reading.
"""

from __future__ import annotations

import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from tools.qualification.vid110.monitor import NearMaxCounter
from tools.qualification.vid160c.win_memory import (
    ProcessMemory,
    read_process_memory,
    read_system_commit,
)

# Near-maximum observation marks -- recorded, never a stop (owner rule 2026-11-28).
WARN_RAM_GB = 1.0  # the original PR-VID-160B/first-160C threshold
RAM_FLOOR_MARK_GB = 0.25  # formerly EMERGENCY_RAM_GB, the PC-responsiveness stop floor
COMMIT_PERCENT_MARK = 97.0  # formerly COMMIT_PERCENT_ABORT
COMMIT_HEADROOM_MARK_GB = 1.0  # formerly COMMIT_HEADROOM_ABORT_GB
CONSECUTIVE_SAMPLES = 2  # streak at which the historical rule would have stopped

GPU_QUERY = "memory.used,temperature.gpu,power.draw,utilization.gpu"
TELEMETRY_HEADER = (
    "elapsed_s,vram_mib,temp_c,power_w,util_pct,"
    "ram_available_gb,swap_used_gb,swap_percent,"
    "commit_total_gb,commit_limit_gb,commit_headroom_gb,commit_percent,"
    "comfy_working_set_gb,comfy_private_usage_gb,warn_ram_low"
)


def _gpu_sample() -> tuple[int, float, float, int]:
    out = subprocess.check_output(
        ["nvidia-smi", f"--query-gpu={GPU_QUERY}", "--format=csv,noheader,nounits"],
        text=True,
        timeout=10,
    )
    vram, temp, power, util = (part.strip() for part in out.strip().splitlines()[0].split(","))
    # nvidia-smi can report a decimal temperature ("83.9"); ``int()`` raised on it and silently ended sampling.
    return int(vram), float(temp), float(power), int(util)


def _vram_used_mib() -> int:
    return _gpu_sample()[0]


def _fmt(value: float | None) -> str:
    return "" if value is None else f"{value:.3f}"


@dataclass
class CommitAwarePeaks:
    samples: int = 0
    vram_baseline_mib: int = 0
    vram_peak_mib: int = 0
    ram_available_min_gb: float = 0.0
    swap_used_max_gb: float = 0.0
    swap_percent_max: float = 0.0
    temp_peak_c: float = 0.0
    power_peak_w: float = 0.0
    commit_limit_gb: float = 0.0
    commit_total_peak_gb: float = 0.0
    commit_percent_peak: float = 0.0
    commit_headroom_min_gb: float = 0.0
    comfy_working_set_peak_gb: float = 0.0
    comfy_private_usage_peak_gb: float = 0.0
    sample_interval_s: float = 0.5
    ram_low: NearMaxCounter = field(default_factory=NearMaxCounter)
    ram_floor: NearMaxCounter = field(default_factory=NearMaxCounter)
    commit_percent_near_max: NearMaxCounter = field(default_factory=NearMaxCounter)
    commit_headroom_near_max: NearMaxCounter = field(default_factory=NearMaxCounter)
    warn_ram_low_seen: bool = False
    near_max_first_seen: str = ""  # first time a historical stop condition held (recorded only)

    def as_dict(self) -> dict[str, object]:
        return {
            "samples": self.samples,
            "vram_baseline_mib": self.vram_baseline_mib,
            "vram_peak_mib": self.vram_peak_mib,
            "ram_available_min_gb": self.ram_available_min_gb,
            "swap_used_max_gb": self.swap_used_max_gb,
            "swap_percent_max": self.swap_percent_max,
            "temp_peak_c": self.temp_peak_c,
            "power_peak_w": self.power_peak_w,
            "commit_limit_gb": round(self.commit_limit_gb, 2),
            "commit_total_peak_gb": round(self.commit_total_peak_gb, 2),
            "commit_percent_peak": round(self.commit_percent_peak, 2),
            "commit_headroom_min_gb": round(self.commit_headroom_min_gb, 2),
            "comfy_working_set_peak_gb": round(self.comfy_working_set_peak_gb, 2),
            "comfy_private_usage_peak_gb": round(self.comfy_private_usage_peak_gb, 2),
            "warn_ram_low_seen": self.warn_ram_low_seen,
            **self.ram_low.as_dict("ram_below_warn"),
            **self.ram_floor.as_dict("ram_below_floor"),
            **self.commit_percent_near_max.as_dict("commit_percent_near_max"),
            **self.commit_headroom_near_max.as_dict("commit_headroom_near_max"),
            "near_max_marks": {
                "warn_ram_gb": WARN_RAM_GB,
                "ram_floor_gb": RAM_FLOOR_MARK_GB,
                "commit_percent": COMMIT_PERCENT_MARK,
                "commit_headroom_gb": COMMIT_HEADROOM_MARK_GB,
            },
            "near_max_first_seen": self.near_max_first_seen,
        }


class CommitAwareResourceSampler:
    """Background sampler recording commit-aware resource use and time spent near maximum. Keeps
    the ``abort_reason()`` hook ``tools.qualification.vid110.comfy_client.ComfyClient.wait``
    accepts, which returns ``""`` for every resource reading (owner rule 2026-11-28)."""

    def __init__(
        self, *, comfy_pid: int | None, interval: float = 0.5, log_path: Path | None = None
    ) -> None:
        self.interval = interval
        self._comfy_pid = comfy_pid
        self._log_path = log_path
        self._log = None
        self._t0 = time.monotonic()
        self.peaks = CommitAwarePeaks(sample_interval_s=interval)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def _sample(self) -> None:
        import psutil

        try:
            vram, temp, power, util = _gpu_sample()
        except (OSError, subprocess.SubprocessError, ValueError, IndexError):
            return
        vmem = psutil.virtual_memory()
        smem = psutil.swap_memory()
        available_gb = vmem.available / 1e9
        swap_used_gb = smem.used / 1e9
        swap_percent = float(smem.percent)

        try:
            commit = read_system_commit()
        except OSError:
            commit = None

        proc_mem: ProcessMemory | None = None
        if self._comfy_pid is not None:
            proc_mem = read_process_memory(self._comfy_pid)

        commit_percent = 0.0
        commit_headroom: float | None = None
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

            if peaks.ram_low.observe(available_gb < WARN_RAM_GB, dt) >= CONSECUTIVE_SAMPLES:
                peaks.warn_ram_low_seen = True
            peaks.ram_floor.observe(available_gb < RAM_FLOOR_MARK_GB, dt)

            if commit is not None:
                peaks.commit_limit_gb = commit.commit_limit_gb
                peaks.commit_total_peak_gb = max(peaks.commit_total_peak_gb, commit.commit_total_gb)
                commit_percent = commit.commit_percent
                peaks.commit_percent_peak = max(peaks.commit_percent_peak, commit_percent)
                commit_headroom = commit.commit_headroom_gb
                if (
                    peaks.commit_headroom_min_gb == 0.0
                    or commit_headroom < peaks.commit_headroom_min_gb
                ):
                    peaks.commit_headroom_min_gb = round(commit_headroom, 2)

                peaks.commit_percent_near_max.observe(commit_percent >= COMMIT_PERCENT_MARK, dt)
                peaks.commit_headroom_near_max.observe(
                    commit_headroom < COMMIT_HEADROOM_MARK_GB, dt
                )

            if proc_mem is not None:
                peaks.comfy_working_set_peak_gb = max(
                    peaks.comfy_working_set_peak_gb, proc_mem.working_set_gb
                )
                peaks.comfy_private_usage_peak_gb = max(
                    peaks.comfy_private_usage_peak_gb, proc_mem.private_usage_gb
                )

            if not peaks.near_max_first_seen:
                at = f"at sample {peaks.samples} (recorded, not a stop)"
                if peaks.commit_percent_near_max.streak >= CONSECUTIVE_SAMPLES:
                    peaks.near_max_first_seen = (
                        f"system commit {commit_percent:.1f}% >= {COMMIT_PERCENT_MARK}% of commit "
                        f"limit for {peaks.commit_percent_near_max.streak} consecutive samples {at}"
                    )
                elif peaks.commit_headroom_near_max.streak >= CONSECUTIVE_SAMPLES:
                    peaks.near_max_first_seen = (
                        f"system commit headroom < {COMMIT_HEADROOM_MARK_GB} GB for "
                        f"{peaks.commit_headroom_near_max.streak} consecutive samples "
                        f"(last={commit_headroom:.2f} GB) {at}"
                    )
                elif peaks.ram_floor.streak >= CONSECUTIVE_SAMPLES:
                    peaks.near_max_first_seen = (
                        f"available RAM < {RAM_FLOOR_MARK_GB} GB (former emergency floor) for "
                        f"{peaks.ram_floor.streak} consecutive samples "
                        f"(last={available_gb:.2f} GB) {at}"
                    )
        if self._log is not None:
            self._log.write(
                f"{time.monotonic() - self._t0:.1f},{vram},{temp},{power},{util},"
                f"{available_gb:.2f},{swap_used_gb:.2f},{swap_percent:.1f},"
                f"{_fmt(commit.commit_total_gb if commit else None)},"
                f"{_fmt(commit.commit_limit_gb if commit else None)},"
                f"{_fmt(commit_headroom)},"
                f"{_fmt(commit_percent if commit else None)},"
                f"{_fmt(proc_mem.working_set_gb if proc_mem else None)},"
                f"{_fmt(proc_mem.private_usage_gb if proc_mem else None)},"
                f"{int(available_gb < WARN_RAM_GB)}\n"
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

    def __enter__(self) -> CommitAwareResourceSampler:
        try:
            self.peaks.vram_baseline_mib = _vram_used_mib()
        except (OSError, subprocess.SubprocessError, ValueError):
            self.peaks.vram_baseline_mib = 0
        self.peaks.vram_peak_mib = self.peaks.vram_baseline_mib
        try:
            self.peaks.commit_limit_gb = read_system_commit().commit_limit_gb
        except OSError:
            pass
        if self._log_path is not None:
            self._log_path.parent.mkdir(parents=True, exist_ok=True)
            self._log = self._log_path.open("w", encoding="utf-8")
            self._log.write(TELEMETRY_HEADER + "\n")
        self._t0 = time.monotonic()
        self._thread = threading.Thread(
            target=self._run, name="vid160c-commit-sampler", daemon=True
        )
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        self._sample()
