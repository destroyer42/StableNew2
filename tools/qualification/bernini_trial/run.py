"""The BERNINI-TRIAL runner: one clip at a time on the managed ComfyUI, resumable, with the app's queue checked before every clip.

Order of things for each clip: the app's job queue must be empty, or paused with nothing running (if not, this harness stops its own
ComfyUI and waits, then starts it again), the graph is written to disk and its digest recorded, ``submitted.json``
is written BEFORE the prompt is sent, the clip is polled to the end and downloaded, its shape is probed, and the row (wall time,
cold or warm, peak VRAM, lowest free RAM, seed, graph digest) is saved atomically. A resume skips every finished clip, and a clip
that was submitted but never finished counts as an attempt. The harness never touches a ComfyUI it did not start, never closes
the app, and never writes the live ``extra_model_paths.yaml``.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.utils.atomic_io import atomic_write_json
from tools.qualification.bernini_trial import files as files_mod
from tools.qualification.bernini_trial import graphs as graphs_mod
from tools.qualification.bernini_trial import plan as plan_mod
from tools.qualification.char_lib_cls1.run import port_open
from tools.qualification.ident_screen.run import Sampler, classify_error

__all__ = [
    "Layout",
    "RunStopped",
    "TrialRefused",
    "TrialRuntime",
    "active_jobs",
    "probe_clip",
    "run_trial",
    "vram_used_mib",
]

COMFY_PORT = 8188
POLL_SECONDS = 2.0
IDLE_POLL_SECONDS = 30.0
SETTLED_VRAM_MIB = 2500
SETTLE_POLL_SECONDS = 10.0
SETTLE_CHECKS = 18
MAX_ATTEMPTS = 2
VIDEO_SUFFIXES = (".mp4", ".webm", ".mkv", ".mov")
IDLE_STATES = ("completed", "failed", "cancelled")

Log = Callable[[str], None]


class TrialRefused(Exception):
    """The run is refused before anything starts; nothing was sent to a GPU."""


class RunStopped(Exception):
    """The run stops here (device loss, a crash, an ambiguous dispatch, a slow first clip); what finished stays recorded."""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


# ------------------------------------------------------------------------------ layout


@dataclass(frozen=True)
class Layout:
    """The run folder: everything the trial writes, in one place (the CONT-3 evidence is never written)."""

    root: Path

    @property
    def results(self) -> Path:
        return self.root / "results.json"

    @property
    def submitted(self) -> Path:
        return self.root / "submitted.json"

    @property
    def inputs(self) -> Path:
        return self.root / "inputs"

    @property
    def clips(self) -> Path:
        return self.root / "clips"

    @property
    def graphs(self) -> Path:
        return self.root / "graphs"

    @property
    def comfy_runtime(self) -> Path:
        return self.root / "comfy_runtime"

    @property
    def hash_cache(self) -> Path:
        return self.root / "hashes.json"

    def clip_path(self, clip_id: str) -> Path:
        return self.clips / f"{clip_id}.mp4"


# ------------------------------------------------------------------------------ probes


def vram_used_mib() -> int | None:
    """Total GPU memory in use, in MiB, from ``nvidia-smi``'s ``memory.used`` alone.

    The identity run's sampler read 0 for every job because the shared probe asked for seven fields and crashed on this
    driver's output; this asks for one and returns ``None`` (not 0) when it cannot read.
    """

    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            text=True,
            timeout=10,
        )
        return int(out.strip().splitlines()[0].strip())
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def _queue_paused(connection: sqlite3.Connection) -> bool:
    """The owner's "Pause queue" setting. A missing or unreadable setting counts as not paused."""

    try:
        row = connection.execute(
            "select value from repository_metadata where key = 'queue_paused'"
        ).fetchone()
        return row is not None and json.loads(row[0]) is True
    except (sqlite3.Error, ValueError, TypeError):
        return False


def active_jobs(jobs_db: Path) -> int:
    """The app's jobs that keep the card busy (read-only sqlite; the app is never contacted).

    Every job not completed, failed or cancelled counts. While the owner has the queue paused, jobs that are only
    ``queued`` cannot start, so they do not count; a running or dispatched one still does.
    """

    marks = ",".join("?" for _ in IDLE_STATES)
    uri = f"file:{Path(jobs_db).as_posix()}?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=10)
    try:
        ignored = IDLE_STATES
        if _queue_paused(connection):
            ignored = (*IDLE_STATES, "queued")
            marks = ",".join("?" for _ in ignored)
        row = connection.execute(
            f"select count(*) from jobs where status not in ({marks})", ignored
        ).fetchone()
    finally:
        connection.close()
    return int(row[0])


