"""Explicitly authorized WAN-321F qualification, never a production submission path.

No import-time device, runtime or filesystem operations. Launch/stop ownership stays
with ComfyProcessManager; this adapter supplies bounded qualification policy only.

QUAL-927 fixed the two adapter defects found in the 2026-10-23 session (whose evidence
stays tied to the executed SHA 6fc4a906): per-process memory now covers the whole owned
tree (the launcher stub and the Comfy worker beneath it), and teardown is verified by a
bounded, observation-only wait over every recorded process and the owned port
(tools/qualification/owned_tree.py) instead of one immediate pid_exists check.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from tools.qualification.owned_tree import (
    DEFAULT_TEARDOWN_DEADLINE_SECONDS,
    DEFAULT_TEARDOWN_POLL_SECONDS,
    OwnedProcess,
    OwnedTreeSampler,
    ProcessTable,
    PsutilProcessTable,
    merge_owned,
    verify_teardown,
)
from tools.qualification.wan321f.controls import (
    NEAR_MAX_NAMES,
    AttemptLedger,
    SafetyGuard,
    Sample,
    owned_session,
    write_new_json,
)
from tools.qualification.wan321f.plan import (
    EVIDENCE_ROOT,
    INPUT_PATH,
    INPUT_SHA,
    INSTALL,
    asset_refusals,
    build_graph,
    digest,
    frozen_plan,
    source_refusals,
)

#: The frozen plan this adapter runs.  The 2026-10-23 physical-001 run used 7b47d278... (memory abort thresholds); the
#: 2026-11-28 owner rule made those recorded observations, which is a new plan identity needing a new authorization.
PLAN_SHA = "c2bc317315b2d85fb71606bdcbbaeb2399120f29de455dfc14f6f71532878931"
DEVICE_LOSS = re.compile(
    r"GPU is lost|GPU has fallen off|CUDA error: (?:unknown|.*device)|device-side assert", re.I
)
ALLOCATION_FAILURE = re.compile(
    r"out.?of.?memory|\bOOM\b|Allocation on device|CUDA.*alloc.*fail", re.I
)
#: Bounded teardown wait after the manager's stop (QUAL-927); recorded in teardown.json.
TEARDOWN_DEADLINE_SECONDS = DEFAULT_TEARDOWN_DEADLINE_SECONDS
TEARDOWN_POLL_SECONDS = DEFAULT_TEARDOWN_POLL_SECONDS


def process_table() -> ProcessTable:
    """The read-only process table (a seam for deterministic tests)."""

    return PsutilProcessTable()


def owned_port(base_url: str) -> int:
    parts = urlsplit(base_url)
    if parts.port is None:
        raise ValueError(f"the owned runtime URL names no port: {base_url!r}")
    return parts.port


class AllocationFailure(RuntimeError):
    """A structured Comfy allocation failure is NO-GO for this exact workload."""


def event_log(start: datetime) -> dict[str, Any]:
    stamp = start.isoformat()
    script = (
        "$ErrorActionPreference='Stop'; Get-WinEvent -LogName System -MaxEvents 1 | Out-Null; "
        f"$start=[datetime]::Parse('{stamp}'); "
        "@(Get-WinEvent -FilterHashtable @{LogName='System';StartTime=$start} -ErrorAction SilentlyContinue | "
        "Where-Object { $_.Id -in @(1,41,153,157,4101,6008) -or $_.ProviderName -like '*nvlddmkm*' "
        "-or $_.ProviderName -like '*WHEA*' } | Select-Object TimeCreated,Id,ProviderName,Message) | ConvertTo-Json -Compress"
    )
    result = subprocess.run(
        ["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True, timeout=15
    )
    if result.returncode:
        raise RuntimeError("System event log unavailable: " + result.stderr[-1000:])
    return {
        "start_utc": stamp,
        "events": json.loads(result.stdout) if result.stdout.strip() else [],
    }


def gpu_sample() -> dict[str, Any]:
    result = subprocess.run(
        [
            "nvidia-smi",
            "-i",
            "0",
            "--query-gpu=name,driver_version,memory.total,memory.used,memory.free,temperature.gpu,power.draw,utilization.gpu",
            "--format=csv,noheader,nounits",
        ],
        capture_output=True,
        text=True,
        timeout=1.5,
        check=True,
    )
    name, driver, total, used, free, temp, power, util = [
        v.strip() for v in result.stdout.strip().split(",")
    ]
    return {
        "name": name,
        "driver": driver,
        "total_mib": float(total),
        "used_mib": float(used),
        "free_mib": float(free),
        "temperature_c": float(temp),
        "power_w": float(power),
        "utilization": float(util),
    }


class Monitor:
    """Independent sampling and deadline watchdogs; only the supplied manager stops its child."""

    def __init__(
        self,
        manager: Any,
        root: Path,
        policy: dict[str, Any],
        *,
        table: ProcessTable | None = None,
        memory: Any = None,
    ) -> None:
        self.manager, self.root, self.policy = manager, root, dict(policy)
        # The whole owned tree: the manager's PID is the launcher stub; the Comfy worker is its descendant (QUAL-927).
        self.tree = OwnedTreeSampler(
            lambda: self.manager.pid, table=table or process_table(), memory=memory
        )
        self.stop_event = threading.Event()
        self.lock = threading.RLock()
        self.reason = ""
        self.prompt_id: str | None = None
        self.guard = SafetyGuard({**policy, "attempt_seconds": policy["session_seconds"]})
        self.epoch = time.monotonic()
        self.attempt_timer: threading.Timer | None = None
        self.session_timer = threading.Timer(
            policy["session_seconds"], self.abort, args=("session time limit",)
        )
        self.thread = threading.Thread(target=self.loop, name="WAN321F-telemetry")
        self.watchdog = threading.Thread(target=self.watchdog_loop, name="WAN321F-freshness")
        self.last_completed_sample = time.monotonic()
        self.last_sample: dict[str, Any] | None = None
        self.error: str | None = None
        self.children: set[int] = set()

    def abort(self, reason: str) -> None:
        with self.lock:
            first = not self.reason
            if first:
                self.reason = reason
        # Killing this manager's contained child ends only this qualification session.
        # Do not wait for HTTP or a possibly blocked driver probe to enforce the deadline.
        if self.manager.owns_process:
            self.manager.stop(grace_seconds=0)
        if first:
            try:
                write_new_json(
                    self.root / "safety-stop.json",
                    {"reason": self.reason, "utc": datetime.now(UTC).isoformat()},
                )
            except Exception as exc:
                self.error = "Safety evidence write failed: " + str(exc)

    def arm(self) -> None:
        with self.lock:
            self.epoch = time.monotonic()
            self.guard = SafetyGuard(self.policy)
        self.attempt_timer = threading.Timer(
            self.policy["attempt_seconds"], self.abort, args=("attempt time limit",)
        )
        self.attempt_timer.start()

    def disarm(self) -> None:
        if self.attempt_timer:
            self.attempt_timer.cancel()
            self.attempt_timer.join()
            self.attempt_timer = None
        with self.lock:
            self.epoch = time.monotonic()
            self.guard = SafetyGuard(
                {**self.policy, "attempt_seconds": self.policy["session_seconds"]}
            )

    def sample_once(self) -> None:
        from tools.qualification.vid160c.win_memory import read_system_commit

        commit = read_system_commit()
        gpu = gpu_sample()
        if gpu["name"] != "NVIDIA GeForce RTX 4070 Ti" or gpu["total_mib"] != 12282:
            raise RuntimeError("Target GPU identity mismatch")
        if not 31 <= commit.physical_total_gb <= 32:
            raise RuntimeError("Target 32 GB host memory identity mismatch")
        pid = self.manager.pid
        tree = self.tree.sample()
        if pid and not tree["readable_pids"]:
            raise RuntimeError("Owned-process memory telemetry unavailable")
        self.children.update(p for p in tree["pids"] if p != pid)
        logs = "\n".join(self.manager.get_stdout_tail() + self.manager.get_stderr_tail())
        if ALLOCATION_FAILURE.search(logs):
            self.abort("allocation failure")
        with self.lock:
            sample = Sample(
                time.monotonic() - self.epoch,
                commit.commit_percent,
                commit.commit_headroom_gb,
                commit.physical_available_gb,
                tree["tree_working_set_gib"],
                tree["tree_private_gib"],
                gpu["used_mib"],
                gpu["total_mib"],
                device_loss=bool(DEVICE_LOSS.search(logs)),
            )
            reason = self.guard.observe(sample)
            record = {
                "utc": datetime.now(UTC).isoformat(),
                "sample": asdict(sample),
                # observation markers this sample is past; recorded, never a stop (owner rule 2026-11-28)
                "near_max": self.guard.near_max_markers(sample),
                "gpu": gpu,
                "system": asdict(commit),
                # per-process and summed working set / private commit, and the PID set of this sample
                "process_tree": tree,
                "owned_pid": pid,
            }
            self.last_sample = record
        if reason:
            self.abort(reason)  # Stop before potentially blocking evidence I/O.
        # No filesystem I/O holds the watchdog's policy lock.
        with (self.root / "telemetry.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, allow_nan=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        self.last_completed_sample = time.monotonic()

    def loop(self) -> None:
        while not self.stop_event.wait(self.policy["sample_seconds"]):
            try:
                self.sample_once()
            except BaseException as exc:
                self.error = type(exc).__name__ + ": " + str(exc)
                self.abort("missing or invalid telemetry: " + self.error)
                return

    def watchdog_loop(self) -> None:
        while not self.stop_event.wait(0.1):
            if (
                self.reason
                or time.monotonic() - self.last_completed_sample
                > self.policy["telemetry_gap_seconds"]
            ):
                self.abort(self.reason or "missing telemetry: freshness deadline exceeded")

    def start(self) -> None:
        self.sample_once()  # A complete baseline is required before launch.
        if self.reason:
            raise RuntimeError(self.reason)
        self.session_timer.start()
        self.thread.start()
        self.watchdog.start()

    def close(self) -> None:
        self.disarm()
        self.session_timer.cancel()
        if self.session_timer.ident:
            self.session_timer.join()
        self.stop_event.set()
        if self.thread.ident:
            self.thread.join(timeout=5)
            if self.thread.is_alive():
                raise RuntimeError("Telemetry worker did not stop")
        if self.watchdog.ident:
            self.watchdog.join(timeout=5)
            if self.watchdog.is_alive():
                raise RuntimeError("Freshness watchdog did not stop")


def validate_schema(info: dict[str, Any], graph: dict[str, Any]) -> None:
    for node in graph.values():
        schema = info.get(node["class_type"])
        if not isinstance(schema, dict):
            raise RuntimeError("Missing stock node: " + node["class_type"])
        inputs = schema.get("input", {})
        required = inputs.get("required", {})
        declared = {**required, **inputs.get("optional", {})}
        if set(required) - set(node["inputs"]):
            raise RuntimeError("Missing required node inputs: " + node["class_type"])
        for key, value in node["inputs"].items():
            if key not in declared:
                raise RuntimeError("Unsupported node input: " + node["class_type"] + "." + key)
            descriptor = declared[key]
            if (
                isinstance(value, str)
                and isinstance(descriptor[0], list)
                and value not in descriptor[0]
            ):
                raise RuntimeError("Unavailable node option: " + value)


def validate_outputs(history: dict[str, Any], output_root: Path) -> dict[str, Any]:
    from PIL import Image

    images = history.get("outputs", {}).get("16", {}).get("images", [])
    if len(images) != 81:
        raise RuntimeError(f"Expected 81 PNG frames, found {len(images)}")
    records = []
    seen: set[Path] = set()
    for image in images:
        if image.get("type") != "output":
            raise RuntimeError("Unexpected output file type")
        path = (output_root / image.get("subfolder", "") / image["filename"]).resolve()
        if (
            not path.is_relative_to(output_root.resolve())
            or path in seen
            or path.suffix.lower() != ".png"
        ):
            raise RuntimeError("Escaped, duplicate or invalid frame path")
        seen.add(path)
        with Image.open(path) as frame:
            frame.load()
            if frame.size != (480, 832) or frame.mode not in ("RGB", "RGBA"):
                raise RuntimeError("Invalid frame geometry or channels")
        with path.open("rb") as handle:
            sha = hashlib.file_digest(handle, "sha256").hexdigest()
        records.append({"path": str(path), "sha256": sha, "bytes": path.stat().st_size})
    return {"valid": True, "count": len(records), "frames": records}


def wait_attempt(
    client: Any, monitor: Any, prompt_id: str, *, clock=time.monotonic, sleep=time.sleep
) -> dict[str, Any]:
    deadline = clock() + 300
    while clock() < deadline:
        if monitor.reason:
            raise RuntimeError(monitor.reason)
        history = client.get_history(prompt_id, timeout=2).get(prompt_id)
        if history:
            status = history.get("status", {})
            if status.get("status_str") == "error":
                return history  # Preserve the complete error history before interpretation.
            if status.get("completed"):
                return history
        sleep(0.5)
    monitor.abort("attempt time limit")
    raise RuntimeError("attempt time limit")


def summarize(root: Path, verdict: str) -> dict[str, Any]:
    path = root / "telemetry.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()] if path.is_file() else []
    samples = [r["sample"] for r in rows]
    if not samples:
        return {"verdict": "INCONCLUSIVE", "samples": 0}
    return {
        "verdict": verdict,
        "samples": len(samples),
        "commit_percent_peak": max(s["commit_percent"] for s in samples),
        "commit_headroom_min_gib": min(s["commit_headroom_gib"] for s in samples),
        "physical_available_min_gib": min(s["physical_available_gib"] for s in samples),
        "owned_working_set_peak_gib": max(s["owned_working_set_gib"] for s in samples),
        "owned_private_peak_gib": max(s["owned_private_gib"] for s in samples),
        "vram_peak_mib": max(s["vram_used_mib"] for s in samples),
        "vram_free_min_mib": min(s["vram_total_mib"] - s["vram_used_mib"] for s in samples),
        "near_max": near_max_summary(rows),
    }


def near_max_summary(rows: list[dict[str, Any]]) -> dict[str, dict[str, float]]:
    """Samples and seconds each observation marker was passed (the step from the previous sample counts)."""

    summary = {name: {"samples": 0, "seconds": 0.0} for name in NEAR_MAX_NAMES}
    previous: float | None = None
    for row in rows:
        elapsed = float(row["sample"]["elapsed"])
        step = 0.0 if previous is None or elapsed < previous else elapsed - previous
        for name in row.get("near_max") or ():
            if name in summary:
                summary[name]["samples"] += 1
                summary[name]["seconds"] = round(summary[name]["seconds"] + step, 3)
        previous = elapsed
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--authorize-plan", required=True)
    args = parser.parse_args()
    plan = frozen_plan()
    if args.authorize_plan != PLAN_SHA or digest(plan) != PLAN_SHA:
        raise SystemExit("Authorization does not match the frozen plan")
    root = Path(EVIDENCE_ROOT) / "physical-001"
    root.mkdir()  # Persistent session claim: no restart or second execution of this budget.
    write_new_json(
        root / "execution-manifest.json",
        {
            "proposal": plan,
            "proposal_sha256": PLAN_SHA,
            "owner_authorization": "Authorize the physical work.",
            "memory_limits_accepted": True,
            "authorization": {
                "asset_download": True,
                "owned_runtime_start": True,
                "generation": True,
                "runtime_restart": False,
                "production_promotion": False,
            },
            "executed_sha": subprocess.check_output(
                ["git", "rev-parse", "HEAD"], text=True
            ).strip(),
            "physical_adapter_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "maximum_attempts": 3,
            "maximum_retries": 1,
            "attempt_seconds": 300,
        },
    )
    failures = asset_refusals() + source_refusals()
    if failures:
        write_new_json(root / "preflight-refusal.json", failures)
        raise SystemExit("Preflight refused; see preserved evidence")
    from src.video.comfy_api_client import ComfyApiClient
    from src.video.comfy_process_manager import ComfyProcessConfig, ComfyProcessManager

    started = datetime.now(UTC)
    write_new_json(root / "events-before.json", event_log(started))
    runtime = Path(EVIDENCE_ROOT) / "runtime"
    if runtime.exists():
        raise SystemExit("Frozen runtime scratch already exists; refusing reuse")
    for folder in ("input", "output", "temp", "user"):
        (runtime / folder).mkdir(parents=True)
    source = Path(INPUT_PATH).read_bytes()
    if hashlib.sha256(source).hexdigest() != INPUT_SHA:
        raise SystemExit("Input changed")
    (runtime / "input/wan321f-source.png").write_bytes(source)
    paths = {"wan321f": plan["runtime"]["extra_model_paths"]}
    (runtime / "extra_model_paths.yaml").write_text(
        json.dumps(paths), encoding="utf-8"
    )  # JSON is valid YAML.
    if shutil.disk_usage(runtime).free < 1364875264:
        raise SystemExit("Insufficient evidence capacity")
    manager = ComfyProcessManager(
        ComfyProcessConfig(
            command=plan["launch_command"],
            working_dir=f"{INSTALL}/source",
            base_url=plan["runtime"]["base_url"],
            log_path=root / "comfy.log",
            startup_timeout_seconds=240,
        )
    )
    client = ComfyApiClient(base_url=plan["runtime"]["base_url"])
    table = process_table()
    # A malformed URL refuses here, before anything starts.
    port = owned_port(plan["runtime"]["base_url"])
    monitor = Monitor(manager, root, plan["safety_proposal"], table=table)
    verdict, completed, pid, children = "INCONCLUSIVE", 0, None, []
    captured: list[OwnedProcess] = []

    def capture(owned_pid: int | None) -> list[int]:
        # Only a real manager PID is walked: psutil reads a missing PID as this harness process itself.
        if not isinstance(owned_pid, int):
            return []
        found = [OwnedProcess(owned_pid, table.create_time(owned_pid))]
        found += [OwnedProcess(p, table.create_time(p)) for p in table.children(owned_pid)]
        captured.extend(found)
        return [item.pid for item in found[1:]]

    try:
        monitor.start()
        with owned_session(manager):
            pid = manager.pid
            children = capture(pid)
            if monitor.reason:
                raise RuntimeError(monitor.reason)
            manager.check_health()
            stats = client.get_system_stats(timeout=5)
            write_new_json(root / "runtime-stats.json", stats)
            system = stats.get("system", {})
            if (
                system.get("comfyui_version") != "0.38.0"
                or system.get("pytorch_version") != "2.14.0+cu130"
                or not str(system.get("python_version", "")).startswith("3.13.")
            ):
                raise RuntimeError("Pinned runtime identity mismatch")
            info = client.get_object_info(timeout=15)
            validate_schema(info, build_graph(1))
            write_new_json(
                root / "node-schema.json",
                {k: info[k] for k in {n["class_type"] for n in build_graph(1).values()}},
            )
            ledger = AttemptLedger(root)
            for attempt in (1, 2, 3):
                if monitor.reason or not manager.is_running():
                    raise RuntimeError(monitor.reason or "Owned runtime exited")
                monitor.arm()
                reply = ledger.dispatch_once(attempt, client.queue_prompt)
                monitor.prompt_id = reply["prompt_id"]
                history = wait_attempt(client, monitor, reply["prompt_id"])
                write_new_json(root / f"attempt-{attempt}/history.json", history)
                if history.get("status", {}).get("status_str") == "error":
                    detail = json.dumps(history["status"])
                    kind = AllocationFailure if ALLOCATION_FAILURE.search(detail) else RuntimeError
                    raise kind("Comfy execution error: " + detail[-3000:])
                validity = validate_outputs(history, runtime / "output")
                write_new_json(root / f"attempt-{attempt}/validity.json", validity)
                monitor.disarm()
                completed += 1
            verdict = "PASS" if completed == 3 else "INCONCLUSIVE"
            children = capture(pid)
    except BaseException as exc:
        message = type(exc).__name__ + ": " + str(exc)
        if isinstance(exc, AllocationFailure) or any(
            s in (monitor.reason + message).lower()
            for s in ("allocation failure", "out of memory", "device loss")
        ):
            verdict = "NO-GO"
        write_new_json(root / "failure.json", {"message": message, "safety_reason": monitor.reason})
    finally:
        if manager.owns_process:
            manager.stop(grace_seconds=0)
        try:
            monitor.close()
        except Exception as exc:
            verdict = "INCONCLUSIVE"
            write_new_json(root / "monitor-close-failure.json", {"error": str(exc)})
        client.close()
        children = sorted(set(children) | getattr(monitor, "children", set()))
        # Bounded, observation-only wait (QUAL-927) over every process recorded in the owned tree (sampled by the
        # monitor or captured here, with creation times so a reused PID is never a survivor) and the owned port.
        owned = merge_owned(
            getattr(getattr(monitor, "tree", None), "recorded", ()),
            captured,
            [OwnedProcess(p) for p in children],
            [OwnedProcess(pid)] if pid else [],
        )
        teardown = verify_teardown(
            owned,
            (port,),
            deadline_seconds=TEARDOWN_DEADLINE_SECONDS,
            poll_seconds=TEARDOWN_POLL_SECONDS,
            table=table,
        )
        write_new_json(
            root / "teardown.json",
            {
                "owned_pid": pid,
                "observed_children": children,
                "surviving_pids": list(teardown.survivors),
                "verified": pid is not None and teardown.verified,
                "bounded_wait": teardown.as_dict(),
            },
        )
        if pid is None or not teardown.verified:
            verdict = "INCONCLUSIVE"
        try:
            write_new_json(root / "events-after.json", event_log(started))
        except Exception as exc:
            write_new_json(root / "event-log-failure.json", {"error": str(exc)})
            verdict = "INCONCLUSIVE"
        if monitor.reason and verdict == "PASS":
            verdict = "INCONCLUSIVE"
        result = {
            **summarize(root, verdict),
            "completed_attempts": completed,
            "safety_reason": monitor.reason,
            "automatic_retries": 0,
        }
        write_new_json(root / "result.json", result)
        print(json.dumps(result), flush=True)
    return 0 if verdict == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
