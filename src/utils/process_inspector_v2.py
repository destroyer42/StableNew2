"""Utilities for inspecting and describing Python processes."""

from __future__ import annotations

import shutil
import subprocess
import threading
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from src.utils.logging_helpers_v2 import PROCESS_LOG_PREFIX, format_cmdline

try:
    import psutil  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover - pip install required by Phase 0
    psutil = None

REPO_ROOT = Path(__file__).resolve().parents[2]
_PYTHON_EXECUTABLES = {
    "python",
    "python.exe",
    "pythonw.exe",
    "py.exe",
    "python3",
    "python3.exe",
}
_KNOWN_SCRIPT_NAMES = {"gui_run_packs.py", "launch_webui.py"}
_ENV_PREFIX = "STABLENEW_"
_SIGNIFICANT_MAIN_PROCESS_RSS_MB = 64.0
_PROCESS_SCAN_LOCK = threading.RLock()
_VSCODE_PROCESS_NAMES = {"code", "code.exe"}
_VSCODE_MARKERS = (
    ".vscode\\extensions",
    ".vscode/extensions",
    "ms-python.",
    "pylance",
    "mypy-type-checker",
    "lsp_server.py",
    "debugpy",
    "pythonfiles/lib/python/debugpy",
    "pythonfiles\\lib\\python\\debugpy",
)


@dataclass(frozen=True)
class ProcessInfo:
    pid: int
    parent_pid: int | None
    name: str | None
    cmdline: tuple[str, ...]
    cwd: str | None
    create_time: float | None
    rss_mb: float | None
    env_markers: tuple[str, ...]


@contextmanager
def hold_process_scan_lock() -> Iterator[None]:
    """Serialize psutil process enumeration on Windows-sensitive paths."""

    with _PROCESS_SCAN_LOCK:
        yield


def iter_python_processes() -> Iterator[ProcessInfo]:
    """Yield lightweight info for every Python process psutil can observe."""
    if psutil is None:
        return

    # Only the name is read for every process. On Windows each ppid lookup walks the whole process table, so reading it
    # for all of them took 8-10 s on a PC with 500 processes. Do NOT include "cmdline" or "environ" in either read.
    detail_attrs = ("ppid", "cwd", "create_time")

    with hold_process_scan_lock():
        for proc in psutil.process_iter(attrs=("pid", "name")):
            try:
                info = proc.info
            except (psutil.NoSuchProcess, psutil.ZombieProcess, psutil.AccessDenied):
                continue
            except Exception:
                continue

            # Name check (best-effort)
            raw_name = info.get("name") or ""
            name_lower = raw_name.lower()
            if name_lower not in _PYTHON_EXECUTABLES:
                continue

            pid = int(info.get("pid") or 0)
            try:
                info = proc.as_dict(attrs=detail_attrs)
            except (psutil.Error, OSError):
                continue
            parent_pid = _safe_int(info.get("ppid"))

            # cmdline (guarded; may throw WinError 87 / AccessDenied)
            cmdline: tuple[str, ...]
            try:
                raw_cmd = proc.cmdline()
                cmdline = tuple(str(part) for part in (raw_cmd or []) if part)
            except (psutil.NoSuchProcess, psutil.ZombieProcess, psutil.AccessDenied, OSError):
                continue
            except Exception:
                continue

            if not cmdline:
                continue

            # cwd/create_time from safe info (guarded conversion)
            cwd_val = info.get("cwd")
            cwd = str(cwd_val) if cwd_val else None
            create_time = _safe_float(info.get("create_time"))
            rss_mb = None
            try:
                memory_info = proc.memory_info()
                rss_mb = round(float(getattr(memory_info, "rss", 0.0) or 0.0) / (1024 * 1024), 1)
            except (psutil.NoSuchProcess, psutil.ZombieProcess, psutil.AccessDenied, OSError):
                rss_mb = None
            except Exception:
                rss_mb = None

            # Decide whether to attempt environ().
            # Only do this if cwd/cmdline already looks like it might be ours.
            env_markers: tuple[str, ...] = ()
            looks_stablenew = _shares_repo_path(cwd) or _matches_known_script(cmdline)
            if looks_stablenew:
                try:
                    env = proc.environ()
                except (psutil.NoSuchProcess, psutil.ZombieProcess, psutil.AccessDenied, OSError):
                    env = None
                except Exception:
                    env = None
                env_markers = _collect_env_markers(env)

            yield ProcessInfo(
                pid=pid,
                parent_pid=parent_pid,
                name=raw_name or None,
                cmdline=cmdline,
                cwd=cwd,
                create_time=create_time,
                rss_mb=rss_mb,
                env_markers=env_markers,
            )


