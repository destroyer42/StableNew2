"""Read the finished run back by job id from the harness's own queue database (read-only), keep the pictures, score them.

``collect`` writes ``<root>/collected.json`` (one row per job: status, error, picture, timing, ControlNet evidence) and copies each
finished picture to ``<root>/pictures/<job_id>.png``. ``score`` re-detects the pose in each picture with the app's DWPose worker
and writes ``<root>/scores.json`` (see ``score.py``). The warm-up job is kept in the files but left out of every table.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from src.utils.atomic_io import atomic_write_json
from tools.qualification.cnet_pose import plan as plan_mod
from tools.qualification.cnet_sdxl import collect as sdxl_collect

_find_evidence = sdxl_collect._find_evidence
_brief = sdxl_collect._brief
_picture_of = sdxl_collect._picture_of
_pixel_sha = sdxl_collect._pixel_sha


def default_jobs_db(workspace: Any) -> Path:
    return workspace.run_dir / "state" / "jobs.sqlite3"


def _default_reader() -> Callable[[Path, Sequence[str]], list[dict[str, Any]]]:
    from tools.acceptance.inbox_batch import read_results

    return read_results


def _timings(workspace: Any) -> dict[str, float | None]:
    path = workspace.run_dir / "results.json"
    if not path.is_file():
        return {}
    rows = json.loads(path.read_text(encoding="utf-8")).get("jobs", [])
    return {row["job_id"]: row.get("wall_seconds") for row in rows if "job_id" in row}


def collect(
    workspace: Any,
    jobs: Sequence[plan_mod.Job],
    jobs_db: Path | None = None,
    *,
    reader: Callable[[Path, Sequence[str]], list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    db = Path(jobs_db) if jobs_db else default_jobs_db(workspace)
    if not db.is_file():
        raise FileNotFoundError(f"no job database at {db}; was the run submitted with this --root?")
    rows = (reader or _default_reader())(db, [j.job_id for j in jobs])
    timings = _timings(workspace)
    pictures = workspace.root / "pictures"
    pictures.mkdir(parents=True, exist_ok=True)
    out: list[dict[str, Any]] = []
    for job, row in zip(jobs, rows, strict=True):
        entry: dict[str, Any] = {
            "job_id": job.job_id,
            "map": job.map_id,
            "arm": job.arm,
            "seed_index": job.seed_index,
            "strength": job.strength,
            "model": job.model,
            "warmup": job.warmup,
            "status": str(row.get("status") or ""),
            "error": str(row.get("error_message") or ""),
            "wall_seconds": timings.get(job.job_id),
        }
        if entry["status"] == "completed":
            source = _picture_of(row.get("result"))
            if source:
                target = pictures / f"{job.job_id}.png"
                shutil.copyfile(source, target)
                entry["picture"] = f"pictures/{job.job_id}.png"
                entry["pixel_sha256"] = _pixel_sha(target)
                entry["picture_size"] = _size(target)
            else:
                entry["error"] = entry["error"] or "completed, but no picture file was found"
            evidence = _find_evidence(row.get("result"))
            entry["controlnet_evidence"] = _brief(evidence[0]) if evidence else None
        out.append(entry)
    by_id = {e["job_id"]: e for e in out}
    notes: list[str] = []
    for job in jobs:
        entry = by_id[job.job_id]
        if entry.get("picture") is None or job.warmup:
            continue
        if entry["picture_size"] != [job.width, job.height]:
            notes.append(
                f"{job.job_id}: picture is {entry['picture_size']}, the plan says {list(job.size)}"
            )
        if job.strength is None:
            continue
        if entry.get("controlnet_evidence") is None:
            notes.append(f"{job.job_id}: finished without any ControlNet evidence in its result")
        twin = by_id.get(
            f"{plan_mod.STUDY_ID}-{job.map_id}-s{job.seed_index + 1}-{plan_mod.CONTROL_ARM}", {}
        )
        if twin.get("pixel_sha256") and twin["pixel_sha256"] == entry.get("pixel_sha256"):
            notes.append(
                f"{job.job_id}: identical to its no-ControlNet picture; the unit was not applied"
            )
    real = [e for e in out if not e["warmup"]]
    cn_jobs = [e for e in real if e["strength"] is not None]
    if cn_jobs and all(not e.get("picture") for e in cn_jobs):
        notes.append(
            "every ControlNet job failed: the ControlNet path is broken; see each job's error"
        )
    document = {
        "study": plan_mod.STUDY_ID,
        "jobs_db": str(db),
        "completed": sum(1 for e in real if e.get("picture")),
        "not_completed": sum(1 for e in real if not e.get("picture")),
        "notes": notes,
        "jobs": out,
    }
    atomic_write_json(workspace.root / "collected.json", document, indent=1)
    return document


def _size(path: Path) -> list[int]:
    from PIL import Image

    with Image.open(path) as image:
        return [image.width, image.height]


def score(
    workspace: Any,
    collected: Mapping[str, Any],
    index: Mapping[str, Mapping[str, Any]],
    *,
    detector: Callable[[Sequence[Any]], Any] | None = None,
) -> dict[str, Any]:
    """Score every real picture against its map's reference skeleton; writes ``scores.json``."""

    from tools.qualification.cnet_pose import score as score_mod

    pictures: dict[str, Path] = {}
    references: dict[str, Any] = {}
    for job in collected["jobs"]:
        if job.get("warmup") or not job.get("picture"):
            continue
        pictures[job["job_id"]] = workspace.root / job["picture"]
        references[job["job_id"]] = score_mod.reference_points(index[job["map"]])
    rows = score_mod.score_pictures(pictures, references, detector=detector)
    document = {"pck_radius": score_mod.PCK_RADIUS, "rows": rows}
    atomic_write_json(workspace.root / "scores.json", document, indent=1)
    return document


def hash_picture(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()
