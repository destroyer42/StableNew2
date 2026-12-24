"""PHONE-BATCH PB-2: how long a batch of clips would take, from the PC's own recent history.

The estimate is the median run time of recently completed jobs of the same workflow and frame count, times the job
count. It is read from the job repository (``list_recent_jobs``, one bounded read) and written nowhere. With fewer than
``MIN_SAMPLES`` such jobs there is no estimate: the phone says so instead of guessing. The queue's own estimate
(``stage_chain`` history) mixes engines and lengths and has no video figure, so it is not used here.
"""

from __future__ import annotations

import statistics
from collections.abc import Mapping
from typing import Any

from src.queue.job_model import JobStatus
from src.queue.serial_attempt import worker_of_snapshot

#: Fewer completed jobs than this and the median says nothing.
MIN_SAMPLES = 3
#: How many of the newest completed jobs are read; a clip batch's own engine is among them in practice.
RECENT_JOBS = 300
#: The summary warns above this (a warning, never a refusal).
WARN_ABOVE_SECONDS = 3600


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def clip_facts(snapshot: Any) -> tuple[str, int] | None:
    """``(workflow id, frame count)`` of a stored phone clip job, or ``None`` for anything else."""

    job = _mapping(_mapping(snapshot).get("normalized_job"))
    stages = job.get("stages")
    if not isinstance(stages, list):
        return None
    workflow = next(
        (
            str(_mapping(_mapping(stage).get("extra")).get("workflow_id") or "")
            for stage in stages
            if _mapping(stage).get("stage_type") == "video_workflow"
        ),
        "",
    )
    metadata = _mapping(_mapping(job.get("provenance")).get("metadata"))
    intent = _mapping(_mapping(metadata.get("video_workflow")).get("motion_intent"))
    frames = _mapping(intent.get("duration")).get("frames")
    if not workflow or type(frames) is not int:
        return None
    return workflow, frames


def median_seconds(repository: Any, workflow_id: str, frames: int) -> float | None:
    """The median run time of recent completed clips of this workflow and length, or ``None`` with too few."""

    if repository is None:
        return None
    try:
        entries = repository.list_recent_jobs(statuses={JobStatus.COMPLETED}, limit=RECENT_JOBS)
    except Exception:  # noqa: BLE001 - an unreadable history only means no estimate
        return None
    seconds = [
        entry.duration_ms / 1000
        for entry in entries
        if entry.duration_ms
        and clip_facts(entry.snapshot) == (workflow_id, frames)
        and worker_of_snapshot(entry.snapshot, entry.job_id)
        == "local"  # these clips run on this PC
    ]
    return statistics.median(seconds) if len(seconds) >= MIN_SAMPLES else None


def batch_seconds(repository: Any, clips: list[tuple[str, int]]) -> int | None:
    """The whole batch's estimate in seconds, or ``None`` when any (workflow, length) in it has too few samples."""

    total = 0.0
    for kind in dict.fromkeys(clips):
        median = median_seconds(repository, *kind)
        if median is None:
            return None
        total += median * clips.count(kind)
    return round(total)


__all__ = [
    "MIN_SAMPLES",
    "RECENT_JOBS",
    "WARN_ABOVE_SECONDS",
    "batch_seconds",
    "clip_facts",
    "median_seconds",
]
