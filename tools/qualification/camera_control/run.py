"""Prepare the inputs (CPU) and run the clips on a ComfyUI this harness starts itself.

The runtime, sampler, state files and failure classes are BERNINI-TRIAL's and the frame fetch is Wan-Move's. The operator
pauses and closes the app first; this harness reads no job database and never adopts a ComfyUI it did not start.
"""

from __future__ import annotations

import hashlib
import shutil
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from PIL import Image

from src.utils.atomic_io import atomic_write_json
from src.video.frames_out import encode_frames_out
from tools.qualification.bernini_trial.graphs import graph_digest, graph_problems
from tools.qualification.bernini_trial.plan import file_sha256
from tools.qualification.bernini_trial.run import (
    MAX_ATTEMPTS,
    POLL_SECONDS,
    Layout,
    RunStopped,
    TrialRefused,
    TrialRuntime,
    _error_text,
    _history_entry,
    _now,
    attempts_of,
    default_client,
    finished,
    load_results,
    load_submitted,
    probe_clip,
    vram_used_mib,
)
from tools.qualification.camera_control import graphs as graphs_mod
from tools.qualification.camera_control import guide as guide_mod
from tools.qualification.camera_control import plan as plan_mod
from tools.qualification.ident_screen.run import Sampler, classify_error
from tools.qualification.wan_move.plan import prepare_picture
from tools.qualification.wan_move.run import saved_frames

#: Appended to the harness's private copy of the model path config, so ``ModelPatchLoader`` can see the Uni3C file.
EXTRA_SECTION = """
camera_control_patches:
  base_path: {base}
  model_patches: model_patches
"""


class CameraRuntime(TrialRuntime):
    """BERNINI-TRIAL's runtime, with the ``model_patches`` folder added to the private path config."""

    def prepare(self) -> dict[str, list[Path]]:
        folders = super().prepare()
        target = self._layout.comfy_runtime / self._contract().extra_model_paths_file
        base = str(self._models_root).replace("\\", "/")
        with target.open("a", encoding="utf-8") as handle:
            handle.write(EXTRA_SECTION.format(base=base))
        return folders


def prepare_inputs(
    plan: Mapping[str, Any],
    layout: Layout,
    *,
    estimate: Callable[[Image.Image], Any] = guide_mod.estimate_disparity,
    encode: Callable[..., Any] = encode_frames_out,
    log: Callable[[str], None] = print,
) -> None:
    """Each picture's prepared copy and, for the Uni3C arm, one guide video per picture and move. CPU only."""

    layout.inputs.mkdir(parents=True, exist_ok=True)
    wanted = sorted(
        {(c.picture, c.move) for c in plan_mod.clips_of(plan) if c.arm == plan_mod.ARM_UNI3C}
    )
    for entry in plan["pictures"]:
        if file_sha256(Path(entry["image"])) != entry["sha256"]:
            raise TrialRefused(f"picture {entry['id']} changed since the plan was made")
        prepared = layout.inputs / plan_mod.prepared_name(entry)
        prepared.write_bytes(prepare_picture(Path(entry["image"])).to_png_bytes())
    for picture, move in wanted:
        entry = plan_mod.picture_of(plan, picture)
        target = layout.inputs / plan_mod.guide_name(entry, move)
        if target.is_file():
            continue
        log(f"guide {picture} {move}")
        with Image.open(layout.inputs / plan_mod.prepared_name(entry)) as image:
            frames = guide_mod.write_guide_frames(
                image,
                move,
                plan["frames"],
                layout.root / "guides" / f"{picture}-{move}",
                estimate=estimate,
            )
        record = encode(
            frame_paths=frames,
            output_dir=layout.root / "guides",
            stem=target.stem,
            fps=plan_mod.FPS,
            expected_frame_count=plan["frames"],
        )
        shutil.copyfile(record.video_path, target)


def inputs_of(plan: Mapping[str, Any], layout: Layout, clip: plan_mod.Clip) -> list[Path]:
    entry = plan_mod.picture_of(plan, clip.picture)
    found = [layout.inputs / plan_mod.prepared_name(entry)]
    if clip.arm == plan_mod.ARM_UNI3C:
        found.append(layout.inputs / plan_mod.guide_name(entry, clip.move))
    return found


