"""QUEUE-JOB-DETAILS: the words for a job in the Queue list and the Running Job card (no Tk calls, phone-reusable).

A row says what the job is, from what the job holds: ``Video · Wan2.2 TI2V (comfy) · 832×480 · 5.0 s clip (121 fr @
24 fps) · about 12 min (rough)`` or ``Image · juggernautXL · 1024×1024 · 4 img · 30 steps · about 3 min``. A field the
job does not hold is left out (never ``unknown`` or ``0×0``). The estimate comes from the duration history behind the
Queue chip (``DurationStatsService.estimate_for_facts``); a job with no similar history says ``time unknown`` and adds
nothing to the queue total, which never contains an invented number.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from src.gui.view_contracts.queue_chip_contract import TIME_UNKNOWN, format_remaining
from src.pipeline.job_facts import (
    KIND_IMAGE,
    KIND_TRAINING,
    KIND_UPSCALE,
    KIND_VIDEO,
    JobFacts,
    facts_of,
)

TIMES = "×"
_KIND_WORDS = {
    KIND_IMAGE: "Image",
    KIND_VIDEO: "Video",
    KIND_UPSCALE: "Upscale",
    KIND_TRAINING: "Training",
}
ROUGH = "rough"


@dataclass(frozen=True)
class JobEstimate:
    """``seconds`` is ``None`` when no similar job is in the history; ``rough`` when only a looser match was."""

    seconds: float | None = None
    rough: bool = False


@dataclass(frozen=True)
class QueueTotal:
    seconds: float | None
    rough: bool
    unknown_jobs: int = 0


def estimate_job(stats: Any, job: Any) -> JobEstimate:
    """The job's estimate from ``stats`` (the duration stats service); no stats or no history gives none."""

    if stats is None:
        return JobEstimate()
    facts = facts_of(job)
    try:
        by_facts = getattr(stats, "estimate_for_facts", None)
        found = by_facts(facts) if callable(by_facts) else None
        if found is not None:
            return JobEstimate(float(found[0]), bool(found[1]))
        if facts.chain and not callable(by_facts):
            chain = stats.get_estimate_for_chain(facts.chain)
            return JobEstimate(None if chain is None else float(chain), True)
    except (
        AttributeError,
        TypeError,
        ValueError,
        ArithmeticError,
    ):  # unreadable history: no number, never a guess
        pass
    return JobEstimate()


def elapsed_since(started_at: datetime | None) -> float | None:
    """Seconds since a naive-UTC start (the job queue's clock); ``None`` when the start is unknown."""

    if not isinstance(started_at, datetime):
        return None
    now = datetime.now(UTC) if started_at.tzinfo else datetime.now(UTC).replace(tzinfo=None)
    return max(0.0, (now - started_at).total_seconds())


def format_seconds(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    if total < 60:
        return f"about {max(total, 1)} s"
    return format_remaining(seconds)


def format_estimate(estimate: JobEstimate) -> str:
    if estimate.seconds is None:
        return TIME_UNKNOWN
    text = format_seconds(estimate.seconds)
    return f"{text} ({ROUGH})" if estimate.rough else text


def _amount(facts: JobFacts) -> str:
    if facts.kind == KIND_VIDEO:
        if facts.frames <= 0:
            return ""
        detail = f"{facts.frames} fr" + (f" @ {facts.fps:g} fps" if facts.fps > 0 else "")
        if facts.seconds > 0:
            return f"{facts.seconds:.1f} s clip ({detail})"
        return f"{detail}"
    if facts.kind == KIND_TRAINING:
        return ""
    return f"{max(1, facts.images)} img"


def describe_job(job: Any) -> str:
    """What the job is, without its estimate."""

    if getattr(job, "facts", None) is None and callable(getattr(job, "get_display_summary", None)):
        return str(
            job.get_display_summary()
        )  # a job without an NJR keeps its own (unknown-free) summary
    facts = facts_of(job)
    kind = _KIND_WORDS.get(facts.kind, facts.kind.title())
    if len(facts.chain) > 1 and facts.kind == KIND_IMAGE:
        kind += f" ({' + '.join(facts.chain)})"
    engine = facts.engine
    if engine and facts.backend:
        engine = f"{engine} ({facts.backend})"
    elif facts.backend:
        engine = facts.backend
    size = f"{facts.width}{TIMES}{facts.height}" if facts.width > 0 and facts.height > 0 else ""
    steps = f"{facts.steps} steps" if facts.steps > 0 and facts.kind != KIND_VIDEO else ""
    pack = str(getattr(job, "prompt_pack_name", "") or "")
    where = f"{pack} row {int(getattr(job, 'prompt_pack_row_index', 0) or 0) + 1}" if pack else ""
    return " · ".join(part for part in (kind, engine, size, _amount(facts), steps, where) if part)


def size_and_amount(job: Any) -> str:
    """``832×480 · 5.0 s clip (121 fr @ 24 fps)``: the parts of a job's line the phone's detail text lacks."""

    facts = facts_of(job)
    size = f"{facts.width}{TIMES}{facts.height}" if facts.width > 0 and facts.height > 0 else ""
    return " · ".join(part for part in (size, _amount(facts)) if part)


def format_job_line(job: Any, estimate: JobEstimate | None = None) -> str:
    """The job's description and, when an estimate was asked for, its time (``time unknown`` without history)."""

    text = describe_job(job)
    if estimate is None:
        return text
    return f"{text} · {format_estimate(estimate)}"


def estimate_queue(
    stats: Any,
    queued: Sequence[Any],
    running: Any | None = None,
    elapsed: float | None = None,
) -> QueueTotal:
    """Sum of the waiting jobs' estimates plus what is left of the running job's; jobs without history add nothing."""

    total = 0.0
    known = 0
    unknown = 0
    rough = False
    for job in queued:
        estimate = estimate_job(stats, job)
        if estimate.seconds is None:
            unknown += 1
            continue
        known += 1
        total += estimate.seconds
        rough = rough or estimate.rough
    if running is not None:
        estimate = estimate_job(stats, running)
        if estimate.seconds is None:
            unknown += 1
        else:
            known += 1
            total += max(0.0, estimate.seconds - (elapsed or 0.0))
            rough = rough or estimate.rough
    if known == 0:
        return QueueTotal(None, False, unknown)
    return QueueTotal(total, rough or unknown > 0, unknown)


def format_queue_total(total: QueueTotal) -> str:
    if total.seconds is None:
        return f"Est. total: {TIME_UNKNOWN}"
    text = f"Est. total: {format_seconds(total.seconds)}"
    notes = [ROUGH] if total.rough else []
    if total.unknown_jobs:
        plural = "s" if total.unknown_jobs != 1 else ""
        notes.append(f"{total.unknown_jobs} job{plural} without history")
    return f"{text} ({', '.join(notes)})" if notes else text


def format_running_eta(estimate: JobEstimate, elapsed: float | None) -> str:
    """``ETA: about 4 min (rough)`` from the history estimate less the time already run."""

    if estimate.seconds is None:
        return f"ETA: {TIME_UNKNOWN}"
    left = estimate.seconds - (elapsed or 0.0)
    if left <= 0:
        return "ETA: past the usual time"
    text = f"ETA: {format_seconds(left)}"
    return f"{text} ({ROUGH})" if estimate.rough else text


__all__ = [
    "JobEstimate",
    "QueueTotal",
    "describe_job",
    "elapsed_since",
    "estimate_job",
    "estimate_queue",
    "format_estimate",
    "format_job_line",
    "format_queue_total",
    "format_running_eta",
]
