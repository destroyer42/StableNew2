"""Owner-only future physical driver, with injectable runtime/client/probes for offline tests.

No retries or resume: an ambiguous POST, OOM, fault, timeout or 90% host commit
stops this run. The owner must review it before authorizing another fresh root.
The standard harness runtime owns only the process it starts; never adopt one.
"""

from __future__ import annotations

import hashlib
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
    probe_clip,
)
from tools.qualification.ident_screen.run import classify_error
from tools.qualification.long_clip import plan as plan_mod
from tools.qualification.long_clip.telemetry import LongClipSampler
from tools.qualification.wan_move.run import saved_frames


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
) -> dict[str, Any]:
    """All 81-frame baselines before increasing length, phone jobs first between clips."""
    plan_mod.check_inputs(plan)
    if layout.results.exists() or layout.submitted.exists():
        raise TrialRefused(
            "existing run evidence: no automatic retry or resume; use an owner-approved fresh root"
        )
    results = {"plan_digest": plan_mod.plan_digest(plan), "rows": [], "stop_reason": ""}
    submitted = {"plan_digest": results["plan_digest"], "attempts": {}}
    client = None
    try:
        for clip in plan["clips"]:
            if queue_count() != 0:
                raise RunStopped("app queue is not empty; phone submissions take priority")
            row = {**clip, "status": "stopped", "error": "", "path": None}
            results["rows"].append(row)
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
                    submitted["attempts"][clip["clip_id"]] = [{"graph_digest": graph_digest(graph)}]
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
                atomic_write_json(layout.results, results, indent=1)
    except RunStopped as exc:
        results["stop_reason"] = str(exc)
        atomic_write_json(layout.results, results, indent=1)
        raise
    finally:
        runtime.stop()  # only this private harness's owned process
    return results