def graph_issues(
    plan: Mapping[str, Any], clips: Sequence[plan_mod.Clip], info: Mapping[str, Any]
) -> list[str]:
    """Graph problems against a live ``/object_info``; the guide video is uploaded later, so its name is not listed yet."""

    found: set[str] = set()
    for clip in clips:
        found.update(graph_problems(graphs_mod.build_graph(plan, clip), info))
    return sorted(problem for problem in found if "(LoadVideo)" not in problem)


def run_clip(
    client: Any,
    plan: Mapping[str, Any],
    layout: Layout,
    clip: plan_mod.Clip,
    *,
    sampler: Sampler,
    submitted: dict[str, Any],
    attempt: int,
    warm: bool,
    probe: Callable[[Path], dict[str, Any]] = probe_clip,
    encode: Callable[..., Any] = encode_frames_out,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """One clip; the returned row is what ``results.json`` keeps."""

    from src.api.http_transport import DispatchOutcomeUnknown, HttpTransportError

    limit = float(plan["run"]["clip_limit_minutes"]) * 60.0
    graph = graphs_mod.build_graph(plan, clip)
    entry = plan_mod.picture_of(plan, clip.picture)
    row: dict[str, Any] = {
        "clip_id": clip.clip_id,
        "arm": clip.arm,
        "picture": clip.picture,
        "move": clip.move,
        "seed": clip.seed,
        "speed": clip.speed,
        "prompt": plan_mod.prompt_for(plan, clip),
        "frames": plan["frames"],
        "attempt": attempt,
        "graph_digest": graph_digest(graph),
        "warm": warm,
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
            for path in inputs_of(plan, layout, clip):
                client.upload_image(path, overwrite=True, expected_sha256=file_sha256(path))
            submitted.setdefault("attempts", {}).setdefault(clip.clip_id, []).append(
                {"at": _now(), "graph_digest": row["graph_digest"], "attempt": attempt}
            )
            atomic_write_json(layout.submitted, submitted, indent=1)
            try:
                reply = client.queue_prompt({"prompt": graph, "client_id": uuid.uuid4().hex})
            except DispatchOutcomeUnknown as exc:
                row["status"], row["error"] = "ambiguous", f"dispatch outcome unknown: {exc}"
                raise RunStopped(row["error"]) from exc
            row["prompt_id"] = str(reply.get("prompt_id") or "")
            if not row["prompt_id"]:
                row["error"] = f"ComfyUI refused the prompt: {reply}"
                return row
            deadline = clock() + limit
            while (history := _history_entry(client, row["prompt_id"])) is None:
                if clock() >= deadline:
                    client.interrupt(row["prompt_id"])
                    row["status"], row["error"] = "timeout", f"no result after {limit / 60:.0f} min"
                    return row
                sleep(POLL_SECONDS)
            if (history.get("status") or {}).get("status_str") == "error":
                row["error"] = _error_text(history)
                return row
            items = saved_frames(history, graph)
            if len(items) != plan["frames"]:
                row["status"] = "wrong_shape"
                row["error"] = f"{len(items)} frames were saved, not {plan['frames']}"
                return row
            folder = layout.root / "frames" / clip.clip_id
            folder.mkdir(parents=True, exist_ok=True)
            frames = []
            for number, item in enumerate(items):
                target = folder / f"{number:05d}.png"
                client.download_view(
                    item["filename"],
                    target,
                    subfolder=item.get("subfolder", ""),
                    file_type=item.get("type", "output"),
                )
                frames.append(target)
            row["frames_sha256"] = hashlib.sha256(
                "".join(file_sha256(frame) for frame in frames).encode()
            ).hexdigest()
            record = encode(
                frame_paths=frames,
                output_dir=layout.clips,
                stem=clip.clip_id,
                fps=plan_mod.FPS,
                expected_frame_count=plan["frames"],
            )
            row["path"] = str(record.video_path)
            row["shape"] = probe(Path(record.video_path))
            want = [*entry["size"], plan["frames"]]
            got = [row["shape"]["width"], row["shape"]["height"], row["shape"]["frames"]]
            if got != want:
                row["status"], row["error"] = "wrong_shape", f"the clip is {got}, not {want}"
                return row
            row["status"] = "completed"
    except HttpTransportError as exc:
        row["status"], row["error"] = "crashed", f"{type(exc).__name__}: {exc}"
        raise RunStopped(row["error"]) from exc
    finally:
        row["wall_seconds"] = round(clock() - started, 1)
        row["peaks"] = sampler.as_dict()
    return row


def estimate_minutes(
    results: Mapping[str, Any], remaining: Sequence[plan_mod.Clip]
) -> float | None:
    """What the rest is likely to take, from the mean completed clip of each arm."""

    means: dict[str, float] = {}
    for arm in plan_mod.ARMS:
        times = [
            r["wall_seconds"]
            for r in results["rows"]
            if r["arm"] == arm and r["status"] == "completed" and r["clip_id"] != "warmup"
        ]
        if times:
            means[arm] = sum(times) / len(times)
    if any(clip.arm not in means for clip in remaining):
        return None
    return round(sum(means[clip.arm] for clip in remaining) / 60.0, 1)


def run_screen(
    plan: Mapping[str, Any],
    layout: Layout,
    runtime: Any,
    *,
    canary: bool = False,
    client_factory: Callable[[str], Any] = default_client,
    sampler_factory: Callable[[Callable[[], int | None]], Any] | None = None,
    probe: Callable[[Path], dict[str, Any]] = probe_clip,
    encode: Callable[..., Any] = encode_frames_out,
    log: Callable[[str], None] = print,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """The warm-up, then the canary (first clip of each arm) or everything not yet done."""

    results = load_results(layout, plan_mod.plan_digest(plan))
    submitted = load_submitted(layout)
    every = plan_mod.clips_of(plan)
    wanted = plan_mod.canaries(every) if canary else every
    todo = [c for c in wanted if not finished(results, c.clip_id)]
    if not todo:
        return results
    warmup = plan_mod.warmup_clip(plan["pictures"][0]["id"], plan["seed"])
    make_sampler = sampler_factory or (lambda pid: Sampler(pid, vram=vram_used_mib))
    try:
        client = client_factory(runtime.start())
        if problems := graph_issues(plan, [warmup, *every], client.get_object_info()):
            raise RunStopped("the graphs do not match this ComfyUI: " + "; ".join(problems))
        family: str | None = None
        jobs = 0
        for clip in (warmup, *todo):
            while True:
                attempt = attempts_of(submitted, clip.clip_id) + 1
                if clip.clip_id != "warmup" and attempt > MAX_ATTEMPTS:
                    log(f"{clip.clip_id}: already attempted {MAX_ATTEMPTS} times; skipped")
                    break
                wanted_family = "fun" if clip.arm == plan_mod.ARM_FUN else "plain"
                if family not in (None, wanted_family):
                    client.free_memory()  # one model set at a time, so each peak is its own
                family = wanted_family
                row = run_clip(
                    client,
                    plan,
                    layout,
                    clip,
                    sampler=make_sampler(lambda: runtime.pid),
                    submitted=submitted,
                    attempt=attempt,
                    warm=jobs > 0,
                    probe=probe,
                    encode=encode,
                    sleep=sleep,
                    clock=clock,
                )
                jobs += 1
                row["error_class"] = classify_error(row["error"]) if row["error"] else ""
                log(f"{clip.clip_id}: {row['status']} in {row['wall_seconds']} s; {row['peaks']}")
                if clip.clip_id != "warmup":
                    results["rows"].append(row)
                    atomic_write_json(layout.results, results, indent=1)
                if row["error_class"] == "device_lost":
                    raise RunStopped(f"{clip.clip_id}: GPU device loss: {row['error']}")
                if row["error_class"] == "oom" and attempt < MAX_ATTEMPTS:
                    client.free_memory()
                    continue
                break
            if canary and clip.clip_id != "warmup" and row["status"] != "completed":
                raise RunStopped(f"the canary {clip.clip_id} did not complete: {row['error']}")
    finally:
        runtime.stop()
    return results


__all__ = [
    "CameraRuntime",
    "Layout",
    "RunStopped",
    "TrialRefused",
    "estimate_minutes",
    "prepare_inputs",
    "run_screen",
]