def probe_clip(path: Path) -> dict[str, Any]:
    """Width, height, frame count and fps of a finished clip, read by ffprobe (counted, not guessed)."""

    exe = shutil.which("ffprobe")
    if exe is None:
        from src.pipeline.video import resolve_ffmpeg_executable

        ffmpeg = resolve_ffmpeg_executable()
        candidate = ffmpeg.with_name("ffprobe.exe") if ffmpeg else None
        if candidate is None or not candidate.is_file():
            raise TrialRefused("ffprobe was not found; the clip shapes cannot be checked")
        exe = str(candidate)
    out = subprocess.check_output(
        [
            exe,
            "-v",
            "error",
            "-count_frames",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height,nb_read_frames,r_frame_rate",
            "-of",
            "default=noprint_wrappers=1",
            str(path),
        ],
        text=True,
        timeout=120,
    )
    values = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
    num, _slash, den = values.get("r_frame_rate", "0/1").partition("/")
    fps = float(num) / float(den or 1) if float(den or 1) else 0.0
    return {
        "width": int(values["width"]),
        "height": int(values["height"]),
        "frames": int(values["nb_read_frames"]),
        "fps": round(fps, 3),
    }


# ------------------------------------------------------------------------------ runtime


class TrialRuntime:
    """The managed ComfyUI, started from a private runtime folder. The live yaml is copied and extended, never edited."""

    def __init__(
        self,
        layout: Layout,
        models_root: Path,
        *,
        port: int = COMFY_PORT,
        install_root: Path | None = None,
        release: str | None = None,
    ) -> None:
        """``install_root`` (the folder holding ``<release>-py<minor>``) and ``release`` (e.g. ``v0.48.2``) default
        to the contract's own, so every existing harness behaves as before."""

        self._layout, self._models_root, self._port = layout, models_root, port
        self._install_root, self._release = install_root, release
        self._manager: Any = None
        self._detection: Any = None
        self.base_url = f"http://127.0.0.1:{port}"
        self.command: list[str] = []

    @property
    def pid(self) -> int | None:
        return self._manager.pid if self._manager is not None else None

    @property
    def workdir(self) -> Path | None:
        """ComfyUI's source folder once ``prepare`` has run."""

        return Path(self._detection.workdir) if self._detection is not None else None

    def _contract(self) -> Any:
        import dataclasses

        from src.video.managed_comfy_runtime import load_managed_comfy_contract

        contract = load_managed_comfy_contract()
        if self._release:
            release = self._release if self._release.startswith("v") else f"v{self._release}"
            contract = dataclasses.replace(contract, release=release, version=release[1:])
        return contract

    @property
    def running(self) -> bool:
        return self._manager is not None

    def prepare(self) -> dict[str, list[Path]]:
        """Write the private runtime folder and yaml; return the model search folders (nothing is started)."""

        from src.video.managed_comfy_runtime import detect_managed_comfy

        contract = self._contract()
        live = detect_managed_comfy(contract, port=self._port, install_root=self._install_root)
        runtime = self._layout.comfy_runtime
        for folder in contract.runtime_folders:
            (runtime / folder).mkdir(parents=True, exist_ok=True)
        source = live.runtime_dir / contract.extra_model_paths_file
        if not source.is_file():
            raise TrialRefused(f"the live model path config is missing: {source}")
        target = runtime / contract.extra_model_paths_file
        target.write_text(
            files_mod.with_trial_models(source.read_text(encoding="utf-8"), self._models_root),
            encoding="utf-8",
        )
        self._detection = detect_managed_comfy(
            contract, port=self._port, runtime_dir=runtime, install_root=self._install_root
        )
        if not self._detection.command:
            raise TrialRefused(
                "the managed ComfyUI is not ready: " + "; ".join(self._detection.problems)
            )
        self.command = list(self._detection.command)
        return files_mod.search_folders(target, Path(self._detection.workdir))

    def start(self) -> str:
        from src.video.comfy_process_manager import ComfyProcessConfig, ComfyProcessManager

        if self._detection is None:
            self.prepare()
        if port_open("127.0.0.1", self._port):
            raise TrialRefused(
                f"something already listens on port {self._port}; this harness never adopts, probes or stops "
                "a ComfyUI it did not start"
            )
        config = ComfyProcessConfig(
            command=list(self._detection.command),
            working_dir=self._detection.workdir,
            base_url=self._detection.base_url,
            startup_timeout_seconds=300.0,
            log_path=self._layout.comfy_runtime / "comfy.log",
        )
        self._manager = ComfyProcessManager(config)
        if not self._manager.ensure_running():
            self.stop()
            raise RunStopped("the trial's ComfyUI did not become ready")
        self.base_url = str(self._detection.base_url)
        return self.base_url

    def stop(self) -> None:
        if self._manager is not None:
            self._manager.stop()
            self._manager = None


