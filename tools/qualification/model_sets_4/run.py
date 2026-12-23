"""Run one test on a ComfyUI this harness starts itself; what finished stays recorded, so a stopped run starts again.

The runtime, sampler and failure classes are the earlier pilots'. The operator pauses and closes the app first; this harness
reads no job database and never adopts a ComfyUI it did not start.
"""

from __future__ import annotations

import json
import shutil
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from src.utils.atomic_io import atomic_write_json
from src.video.frames_out import encode_frames_out
from tools.qualification.bernini_trial.graphs import graph_digest, graph_problems
from tools.qualification.bernini_trial.plan import file_sha256
from tools.qualification.bernini_trial.run import (
    MAX_ATTEMPTS,
    Layout,
    RunStopped,
    TrialRefused,
    _error_text,
    _history_entry,
    _now,
    default_client,
    finished,
    load_results,
    probe_clip,
    vram_used_mib,
)
from tools.qualification.camera_control.run import CameraRuntime
from tools.qualification.ident_screen.run import Sampler, classify_error
from tools.qualification.model_sets_4 import graphs as graphs_mod
from tools.qualification.model_sets_4 import plan as plan_mod
from tools.qualification.wan_move.plan import prepare_picture

#: Short, because the time of each step is the time its message is read.
POLL_SECONDS = 0.2
SAMPLERS = ("KSampler", "KSamplerAdvanced")


class StepTimer:
    """Sampling and loading time of one prompt, from the step messages of ComfyUI's progress socket.

    A sampler node first puts the model on the card and then runs its steps. The time per step is taken between the first
    and the last step message; the rest of the node's time before the first step is loading.
    """

    def __init__(self, graph: Mapping[str, Any]) -> None:
        self._samplers = {k for k, node in graph.items() if node["class_type"] in SAMPLERS}
        self._started: dict[str, float] = {}
        self._first: dict[str, tuple[int, float]] = {}
        self._last: dict[str, tuple[int, float]] = {}
        self._steps: dict[str, int] = {}

    def feed(self, text: str, prompt_id: str, now: float) -> None:
        try:
            message = json.loads(text)
        except ValueError:
            return
        data = message.get("data") if isinstance(message, dict) else None
        if not isinstance(data, dict) or data.get("prompt_id") != prompt_id:
            return
        node = data.get("node")
        if node not in self._samplers:
            return
        if message.get("type") == "executing":
            self._started.setdefault(node, now)
        elif message.get("type") == "progress" and int(data.get("value") or 0) > 0:
            step = int(data["value"])
            self._first.setdefault(node, (step, now))
            self._last[node] = (step, now)
            self._steps[node] = int(data.get("max") or step)

    def as_dict(self) -> dict[str, float | None]:
        """``None`` for both when a sampler's steps were not all seen; a guess is never written."""

        sampling = loading = 0.0
        for node in self._samplers:
            first, last = self._first.get(node), self._last.get(node)
            if node not in self._started or first is None or last is None or last[0] <= first[0]:
                return {"sampling_seconds": None, "loading_seconds": None}
            per_step = (last[1] - first[1]) / (last[0] - first[0])
            sampling += per_step * self._steps[node]
            loading += max(0.0, first[1] - self._started[node] - per_step * first[0])
        if not self._samplers:
            return {"sampling_seconds": None, "loading_seconds": None}
        return {"sampling_seconds": round(sampling, 1), "loading_seconds": round(loading, 1)}


def prepare_inputs(plan: Mapping[str, Any], layout: Layout) -> None:
    """Copy the pose maps, or the prepared start pictures, into the run folder after checking them against the plan."""

    layout.inputs.mkdir(parents=True, exist_ok=True)
    for case in plan["cases"]:
        if "image" not in case:
            continue
        source = Path(case["image"])
        if not source.is_file() or file_sha256(source) != case["sha256"]:
            raise TrialRefused(f"the picture of {case['id']} is missing or changed since the plan")
        target = layout.inputs / plan_mod.input_name(case)
        if plan["test"] == plan_mod.ORBIT:
            target.write_bytes(prepare_picture(source).to_png_bytes())
        else:
            shutil.copyfile(source, target)


def _read_steps(stream: Any, timer: StepTimer, prompt_id: str, now: float) -> bool:
    """Feed what has arrived; ``False`` once the socket can no longer be read (timing only, the job goes on)."""

    try:
        for text in stream.read_messages():
            timer.feed(text, prompt_id, now)
    except Exception:  # noqa: BLE001 - only the split of the time is lost, and the row says so
        return False
    return True


