"""MATRIX-M3 read-back: results by job id from a read-only copy of the app's repository, into ``results.jsonl``.

For every cell the state log says was handed to the inbox, the job's row is read by the app's own deterministic job id
(never "the newest N").  A finished job's output goes through the cell's M2 checks; the result says ``ran_pass`` or
``ran_fail`` from them, ``failed`` with the exact error when the job failed, and nothing here ever says "validated"
(that is the ledger USABLE bar, M7).  The app's database is only ever opened read-only, through a private copy.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from tools.acceptance import inbox_batch
from tools.matrix import state as st
from tools.matrix.checks import RAN_FAIL, RAN_PASS, run_checks
from tools.matrix.results_adapter import artifacts_of

RESULTS_FILE = "results.jsonl"
FAILED = "failed"
SETTINGS_KEYS = (
    "model",
    "sampler_name",
    "sampler",
    "scheduler",
    "steps",
    "cfg_scale",
    "width",
    "height",
    "seed",
    "denoising_strength",
    "enable_hr",
)
_PERFORMANCE_KEY = "image_performance"
_VIDEO_KEY = "video_stage_timings"


def find_key(value: Any, key: str, _depth: int = 0) -> Any:
    """The first value stored under ``key`` anywhere in a persisted result (shape-agnostic), else ``None``."""

    if _depth > 12:
        return None
    if isinstance(value, Mapping):
        if key in value and value[key] is not None:
            return value[key]
        for item in value.values():
            found = find_key(item, key, _depth + 1)
            if found is not None:
                return found
    elif isinstance(value, (list, tuple)):
        for item in value:
            found = find_key(item, key, _depth + 1)
            if found is not None:
                return found
    return None


def _seconds(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return datetime.fromisoformat(str(value)).timestamp()
    except ValueError:
        return None


def duration_ms(started: Any, completed: Any) -> int | None:
    a, b = _seconds(started), _seconds(completed)
    return None if a is None or b is None or b < a else round((b - a) * 1000)


def reported_settings(output: str) -> dict[str, Any]:
    """The generation settings the output file itself records (evidence comes from the file, not the plan)."""

    from tools.matrix.checks import metadata

    payload, reason = metadata.load_payload(Path(output), {})
    if payload is None:
        return {"unreadable": reason}
    gen = metadata.generation_of(payload)
    return {k: gen[k] for k in SETTINGS_KEYS if k in gen}


def result_record(
    cell: Mapping[str, Any], line: Mapping[str, Any], row: Mapping[str, Any], digest: str
) -> dict[str, Any]:
    """One ``results.jsonl`` line for a finished or failed job."""

    result = row.get("result")
    base: dict[str, Any] = {
        "digest": digest,
        "cell": cell["cell"],
        "family": cell.get("family"),
        "feature": cell.get("feature"),
        "tier": cell["tier"],
        "attempt": line.get("attempt", 1),
        "batch_id": line.get("batch_id"),
        "job_ids": [row["job_id"]],
        "job_status": row["status"],
        "duration_ms": duration_ms(row.get("started_at"), row.get("completed_at")),
        "peaks": row.get("peaks"),
        "image_performance": find_key(result, _PERFORMANCE_KEY),
        "video_stage_timings": find_key(result, _VIDEO_KEY),
        "error": None,
        "artifacts": [],
        "reported_settings": {},
        "checks": [],
    }
    if row["status"] != "completed":
        base["state"] = FAILED
        base["error"] = row.get("error_message") or f"job {row['status']}"
        return base
    artifacts = artifacts_of(result)
    output = artifacts[0]["path"] if artifacts else ""
    intent = cell.get("intent") or {}
    context: dict[str, Any] = {}
    if (intent.get("lora") or {}).get("name"):
        context["lora_name"] = intent["lora"]["name"]
    checks = run_checks(cell.get("checks") or (), output, cell.get("check_intent") or {}, context)
    base["artifacts"] = artifacts
    base["checks"] = [c.to_dict() for c in checks]
    base["reported_settings"] = reported_settings(output) if output else {}
    base["state"] = RAN_PASS if checks and all(c.passed for c in checks) else RAN_FAIL
    if not checks:
        base["error"] = "the cell names no checks"
    return base


def append_result(path: Path, record: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(record, sort_keys=True, default=str) + "\n")
        handle.flush()


def load_results(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            continue  # a torn last line
        if isinstance(value, dict):
            rows.append(value)
    return rows


def latest_results(rows: Sequence[Mapping[str, Any]]) -> dict[tuple[str, str], Mapping[str, Any]]:
    """The last result per ``(cell, tier)``; a retry's line replaces the failed one it followed."""

    return {(r["cell"], r["tier"]): r for r in rows if "cell" in r and "tier" in r}


def read_back(
    run_dir: Path,
    jobs_db: Path,
    *,
    reader: Callable[[Path, Sequence[str]], list[dict[str, Any]]] = inbox_batch.read_results,
    snapshot: Callable[[Path, Path], Path] = inbox_batch.snapshot_repository,
) -> dict[str, Any]:
    """Settle every ``written`` or ``running`` cell the repository now has an answer for.  Returns counts and lists."""

    state = st.StateFile(run_dir / "state.jsonl")
    cells = json.loads((run_dir / "cells.json").read_text(encoding="utf-8"))
    digest = json.loads((run_dir / "plan.json").read_text(encoding="utf-8"))["digest"]
    waiting = {
        key: line
        for key, line in state.latest().items()
        if line["status"] in (st.WRITTEN, st.RUNNING) and line.get("job_id") and key in cells
    }
    summary: dict[str, Any] = {"done": [], "failed": [], "running": [], "waiting": []}
    if not waiting:
        return summary
    scratch = run_dir / "scratch"
    copy = snapshot(jobs_db, scratch / "jobs_copy.sqlite3")
    try:
        rows = reader(copy, [line["job_id"] for line in waiting.values()])
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    for (key, line), row in zip(waiting.items(), rows, strict=True):
        cell = cells[key]
        status = row["status"]
        if status in ("completed", "failed", "cancelled"):
            record = result_record(cell, line, row, digest)
            append_result(run_dir / RESULTS_FILE, record)
            if status == "completed":
                state.append(
                    key,
                    st.DONE,
                    cell=cell["cell"],
                    tier=cell["tier"],
                    job_id=line["job_id"],
                    attempt=line.get("attempt", 1),
                    outcome=record["state"],
                )
                summary["done"].append(cell["cell"])
            else:
                state.append(
                    key,
                    st.FAILED,
                    cell=cell["cell"],
                    tier=cell["tier"],
                    job_id=line["job_id"],
                    attempt=line.get("attempt", 1),
                    error=record["error"],
                )
                summary["failed"].append(cell["cell"])
        elif status == "running":
            if line["status"] != st.RUNNING:
                state.append(
                    key,
                    st.RUNNING,
                    cell=cell["cell"],
                    tier=cell["tier"],
                    job_id=line["job_id"],
                    attempt=line.get("attempt", 1),
                    batch_id=line.get("batch_id"),
                )
            summary["running"].append(cell["cell"])
        else:  # queued or not yet admitted: the app has not got to it
            summary["waiting"].append(cell["cell"])
    return summary
