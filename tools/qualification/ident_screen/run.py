"""Run stage I against the StableNew-managed ComfyUI, behind the guards that keep it off a busy PC.

The runner owns one ComfyUI at a time (``ComfyProcessManager``): the Qwen arms share one start, Klein gets its own. It starts
it from a private runtime folder under the work folder (its own ``input``, ``output``, ``temp`` and ``user``, plus a *copy* of
the live ``extra_model_paths.yaml``; the live one is never written), uploads each picture it needs, queues one prompt per picture
(``queue_prompt`` is never retried), waits for the history entry, downloads the picture and records time, peak VRAM, the host's
free-RAM low, the ComfyUI process tree's peak, the prompt id and the graph digest. Nothing is closed, killed or restarted that
this run did not start. A run stops on device loss, a crash, an ambiguous dispatch or a timeout; an out-of-memory or other
error counts against its arm, and a second one ends that arm. An arm is submitted once (``submitted.json`` is written first).
An arm whose model files the runtime cannot see is skipped with the reason recorded; it never edits the YAML.
"""

from __future__ import annotations

import shutil
import subprocess
import threading
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.utils.atomic_io import atomic_write_json
from tools.qualification.char_lib_cls1 import plan as cls1_plan
from tools.qualification.char_lib_cls1 import poses as poses_mod
from tools.qualification.char_lib_cls1.run import (
    APP_PORT,
    DEVICE_LOSS,
    Guards,
    RunRefused,
    port_open,
)
from tools.qualification.ident_screen import files as files_mod
from tools.qualification.ident_screen import graphs as graphs_mod
from tools.qualification.ident_screen import plan as plan_mod

__all__ = [
    "APP_PORT",
    "COMFY_PORT",
    "Guards",
    "RunRefused",
    "Sampler",
    "StageRun",
    "Workspace",
    "classify_error",
    "prepare_workspace",
    "run_stage",
]

COMFY_PORT = 8188
JOB_TIMEOUT_SECONDS = 900.0
POLL_SECONDS = 2.0
OOM_MARKERS = ("out of memory", "outofmemory", "cuda out of memory", "allocation on device")
#: Errors of one arm that end that arm (the plan's ``stops`` text).
ARM_ERROR_LIMIT = 2


class RunStopped(Exception):
    """The run stops here (device loss, a crash, an ambiguous dispatch or a timeout); what finished stays recorded."""


def classify_error(text: str) -> str:
    """``device_lost``, ``oom`` or ``error``, from the error text."""

    low = text.lower()
    if any(marker in low for marker in DEVICE_LOSS):
        return "device_lost"
    if any(marker in low for marker in OOM_MARKERS):
        return "oom"
    return "error"


# ------------------------------------------------------------------------------ workspace


@dataclass
class Workspace:
    root: Path
    references: dict[
        str, Path
    ]  # character -> the pinned picture (identity_references/<char>/reference.png)
    inputs: Path  # the files uploaded to ComfyUI, named as the graphs load them

    def arm_dir(self, arm: str) -> Path:
        return self.root / "arms" / arm

    def input_path(self, name: str) -> Path:
        return self.inputs / name


def prepare_workspace(
    plan: Mapping[str, Any],
    root: Path,
    *,
    label_file: Path | None,
    search_dirs: Sequence[Path],
) -> Workspace:
    """The harness's own copies of the three pictures (found by SHA-256) and the four pose maps (drawn from the plan).

    Raises ``SourceRefused`` (a picture is missing or changed) or ``PoseSpecError`` (a drawn map differs from the plan).
    """

    references = cls1_plan.prepare_references(
        plan, root / "identity_references", label_file, search_dirs
    )
    size = [int(plan["recipe"]["width"]), int(plan["recipe"]["height"])]
    drawn = root / "poses"
    files = poses_mod.write_pose_library(plan["poses"], size, drawn)
    inputs = root / "inputs"
    inputs.mkdir(parents=True, exist_ok=True)
    for character, path in references.items():
        shutil.copyfile(path, inputs / plan_mod.reference_input_name(character))
    for pose, name in files.items():
        shutil.copyfile(drawn / name, inputs / plan_mod.pose_input_name(pose))
    return Workspace(root=root, references=references, inputs=inputs)