def iter_stablenew_like_processes() -> Iterator[ProcessInfo]:
    """Return Python processes that look like they belong to StableNew."""

    processes = list(iter_python_processes())
    if not processes:
        return

    processes_by_pid = {process.pid: process for process in processes}
    anchor_pids: set[int] = set()

    for process in processes:
        is_main_process = _is_stablenew_main_process(process.cmdline)
        is_known_script = _matches_known_script(process.cmdline)
        has_env_markers = bool(process.env_markers)
        shares_repo_path = _shares_repo_path(process.cwd)
        if not (shares_repo_path or is_main_process or is_known_script or has_env_markers):
            continue
        if _is_vscode_related_process(process) and not (is_main_process or is_known_script):
            continue
        anchor_pids.add(process.pid)

    if not anchor_pids:
        return

    for process in processes:
        if process.pid in anchor_pids:
            yield process
            continue
        if _is_vscode_related_process(process):
            continue
        if _has_anchor_ancestor(process, anchor_pids, processes_by_pid):
            yield process


def format_process_brief(process: ProcessInfo) -> str:
    """Render a short informational string for the GUI log."""

    segments = [PROCESS_LOG_PREFIX, "inspector", f"pid={process.pid}"]
    if process.parent_pid:
        segments.append(f"ppid={process.parent_pid}")
    if process.name:
        segments.append(f"name={process.name}")
    segments.append(f'cmd="{format_cmdline(process.cmdline)}"')
    if process.cwd:
        segments.append(f'cwd="{process.cwd}"')
    if process.create_time:
        uptime = max(0.0, time.time() - process.create_time)
        segments.append(f"uptime={int(uptime)}s")
    if process.rss_mb is not None:
        segments.append(f"rss_mb={process.rss_mb:.1f}")
    if process.env_markers:
        segments.append(f"env={','.join(process.env_markers)}")
    return " ".join(segments)


def collect_gpu_snapshot() -> dict[str, object] | None:
    """Best-effort GPU snapshot via nvidia-smi when available."""

    nvidia_smi = shutil.which("nvidia-smi")
    if not nvidia_smi:
        return None
    command = [
        nvidia_smi,
        "--query-gpu=index,name,utilization.gpu,memory.total,memory.used,memory.free,temperature.gpu",
        "--format=csv,noheader,nounits",
    ]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
    except Exception:
        return None
    if result.returncode != 0 or not result.stdout.strip():
        return None

    devices: list[dict[str, object]] = []
    for line in result.stdout.splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) < 7:
            continue
        try:
            devices.append(
                {
                    "index": int(parts[0]),
                    "name": parts[1],
                    "utilization_gpu_pct": float(parts[2]),
                    "memory_total_mb": float(parts[3]),
                    "memory_used_mb": float(parts[4]),
                    "memory_free_mb": float(parts[5]),
                    "temperature_c": float(parts[6]),
                }
            )
        except Exception:
            continue
    if not devices:
        return None
    return {"provider": "nvidia-smi", "devices": devices}


# (nvidia-smi query field, record key) pairs. The first block is the original contract; the second block is
# additive evidence for narrowing unexplained device loss (throttle reasons, link ceiling, memory-controller load).
_SURVIVOR_BASE_FIELDS: tuple[tuple[str, str], ...] = (
    ("index", "index"),
    ("name", "name"),
    ("utilization.gpu", "utilization_gpu_pct"),
    ("memory.total", "memory_total_mb"),
    ("memory.used", "memory_used_mb"),
    ("temperature.gpu", "temperature_c"),
    ("power.draw", "power_draw_w"),
    ("power.limit", "power_limit_w"),
    ("clocks.gr", "graphics_clock_mhz"),
    ("clocks.mem", "memory_clock_mhz"),
    ("pstate", "pstate"),
    ("pcie.link.gen.current", "pcie_link_generation"),
    ("pcie.link.width.current", "pcie_link_width"),
)
_SURVIVOR_EXTRA_FIELDS: tuple[tuple[str, str], ...] = (
    ("utilization.memory", "utilization_memory_pct"),
    ("pcie.link.gen.max", "pcie_link_generation_max"),
    ("pcie.link.width.max", "pcie_link_width_max"),
    ("clocks_throttle_reasons.active", "throttle_reasons_active"),
    ("fan.speed", "fan_speed_pct"),
)
_SURVIVOR_TEXT_KEYS = frozenset({"name", "pstate", "throttle_reasons_active"})
_SURVIVOR_INT_KEYS = frozenset(
    {"index", "pcie_link_generation", "pcie_link_width", "pcie_link_generation_max", "pcie_link_width_max"}
)


