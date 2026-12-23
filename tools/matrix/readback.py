"""MATRIX-M3 read-back: results by job id from a read-only copy of the app's repository, into ``results.jsonl``.

For every cell the state log says was handed to the inbox, the job's row is read by the app's own deterministic job id
(never "the newest N").  A finished job's output goes through the cell's M2 checks; the result says ``ran_pass`` or
``ran_fail`` from them, ``failed`` with the exact error when the job failed, and nothing here ever says "validated"
(that is the ledger USABLE bar, M7).  The app's database is only ever opened read-only, through a private copy.

A batch the inbox refused (or the owner cancelled) admits no more jobs: its cells without a job are ``failed`` with the
inbox's own reason, read from the inbox folder the batch was written to.  A batch that waits for the owner says so.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from tools.acceptance import inbox_batch
from tools.matrix import jsonl
from tools.matrix import state as st
from tools.matrix.checks import RAN_FAIL, RAN_PASS, run_checks
from tools.matrix.intent import edit_pictures, picture_sha
from tools.matrix.results_adapter import artifacts_of

RESULTS_FILE = "results.jsonl"
FAILED = "failed"
WAITING = "waiting"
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


def edit_context(intent: Mapping[str, Any]) -> dict[str, Any]:
    """What the mask, outpaint and ControlNet checks compare the file with.  The pictures are generated again and only used
    when they still have the hashes the plan names."""

    edit, unit = intent.get("edit") or {}, intent.get("controlnet") or {}
    context: dict[str, Any] = {}
    if edit:
        settings = edit["settings"]
        if edit["source_sha256"] == picture_sha("source"):
            context["source_png"] = edit_pictures()["source"]
        if edit["operation"] == "inpaint":
            context["mask_blur"] = settings["blur"]
            if edit["mask_sha256"] == picture_sha("mask"):
                context["mask_png"] = edit_pictures()["mask"]
        else:
            context["size"] = (intent["width"], intent["height"])
            context["offset"] = (settings["left"], settings["top"])
    if unit:
        context["controlnet"] = dict(unit)
    return context


def _recorded_commit(result: Any) -> str | None:
    metadata = result.get("metadata") if isinstance(result, Mapping) else None
    return (metadata or {}).get("app_commit") or None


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
        "app_commit": _recorded_commit(result),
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
    context: dict[str, Any] = edit_context(intent)
    if (intent.get("lora") or {}).get("name"):
        context["lora_name"] = intent["lora"]["name"]
    helpers = (intent.get("fields") or {}).get("loras")  # a video cell names a pinned helper
    if helpers:
        context["lora_name"] = helpers[0]["helper"]
    checks = run_checks(cell.get("checks") or (), output, cell.get("check_intent") or {}, context)
    base["artifacts"] = artifacts
    base["checks"] = [c.to_dict() for c in checks]
    base["reported_settings"] = reported_settings(output) if output else {}
    base["state"] = RAN_PASS if checks and all(c.passed for c in checks) else RAN_FAIL
    if not checks:
        base["error"] = "the cell names no checks"
    return base


def append_result(path: Path, record: Mapping[str, Any]) -> None:
    jsonl.append_line(path, record)


def load_results(path: Path) -> list[dict[str, Any]]:
    return jsonl.read_lines(path, lambda line: "cell" in line and "tier" in line)


def latest_results(rows: Sequence[Mapping[str, Any]]) -> dict[tuple[str, str], Mapping[str, Any]]:
    """The last result per ``(cell, tier)``; a retry's line replaces the failed one it followed."""

    return {(r["cell"], r["tier"]): r for r in rows}


