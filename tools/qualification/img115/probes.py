"""Observation-only probes for the owned-Forge drivers: GPU telemetry and the Windows fault events.

Moved from the retired PR-IMG-110R harness. Nothing here stops a run; it only records.
"""

from __future__ import annotations

import json
import subprocess
import threading
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

# --------------------------------------------------------------------------- telemetry

GPU_QUERY = (
    "memory.used,memory.total,temperature.gpu,power.draw,clocks.gr,utilization.gpu,"
    "clocks_event_reasons.active"
)
TELEMETRY_HEADER = (
    "elapsed_s,vram_used_mib,temp_c,power_w,gpu_mhz,util_pct,throttle_hex,"
    "proc_private_mib,ram_available_gb,stage"
)


def mib(value: float) -> float:
    return round(value / (1024 * 1024), 2)


@dataclass(frozen=True)
class GpuSample:
    vram_used_mib: int
    vram_total_mib: int
    temp_c: int
    power_w: float
    gpu_mhz: int
    util_pct: int
    throttle: int


def parse_gpu_line(line: str) -> GpuSample:
    fields = [part.strip() for part in line.split(",")]
    used, total, temp, power, clock, util, throttle = fields[:7]
    return GpuSample(
        int(used), int(total), int(temp), float(power), int(clock), int(util), int(throttle, 16)
    )


def query_gpu() -> GpuSample:
    out = subprocess.check_output(
        ["nvidia-smi", f"--query-gpu={GPU_QUERY}", "--format=csv,noheader,nounits"],
        text=True,
        timeout=10,
    )
    return parse_gpu_line(out.strip().splitlines()[0])


@dataclass
class Peaks:
    samples: int = 0
    vram_used_mib: int = 0
    proc_private_mib: float = 0.0
    ram_available_min_gb: float = 0.0
    temp_c: int = 0
    power_w: float = 0.0
    util_pct: int = 0
    throttle_seen: int = 0
    gpu_mhz_min_busy: int = 0

    def as_dict(self) -> dict[str, Any]:
        record = asdict(self)
        record["throttle_seen"] = hex(self.throttle_seen)
        return record


class Telemetry:
    """Background sampler: driver VRAM, process/system RAM, GPU health.

    Every row is flushed so a hard reset still leaves a trail on disk.
    """

    def __init__(self, log_path: Path, interval: float = 0.5) -> None:
        self.log_path = log_path
        self.interval = interval
        self.peaks = Peaks()
        self.stage = "init"
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._log: Any = None
        self._t0 = time.monotonic()

    def _sample(self) -> None:
        import psutil

        try:
            gpu = query_gpu()
        except (OSError, subprocess.SubprocessError, ValueError, IndexError):
            return
        process = psutil.Process()
        private = mib(getattr(process.memory_info(), "private", process.memory_info().rss))
        available = psutil.virtual_memory().available / 1e9
        peaks = self.peaks
        peaks.samples += 1
        peaks.vram_used_mib = max(peaks.vram_used_mib, gpu.vram_used_mib)
        peaks.proc_private_mib = max(peaks.proc_private_mib, private)
        peaks.temp_c = max(peaks.temp_c, gpu.temp_c)
        peaks.power_w = max(peaks.power_w, gpu.power_w)
        peaks.util_pct = max(peaks.util_pct, gpu.util_pct)
        peaks.throttle_seen |= gpu.throttle
        if gpu.util_pct > 50 and (
            peaks.gpu_mhz_min_busy == 0 or gpu.gpu_mhz < peaks.gpu_mhz_min_busy
        ):
            peaks.gpu_mhz_min_busy = gpu.gpu_mhz
        if peaks.ram_available_min_gb == 0.0 or available < peaks.ram_available_min_gb:
            peaks.ram_available_min_gb = round(available, 2)
        if self._log is not None:
            self._log.write(
                f"{time.monotonic() - self._t0:.1f},{gpu.vram_used_mib},{gpu.temp_c},{gpu.power_w},"
                f"{gpu.gpu_mhz},{gpu.util_pct},{gpu.throttle:#x},"
                f"{private:.0f},{available:.2f},{self.stage}\n"
            )
            self._log.flush()

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            self._sample()

    def __enter__(self) -> Telemetry:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log = self.log_path.open("w", encoding="utf-8")
        self._log.write(TELEMETRY_HEADER + "\n")
        self._t0 = time.monotonic()
        self._thread = threading.Thread(target=self._run, name="img115-telemetry", daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        self._sample()
        if self._log is not None:
            self._log.close()
            self._log = None


# ------------------------------------------------------------------------------ fault events

_EVENT_SCRIPT = r"""
$start = [datetime]::Parse('{start}')
$found = @()
$found += Get-WinEvent -FilterHashtable @{{LogName='System'; StartTime=$start;
    ProviderName='nvlddmkm','Display','Microsoft-Windows-WHEA-Logger'}} -ErrorAction SilentlyContinue
$found += Get-WinEvent -FilterHashtable @{{LogName='System'; StartTime=$start; Id=41}} -ErrorAction SilentlyContinue
$found += Get-WinEvent -FilterHashtable @{{LogName='Application'; StartTime=$start;
    ProviderName='Windows Error Reporting'}} -ErrorAction SilentlyContinue |
    Where-Object {{ $_.Message -match 'LiveKernelEvent|nvlddmkm|python' }}
$found | Sort-Object TimeCreated | ForEach-Object {{
    [pscustomobject]@{{ time=$_.TimeCreated.ToString('s'); provider=$_.ProviderName; id=$_.Id;
        message=(($_.Message -split "`n")[0]) }} }} | ConvertTo-Json -Compress
"""


def fault_events_since(start: datetime) -> list[dict[str, Any]]:
    """GPU/WHEA/reset/WER events logged since ``start`` (empty list when the log is quiet)."""

    script = _EVENT_SCRIPT.format(start=start.strftime("%Y-%m-%dT%H:%M:%S"))
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return [{"provider": "orchestrator", "message": f"event query failed: {exc}"}]
    if not out:
        return []
    parsed = json.loads(out)
    return parsed if isinstance(parsed, list) else [parsed]