@dataclass(frozen=True)
class GpuQueryResult:
    """One ``nvidia-smi`` observation: the snapshot, or why there is none.

    ``status`` is ``ok``, ``gpu_lost`` (the driver reports the device is gone), ``no_devices``, ``timeout``,
    ``no_nvidia_smi``, ``nonzero_exit`` or ``error``. An absent snapshot is an observation about the query, not
    proof about the GPU unless the status says ``gpu_lost``.
    """

    snapshot: dict[str, object] | None
    status: str
    detail: str = ""


def _classify_nvidia_smi_failure(text: str, returncode: int | None) -> str:
    lowered = text.lower()
    if "gpu is lost" in lowered or "unable to determine the device handle" in lowered:
        return "gpu_lost"
    if "no devices were found" in lowered:
        return "no_devices"
    return "nonzero_exit" if returncode else "no_devices"


def _run_survivor_query(
    nvidia_smi: str, fields: tuple[tuple[str, str], ...], timeout_s: float
) -> subprocess.CompletedProcess[str]:
    query = ",".join(name for name, _key in fields)
    return subprocess.run(
        [nvidia_smi, f"--query-gpu={query}", "--format=csv,noheader,nounits"],
        capture_output=True,
        text=True,
        timeout=max(0.1, float(timeout_s)),
        check=False,
    )


def query_gpu_survivor_snapshot(*, timeout_s: float = 1.0) -> GpuQueryResult:
    """Observe the GPU through ``nvidia-smi`` and say why when nothing is returned.

    Observational only: it invokes ``nvidia-smi`` and reads host available memory. Falls back to the original field
    set if a driver rejects an additive field, so extra evidence can never remove the base evidence.
    """

    nvidia_smi = shutil.which("nvidia-smi")
    if not nvidia_smi:
        return GpuQueryResult(None, "no_nvidia_smi")
    fields = _SURVIVOR_BASE_FIELDS + _SURVIVOR_EXTRA_FIELDS
    try:
        result = _run_survivor_query(nvidia_smi, fields, timeout_s)
        if result.returncode != 0 and "not a valid field" in f"{result.stdout}{result.stderr}".lower():
            fields = _SURVIVOR_BASE_FIELDS
            result = _run_survivor_query(nvidia_smi, fields, timeout_s)
    except subprocess.TimeoutExpired:
        return GpuQueryResult(None, "timeout")
    except Exception as exc:
        return GpuQueryResult(None, "error", type(exc).__name__)

    combined = " ".join(f"{result.stdout} {result.stderr}".split())
    keys = tuple(key for _name, key in fields)
    devices: list[dict[str, object]] = []
    if result.returncode == 0:
        for line in result.stdout.splitlines():
            values = [value.strip() for value in line.split(",")]
            if len(values) != len(keys):
                continue
            device: dict[str, object] = {}
            for key, value in zip(keys, values, strict=True):
                if value.upper() in {"N/A", "[N/A]", ""}:
                    device[key] = None
                elif key in _SURVIVOR_TEXT_KEYS:
                    device[key] = value
                else:
                    try:
                        device[key] = int(float(value)) if key in _SURVIVOR_INT_KEYS else float(value)
                    except ValueError:
                        device[key] = None
            devices.append(device)
    if not devices:
        return GpuQueryResult(None, _classify_nvidia_smi_failure(combined, result.returncode), combined[:200])

    host_available_memory_mb: float | None = None
    if psutil is not None:
        try:
            host_available_memory_mb = round(psutil.virtual_memory().available / (1024 * 1024), 1)
        except Exception:
            pass
    snapshot: dict[str, object] = {
        "provider": "nvidia-smi",
        "devices": devices,
        "host_available_memory_mb": host_available_memory_mb,
    }
    return GpuQueryResult(snapshot, "ok", "" if fields is not _SURVIVOR_BASE_FIELDS else "base_fields_only")