def _collect(
    client: Any,
    plan: Mapping[str, Any],
    layout: Layout,
    job: plan_mod.Job,
    graph: Mapping[str, Any],
    history: Mapping[str, Any],
    encode: Callable[..., Any],
    probe: Callable[[Path], dict[str, Any]],
) -> dict[str, str]:
    """Fetch what the job saved: ``{arm: picture or clip}``. Raises ``ValueError`` when it is not what was asked for."""

    want = plan.get("frames", 1)
    size = list(plan_mod.case_of(plan, job.case)["size"])
    found = {}
    for arm, node in graphs_mod.save_nodes(plan, graph).items():
        arm = arm or job.arm
        items = ((history.get("outputs") or {}).get(node) or {}).get("images") or []
        if len(items) != want:
            raise ValueError(f"{len(items)} pictures were saved for {arm}, not {want}")
        folder = layout.root / ("frames" if want > 1 else "pictures")
        folder = folder / job.job_id if want > 1 else folder
        folder.mkdir(parents=True, exist_ok=True)
        files = []
        for number, item in enumerate(items):
            name = f"{number:05d}.png" if want > 1 else f"{job.job_id}-{arm}.png"
            client.download_view(
                item["filename"],
                folder / name,
                subfolder=item.get("subfolder", ""),
                file_type=item.get("type", "output"),
            )
            files.append(folder / name)
        if want == 1:
            from PIL import Image

            with Image.open(files[0]) as picture:
                got = list(picture.size)
            if got != size:
                raise ValueError(f"the picture is {got}, not {size}")
            found[arm] = str(files[0])
            continue
        record = encode(
            frame_paths=files,
            output_dir=layout.clips,
            stem=job.job_id,
            fps=plan_mod.FPS,
            expected_frame_count=want,
        )
        shape = probe(Path(record.video_path))
        got = [shape["width"], shape["height"], shape["frames"]]
        if got != [*size, want]:
            raise ValueError(f"the clip is {got}, not {[*size, want]}")
        found[arm] = str(record.video_path)
    return found


