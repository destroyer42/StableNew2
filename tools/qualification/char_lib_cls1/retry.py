"""Re-run only the CL-S1 pictures that did not complete, without touching what the first run left behind.

An arm is submitted once: ``arms/<arm>/submitted.json`` and ``results.json`` are evidence and are never rewritten. A retry runs the
missing pictures in its own folder ``arms/<arm>/retry-<n>/`` (its own submitted marker, results, output and queue state; a number
is never reused). Readers (``--build-sittings``, ``--verdict`` through the sitting key) see the screen as one list of rows made by
``merged_rows``: the arm's own rows, with a picture that did not complete replaced by a later retry's row that carries
``retried_from`` (the earlier attempts, failure text included).
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from tools.qualification.char_lib_cls1 import plan as plan_mod

RETRY_FOLDER = re.compile(r"^retry-(\d+)$")
COMPLETED = "completed"


def arm_folder(workdir: Path, arm: str) -> Path:
    return workdir / "arms" / arm


def retry_folders(arm_dir: Path) -> list[tuple[int, Path]]:
    """Every retry folder of an arm (used or not), in number order."""

    if not arm_dir.is_dir():
        return []
    found = [
        (int(match.group(1)), child)
        for child in arm_dir.iterdir()
        if child.is_dir() and (match := RETRY_FOLDER.match(child.name))
    ]
    return sorted(found)


def next_retry_folder(arm_dir: Path) -> Path:
    """The folder of the next retry: one past the highest number that exists, so a retry folder is never reused."""

    numbers = [number for number, _folder in retry_folders(arm_dir)]
    return arm_dir / f"retry-{max(numbers, default=0) + 1}"


def has_results(workdir: Path, arm: str) -> bool:
    return (arm_folder(workdir, arm) / "results.json").is_file()


def _jobs(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    return [dict(row) for row in json.loads(path.read_text(encoding="utf-8")).get("jobs", [])]


def _note(row: Mapping[str, Any], source: str) -> dict[str, Any]:
    return {
        "from": source,
        "status": row.get("status"),
        "error": row.get("error", ""),
        "wall_seconds": row.get("wall_seconds"),
    }


def merged_rows(workdir: Path, arm: str) -> list[dict[str, Any]]:
    """The arm's rows as the rest of the harness reads them: its own, with each picture that did not complete taken from the
    latest retry that ran it. A replaced row keeps the earlier attempts under ``retried_from``; the files are not changed."""

    arm_dir = arm_folder(workdir, arm)
    rows: dict[str, dict[str, Any]] = {}
    source: dict[str, str] = {}
    for row in _jobs(arm_dir / "results.json"):
        rows[row["job_id"]] = row
        source[row["job_id"]] = f"arms/{arm}"
    for number, folder in retry_folders(arm_dir):
        where = f"arms/{arm}/retry-{number}"
        for row in _jobs(folder / "results.json"):
            job_id = row["job_id"]
            current = rows.get(job_id)
            if current is not None and current.get("status") == COMPLETED:
                continue
            earlier = []
            if current is not None:
                earlier = [*current.get("retried_from", []), _note(current, source[job_id])]
            replacement = {**row, "retry": number}
            if earlier:
                replacement["retried_from"] = earlier
            rows[job_id] = replacement
            source[job_id] = where
    return list(rows.values())


def missing_job_ids(plan: Mapping[str, Any], workdir: Path, arm: str) -> list[str]:
    """The arm's planned job ids that have no completed picture (a failed or unfinished row, or no row at all), in plan order."""

    done = {row["job_id"] for row in merged_rows(workdir, arm) if row.get("status") == COMPLETED}
    return [job.job_id for job in plan_mod.jobs_of(plan, arm) if job.job_id not in done]