def collect_gpu_survivor_snapshot(*, timeout_s: float = 1.0) -> dict[str, object] | None:
    """Return compact best-effort metrics for durable GPU incident telemetry.

    This is deliberately observational: it only invokes ``nvidia-smi`` and
    reads host available memory.  Callers must treat missing values as unknown,
    never as evidence that a GPU or process was absent. Use ``query_gpu_survivor_snapshot`` when the reason for a
    missing snapshot matters.
    """

    return query_gpu_survivor_snapshot(timeout_s=timeout_s).snapshot


def _independent_process_tree_roots(
    candidates: Sequence[ProcessInfo], processes: Sequence[ProcessInfo]
) -> list[int]:
    """Count matching authorities by ancestry, retaining uncertain ancestry as roots.

    Non-matching observed processes can bridge matching parent/descendant PIDs.
    Missing ancestors never imply a relationship; cyclic ancestry is not safe
    evidence for merging candidates.
    """
    by_pid = {proc.pid: proc for proc in processes}
    matching_pids = {proc.pid for proc in candidates}
    roots = []
    for proc in candidates:
        parent_pid = proc.parent_pid
        visited = {proc.pid}
        matching_ancestor = False
        while parent_pid is not None:
            if parent_pid in visited:
                matching_ancestor = False
                break
            visited.add(parent_pid)
            parent = by_pid.get(parent_pid)
            if parent is None:
                break
            matching_ancestor |= parent_pid in matching_pids
            parent_pid = parent.parent_pid
        if not matching_ancestor:
            roots.append(proc.pid)
    return sorted(roots)


def collect_process_risk_snapshot(
    *,
    rss_mb_threshold: float = 512.0,
    age_s_threshold: float = 300.0,
) -> dict[str, object]:
    """Summarize suspicious StableNew-adjacent Python process state."""

    processes = list(iter_stablenew_like_processes())
    now = time.time()
    main_processes = [proc for proc in processes if _is_stablenew_main_process(proc.cmdline)]
    significant_main_processes = [
        proc
        for proc in main_processes
        if proc.rss_mb is None or proc.rss_mb >= _SIGNIFICANT_MAIN_PROCESS_RSS_MB
    ]
    webui_processes = [proc for proc in processes if _is_webui_process(proc.cmdline, proc.cwd)]
    comfy_processes = [proc for proc in processes if _is_comfyui_process(proc.cmdline, proc.cwd)]
    main_tree_roots = _independent_process_tree_roots(significant_main_processes, processes)
    webui_tree_roots = _independent_process_tree_roots(webui_processes, processes)
    comfy_tree_roots = _independent_process_tree_roots(comfy_processes, processes)

    suspicious: list[dict[str, object]] = []
    affects_status = False
    for proc in processes:
        reasons: list[str] = []
        age_s = max(0.0, now - proc.create_time) if proc.create_time else None
        is_main_process = _is_stablenew_main_process(proc.cmdline)
        is_webui_process = _is_webui_process(proc.cmdline, proc.cwd)
        is_comfy_process = _is_comfyui_process(proc.cmdline, proc.cwd)
        if (
            proc.rss_mb is not None
            and proc.rss_mb >= rss_mb_threshold
            and not is_main_process
            and not is_webui_process
            and not is_comfy_process
        ):
            reasons.append(f"high_rss_{int(rss_mb_threshold)}mb_plus")
        if age_s is not None and age_s >= age_s_threshold and _is_pytest_process(proc.cmdline):
            reasons.append("stale_pytest_process")
        if len(main_tree_roots) > 1 and proc in significant_main_processes:
            reasons.append("duplicate_stablenew_main")
        if len(webui_tree_roots) > 1 and is_webui_process:
            reasons.append("duplicate_webui_process")
        # Named only: ``status`` refuses or degrades jobs, and a second ComfyUI does not do that today.
        affects_status = affects_status or bool(reasons)
        if len(comfy_tree_roots) > 1 and is_comfy_process:
            reasons.append("duplicate_comfy_process")
        if not reasons:
            continue
        suspicious.append(
            {
                "pid": proc.pid,
                "parent_pid": proc.parent_pid,
                "rss_mb": proc.rss_mb,
                "age_s": round(age_s, 1) if age_s is not None else None,
                "cmd": format_cmdline(proc.cmdline),
                "cwd": proc.cwd,
                "reasons": reasons,
            }
        )

    status = "normal"
    if affects_status:
        status = "warning"
    if len(main_tree_roots) > 1 or len(webui_tree_roots) > 1:
        status = "critical"

    return {
        "status": status,
        "stablenew_like_count": len(processes),
        "main_process_count": len(main_processes),
        "significant_main_process_count": len(significant_main_processes),
        "significant_main_tree_count": len(main_tree_roots),
        "significant_main_tree_roots": main_tree_roots,
        "webui_process_count": len(webui_processes),
        "webui_runtime_tree_count": len(webui_tree_roots),
        "webui_runtime_tree_roots": webui_tree_roots,
        "comfy_process_count": len(comfy_processes),
        "comfy_runtime_tree_count": len(comfy_tree_roots),
        "comfy_runtime_tree_roots": comfy_tree_roots,
        "suspicious_processes": suspicious,
    }


