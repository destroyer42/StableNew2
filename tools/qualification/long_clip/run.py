"""Owner-only future physical driver, with injectable runtime/client/probes for offline tests.

No retries inside a run: an ambiguous POST, OOM, fault, timeout or 90% host commit
stops this run. With ``resume`` a later session may continue the same root and plan digest:
clips with complete, valid evidence are skipped (file, SHA-256 and ffprobe shape re-checked),
a partial or invalid clip is redone, and no clip is submitted a third time.
The standard harness runtime owns only the process it starts; never adopt one.
"""

from __future__ import annotations

import hashlib
import shutil
import time
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from src.utils.atomic_io import atomic_write_json
from src.video.frames_out import encode_frames_out
from tools.qualification.bernini_trial.graphs import graph_digest, graph_problems
from tools.qualification.bernini_trial.plan import file_sha256
from tools.qualification.bernini_trial.run import (
    Layout,
    RunStopped,
    TrialRefused,
    _error_text,
    _history_entry,
    default_client,
    load_results,
    load_submitted,
    probe_clip,
)
from tools.qualification.ident_screen.run import classify_error
from tools.qualification.long_clip import plan as plan_mod
from tools.qualification.long_clip.telemetry import LongClipSampler
from tools.qualification.wan_move.run import saved_frames

MAX_ATTEMPTS = 2


def valid_completed(
    row: Mapping[str, Any],
    clip: Mapping[str, Any],
    plan: Mapping[str, Any],
    probe: Callable,
) -> bool:
    """A finished clip whose file, hash and shape still match the plan (nothing is trusted from the row alone)."""

    try:
        if row.get("status") != "completed" or any(row.get(k) != v for k, v in clip.items()):
            return False
        path = Path(str(row.get("path") or ""))
        if not path.is_file() or file_sha256(path) != row.get("video_sha256"):
            return False
        shape = probe(path)
        size = plan_mod.picture_of(plan, clip)["size"]
        return [shape[k] for k in ("width", "height", "frames")] == [*size, clip["frames"]]
    except Exception:  # noqa: BLE001 - unreadable evidence is invalid evidence
        return False


