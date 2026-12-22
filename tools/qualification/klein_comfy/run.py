"""Run one arm on the canonical path (CLI NJRs -> JobService -> queue -> PipelineRunner) and keep what collect needs.

A phase is submitted once: ``submitted.json`` is written before the batch is admitted, so an interrupted phase is
looked at by the operator rather than replayed. The Forge arm starts managed Forge (it holds the application lock, so
the app must be closed). The Comfy arm starts nothing, but takes the same application lock first: its leg leases the runtime inside the job.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from src.pipeline.result_contract_v26 import collect_canonical_artifacts
from src.services.runtime_warm_hold import end_runtime_warm_hold
from src.utils.atomic_io import atomic_write_json
from src.utils.single_instance import SingleInstanceLock
from tools.acceptance.img_forge_100_acceptance import _await_terminal
from tools.qualification.klein_comfy.study import FORGE, phase_dir, plan_digest

JOB_TIMEOUT_SECONDS = 900.0


def outcome(entry: Any) -> dict[str, Any]:
    """Status, time and the picture path of one finished job."""

    started, completed = entry.started_at, entry.completed_at
    row: dict[str, Any] = {
        "status": entry.status.value,
        "error": str(entry.error_message or ""),
        "wall_seconds": round((completed - started).total_seconds(), 1)
        if started and completed
        else None,
    }
    if row["status"] == "completed":
        found = [
            str(a.get("primary_path") or "")
            for a in collect_canonical_artifacts(entry.result or {})
        ]
        row["path"] = next((path for path in reversed(found) if path and Path(path).is_file()), "")
    return row


def run_phase(
    root: Path,
    arm: str,
    records: Sequence[Any],
    jobs: Sequence[Mapping[str, Any]],
    *,
    stack_factory: Callable[[Path, Path], Any],
    sampler: Any = None,
    timeout_seconds: float = JOB_TIMEOUT_SECONDS,
) -> list[dict[str, Any]]:
    """Admit ``records`` and wait for each. ``jobs`` are their descriptions, in the same order."""

    from src.controller.submission_policy_v26 import SubmissionPolicy

    folder = phase_dir(root, arm)
    marker = folder / "submitted.json"
    if marker.exists():
        raise FileExistsError(f"{folder} already holds a run; a phase is never submitted twice")
    folder.mkdir(parents=True, exist_ok=True)
    atomic_write_json(
        folder / "plan.json", {"plan_sha256": plan_digest(records), "jobs": list(jobs)}, indent=1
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
        # The jobs run one after another, so the samples taken while waiting for one are that job's.
        series = getattr(getattr(sampler, "peaks", None), "vram_series", [])
        for record, job in zip(records, jobs, strict=True):
            first = len(series)
            entry = _await_terminal(stack.repository, record.job_id, timeout_seconds)
            peak = max(series[first:], default=None)
            rows.append({**job, **outcome(entry), "vram_peak_mib": peak})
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


def execute(root: Path, arm: str, records: list[Any], jobs: list[dict]) -> list[dict[str, Any]]:
    """Run one arm for real. Forge is started and stopped here; Comfy is leased by the job itself."""

    from tools.acceptance.img_forge_120_default_acceptance import (
        DefaultManagedRuntime,
        build_default_stack,
    )
    from tools.qualification.vid110.monitor import ResourceSampler

    sampler = ResourceSampler(log_path=phase_dir(root, arm) / "telemetry.csv")
    if arm != FORGE:
        # The Comfy leg may lease or switch the application's runtime, so the application must not be open:
        # take the application lock first (the Forge arm takes it inside ``DefaultManagedRuntime.start``).
        lock = SingleInstanceLock()
        if not lock.acquire():
            raise RuntimeError(
                "Another StableNew instance holds the application lock; close the application. Nothing was submitted"
            )
        try:
            return run_phase(
                root, arm, records, jobs, stack_factory=build_default_stack, sampler=sampler
            )
        finally:
            # A ComfyUI kept warm for a next job would otherwise outlive this process: end it through its owner.
            end_runtime_warm_hold("klein study arm finished")
            lock.release()
    runtime = DefaultManagedRuntime()  # refuses a configuration that is not managed Forge
    try:
        runtime.start()
        return run_phase(
            root, arm, records, jobs, stack_factory=build_default_stack, sampler=sampler
        )
    finally:
        runtime.stop()
