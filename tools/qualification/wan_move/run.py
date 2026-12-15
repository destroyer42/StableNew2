"""Run the plan's clips on a ComfyUI this harness starts itself, recording VRAM, RAM and time.

The runtime, sampler, queue check, state files and failure classes are BERNINI-TRIAL's, imported. What differs: both
workflows save frames (``SaveImage``), which are fetched and encoded with the product's ``encode_frames_out``.
"""

from __future__ import annotations

import hashlib
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from src.utils.atomic_io import atomic_write_json
from src.video.frames_out import encode_frames_out
from tools.qualification.bernini_trial.files import _cached_sha256, locate
from tools.qualification.bernini_trial.graphs import graph_digest, graph_problems
from tools.qualification.bernini_trial.plan import SourceRefused, file_sha256
from tools.qualification.bernini_trial.run import (
    IDLE_POLL_SECONDS,
    MAX_ATTEMPTS,
    POLL_SECONDS,
    SETTLE_CHECKS,
    SETTLE_POLL_SECONDS,
    SETTLED_VRAM_MIB,
    Layout,
    RunStopped,
    TrialRefused,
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
from tools.qualification.ident_screen.run import Sampler, classify_error
from tools.qualification.wan_move import plan as plan_mod

FPS = 16
#: ComfyUI loader input -> the model folder kind it reads.
ROLES = {
    "UNETLoader.unet_name": "diffusion_models",
    "LoraLoaderModelOnly.lora_name": "loras",
    "CLIPLoader.clip_name": "text_encoders",
    "VAELoader.vae_name": "vae",
    "CLIPVisionLoader.clip_name": "clip_vision",
}


def check_models(
    plan: Mapping[str, Any],
    folders: Mapping[str, Any],
    *,
    cache_file: Path | None = None,
    hasher: Callable[[Path], str] = file_sha256,
) -> dict[str, Path]:
    """``id -> path`` of the five Wan-Move files; raises ``SourceRefused``. Reads only, never downloads.

    The catalog pins no sizes, so a size is checked only when a plan entry carries one.
    """

    found: dict[str, Path] = {}
    problems: list[str] = []
    for pin in plan["models"]:
        path = locate(pin["filename"], ROLES[pin["loader"]], folders)
        if path is None:
            problems.append(f"{pin['id']}: {pin['filename']} is not visible to the pilot's ComfyUI")
        elif pin.get("size") and path.stat().st_size != int(pin["size"]):
            problems.append(f"{pin['id']}: {path} has a different size from the plan")
        elif _cached_sha256(path, cache_file, hasher) != pin["sha256"]:
            problems.append(f"{pin['id']}: {path} has a different SHA-256 from the plan")
        else:
            found[pin["id"]] = path
    if problems:
        raise SourceRefused(problems)
    return found


def model_folders(runtime: Any) -> dict[str, list[Path]]:
    """The runtime's search folders, plus ComfyUI's own ``models/clip_vision`` (the shared helper does not list it)."""

    from src.video.managed_comfy_runtime import detect_managed_comfy, load_managed_comfy_contract

    folders = dict(runtime.prepare())
    workdir = Path(detect_managed_comfy(load_managed_comfy_contract()).workdir)
    folders["clip_vision"] = [*folders.get("clip_vision", []), workdir / "models" / "clip_vision"]
    return folders


def prepare_inputs(plan: Mapping[str, Any], layout: Layout) -> None:
    """Write each picture's prepared (cover-cropped) copy, which is what every arm uploads."""

    layout.inputs.mkdir(parents=True, exist_ok=True)
    for entry in plan["pictures"]:
        target = layout.inputs / plan_mod.prepared_name(entry)
        target.write_bytes(plan_mod.prepare_picture(Path(entry["image"])).to_png_bytes())


def saved_frames(entry: Mapping[str, Any], graph: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    outputs = entry.get("outputs") or {}
    return [
        item
        for node_id, node in graph.items()
        if node["class_type"] == "SaveImage"
        for item in (outputs.get(node_id) or {}).get("images") or []
        if str(item.get("type") or "output") == "output"
    ]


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
    """One clip; the returned row is what ``results.json`` keeps. Raises ``RunStopped`` where the run must stop."""

    from src.api.http_transport import DispatchOutcomeUnknown, HttpTransportError

    limit = float(plan["run"]["clip_limit_minutes"]) * 60.0
    graph, _tracks = plan_mod.build_graph(plan, clip)
    entry_plan = plan_mod.picture_of(plan, clip.picture)
    row: dict[str, Any] = {
        "clip_id": clip.clip_id,
        "arm": clip.arm,
        "picture": clip.picture,
        "path_id": clip.path,
        "seed": clip.seed,
        "frames": clip.frames,
        "strength": clip.strength,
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
            row["vram_baseline_mib"] = sampler.vram_used_mib
            picture = layout.inputs / plan_mod.prepared_name(entry_plan)
            client.upload_image(picture, overwrite=True, expected_sha256=file_sha256(picture))
            submitted.setdefault("attempts", {}).setdefault(clip.clip_id, []).append(
                {"at": _now(), "graph_digest": row["graph_digest"], "attempt": attempt}
            )
            atomic_write_json(layout.submitted, submitted, indent=1)
            try:
                reply = client.queue_prompt({"prompt": graph, "client_id": uuid.uuid4().hex})
            except DispatchOutcomeUnknown as exc:
                row["status"], row["error"] = "ambiguous", f"dispatch outcome unknown: {exc}"
                raise RunStopped(row["error"]) from exc
            prompt_id = str(reply.get("prompt_id") or "")
            row["prompt_id"] = prompt_id
            if not prompt_id:
                row["error"] = f"ComfyUI refused the prompt: {reply}"
                return row
            deadline = clock() + limit
            while (entry := _history_entry(client, prompt_id)) is None:
                if clock() >= deadline:
                    try:
                        client.interrupt(prompt_id)
                    except Exception:  # noqa: BLE001 - recorded as a timeout either way
                        pass
                    row["status"], row["error"] = "timeout", f"no result after {limit / 60:.0f} min"
                    return row
                sleep(POLL_SECONDS)
            if (entry.get("status") or {}).get("status_str") == "error":
                row["error"] = _error_text(entry)
                return row
            items = saved_frames(entry, graph)
            if len(items) != clip.frames:
                row["status"] = "wrong_shape"
                row["error"] = f"{len(items)} frames were saved; the plan says {clip.frames}"
                return row
            folder = layout.root / "frames" / clip.clip_id
            folder.mkdir(parents=True, exist_ok=True)
            for old in folder.glob("*.png"):
                old.unlink()  # this harness's own frames of an earlier attempt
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
                fps=FPS,
                expected_frame_count=clip.frames,
            )
            row["path"] = str(record.video_path)
            row["shape"] = probe(Path(record.video_path))
            want = [*entry_plan["size"], clip.frames]
            got = [row["shape"]["width"], row["shape"]["height"], row["shape"]["frames"]]
            if got != want:
                row["status"] = "wrong_shape"
                row["error"] = f"the clip is {got}; the plan says {want}"
                return row
            row["status"] = "completed"
    except HttpTransportError as exc:
        row["status"], row["error"] = "crashed", f"{type(exc).__name__}: {exc}"
        raise RunStopped(row["error"]) from exc
    finally:
        row["wall_seconds"] = round(clock() - started, 1)
        row["peaks"] = sampler.as_dict()
    return row


def run_pilot(
    plan: Mapping[str, Any],
    layout: Layout,
    runtime: Any,
    *,
    queue_count: Callable[[], int],
    clips: Sequence[plan_mod.Clip] | None = None,
    client_factory: Callable[[str], Any] = default_client,
    sampler_factory: Callable[[Callable[[], int | None]], Any] | None = None,
    vram_probe: Callable[[], int | None] = vram_used_mib,
    probe: Callable[[Path], dict[str, Any]] = probe_clip,
    encode: Callable[..., Any] = encode_frames_out,
    log: Callable[[str], None] = print,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    max_idle_wait_seconds: float = 6 * 3600.0,
) -> dict[str, Any]:
    """The plan's clips in order. Each waits for an empty app queue; both fit clips must complete before the rest."""

    digest = plan_mod.plan_digest(plan)
    results = load_results(layout, digest)
    submitted = load_submitted(layout)
    clips = plan_mod.clips_of(plan) if clips is None else list(clips)
    state: dict[str, Any] = {"client": None, "jobs": 0, "family": None}
    make_sampler = sampler_factory or (lambda pid: Sampler(pid, vram=vram_used_mib))

    def stop_runtime() -> None:
        runtime.stop()
        state.update(client=None, jobs=0, family=None)

    def gate(clip_id: str) -> None:
        if queue_count() == 0:
            return
        log(f"{clip_id}: the app has jobs; stopping the pilot's ComfyUI and waiting")
        stop_runtime()
        began = clock()
        while queue_count() != 0:
            if clock() - began > max_idle_wait_seconds:
                raise RunStopped("the app's queue did not empty in time")
            sleep(IDLE_POLL_SECONDS)

    def client_for_clip() -> Any:
        if state["client"] is None:
            used = vram_probe()
            for _ in range(SETTLE_CHECKS):
                if used is None or used < SETTLED_VRAM_MIB:
                    break
                sleep(SETTLE_POLL_SECONDS)
                used = vram_probe()
            state["client"] = client_factory(runtime.start())
            info = state["client"].get_object_info()
            problems = set()
            for clip in plan_mod.clips_of(plan):
                problems.update(graph_problems(plan_mod.build_graph(plan, clip)[0], info))
            if problems:
                raise RunStopped(
                    "the graphs do not match this ComfyUI: " + "; ".join(sorted(problems))
                )
        return state["client"]

    try:
        for clip in clips:
            if finished(results, clip.clip_id):
                continue
            if clip.arm != plan_mod.FIT_ARM and not all(
                finished(results, f"fit-{n}") for n in (plan_mod.SHORT_FRAMES, plan_mod.FULL_FRAMES)
            ):
                raise RunStopped("the 17-frame and 81-frame fit clips have not both completed")
            if attempts_of(submitted, clip.clip_id) >= MAX_ATTEMPTS:
                log(f"{clip.clip_id}: already attempted {MAX_ATTEMPTS} times; skipped")
                continue
            if clip.fresh_process:
                stop_runtime()
            while True:
                gate(clip.clip_id)
                client = client_for_clip()
                family = plan_mod.spec_for(clip.arm).workflow_id
                if state["family"] not in (None, family):
                    client.free_memory()  # one model set at a time, so each peak is its own
                state["family"] = family
                attempt = attempts_of(submitted, clip.clip_id) + 1
                log(f"{clip.clip_id}: attempt {attempt}, {clip.frames} frames")
                row = run_clip(
                    client,
                    plan,
                    layout,
                    clip,
                    sampler=make_sampler(lambda: runtime.pid),
                    submitted=submitted,
                    attempt=attempt,
                    warm=state["jobs"] > 0,
                    probe=probe,
                    encode=encode,
                    sleep=sleep,
                    clock=clock,
                )
                state["jobs"] += 1
                row["error_class"] = classify_error(row["error"]) if row["error"] else ""
                results["rows"].append(row)
                atomic_write_json(layout.results, results, indent=1)
                log(f"{clip.clip_id}: {row['status']} in {row['wall_seconds']} s; {row['peaks']}")
                if row["error_class"] == "device_lost":
                    raise RunStopped(f"{clip.clip_id}: GPU device loss: {row['error']}")
                if row["error_class"] == "oom" and attempt < MAX_ATTEMPTS:
                    client.free_memory()
                    continue
                break
            if (
                clip.arm == plan_mod.FIT_ARM
                and row["status"] == "completed"
                and row["peaks"]["vram_used_mib"] <= 0
            ):
                raise RunStopped("no real VRAM figure was sampled; the run stops")
    finally:
        runtime.stop()
    return results


__all__ = [
    "Layout",
    "RunStopped",
    "TrialRefused",
    "check_models",
    "model_folders",
    "prepare_inputs",
    "run_clip",
    "run_pilot",
]