def run_trial(
    plan: Mapping[str, Any],
    layout: Layout,
    runtime: Any,
    *,
    queue_count: Callable[[], int],
    sampler_factory: Callable = LongClipSampler,
    client_factory: Callable = default_client,
    probe: Callable = probe_clip,
    encode: Callable = encode_frames_out,
    sleep: Callable = time.sleep,
    clock: Callable = time.monotonic,
    resume: bool = False,
    session_seconds: float | None = None,
) -> dict[str, Any]:
    """All 81-frame baselines before increasing length, phone jobs first between clips.

    ``resume`` continues an existing root (same plan digest only). ``session_seconds`` stops the session
    before the next clip once that much time has passed; the clip in progress always finishes.
    """
    plan_mod.check_inputs(plan)
    digest = plan_mod.plan_digest(plan)
    existing = layout.results.exists() or layout.submitted.exists()
    if existing and not resume:
        raise TrialRefused(
            "existing run evidence: pass --resume to continue this root, or use a fresh root"
        )
    results: dict[str, Any] = {"plan_digest": digest, "rows": [], "stop_reason": ""}
    submitted: dict[str, Any] = {"plan_digest": digest, "attempts": {}}
    rows: dict[str, dict[str, Any]] = {}
    if existing:
        old = load_results(layout, digest)  # refuses another plan digest
        old_submitted = load_submitted(layout)
        if old_submitted.get("plan_digest", digest) != digest:
            raise TrialRefused("submitted.json was written for a different plan digest")
        submitted["attempts"] = dict(old_submitted.get("attempts", {}))
        by_id = {c["clip_id"]: c for c in plan["clips"]}
        for old_row in old.get("rows", []):
            clip = by_id.get(old_row.get("clip_id"))
            if clip is not None and valid_completed(old_row, clip, plan, probe):
                rows[clip["clip_id"]] = old_row
        earlier = list(old.get("earlier_stops", []))
        if old.get("stop_reason"):
            earlier.append(old["stop_reason"])
        if earlier:
            results["earlier_stops"] = earlier

    def sync() -> None:
        results["rows"] = [rows[c["clip_id"]] for c in plan["clips"] if c["clip_id"] in rows]

    sync()
    session_start = clock()
    client = None
    try:
        for clip in plan["clips"]:
            if clip["clip_id"] in rows:
                continue
            if session_seconds is not None and clock() - session_start >= session_seconds:
                results["paused"] = (
                    f"session limit reached with {len(rows)} of {len(plan['clips'])} clips finished"
                )
                break
            if len(submitted["attempts"].get(clip["clip_id"], [])) >= MAX_ATTEMPTS:
                raise TrialRefused(
                    f"{clip['clip_id']} was already submitted {MAX_ATTEMPTS} times; the owner decides"
                )
            if queue_count() != 0:
                raise RunStopped("app queue is not empty; phone submissions take priority")
            row = {**clip, "status": "stopped", "error": "", "path": None}
            rows[clip["clip_id"]] = row
            sync()
            began = clock()
            sampler = sampler_factory(lambda: runtime.pid)
            try:
                with sampler:
                    sampler.check()  # host guard before starting or uploading anything
                    if client is None:
                        client = client_factory(runtime.start())
                        sampler.check()
                        info = client.get_object_info()
                        runtime.verify_nodes(info)
                        problems = {
                            problem
                            for c in plan["clips"]
                            for problem in graph_problems(plan_mod.build_graph(plan, c), info)
                        }
                        if problems:
                            raise RunStopped(
                                "graphs do not match runtime: " + "; ".join(sorted(problems))
                            )
                    plan_mod.check_inputs(plan)
                    if queue_count() != 0:
                        raise RunStopped(
                            "app queue changed before dispatch; phone submissions take priority"
                        )
                    entry = plan_mod.picture_of(plan, clip)
                    picture = layout.inputs / plan_mod.prepared_name(entry)
                    picture.parent.mkdir(parents=True, exist_ok=True)
                    picture.write_bytes(
                        plan_mod.prepare_picture(Path(entry["image"])).to_png_bytes()
                    )
                    client.upload_image(
                        picture, overwrite=True, expected_sha256=file_sha256(picture)
                    )
                    graph = plan_mod.build_graph(plan, clip)
                    atomic_write_json(layout.graphs / f"{clip['clip_id']}.json", graph, indent=1)
                    sampler.check()
                    # Persist intent before the POST: uncertainty must never replay dispatch.
                    submitted["attempts"].setdefault(clip["clip_id"], []).append(
                        {"graph_digest": graph_digest(graph)}
                    )
                    atomic_write_json(layout.submitted, submitted, indent=1)
                    reply = client.queue_prompt({"prompt": graph, "client_id": uuid.uuid4().hex})
                    prompt_id = str(reply.get("prompt_id") or "")
                    row["prompt_id"] = prompt_id
                    if not prompt_id:
                        raise RunStopped(f"prompt refused: {reply}")
                    deadline = clock() + 5400
                    while True:
                        sampler.check()
                        history = _history_entry(client, prompt_id)
                        if history is not None:
                            break
                        if clock() >= deadline:
                            raise RunStopped("clip exceeded its 90 minute timeout")
                        sleep(0.5)
                    if (history.get("status") or {}).get("status_str") == "error":
                        raise RunStopped(_error_text(history))
                    frames = saved_frames(history, graph)
                    if len(frames) != clip["frames"]:
                        raise RunStopped("saved frame count differs from plan")
                    folder = layout.root / "frames" / clip["clip_id"]
                    shutil.rmtree(folder, ignore_errors=True)  # a redone clip starts clean
                    folder.mkdir(parents=True)
                    paths = []
                    for n, frame in enumerate(frames):
                        sampler.check()
                        target = folder / f"{n:05d}.png"
                        client.download_view(
                            frame["filename"],
                            target,
                            subfolder=frame.get("subfolder", ""),
                            file_type=frame.get("type", "output"),
                        )
                        paths.append(target)
                    row["frames_sha256"] = hashlib.sha256(
                        "".join(file_sha256(p) for p in paths).encode()
                    ).hexdigest()
                    layout.clip_path(clip["clip_id"]).unlink(missing_ok=True)
                    record = encode(
                        frame_paths=paths,
                        output_dir=layout.clips,
                        stem=clip["clip_id"],
                        fps=16,
                        expected_frame_count=clip["frames"],
                    )
                    row["path"] = str(Path(record.video_path).resolve())
                    row["shape"] = probe(Path(row["path"]))
                    if [row["shape"][k] for k in ("width", "height", "frames")] != [
                        *entry["size"],
                        clip["frames"],
                    ]:
                        raise RunStopped("encoded clip shape differs from plan")
                    row["video_sha256"] = file_sha256(Path(row["path"]))
                    sampler.check()
                sampler.check()  # include the final sample taken at context exit
                row["status"] = "completed"
            except Exception as exc:  # noqa: BLE001 - persist all failures, then stop, never retry
                row["error"] = str(exc)
                row["error_class"] = classify_error(str(exc))
                raise RunStopped(str(exc)) from exc
            finally:
                row["wall_seconds"] = clock() - began
                row["peaks"] = sampler.as_dict()
                sync()
                atomic_write_json(layout.results, results, indent=1)
    except RunStopped as exc:
        sync()
        results["stop_reason"] = str(exc)
        atomic_write_json(layout.results, results, indent=1)
        raise
    finally:
        runtime.stop()  # only this private harness's owned process
    sync()
    atomic_write_json(layout.results, results, indent=1)
    return results