def _collect_env_markers(env: Mapping[str, str] | None) -> tuple[str, ...]:
    if not env:
        return ()
    markers: list[str] = []
    for key, value in env.items():
        try:
            if str(key).startswith(_ENV_PREFIX):
                markers.append(f"{key}={value}")
        except Exception:
            continue
    return tuple(markers)


def _matches_known_script(cmdline: Sequence[str]) -> bool:
    lowered = {part.lower() for part in cmdline}
    for script in _KNOWN_SCRIPT_NAMES:
        if any(script in part for part in lowered):
            return True
    return False


def _is_stablenew_main_process(cmdline: Sequence[str]) -> bool:
    rendered = " ".join(part.lower() for part in cmdline)
    return "-m src.main" in rendered or "\\src\\main.py" in rendered or "/src/main.py" in rendered


def _is_vscode_related_process(process: ProcessInfo) -> bool:
    name = (process.name or "").lower()
    if name in _VSCODE_PROCESS_NAMES:
        return True

    rendered_cmd = " ".join(part.lower() for part in process.cmdline)
    if rendered_cmd and any(marker in rendered_cmd for marker in _VSCODE_MARKERS):
        return True

    cwd = (process.cwd or "").lower()
    if cwd and (".vscode\\extensions" in cwd or ".vscode/extensions" in cwd):
        return True

    return False


def _has_anchor_ancestor(
    process: ProcessInfo,
    anchor_pids: set[int],
    processes_by_pid: Mapping[int, ProcessInfo],
) -> bool:
    parent_pid = process.parent_pid
    visited: set[int] = set()
    while parent_pid is not None and parent_pid not in visited:
        if parent_pid in anchor_pids:
            return True
        visited.add(parent_pid)
        parent = processes_by_pid.get(parent_pid)
        if parent is None:
            return False
        parent_pid = parent.parent_pid
    return False


def _is_webui_process(cmdline: Sequence[str], cwd: str | None) -> bool:
    rendered = " ".join(part.lower() for part in cmdline)
    return (
        "stable-diffusion-webui" in rendered
        or " launch.py" in rendered
        or (cwd or "").lower().find("stable-diffusion-webui") >= 0
    )


def _is_comfyui_process(cmdline: Sequence[str], cwd: str | None) -> bool:
    rendered = " ".join(part.lower() for part in cmdline)
    lowered_cwd = (cwd or "").lower()
    return (
        "comfyui" in rendered
        or "\\main.py" in rendered
        and "comfy" in rendered
        or "/main.py" in rendered
        and "comfy" in rendered
        or "comfyui" in lowered_cwd
    )


def _is_pytest_process(cmdline: Sequence[str]) -> bool:
    rendered = " ".join(part.lower() for part in cmdline)
    return "pytest" in rendered


def _shares_repo_path(cwd: str | None) -> bool:
    if not cwd:
        return False
    try:
        cwd_path = Path(cwd).resolve()
    except Exception:
        return False
    return REPO_ROOT == cwd_path or REPO_ROOT in cwd_path.parents


def _safe_float(value: object | None) -> float | None:
    try:
        if value is None:
            return None
        if not isinstance(value, (int, float, str)):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _safe_int(value: object | None) -> int | None:
    try:
        if value is None:
            return None
        if not isinstance(value, (int, float, str)):
            return None
        return int(value)
    except (TypeError, ValueError):
        return None
