"""Read the finished run back by job id from the harness's own queue database (read-only) and keep the pictures.

``--collect`` writes ``<root>/collected.json`` (one row per job: status, error, picture, and the evidence that the ControlNet unit
was applied) and copies each finished picture to ``<root>/pictures/<job_id>.png``. Two cheap automatic checks come with it:
a ControlNet job whose result carries no ControlNet evidence, and a weight-0.9 picture that is pixel-identical to its
no-ControlNet twin (same seed and prompt, so an applied unit must change the picture).
"""

from __future__ import annotations

import hashlib
import shutil
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from src.utils.atomic_io import atomic_write_json
from tools.qualification.cnet_sdxl import plan as plan_mod

SHORT = 160


def default_jobs_db(workspace: Any) -> Path:
    return workspace.run_dir / "state" / "jobs.sqlite3"


def _find_evidence(node: Any, found: list[Any] | None = None) -> list[Any]:
    """Every ``controlnet_units`` value anywhere in a persisted result (shape-agnostic)."""

    found = [] if found is None else found
    if isinstance(node, Mapping):
        for key, value in node.items():
            if key == "controlnet_units" and value:
                found.append(value)
            else:
                _find_evidence(value, found)
    elif isinstance(node, (list, tuple)):
        for value in node:
            _find_evidence(value, found)
    return found


def _brief(value: Any, depth: int = 0) -> Any:
    """A short, JSON-safe digest of an evidence tree (long strings and binary-looking values are cut)."""

    if isinstance(value, Mapping):
        if depth >= 4:
            return "..."
        return {str(k): _brief(v, depth + 1) for k, v in list(value.items())[:24]}
    if isinstance(value, (list, tuple)):
        return [_brief(v, depth + 1) for v in list(value)[:8]]
    if isinstance(value, str) and len(value) > SHORT:
        return value[:SHORT] + "..."
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)[:SHORT]


def _picture_of(result: Any) -> str:
    from src.pipeline.result_contract_v26 import collect_canonical_artifacts

    found = [str(a.get("primary_path") or "") for a in collect_canonical_artifacts(result or {})]
    return next((p for p in reversed(found) if p and Path(p).is_file()), "")


def _pixel_sha(path: Path) -> str:
    from PIL import Image

    with Image.open(path) as image:
        return hashlib.sha256(image.convert("RGB").tobytes()).hexdigest()


def _default_reader() -> Callable[[Path, Sequence[str]], list[dict[str, Any]]]:
    from tools.acceptance.inbox_batch import read_results

    return read_results


def collect(
    workspace: Any,
    jobs_db: Path | None = None,
    *,
    reader: Callable[[Path, Sequence[str]], list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Read every job's outcome, copy the pictures, run the two checks and write ``collected.json``."""

    jobs = plan_mod.jobs()
    db = Path(jobs_db) if jobs_db else default_jobs_db(workspace)
    if not db.is_file():
        raise FileNotFoundError(f"no job database at {db}; was the run submitted with this --root?")
    rows = (reader or _default_reader())(db, [j.job_id for j in jobs])
    pictures = workspace.root / "pictures"
    pictures.mkdir(parents=True, exist_ok=True)
    out: list[dict[str, Any]] = []
    for job, row in zip(jobs, rows, strict=True):
        entry: dict[str, Any] = {
            "job_id": job.job_id,
            "reference": job.reference,
            "control": job.control,
            "arm": job.arm,
            "weight": job.weight,
            "status": str(row.get("status") or ""),
            "error": str(row.get("error_message") or ""),
        }
        if entry["status"] == "completed":
            source = _picture_of(row.get("result"))
            if source:
                target = pictures / f"{job.job_id}.png"
                shutil.copyfile(source, target)
                entry["picture"] = f"pictures/{job.job_id}.png"
                entry["pixel_sha256"] = _pixel_sha(target)
            else:
                entry["error"] = entry["error"] or "completed, but no picture file was found"
            evidence = _find_evidence(row.get("result"))
            entry["controlnet_evidence"] = _brief(evidence[0]) if evidence else None
        out.append(entry)
    by_id = {e["job_id"]: e for e in out}
    notes: list[str] = []
    for job in jobs:
        entry = by_id[job.job_id]
        if entry.get("picture") is None:
            continue
        if job.weight is not None and entry.get("controlnet_evidence") is None:
            notes.append(f"{job.job_id}: finished without any ControlNet evidence in its result")
        if job.arm == "A9":
            twin = by_id.get(f"{plan_mod.STUDY_ID}-{job.reference}-{job.control}-a0", {})
            if twin.get("pixel_sha256") and twin["pixel_sha256"] == entry.get("pixel_sha256"):
                notes.append(
                    f"{job.job_id}: identical to its no-ControlNet picture; the unit was not applied"
                )
    completed = [e for e in out if e.get("picture")]
    failed = [e for e in out if not e.get("picture")]
    cn_jobs = [e for e in out if e["weight"] is not None]
    if cn_jobs and all(not e.get("picture") for e in cn_jobs):
        notes.append(
            "every ControlNet job failed: the ControlNet path is broken; see each job's error"
        )
    document = {
        "study": plan_mod.STUDY_ID,
        "jobs_db": str(db),
        "completed": len(completed),
        "not_completed": len(failed),
        "notes": notes,
        "jobs": out,
    }
    atomic_write_json(workspace.root / "collected.json", document, indent=1)
    return document
