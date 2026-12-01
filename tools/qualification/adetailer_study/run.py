"""Run one phase on the canonical path and keep what the report needs.

``JobService.submit_njrs`` (one atomic batch) -> the study's own SQLite queue -> the single-node runner ->
``PipelineRunner.run_njr``. A phase is submitted once: ``submitted.json`` is written before the batch is admitted, so
an interrupted phase is looked at by the operator rather than replayed. A refusal before that (preflight) leaves the
phase free to run.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from src.pipeline.result_contract_v26 import collect_canonical_artifacts
from src.utils.atomic_io import atomic_write_json
from tools.acceptance.img_forge_100_acceptance import _await_terminal
from tools.qualification.adetailer_study.jobs import plan_digest
from tools.qualification.adetailer_study.study import Study

JOB_TIMEOUT_SECONDS = 900.0


def phase_dir(study: Study, phase: str) -> Path:
    return study.root / "runs" / phase


def _localized(node: Any) -> Mapping[str, Any] | None:
    """The stage result that carries the localized-refinement record, wherever the job result nests it."""

    if isinstance(node, Mapping):
        if isinstance(node.get("adetailer_localized"), Mapping):
            return node
        node = list(node.values())
    if isinstance(node, list):
        for value in node:
            if (found := _localized(value)) is not None:
                return found
    return None


def outcome(entry: Any, *, fix: bool) -> dict[str, Any]:
    """Status, time and the stage's own mask and pixel record of one finished job."""

    started, completed = entry.started_at, entry.completed_at
    row: dict[str, Any] = {
        "status": entry.status.value,
        "error": str(entry.error_message or ""),
        "wall_seconds": round((completed - started).total_seconds(), 1)
        if started and completed
        else None,
    }
    if row["status"] != "completed":
        return row
    if not fix:
        artifacts = collect_canonical_artifacts(entry.result or {})
        found = [str(a.get("primary_path") or "") for a in artifacts]
        row["path"] = next((path for path in reversed(found) if path and Path(path).is_file()), "")
        return row
    stage = _localized(entry.result or {})
    if stage is None:
        row["status"], row["error"] = "failed", "no localized-refinement record in the job result"
        return row
    record = stage["adetailer_localized"]
    row["mask"] = {
        "count": record["effective_mask_count"],
        "signature": [[m["pixels"], m["bbox"]] for p in record["passes"] for m in p["masks"]],
        "fraction": record["authorized_region"]["fraction"],
    }
    row["changed_pixels"] = record["pixel_change"]["changed_pixels"]
    # A pass that sampled nothing publishes no file of its own: there is no fixed picture to judge.
    row["pixel_sha256"] = record.get("output_pixel_sha256")
    row["path"] = str(stage.get("path") or "") if row["pixel_sha256"] else ""
    return row


def run_phase(
    study: Study,
    phase: str,
    records: Sequence[Any],
    jobs: Sequence[Mapping[str, Any]],
    *,
    stack_factory: Callable[[Path, Path], Any],
    extra_plan: Mapping[str, Any] | None = None,
    sampler: Any = None,
    timeout_seconds: float = JOB_TIMEOUT_SECONDS,
) -> list[dict[str, Any]]:
    """Admit ``records`` and wait for each. ``jobs`` are their descriptions, in the same order."""

    from src.controller.submission_policy_v26 import SubmissionPolicy

    folder = phase_dir(study, phase)
    marker = folder / "submitted.json"
    if marker.exists():
        raise FileExistsError(f"{folder} already holds a run; a phase is never submitted twice")
    folder.mkdir(parents=True, exist_ok=True)
    atomic_write_json(
        folder / "plan.json",
        {"plan_sha256": plan_digest(records), "jobs": list(jobs), **(extra_plan or {})},
        indent=1,
    )
    rows: list[dict[str, Any]] = []
    document: dict[str, Any] = {"complete": False, "jobs": rows, "peaks": None}

    def save() -> None:
        atomic_write_json(folder / "results.json", document, indent=1)

    stack = stack_factory(folder / "state", folder / "output")
    try:
        if sampler is not None:
            sampler.__enter__()
        atomic_write_json(marker, {"job_ids": [record.job_id for record in records]}, indent=1)
        stack.service.submit_njrs(list(records), SubmissionPolicy(start_when_idle=True))
        for record, job in zip(records, jobs, strict=True):
            entry = _await_terminal(stack.repository, record.job_id, timeout_seconds)
            rows.append({**job, **outcome(entry, fix="denoise" in job)})
            save()
        document["complete"] = True
    finally:
        if sampler is not None:
            sampler.__exit__(None, None, None)
            peaks = getattr(sampler, "peaks", None)
            document["peaks"] = peaks.as_dict() if peaks is not None else None
        save()
        stack.service.stop()
        stack.repository.close()
    return rows
