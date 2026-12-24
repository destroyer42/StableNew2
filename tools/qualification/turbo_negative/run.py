"""Run one model's pictures on a ComfyUI this harness starts and stops itself.

The application must be closed: its lock is taken first.  A run is submitted once (``submitted.json``), so a stopped one
is looked at rather than replayed.  A file named ``stop`` in the model's folder ends it within a second or so.
"""

from __future__ import annotations

import json
import shutil
import socket
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any, Protocol

from src.utils.atomic_io import atomic_write_json
from src.utils.single_instance import SingleInstanceLock
from tools.qualification.turbo_negative.study import GUIDED, Job, model_dir

PORT = 8197
JOB_TIMEOUT_SECONDS = 600.0
POLL_SECONDS = 0.1


class RunStopped(RuntimeError):
    """The ``stop`` file was found."""


class StepTimer:
    """Sampling time of one prompt from ComfyUI's step messages, without the load of the model before the first step.

    A step's message comes after its model call, so the time between the first and the last covers all steps but one;
    that one is counted as long as the second (in every arm the first two steps do the same work).
    """

    def __init__(self, node: str) -> None:
        self._node = node
        self._times: list[float] = []

    def feed(self, raw: str, now: float) -> None:
        try:
            message = json.loads(raw)
        except ValueError:
            return
        data = message.get("data") if isinstance(message, dict) else None
        if (
            isinstance(data, dict)
            and message.get("type") == "progress"
            and str(data.get("node")) == self._node
        ):
            self._times.append(now)

    def seconds(self) -> float | None:
        if len(self._times) < 3:
            return None
        first, second, last = self._times[0], self._times[1], self._times[-1]
        return round(last - first + second - first, 2)


def job_seconds(entry: Mapping[str, Any]) -> float | None:
    """ComfyUI's own start-to-end time of one prompt."""

    stamps = {}
    for name, data in (entry.get("status") or {}).get("messages") or []:
        stamps[name] = (data or {}).get("timestamp")
    start, end = stamps.get("execution_start"), stamps.get("execution_success")
    return round((end - start) / 1000.0, 2) if start and end else None


def failure_text(entry: Mapping[str, Any]) -> str:
    for name, data in (entry.get("status") or {}).get("messages") or []:
        if name == "execution_error":
            return f"{data.get('node_type')}: {str(data.get('exception_message')).strip()}"[:600]
    return "ComfyUI returned no picture"


class Service(Protocol):
    def draw(self, job: Job, target: Path, check: Callable[[], None]) -> dict[str, Any]:
        """Draw one picture into ``target``; returns its times and what the guidance reports."""


class ComfyService:
    """One started ComfyUI and its client."""

    def __init__(self, client: Any) -> None:
        self._client = client

    def draw(self, job: Job, target: Path, check: Callable[[], None]) -> dict[str, Any]:
        client_id = uuid.uuid4().hex
        stream = self._client.open_progress_socket(client_id)
        timer = StepTimer(job.sampler_node)
        try:
            started = time.monotonic()
            reply = self._client.queue_prompt({"prompt": job.graph, "client_id": client_id})
            prompt_id = str(reply.get("prompt_id") or "")
            if not prompt_id:
                raise RuntimeError(f"ComfyUI refused the graph: {str(reply)[:400]}")
            entry = self._wait(prompt_id, stream, timer, started, check)
        finally:
            if stream is not None:
                stream.close()
        outputs = entry.get("outputs") or {}
        images = (outputs.get("9") or {}).get("images")
        if not images:
            raise RuntimeError(failure_text(entry))
        self._client.download_view(
            images[0]["filename"],
            target,
            subfolder=images[0].get("subfolder", ""),
            file_type=images[0].get("type", "output"),
        )
        reports = (outputs.get("31") or {}).get("guidance") or []
        return {
            "total_seconds": job_seconds(entry),
            "sampling_seconds": timer.seconds(),
            "guidance": reports[0] if reports else None,
        }

    def _wait(
        self,
        prompt_id: str,
        stream: Any,
        timer: StepTimer,
        started: float,
        check: Callable[[], None],
    ) -> Mapping[str, Any]:
        next_look = 0.0
        while time.monotonic() - started < JOB_TIMEOUT_SECONDS:
            check()
            if stream is not None:
                for raw in stream.read_messages():
                    timer.feed(raw, time.monotonic())
            if time.monotonic() >= next_look:
                next_look = time.monotonic() + 1.0
                entry = (self._client.get_history(prompt_id) or {}).get(prompt_id)
                status = (entry or {}).get("status") or {}
                if entry and (status.get("completed") or status.get("status_str") == "error"):
                    return entry
            time.sleep(POLL_SECONDS)
        raise TimeoutError(f"no picture after {JOB_TIMEOUT_SECONDS:.0f} s")


