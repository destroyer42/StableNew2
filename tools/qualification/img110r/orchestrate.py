"""Fresh-process orchestration, fault capture and matrix reporting for PR-IMG-110R.

    python -m tools.qualification.img110r.orchestrate run --runtime official-staged --level 1
    python -m tools.qualification.img110r.orchestrate matrix

The orchestrator (standard library only) starts *one* run in a fresh child process inside the
disposable environment, bounds it in wall time, records host RAM over the run, terminates only
that child, and records Windows GPU/WHEA/WER events for the run window.  After a CUDA fault, a
vanished process or an unresolved in-flight run it refuses to start another until the machine has
rebooted (or the crash is explicitly acknowledged).

Owner rule (2026-11-28): host RAM is RECORDED, never a stop.  A low reading before the start is
noted and the run starts; RAM near exhaustion during the run is counted and timed (``peaks``
``orchestrator_ram``) and the run continues.  Only the wall-clock bound, the child exiting or
crashing, and CUDA/fault evidence end or fail a run.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from tools.qualification.img110r.common import (
    LEVELS,
    RunRecord,
    classify_failure,
    query_gpu,
)
from tools.qualification.img110r.verdict import decide

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_EVIDENCE = REPO_ROOT / "reports" / "img110r"
DEFAULT_ROOT = Path.home() / "img110r"
STATE_FILE = "state.json"
#: Observation markers only (the former start minimum and the former emergency-kill floor): a reading
#: below one is recorded and timed; neither refuses a start nor terminates a run.
START_RAM_NOTE_GB = 6.0
LOW_RAM_NOTE_GB = 0.4
SUPERVISION_INTERVAL_S = 2.0
BOUNDS = {1: 900, 2: 1500, 3: 2400, 4: 5400}

RUNTIMES: dict[str, dict[str, Any]] = {
    "official-as-shipped": {
        "module": "run_official",
        "env": "venv-ref",
        "args": ["--mode", "as_shipped"],
    },
    "official-staged": {"module": "run_official", "env": "venv-ref", "args": ["--mode", "staged"]},
    "official-staged-swap": {
        "module": "run_official",
        "env": "venv-ref",
        "args": ["--mode", "staged_swap"],
    },
    "diffusers-cuda": {"module": "run_diffusers", "env": "venv-dfz", "args": ["--mode", "cuda"]},
    "diffusers-cpu-offload": {
        "module": "run_diffusers",
        "env": "venv-dfz",
        "args": ["--mode", "cpu_offload"],
    },
    "diffusers-staged": {
        "module": "run_diffusers",
        "env": "venv-dfz",
        "args": ["--mode", "staged"],
    },
    "diffusers-staged-swap": {
        "module": "run_diffusers",
        "env": "venv-dfz",
        "args": ["--mode", "staged_swap"],
    },
    "diffusers-group-leaf": {
        "module": "run_diffusers",
        "env": "venv-dfz",
        "args": ["--mode", "group_leaf"],
    },
}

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


def _boot_time() -> float:
    import psutil

    return round(psutil.boot_time(), 0)


def _state_path(evidence: Path) -> Path:
    return evidence / STATE_FILE


def _load_state(evidence: Path) -> dict[str, Any]:
    path = _state_path(evidence)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _save_state(evidence: Path, state: dict[str, Any]) -> None:
    evidence.mkdir(parents=True, exist_ok=True)
    _state_path(evidence).write_text(json.dumps(state, indent=2), encoding="utf-8")


def preflight(evidence: Path, *, acknowledge_crash: bool) -> dict[str, Any]:
    """Refuse to start on a dirty machine/context; return the baseline that is recorded."""

    import psutil

    state = _load_state(evidence)
    if state.get("in_flight") and not acknowledge_crash:
        raise SystemExit(
            f"run {state['in_flight']} never finished (orchestrator or machine died); "
            "review it, then pass --acknowledge-crash to continue"
        )
    if state.get("reboot_required") and state.get("boot_time") == _boot_time():
        raise SystemExit("a CUDA fault/poisoned context was recorded; reboot before more GPU runs")
    try:
        gpu = query_gpu()
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise SystemExit(f"nvidia-smi is not healthy ({exc}); reboot before more GPU runs") from exc
    free_ram = psutil.virtual_memory().available / 1e9
    # Recorded, not refused: the run starts and its RAM use is measured.
    return {
        "vram_used_mib": gpu.vram_used_mib,
        "vram_total_mib": gpu.vram_total_mib,
        "temp_c": gpu.temp_c,
        "ram_available_gb": round(free_ram, 1),
        "ram_below_start_marker": free_ram < START_RAM_NOTE_GB,
    }


@dataclass
class RamWatch:
    """Host available RAM over one run: the low, and how long it sat below the near-exhaustion marker.

    Recording only.  A reading below the marker counts toward ``low_seconds`` until the next reading.
    """

    low_marker_gb: float = LOW_RAM_NOTE_GB
    samples: int = 0
    min_available_gb: float | None = None
    low_samples: int = 0
    low_seconds: float = 0.0
    longest_low_s: float = 0.0
    _last_mono: float | None = None
    _last_low: bool = False
    _low_since: float | None = None

    def observe(self, available_gb: float, now: float) -> None:
        if self._last_mono is not None and self._last_low:
            self.low_seconds += now - self._last_mono
        low = available_gb < self.low_marker_gb
        self.samples += 1
        self.min_available_gb = (
            available_gb
            if self.min_available_gb is None
            else min(self.min_available_gb, available_gb)
        )
        if low:
            self.low_samples += 1
            self._low_since = self._low_since if self._low_since is not None else now
            self.longest_low_s = max(self.longest_low_s, now - self._low_since)
        else:
            self._low_since = None
        self._last_mono, self._last_low = now, low

    def as_dict(self) -> dict[str, Any]:
        return {
            "low_marker_gb": self.low_marker_gb,
            "samples": self.samples,
            "ram_available_min_gb": None
            if self.min_available_gb is None
            else round(self.min_available_gb, 2),
            "low_samples": self.low_samples,
            "low_seconds": round(self.low_seconds, 1),
            "longest_low_s": round(self.longest_low_s, 1),
            "recording_only": True,
        }


class _Child(Protocol):
    def poll(self) -> int | None: ...


def supervise(
    process: _Child,
    *,
    bound: float,
    began: float,
    read_available_gb: Callable[[], float],
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    interval: float = SUPERVISION_INTERVAL_S,
) -> tuple[bool, RamWatch]:
    """Wait for the child, ending early only at the wall-clock ``bound``; host RAM is recorded throughout.

    Returns ``(timed_out, ram_watch)``.  A child that exits (success or crash) ends supervision.
    """

    watch = RamWatch()
    while process.poll() is None:
        sleep(interval)
        now = clock()
        if now - began > bound:
            return True, watch
        watch.observe(read_available_gb(), now)
    return False, watch


def _next_run_id(evidence: Path, runtime: str, level: int, tag: str) -> str:
    base = f"L{level}-{runtime}{'-' + tag if tag else ''}"
    existing = sorted(evidence.glob(f"{base}-r*.json"))
    return f"{base}-r{len(existing) + 1}"


def run_one(args: argparse.Namespace) -> int:
    import psutil

    evidence: Path = args.evidence_dir
    spec = RUNTIMES[args.runtime]
    baseline = preflight(evidence, acknowledge_crash=args.acknowledge_crash)
    python = args.root / spec["env"] / "Scripts" / "python.exe"
    run_id = _next_run_id(evidence, args.runtime, args.level, args.tag)
    command = [
        str(python),
        "-m",
        f"tools.qualification.img110r.{spec['module']}",
        *spec["args"],
        "--level",
        str(args.level),
        "--out-dir",
        str(evidence),
        "--run-id",
        run_id,
    ]
    if args.vram_cap_mib:
        command += ["--vram-cap-mib", str(args.vram_cap_mib)]
    if spec["module"] == "run_diffusers":
        command += ["--max-seq", args.max_seq]
    bound = args.bound_seconds or BOUNDS[args.level]
    state = _load_state(evidence)
    state.update(in_flight=run_id, boot_time=_boot_time(), reboot_required=False)
    _save_state(evidence, state)

    window_start = datetime.now()
    log_path = evidence / f"{run_id}.log"
    began = time.monotonic()
    print(f"[{run_id}] start bound={bound}s baseline={baseline}", flush=True)
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(  # noqa: S603 - fixed argv, disposable qualification env
            command, cwd=REPO_ROOT, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL
        )
        timed_out, ram_watch = supervise(
            process,
            bound=bound,
            began=began,
            read_available_gb=lambda: psutil.virtual_memory().available / 1e9,
        )
        if process.poll() is None:  # only our own child is ever terminated
            process.terminate()
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=30)
    wall = round(time.monotonic() - began, 1)
    result_path = evidence / f"{run_id}.json"
    if result_path.exists():
        record = RunRecord.read(result_path)
    else:
        spec_level = LEVELS[args.level]
        record = RunRecord(
            run_id=run_id,
            runtime=args.runtime,
            family="official" if args.runtime.startswith("official") else "diffusers",
            level=args.level,
            width=spec_level.width,
            height=spec_level.height,
            preset=spec_level.preset,
            steps=0,
            stage="created",
        )
    record.timed_out = timed_out
    record.peaks["orchestrator_ram"] = ram_watch.as_dict()
    if ram_watch.low_samples:
        record.notes.append(
            f"host RAM below {ram_watch.low_marker_gb} GB for {ram_watch.low_seconds:.0f}s "
            f"(min {ram_watch.as_dict()['ram_available_min_gb']} GB); recorded, the run was not stopped"
        )
    record.notes.append(f"wall {wall}s, exit {process.returncode}, baseline {baseline}")
    if not record.success and not record.exception_type:
        record.exception_type = "Timeout" if timed_out else "ProcessExit"
        record.exception = (
            f"bound {bound}s reached at stage {record.stage}"
            if timed_out
            else f"process exited {process.returncode} at stage {record.stage} without a record"
        )
    time.sleep(3)
    record.fault_events = fault_events_since(window_start)
    try:
        after = query_gpu()
        record.notes.append(f"post-run VRAM used {after.vram_used_mib} MiB, temp {after.temp_c} C")
        healthy = True
    except (OSError, subprocess.SubprocessError, ValueError):
        record.notes.append("post-run nvidia-smi FAILED (GPU lost?)")
        healthy = False
    record.classification = classify_failure(record)
    if record.fault_events and record.classification == "success":
        record.notes.append("success, but fault-class events were logged in the run window")
    record.write(result_path)
    stop = record.context_poisoned or not healthy or bool(record.fault_events)
    state.update(in_flight=None, reboot_required=stop, boot_time=_boot_time())
    _save_state(evidence, state)
    print(
        f"[{run_id}] {record.classification} stage={record.stage} wall={wall}s "
        f"faults={len(record.fault_events)} stop={stop}",
        flush=True,
    )
    if stop:
        print("STOP: reboot before further CUDA inference.", file=sys.stderr)
    return 0 if record.success else 1


def load_records(evidence: Path) -> list[RunRecord]:
    records = []
    for path in sorted(evidence.glob("L*-r*.json")):
        try:
            records.append(RunRecord.read(path))
        except (TypeError, json.JSONDecodeError):
            continue
    return records


def matrix(evidence: Path) -> int:
    records = load_records(evidence)
    header = (
        "run", "runtime", "res", "preset", "class", "load_s", "1st_step_s", "gen_s",
        "vramPeak", "torchRes", "privMiB", "ramMin", "temp", "faults",
    )  # fmt: skip
    print(" | ".join(header))
    for r in records:
        t, p = r.timing, r.peaks
        print(
            " | ".join(
                str(x)
                for x in (
                    r.run_id, r.runtime, f"{r.width}x{r.height}", r.preset, r.classification or "?",
                    t.get("load_s", "-"), t.get("first_step_seconds", "-"), t.get("generate_total_s", "-"),
                    p.get("vram_used_mib", "-"), p.get("torch_max_reserved_mib", "-"),
                    p.get("proc_private_mib", "-"), p.get("ram_available_min_gb", "-"),
                    p.get("temp_c", "-"), len(r.fault_events),
                )
            )
        )  # fmt: skip
    print(json.dumps(decide(records).as_dict(), indent=2))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run")
    run.add_argument("--runtime", choices=sorted(RUNTIMES), required=True)
    run.add_argument("--level", type=int, choices=sorted(LEVELS), required=True)
    run.add_argument("--max-seq", choices=("default", "fit"), default="fit")
    run.add_argument("--vram-cap-mib", type=int)
    run.add_argument("--bound-seconds", type=int)
    run.add_argument("--tag", default="")
    run.add_argument("--acknowledge-crash", action="store_true")
    run.add_argument(
        "--root", type=Path, default=DEFAULT_ROOT, help="folder holding venv-ref/venv-dfz"
    )
    run.add_argument("--evidence-dir", type=Path, default=DEFAULT_EVIDENCE)
    report = sub.add_parser("matrix")
    report.add_argument("--evidence-dir", type=Path, default=DEFAULT_EVIDENCE)
    args = parser.parse_args()
    if args.command == "run":
        return run_one(args)
    return matrix(args.evidence_dir)


if __name__ == "__main__":
    raise SystemExit(main())