def _inbox_json(path: Path) -> dict[str, Any]:
    """A small file of the app's inbox; ``{}`` when it is absent or cannot be read (the app may be replacing it)."""

    try:
        value = json.loads(path.read_bytes().decode("utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def inbox_verdict(batch_id: str, ours: Path, inbox_root: Path) -> tuple[str, str]:
    """``("failed", why)`` when the inbox will admit no more of this batch, ``("waiting", why)`` otherwise.

    A refused file counts only when its content is the batch this run wrote (``ours``): the inbox keeps earlier
    refusals of the same id.
    """

    record = _inbox_json(inbox_root / "state" / f"{batch_id}.state.json")
    status = str(record.get("status") or "")
    detail = str(record.get("detail") or "")
    if status == "cancelled":
        return FAILED, "the batch was cancelled in the inbox"
    if status in ("needs_ok", "stalled"):
        return WAITING, f"the inbox holds the batch ({status}): {detail}"
    if record or inbox_batch.find_batch(batch_id, inbox_root=inbox_root) is not None:
        return WAITING, ""
    mine = _inbox_json(ours)
    refused: list[tuple[str, str]] = []
    for path in sorted((inbox_root / "rejected").glob(f"{batch_id}*.reason.json")):
        stem = path.name[: -len(".reason.json")]
        if stem != batch_id and not stem.startswith(f"{batch_id}~"):
            continue  # another batch whose id starts the same (-r2)
        reason = _inbox_json(path)
        if not mine or not reason or _inbox_json(path.with_name(f"{stem}.batch.json")) != mine:
            continue
        why = f"{reason.get('reason')}: {reason.get('detail')}"
        if reason.get("intent_index") is not None:
            why += f" (intent {reason['intent_index']})"
        refused.append((str(reason.get("rejected_at") or ""), why))
    if refused:
        return FAILED, "the inbox refused the batch: " + max(refused)[1]
    return WAITING, ""


def read_back(
    run_dir: Path,
    jobs_db: Path,
    *,
    reader: Callable[[Path, Sequence[str]], list[dict[str, Any]]] = inbox_batch.read_results,
    snapshot: Callable[[Path, Path], Path] = inbox_batch.snapshot_repository,
    inbox_root: Path | None = None,
) -> dict[str, Any]:
    """Settle every ``written`` or ``running`` cell the repository now has an answer for.  Returns the cells per outcome, and ``why``
    for refused and held ones.  ``inbox_root`` is only used for a batch whose state line does not name its file."""

    state = st.StateFile(run_dir / "state.jsonl")
    cells = jsonl.read_json(run_dir / "cells.json", dict)
    digest = jsonl.read_json(run_dir / "plan.json", dict)["digest"]
    load_results(
        run_dir / RESULTS_FILE
    )  # a damaged results file stops here, before anything is settled
    waiting = {
        key: line
        for key, line in state.latest().items()
        if line["status"] in (st.WRITTEN, st.RUNNING) and line.get("job_id") and key in cells
    }
    summary: dict[str, Any] = {"done": [], "failed": [], "running": [], "waiting": [], "why": {}}
    if not waiting:
        return summary
    # The inbox is read before the repository: a batch refused by now has no job that appears later.
    verdicts: dict[str, tuple[str, str]] = {}
    for line in waiting.values():
        batch_id = str(line.get("batch_id") or "")
        if line["status"] == st.WRITTEN and batch_id and batch_id not in verdicts:
            root = Path(line["file"]).parent.parent if line.get("file") else inbox_root
            verdicts[batch_id] = inbox_verdict(
                batch_id,
                run_dir / "batches" / f"{batch_id}.batch.json",
                Path(root or inbox_batch.default_inbox_root()),
            )
    scratch = run_dir / "scratch"
    copy = snapshot(jobs_db, scratch / "jobs_copy.sqlite3")
    try:
        rows = reader(copy, [line["job_id"] for line in waiting.values()])
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    for (key, line), row in zip(waiting.items(), rows, strict=True):
        cell = cells[key]
        status = row["status"]
        verdict, why = verdicts.get(str(line.get("batch_id") or ""), (WAITING, ""))
        if status == "not_admitted" and line["status"] == st.WRITTEN:
            if why:
                summary["why"][cell["cell"]] = why
            if verdict == FAILED:
                status = "refused"
                row = {**row, "status": status, "error_message": why}
        if status in ("completed", "failed", "cancelled", "refused"):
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