def run_job(
    client: Any,
    plan: Mapping[str, Any],
    layout: Layout,
    job: plan_mod.Job,
    *,
    sampler: Sampler,
    encode: Callable[..., Any] = encode_frames_out,
    probe: Callable[[Path], dict[str, Any]] = probe_clip,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """One job; the returned row is what ``results.json`` keeps. Status ``crashed`` or ``ambiguous`` ends the run."""

    from src.api.http_transport import DispatchOutcomeUnknown, HttpTransportError

    limit = float(plan["run"]["job_limit_minutes"]) * 60.0
    graph = graphs_mod.build_graph(plan, job)
    timer = StepTimer(graph)
    row: dict[str, Any] = {
        "clip_id": job.job_id,  # the name the shared state helpers look for
        "arm": job.arm,
        "case": job.case,
        "seed": job.seed,
        "strength": job.strength,
        "graph_digest": graph_digest(graph),
        "started_at": _now(),
        "status": "failed",
        "outputs": {},
        "error": "",
    }
    layout.graphs.mkdir(parents=True, exist_ok=True)
    atomic_write_json(layout.graphs / f"{job.job_id}.json", graph, indent=1)
    stream = None
    started = clock()
    try:
        with sampler:
            uploads = [
                node["inputs"]["image"]
                for node in graph.values()
                if node["class_type"] == "LoadImage"
            ]
            for name in uploads:
                path = layout.inputs / name
                client.upload_image(path, overwrite=True, expected_sha256=file_sha256(path))
            client_id = uuid.uuid4().hex
            stream = client.open_progress_socket(client_id)
            started = clock()
            reply = client.queue_prompt({"prompt": graph, "client_id": client_id})
            prompt_id = str(reply.get("prompt_id") or "")
            if not prompt_id:
                row["error"] = f"ComfyUI refused the prompt: {reply}"
                return row
            history = None
            reading = stream is not None
            while history is None:
                if reading:
                    reading = _read_steps(stream, timer, prompt_id, clock())
                history = _history_entry(client, prompt_id)
                if history is None:
                    if clock() - started >= limit:
                        client.interrupt(prompt_id)
                        row["status"] = "timeout"
                        row["error"] = f"no result after {limit / 60:.0f} min"
                        return row
                    sleep(POLL_SECONDS)
            row["wall_seconds"] = round(clock() - started, 1)
            if reading:
                _read_steps(stream, timer, prompt_id, clock())
            if (history.get("status") or {}).get("status_str") == "error":
                row["error"] = _error_text(history)
                return row
            row["outputs"] = _collect(client, plan, layout, job, graph, history, encode, probe)
            row["status"] = "completed"
    except DispatchOutcomeUnknown as exc:
        row["status"], row["error"] = "ambiguous", f"dispatch outcome unknown: {exc}"
    except HttpTransportError as exc:
        row["status"], row["error"] = "crashed", f"{type(exc).__name__}: {exc}"
    except ValueError as exc:
        row["status"], row["error"] = "wrong_shape", str(exc)
    finally:
        if stream is not None:
            stream.close()
        row.setdefault("wall_seconds", round(clock() - started, 1))
        row.update(timer.as_dict())
        row["peaks"] = sampler.as_dict()
    return row


def failures(results: Mapping[str, Any], job_id: str) -> int:
    return sum(r["clip_id"] == job_id and r["status"] != "completed" for r in results["rows"])


def left_over(plan: Mapping[str, Any], results: Mapping[str, Any]) -> list[plan_mod.Job]:
    return [job for job in plan_mod.jobs_of(plan) if not finished(results, job.job_id)]


def run_test(
    plan: Mapping[str, Any],
    layout: Layout,
    runtime: Any,
    *,
    canary: bool = False,
    client_factory: Callable[[str], Any] = default_client,
    sampler_factory: Callable[[Callable[[], int | None]], Any] | None = None,
    encode: Callable[..., Any] = encode_frames_out,
    probe: Callable[[Path], dict[str, Any]] = probe_clip,
    log: Callable[[str], None] = print,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """The discarded warm-up, then every job not yet done (``canary``: only those of the first case).

    A job that was cut off leaves no row and simply runs again; one that failed ``MAX_ATTEMPTS`` times is left out.
    """

    results = load_results(layout, plan_mod.plan_digest(plan))
    todo = [
        job
        for job in left_over(plan, results)
        if failures(results, job.job_id) < MAX_ATTEMPTS
        and (not canary or job.case == plan["cases"][0]["id"])
    ]
    if not todo:
        return results
    make_sampler = sampler_factory or (lambda pid: Sampler(pid, vram=vram_used_mib))
    try:
        client = client_factory(runtime.start())
        info = client.get_object_info()
        problems = {
            p for job in todo for p in graph_problems(graphs_mod.build_graph(plan, job), info)
        }
        if problems:
            raise RunStopped("the graphs do not match this ComfyUI: " + "; ".join(sorted(problems)))
        for job in (plan_mod.warmup_job(plan), *todo):
            warmup = job.job_id == "warmup"
            while True:
                row = run_job(
                    client,
                    plan,
                    layout,
                    job,
                    sampler=make_sampler(lambda: runtime.pid),
                    encode=encode,
                    probe=probe,
                    sleep=sleep,
                    clock=clock,
                )
                row["error_class"] = classify_error(row["error"]) if row["error"] else ""
                log(
                    f"{job.job_id}: {row['status']} in {row['wall_seconds']} s "
                    f"(sampling {row['sampling_seconds']}, loading {row['loading_seconds']}) {row['error']}"
                )
                if warmup:
                    results.setdefault("warmups", []).append(row)
                else:
                    results["rows"].append(row)
                atomic_write_json(layout.results, results, indent=1)
                if row["status"] in ("crashed", "ambiguous") or row["error_class"] == "device_lost":
                    raise RunStopped(f"{job.job_id}: {row['error']}")
                if row["status"] == "completed":
                    break
                if warmup or canary:
                    raise RunStopped(f"{job.job_id} did not complete: {row['error']}")
                if row["error_class"] != "oom" or failures(results, job.job_id) >= MAX_ATTEMPTS:
                    break
                client.free_memory()
    finally:
        runtime.stop()
    return results


def estimate_left(
    plan: Mapping[str, Any], results: Mapping[str, Any], jobs: Sequence[plan_mod.Job]
) -> float | None:
    """Minutes for ``jobs`` from this run's own mean per arm; ``None`` while an arm has no finished job."""

    means = {}
    for arm in {job.arm for job in jobs}:
        times = [
            r["wall_seconds"]
            for r in results["rows"]
            if r["arm"] == arm and r["status"] == "completed"
        ]
        if not times:
            return None
        means[arm] = sum(times) / len(times)
    return round(sum(means[job.arm] for job in jobs) / 60, 1)


__all__ = [
    "CameraRuntime",
    "Layout",
    "RunStopped",
    "StepTimer",
    "TrialRefused",
    "estimate_left",
    "left_over",
    "prepare_inputs",
    "run_job",
    "run_test",
]
