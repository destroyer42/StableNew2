"""Run one file's group on the canonical path and record what the report needs.

``JobService.submit_njrs`` (one atomic batch) -> the study's own SQLite queue -> the single-node runner ->
``PipelineRunner.run_njr``. A group is submitted once (``submitted.json`` is written first). Time, peak VRAM and the
host-RAM low are recorded, never a stop (``docs/Subsystems/Testing/TESTING_AND_CI.md`` section 11d); the run stops only
on an error, a crash, device loss or the job timeout.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from PIL import Image

from src.pipeline.result_contract_v26 import collect_canonical_artifacts
from src.utils.atomic_io import atomic_write_json
from tools.qualification.zimage_img2img.plan import Cell, Study, plan_digest

JOB_TIMEOUT_SECONDS = 900.0


def flags(path: str, expected: Sequence[int]) -> list[str]:
    """Visibly broken results from the decoded picture: unreadable, wrong size, all-black."""

    try:
        with Image.open(path) as image:
            image.load()
            found = []
            if list(image.size) != [int(expected[0]), int(expected[1])]:
                found.append(
                    f"size {image.size[0]}x{image.size[1]} (expected {expected[0]}x{expected[1]})"
                )
            if not any(high for _low, high in image.convert("RGB").getextrema()):
                found.append("black frame")
            return found
    except Exception as error:  # a corrupt file is a finding, not a crash of the harness
        return [f"unreadable: {type(error).__name__}"]


def outcome(entry: Any, expected_size: Sequence[int]) -> dict[str, Any]:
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
    artifacts = collect_canonical_artifacts(entry.result or {})
    found = [str(a.get("primary_path") or "") for a in artifacts]
    row["path"] = next((p for p in reversed(found) if p and Path(p).is_file()), "")
    row["flags"] = flags(row["path"], expected_size) if row["path"] else ["no picture"]
    return row


def run_group(
    study: Study,
    file: str,
    pairs: Sequence[tuple[Cell, Any]],
    descriptions: Mapping[str, Mapping[str, Any]],
    digest: str,
    *,
    stack_factory: Callable[[Path, Path], Any],
    sampler: Any = None,
    timeout_seconds: float = JOB_TIMEOUT_SECONDS,
) -> list[dict[str, Any]]:
    """Admit the group's records and wait for each. ``descriptions`` maps cell id to its plan row."""

    from src.controller.submission_policy_v26 import SubmissionPolicy
    from tools.acceptance.img_forge_100_acceptance import _await_terminal

    folder = study.run_dir(file)
    marker = folder / "submitted.json"
    if marker.exists():
        raise FileExistsError(f"{folder} already holds a run; a group is never submitted twice")
    folder.mkdir(parents=True, exist_ok=True)
    records = [record for _cell, record in pairs]
    atomic_write_json(
        folder / "plan.json",
        {
            "plan_sha256": digest,
            "group_sha256": plan_digest(records),
            "jobs": list(descriptions.values()),
        },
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
        atomic_write_json(marker, {"job_ids": [r.job_id for r in records]}, indent=1)
        stack.service.submit_njrs(records, SubmissionPolicy(start_when_idle=True))
        for cell, record in pairs:
            entry = _await_terminal(stack.repository, record.job_id, timeout_seconds)
            description = descriptions[cell.cell_id]
            rows.append({**description, **outcome(entry, description["run_size"])})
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