def default_client(base_url: str) -> Any:
    from src.video.comfy_api_client import ComfyApiClient

    return ComfyApiClient(base_url=base_url, direct=True)


# ------------------------------------------------------------------------------ state files


def _read(path: Path, default: Mapping[str, Any]) -> dict[str, Any]:
    if path.is_file():
        import json

        return dict(json.loads(path.read_text(encoding="utf-8")))
    return dict(default)


def load_results(layout: Layout, digest: str) -> dict[str, Any]:
    data = _read(layout.results, {"plan_digest": digest, "rows": []})
    if data.get("plan_digest") != digest:
        raise TrialRefused(
            "results.json was written for a different plan digest; this run folder is not reused"
        )
    return data


def load_submitted(layout: Layout) -> dict[str, Any]:
    return _read(layout.submitted, {"attempts": {}})


def attempts_of(submitted: Mapping[str, Any], clip_id: str) -> int:
    return len(submitted.get("attempts", {}).get(clip_id, []))


def finished(results: Mapping[str, Any], clip_id: str) -> bool:
    return any(
        row["clip_id"] == clip_id and row["status"] == "completed" for row in results["rows"]
    )


# ------------------------------------------------------------------------------ one clip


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


def find_video(entry: Mapping[str, Any], graph: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """The clip the graph's ``SaveVideo`` node wrote (listed under ``images`` with ``animated`` set).

    Never just the first video in the entry: ``LoadVideo`` reports its own source clip there too, as ``type: input``.
    """

    outputs = entry.get("outputs") or {}
    for node_id, node in graph.items():
        if node["class_type"] != "SaveVideo":
            continue
        for kind in ("images", "videos", "gifs"):
            for item in (outputs.get(node_id) or {}).get(kind) or []:
                is_video = str(item.get("filename", "")).lower().endswith(VIDEO_SUFFIXES)
                if is_video and str(item.get("type") or "output") == "output":
                    return item
    return None


def run_clip(
    client: Any,
    plan: Mapping[str, Any],
    layout: Layout,
    clip: plan_mod.Clip,
    *,
    sampler: Sampler,
    warm: bool,
    process_job_index: int,
    attempt: int,
    submitted: dict[str, Any],
    probe: Callable[[Path], dict[str, Any]] = probe_clip,
    timeout_seconds: float | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """Run one clip; the returned row is what ``results.json`` keeps. Raises ``RunStopped`` where the run must stop."""

    from src.api.http_transport import DispatchOutcomeUnknown, HttpTransportError

    limit = timeout_seconds or float(plan["run"]["clip_limit_minutes"]) * 60.0
    graph = graphs_mod.build_graph(plan, clip)
    digest = graphs_mod.graph_digest(graph)
    names = graphs_mod.input_names(clip)
    row: dict[str, Any] = {
        "clip_id": clip.clip_id,
        "case": clip.case,
        "task": clip.task,
        "smoke": clip.smoke,
        "seed": clip.seed,
        "frames": clip.frames,
        "attempt": attempt,
        "plan_digest": plan_mod.plan_digest(plan),
        "graph_digest": digest,
        "prompt": plan_mod.prompt_for(plan, clip),
        "warm": warm,
        "process_job_index": process_job_index,
        "started_at": _now(),
        "status": "failed",
        "path": None,
        "prompt_id": None,
        "error": "",
        "wall_seconds": None,
    }
    atomic_write_json(layout.graphs / f"{clip.clip_id}.json", graph, indent=1)
    started = clock()
    try:
        with sampler:
            row["vram_baseline_mib"] = sampler.vram_used_mib
            input_digests = set()
            for kind, name in names.items():
                path = layout.inputs / name
                input_digest = plan_mod.file_sha256(path)
                input_digests.add(input_digest)
                client.upload_image(path, overwrite=True, expected_sha256=input_digest)
                row.setdefault("inputs", {})[kind] = name
            submitted.setdefault("attempts", {}).setdefault(clip.clip_id, []).append(
                {"at": _now(), "graph_digest": digest, "attempt": attempt}
            )
            atomic_write_json(layout.submitted, submitted, indent=1)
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
            deadline = clock() + limit
            entry = None
            while entry is None:
                entry = _history_entry(client, prompt_id)
                if entry is not None:
                    break
                if clock() >= deadline:
                    try:
                        client.interrupt(prompt_id)
                    except Exception:  # noqa: BLE001 - recorded as a timeout either way
                        pass
                    row["status"] = "timeout"
                    row["error"] = f"no result after {limit / 60:.0f} minutes"
                    return row
                sleep(POLL_SECONDS)
            if (entry.get("status") or {}).get("status_str") == "error":
                row["error"] = _error_text(entry)
                return row
            video = find_video(entry, graph)
            if video is None:
                row["error"] = "the history entry has no saved clip"
                return row
            target = layout.clip_path(clip.clip_id)
            client.download_view(
                video["filename"],
                target,
                subfolder=video.get("subfolder", ""),
                file_type=video.get("type", "output"),
            )
            row["path"] = str(target)
            row["output_sha256"] = plan_mod.file_sha256(target)
            if row["output_sha256"] in input_digests:
                row["error"] = "the saved clip is byte for byte one of its own inputs"
                return row
            row["shape"] = probe(target)
            want = [int(plan["size"][0]), int(plan["size"][1]), clip.frames]
            got = [row["shape"]["width"], row["shape"]["height"], row["shape"]["frames"]]
            if got != want:
                row["status"] = "wrong_shape"
                row["error"] = (
                    f"the clip is {got[0]}x{got[1]} with {got[2]} frames; the plan says {want}"
                )
                return row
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


# ------------------------------------------------------------------------------ the run


def _save(layout: Layout, results: dict[str, Any]) -> None:
    atomic_write_json(layout.results, results, indent=1)


def prepare_inputs(plan: Mapping[str, Any], layout: Layout, cont3_run: Path) -> None:
    """Check every CONT-3 input against the plan, then copy the ones the graphs load into the run folder (the evidence is read only)."""

    paths = plan_mod.check_inputs(plan, cont3_run)
    layout.inputs.mkdir(parents=True, exist_ok=True)
    for case in plan["cases"]:
        for clip_task in plan_mod.TASKS:
            clip = plan_mod.Clip("-", case["case"], clip_task, 0, 0)
            names = graphs_mod.input_names(clip)
            shutil.copyfile(paths[f"{case['case']}/picture"], layout.inputs / names["picture"])
            if "source" in names:
                shutil.copyfile(paths[f"{case['case']}/drifted"], layout.inputs / names["source"])


def pending(
    plan: Mapping[str, Any],
    results: Mapping[str, Any],
    submitted: Mapping[str, Any],
    *,
    only: Sequence[str] | None = None,
) -> list[plan_mod.Clip]:
    """The planned clips still to run, in plan order: not finished and under the attempt limit."""

    out = []
    for clip in plan_mod.clips_of(plan):
        if only is not None and clip.clip_id not in only:
            continue
        if finished(results, clip.clip_id) or attempts_of(submitted, clip.clip_id) >= MAX_ATTEMPTS:
            continue
        out.append(clip)
    return out


def run_trial(
    plan: Mapping[str, Any],
    layout: Layout,
    runtime: Any,
    *,
    clips: Sequence[plan_mod.Clip],
    queue_count: Callable[[], int],
    client_factory: Callable[[str], Any] = default_client,
    sampler_factory: Callable[[Callable[[], int | None]], Sampler] | None = None,
    probe: Callable[[Path], dict[str, Any]] = probe_clip,
    log: Log = print,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    max_idle_wait_seconds: float = 6 * 3600.0,
    vram_probe: Callable[[], int | None] | None = None,
) -> dict[str, Any]:
    """Run ``clips`` in order. Each clip waits for the app's queue to be idle first. Returns the saved results."""

    digest = plan_mod.plan_digest(plan)
    results = load_results(layout, digest)
    submitted = load_submitted(layout)
    state: dict[str, Any] = {"client": None, "jobs": 0, "checked": False}
    make_sampler = sampler_factory or (lambda pid: Sampler(pid, vram=vram_used_mib))

    def gate(clip_id: str) -> float:
        waited = 0.0
        if queue_count() == 0:
            return waited
        log(
            f"{clip_id}: the app has jobs; stopping the trial's ComfyUI and waiting for an empty or paused queue"
        )
        runtime.stop()
        state.update(client=None, jobs=0, checked=False)
        began = clock()
        while queue_count() != 0:
            waited = clock() - began
            if waited > max_idle_wait_seconds:
                raise RunStopped(f"the app's queue did not empty in {waited / 3600:.1f} hours")
            sleep(IDLE_POLL_SECONDS)
        return round(clock() - began, 1)

    def let_the_card_settle() -> None:
        """Give the last job's memory up to 3 minutes to be released before this harness loads its own models."""

        read = vram_probe or vram_used_mib
        used = read()
        for _ in range(SETTLE_CHECKS):
            if used is None or used < SETTLED_VRAM_MIB:
                return
            sleep(SETTLE_POLL_SECONDS)
            used = read()
        log(f"the card still holds {used} MiB; going on")

    def client_for_clip() -> Any:
        if state["client"] is None:
            let_the_card_settle()
            base_url = runtime.start()
            state["client"] = client_factory(base_url)
            state["jobs"] = 0
            state["checked"] = False
            log(f"the trial's ComfyUI is up at {base_url}")
        if not state["checked"]:
            problems = []
            info = state["client"].get_object_info()
            for clip in {
                c.task: c for c in [*plan_mod.clips_of(plan), plan_mod.smoke_clip(plan)]
            }.values():
                problems += graphs_mod.graph_problems(graphs_mod.build_graph(plan, clip), info)
            if problems:
                raise RunStopped(
                    "the graphs do not match this ComfyUI: " + "; ".join(sorted(set(problems)))
                )
            state["checked"] = True
        return state["client"]

    try:
        for clip in clips:
            if not clip.smoke:
                smoke = [r for r in results["rows"] if r["smoke"] and r["status"] == "completed"]
                if not smoke:
                    raise TrialRefused("the smoke clip has not completed; run it first")
            if attempts_of(submitted, clip.clip_id) >= MAX_ATTEMPTS:
                log(f"{clip.clip_id}: already attempted {MAX_ATTEMPTS} times; skipped")
                continue
            if finished(results, clip.clip_id):
                continue
            while True:
                waited = gate(clip.clip_id)
                client = client_for_clip()
                sampler = make_sampler(lambda: runtime.pid)
                attempt = attempts_of(submitted, clip.clip_id) + 1
                warm = state["jobs"] > 0
                log(
                    f"{clip.clip_id}: attempt {attempt}, {'warm' if warm else 'cold'}, {clip.frames} frames"
                )
                row = run_clip(
                    client,
                    plan,
                    layout,
                    clip,
                    sampler=sampler,
                    warm=warm,
                    process_job_index=state["jobs"],
                    attempt=attempt,
                    submitted=submitted,
                    probe=probe,
                    sleep=sleep,
                    clock=clock,
                )
                state["jobs"] += 1
                row["queue_waited_seconds"] = waited
                row["error_class"] = classify_error(row["error"]) if row["error"] else ""
                results["rows"].append(row)
                _save(layout, results)
                log(f"{clip.clip_id}: {row['status']} in {row['wall_seconds']} s; {row['peaks']}")
                if row["error_class"] == "device_lost":
                    raise RunStopped(
                        f"{clip.clip_id}: the GPU reported a device loss: {row['error']}"
                    )
                if row["error_class"] == "oom" and attempt < MAX_ATTEMPTS:
                    log(f"{clip.clip_id}: out of memory; unloading models and retrying once")
                    try:
                        client.free_memory()
                    except Exception:  # noqa: BLE001 - the retry still goes ahead
                        pass
                    continue
                break
            if clip.smoke:
                peaks = row["peaks"]
                if row["status"] == "completed" and (
                    peaks["vram_used_mib"] <= 0 or peaks["samples"] < 2
                ):
                    raise RunStopped(
                        "the smoke clip reports no real VRAM figure; the sampler is broken and the run stops"
                    )
            elif (
                row["status"] == "completed"
                and not any(
                    r["status"] == "completed" and not r["smoke"] for r in results["rows"][:-1]
                )
                and row["wall_seconds"] > float(plan["run"]["stop_report_minutes"]) * 60
            ):
                raise RunStopped(
                    f"the first full clip took {row['wall_seconds'] / 60:.0f} minutes, over "
                    f"{plan['run']['stop_report_minutes']}; the run stops for a report"
                )
    finally:
        runtime.stop()
    return results