# ------------------------------------------------------------------------------ telemetry


def _default_gpu_vram() -> int | None:
    # Only the one field recorded here: a full telemetry query is lost when any other field cannot be read.
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            text=True,
            timeout=10,
        )
        return int(out.strip().splitlines()[0])
    except Exception:  # noqa: BLE001 - observation only
        return None


def _default_ram_available_gb() -> float:
    import psutil

    return psutil.virtual_memory().available / 1e9


def _default_tree_mib(pid: int | None) -> float | None:
    """Private memory of the process and its children in MiB (the ComfyUI process tree); None when it cannot be read."""

    if not pid:
        return None
    import psutil

    try:
        root = psutil.Process(pid)
        total = 0
        for proc in [root, *root.children(recursive=True)]:
            info = proc.memory_info()
            total += getattr(info, "private", info.rss)
        return round(total / (1024 * 1024), 1)
    except psutil.Error:
        return None


class Sampler:
    """Peak VRAM, free-RAM low and process-tree peak while one picture runs. Observation only; every probe is injectable."""

    def __init__(
        self,
        pid: Callable[[], int | None] = lambda: None,
        *,
        vram: Callable[[], int | None] = _default_gpu_vram,
        ram: Callable[[], float] = _default_ram_available_gb,
        tree: Callable[[int | None], float | None] = _default_tree_mib,
        interval: float = 0.5,
    ) -> None:
        self._pid, self._vram, self._ram, self._tree = pid, vram, ram, tree
        self._interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.vram_used_mib: int | None = None
        self.ram_available_min_gb: float | None = None
        self.tree_private_mib: float | None = None
        self.samples = 0

    def sample(self) -> None:
        vram = self._vram()
        if vram is not None:
            self.vram_used_mib = max(self.vram_used_mib or 0, int(vram))
        ram = float(self._ram())
        if self.ram_available_min_gb is None or ram < self.ram_available_min_gb:
            self.ram_available_min_gb = round(ram, 2)
        tree = self._tree(self._pid())
        if tree is not None:
            self.tree_private_mib = max(self.tree_private_mib or 0.0, float(tree))
        self.samples += 1

    def _loop(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                self.sample()
            except Exception:  # noqa: BLE001 - never lets observation break a run
                continue

    def __enter__(self) -> Sampler:
        self.sample()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        try:
            self.sample()
        except Exception:  # noqa: BLE001
            pass

    def as_dict(self) -> dict[str, Any]:
        return {
            "vram_used_mib": self.vram_used_mib,
            "ram_available_min_gb": self.ram_available_min_gb,
            "tree_private_mib": self.tree_private_mib,
            "samples": self.samples,
        }


# ------------------------------------------------------------------------------ runtime


class ManagedRuntime:
    """The StableNew-managed ComfyUI, started from a private runtime folder (the live YAML is copied, never edited)."""

    def __init__(self, workspace: Workspace, *, port: int = COMFY_PORT) -> None:
        self._workspace, self._port = workspace, port
        self._manager: Any = None
        self.base_url = f"http://127.0.0.1:{port}"

    @property
    def pid(self) -> int | None:
        return self._manager.pid if self._manager is not None else None

    def start(self) -> str:
        from src.video.comfy_process_manager import ComfyProcessConfig, ComfyProcessManager
        from src.video.managed_comfy_runtime import (
            detect_managed_comfy,
            load_managed_comfy_contract,
        )

        contract = load_managed_comfy_contract()
        live = detect_managed_comfy(contract, port=self._port)
        runtime = self._workspace.root / "comfy_runtime"
        for folder in contract.runtime_folders:
            (runtime / folder).mkdir(parents=True, exist_ok=True)
        source = live.runtime_dir / contract.extra_model_paths_file
        if not source.is_file():
            raise RunRefused(f"the live model path config is missing: {source}")
        shutil.copyfile(source, runtime / contract.extra_model_paths_file)
        detection = detect_managed_comfy(contract, port=self._port, runtime_dir=runtime)
        if not detection.command:
            raise RunRefused("the managed ComfyUI is not ready: " + "; ".join(detection.problems))
        # The pictures the graphs load are put in this private input folder by the upload, not by a copy.
        config = ComfyProcessConfig(
            command=list(detection.command),
            working_dir=detection.workdir,
            base_url=detection.base_url,
            startup_timeout_seconds=300.0,
            log_path=runtime / "comfy.log",
        )
        self._manager = ComfyProcessManager(config)
        if not self._manager.ensure_running():
            raise RunStopped("the managed ComfyUI did not become ready")
        self.base_url = str(detection.base_url)
        return self.base_url

    def stop(self) -> None:
        if self._manager is not None:
            self._manager.stop()
            self._manager = None


def default_client(base_url: str) -> Any:
    from src.video.comfy_api_client import ComfyApiClient

    return ComfyApiClient(base_url=base_url, direct=True)


# ------------------------------------------------------------------------------ one picture


def _history_entry(client: Any, prompt_id: str) -> Mapping[str, Any] | None:
    history = client.get_history(prompt_id)
    entry = history.get(prompt_id) if isinstance(history, Mapping) else None
    if not entry:
        return None
    status = entry.get("status") or {}
    if status.get("status_str") == "error" or status.get("completed") or entry.get("outputs"):
        return entry
    return None


def _error_text(entry: Mapping[str, Any]) -> str:
    parts: list[str] = []
    for message in (entry.get("status") or {}).get("messages") or []:
        if isinstance(message, Sequence) and len(message) == 2 and isinstance(message[1], Mapping):
            data = message[1]
            if message[0] == "execution_error":
                parts.append(
                    f"{data.get('exception_type', '')}: {data.get('exception_message', '')}".strip()
                )
    return " | ".join(p for p in parts if p) or "ComfyUI reported an error without a message"


def _save_node(graph: Mapping[str, Any]) -> str:
    return next(nid for nid, node in graph.items() if node["class_type"] == "SaveImage")


def run_job(
    client: Any,
    plan: Mapping[str, Any],
    workspace: Workspace,
    job: plan_mod.Job,
    *,
    folder: Path,
    sampler: Sampler,
    warm: bool,
    timeout_seconds: float = JOB_TIMEOUT_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """Run one picture; the returned row is what ``results.json`` keeps. Raises ``RunStopped`` where the run must stop."""

    from src.api.http_transport import DispatchOutcomeUnknown, HttpTransportError

    graph = graphs_mod.build_graph(plan, job)
    row: dict[str, Any] = {
        "job_id": job.job_id,
        "arm": job.arm,
        "character": job.character,
        "case": job.case,
        "seed": job.seed,
        "family": plan["arms"][job.arm]["family"],
        "warm": warm,
        "graph_digest": graphs_mod.graph_digest(graph),
        "prompt": plan_mod.prompt_for(plan, job),
        "inputs": plan_mod.input_names(plan, job),
        "status": "failed",
        "path": None,
        "prompt_id": None,
        "error": "",
        "wall_seconds": None,
    }
    folder.mkdir(parents=True, exist_ok=True)
    atomic_write_json(folder / "graphs" / f"{job.job_id}.json", graph, indent=1)
    started = clock()
    try:
        with sampler:
            for name in row["inputs"]:
                client.upload_image(workspace.input_path(name), overwrite=True)
            try:
                reply = client.queue_prompt({"prompt": graph, "client_id": uuid.uuid4().hex})
            except DispatchOutcomeUnknown as exc:
                row["error"] = f"dispatch outcome unknown: {exc}"
                row["status"] = "ambiguous"
                raise RunStopped(row["error"]) from exc
            prompt_id = str(reply.get("prompt_id") or "")
            row["prompt_id"] = prompt_id
            if not prompt_id:
                row["error"] = f"ComfyUI refused the prompt: {reply}"
                return row
            deadline = clock() + timeout_seconds
            entry = None
            while entry is None:
                entry = _history_entry(client, prompt_id)
                if entry is not None:
                    break
                if clock() >= deadline:
                    try:
                        client.interrupt(prompt_id)
                    except Exception:  # noqa: BLE001 - the run stops either way
                        pass
                    row["status"] = "timeout"
                    row["error"] = f"no result after {timeout_seconds:.0f} s"
                    raise RunStopped(row["error"])
                sleep(POLL_SECONDS)
            if (entry.get("status") or {}).get("status_str") == "error":
                row["error"] = _error_text(entry)
                return row
            images = (entry.get("outputs", {}).get(_save_node(graph), {}) or {}).get("images") or []
            if not images:
                row["error"] = "the history entry has no saved picture"
                return row
            image = images[0]
            target = folder / "output" / f"{job.job_id}.png"
            client.download_view(
                image["filename"],
                target,
                subfolder=image.get("subfolder", ""),
                file_type=image.get("type", "output"),
            )
            row["path"] = str(target)
            row["status"] = "completed"
    except RunStopped:
        raise
    except HttpTransportError as exc:
        row["error"] = f"{type(exc).__name__}: {exc}"
        row["status"] = "crashed"
        raise RunStopped(row["error"]) from exc
    finally:
        row["wall_seconds"] = round(clock() - started, 1)
        row["peaks"] = sampler.as_dict()
    return row


# ------------------------------------------------------------------------------ the stage


@dataclass
class StageRun:
    rows: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    skipped: dict[str, str] = field(default_factory=dict)
    stopped: str | None = None
    ended: dict[str, str] = field(default_factory=dict)

    @property
    def complete(self) -> bool:
        return self.stopped is None and not self.ended and not self.skipped and bool(self.rows)


def _groups(plan: Mapping[str, Any], arms: Sequence[str]) -> list[list[str]]:
    """The arms in run order, grouped by model family (one runtime start per group)."""

    groups: list[list[str]] = []
    for arm in arms:
        family = plan["arms"][arm]["family"]
        if groups and plan["arms"][groups[-1][0]]["family"] == family:
            groups[-1].append(arm)
        else:
            groups.append([arm])
    return groups


def run_stage(
    plan: Mapping[str, Any],
    workspace: Workspace,
    arms: Sequence[str],
    *,
    plan_sha: str,
    ready: Mapping[str, files_mod.ArmFiles],
    guards: Guards,
    runtime_factory: Callable[[Workspace], Any] = ManagedRuntime,
    client_factory: Callable[[str], Any] = default_client,
    sampler_factory: Callable[[Callable[[], int | None]], Sampler] = lambda pid: Sampler(pid),
    timeout_seconds: float = JOB_TIMEOUT_SECONDS,
    comfy_listening: Callable[[], bool] = lambda: port_open("127.0.0.1", COMFY_PORT),
    sleep: Callable[[float], None] = time.sleep,
) -> StageRun:
    """Run the selected arms in order. Refuses (``RunRefused``) before anything starts when a guard fails, an arm already ran or
    nothing is ready; an arm whose files are not visible is skipped with the reason written down."""

    guards.check()
    if comfy_listening():
        raise RunRefused(
            f"something already listens on the ComfyUI port {COMFY_PORT}; this harness never adopts or kills one"
        )
    result = StageRun()
    runnable: list[str] = []
    for arm in arms:
        if (workspace.arm_dir(arm) / "submitted.json").exists():
            raise RunRefused(f"arm {arm} was already submitted; an arm is never submitted twice")
        status = ready.get(arm)
        if status is None or not status.ready:
            result.skipped[arm] = (
                "; ".join(status.problems) if status is not None else "no file check was made"
            )
        else:
            runnable.append(arm)
    if not runnable:
        raise RunRefused(
            "no selected arm is ready: " + "; ".join(f"{a}: {r}" for a, r in result.skipped.items())
        )
    record = workspace.root / "screen.json"

    def save(note: str | None = None) -> None:
        atomic_write_json(
            record,
            {
                "plan_sha256": plan_sha,
                "updated": datetime.now(UTC).isoformat(timespec="seconds"),
                "arms": list(arms),
                "skipped": result.skipped,
                "ended": result.ended,
                "stopped": result.stopped or note,
            },
            indent=1,
        )

    save()
    for group in _groups(plan, runnable):
        runtime = runtime_factory(workspace)
        try:
            try:
                client = client_factory(runtime.start())
                _check_graphs(plan, client, workspace, group)
            except RunRefused as exc:
                result.stopped = f"graph check refused: {exc}"
                save()
                return result
            except RunStopped as exc:
                result.stopped = str(exc)
                save()
                return result
            warm = False
            for arm in group:
                folder = workspace.arm_dir(arm)
                folder.mkdir(parents=True, exist_ok=True)
                atomic_write_json(
                    folder / "submitted.json",
                    {"job_ids": [j.job_id for j in plan_mod.jobs_of(plan, arm)]},
                    indent=1,
                )
                rows: list[dict[str, Any]] = []
                result.rows[arm] = rows
                document: dict[str, Any] = {"complete": False, "jobs": rows, "peaks": None}
                errors = 0
                for job in plan_mod.jobs_of(plan, arm):
                    sampler = sampler_factory(lambda rt=runtime: rt.pid)
                    try:
                        row = run_job(
                            client,
                            plan,
                            workspace,
                            job,
                            folder=folder,
                            sampler=sampler,
                            warm=warm,
                            timeout_seconds=timeout_seconds,
                            sleep=sleep,
                        )
                    except RunStopped as exc:
                        result.stopped = f"{job.job_id}: {exc}"
                        atomic_write_json(folder / "results.json", document, indent=1)
                        save()
                        return result
                    warm = True
                    rows.append(row)
                    atomic_write_json(folder / "results.json", document, indent=1)
                    if row["status"] != "completed":
                        kind = classify_error(row["error"])
                        if kind == "device_lost":
                            result.stopped = f"{job.job_id}: device lost ({row['error']})"
                            save()
                            return result
                        errors += 1
                        if errors >= ARM_ERROR_LIMIT:
                            result.ended[arm] = f"{errors} errors ({kind}); the arm ends"
                            break
                else:
                    document["complete"] = True
                document["peaks"] = _arm_peaks(rows)
                atomic_write_json(folder / "results.json", document, indent=1)
                save()
        finally:
            runtime.stop()
    save()
    return result


def _arm_peaks(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    peaks = [r.get("peaks") or {} for r in rows]
    rams = [p["ram_available_min_gb"] for p in peaks if p.get("ram_available_min_gb") is not None]
    return {
        "vram_used_mib": max(
            (p["vram_used_mib"] for p in peaks if p.get("vram_used_mib") is not None), default=None
        ),
        "ram_available_min_gb": min(rams) if rams else None,
        "tree_private_mib": max(
            (p["tree_private_mib"] for p in peaks if p.get("tree_private_mib") is not None),
            default=None,
        ),
    }


def _check_graphs(
    plan: Mapping[str, Any], client: Any, workspace: Workspace, arms: Sequence[str]
) -> None:
    """Each arm's first graph against the running ComfyUI's own ``/object_info`` (classes, inputs and the files it lists).

    The pictures go up first: ``LoadImage`` lists only what is already in ComfyUI's input folder, and that folder starts empty."""

    for arm in arms:
        for name in plan_mod.input_names(plan, plan_mod.jobs_of(plan, arm)[0]):
            client.upload_image(workspace.input_path(name), overwrite=True)
    info = client.get_object_info()
    problems: list[str] = []
    for arm in arms:
        job = plan_mod.jobs_of(plan, arm)[0]
        problems += [
            f"{arm}: {p}"
            for p in graphs_mod.graph_problems(graphs_mod.build_graph(plan, job), info)
        ]
    if problems:
        raise RunRefused("; ".join(problems))