def guidance_problem(job: Job, report: Mapping[str, Any] | None) -> str:
    """Why a ``guided`` picture does not count: the negative was not in every step and layer."""

    if job.arm != GUIDED:
        return ""
    if not report or not report.get("applied"):
        return "the guidance reports that it did nothing"
    if report["applied"] != report["evaluations"] * report["layers"]:
        return f"the guidance was applied only in part: {dict(report)}"
    return ""


def run_phase(
    root: Path, model: str, jobs: Sequence[Job], service: Service, sampler: Any
) -> list[dict[str, Any]]:
    """Draw every job in order; ``results.json`` is rewritten after each one."""

    folder = model_dir(root, model)
    stop = folder / "stop"

    def check() -> None:
        if stop.exists():
            raise RunStopped("stopped by the stop file")

    rows: list[dict[str, Any]] = []
    for job in jobs:
        row: dict[str, Any] = {
            "job_id": job.job_id,
            "arm": job.arm,
            "entry_id": job.entry.entry_id,
            "seed": job.entry.seed,
            "warm_up": job.warm_up,
            "status": "failed",
            "error": "",
        }
        rows.append(row)
        seen = len(sampler.peaks.vram_series)
        target = folder / "output" / f"{job.job_id}.png"
        stopped = False
        try:
            check()
            row.update(service.draw(job, target, check))
            row["error"] = guidance_problem(job, row.get("guidance"))
            if not row["error"]:
                row.update(status="completed", path=str(target))
        except RunStopped as error:
            row.update(status="stopped", error=str(error))
            stopped = True
        except (OSError, RuntimeError, ValueError) as error:
            row["error"] = str(error)
        row["vram_peak_mib"] = max(sampler.peaks.vram_series[seen:], default=None)
        atomic_write_json(folder / "results.json", {"model": model, "jobs": rows}, indent=1)
        # A warm-up that fails would fail in every set too.
        if stopped or (job.warm_up and row["status"] != "completed"):
            break
    return rows


def _started_comfy(folder: Path) -> tuple[Any, Any]:
    from src.video.comfy_api_client import ComfyApiClient
    from src.video.comfy_process_manager import ComfyProcessConfig, ComfyProcessManager
    from src.video.managed_comfy_runtime import detect_managed_comfy, load_managed_comfy_contract

    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", PORT)) == 0:
            raise RuntimeError(f"something already listens on port {PORT}")
    contract = load_managed_comfy_contract()
    live = detect_managed_comfy(contract, port=PORT)
    runtime = folder / "comfy_runtime"
    for name in contract.runtime_folders:
        (runtime / name).mkdir(parents=True, exist_ok=True)
    shutil.copyfile(
        live.runtime_dir / contract.extra_model_paths_file,
        runtime / contract.extra_model_paths_file,
    )
    found = detect_managed_comfy(contract, port=PORT, runtime_dir=runtime)
    if not found.command:
        raise RuntimeError("the managed ComfyUI is not ready: " + "; ".join(found.problems))
    manager = ComfyProcessManager(
        ComfyProcessConfig(
            command=list(found.command),
            working_dir=found.workdir,
            base_url=found.base_url,
            startup_timeout_seconds=300.0,
            log_path=runtime / "comfy.log",
        )
    )
    return manager, ComfyApiClient(base_url=str(found.base_url), direct=True)


def execute(
    root: Path,
    model: str,
    jobs: Sequence[Job],
    *,
    start: Callable[[Path], tuple[Any, Any]] = _started_comfy,
    lock: Any = None,
    sampler: AbstractContextManager[Any] | None = None,
) -> list[dict[str, Any]]:
    folder = model_dir(root, model)
    marker = folder / "submitted.json"
    if marker.exists():
        raise RuntimeError(f"{model} was already submitted in this folder; use a new --root")
    lock = lock or SingleInstanceLock()
    if not lock.acquire():
        raise RuntimeError(
            "Another StableNew instance holds the application lock; close the application. Nothing was submitted"
        )
    try:
        folder.mkdir(parents=True, exist_ok=True)
        if sampler is None:
            from tools.qualification.vid110.monitor import ResourceSampler

            sampler = ResourceSampler(log_path=folder / "telemetry.csv")
        manager, client = start(folder)
        try:
            if not manager.ensure_running():
                raise RuntimeError("the managed ComfyUI did not become ready")
            atomic_write_json(marker, {"model": model, "jobs": len(jobs)}, indent=1)
            with sampler as running:
                return run_phase(root, model, jobs, ComfyService(client), running)
        finally:
            manager.stop()
    finally:
        lock.release()
