"""Tk-free per-job summary for Job History and Batches (JOB-HISTORY-REDESIGN).

One place that turns a stored job (the queue snapshot ``{"normalized_job": <NJR v2.6>}``
plus an optional result payload) into the few facts a person wants in a table row:
type, model/engine, size, output, a readable name, and a details block.

Why the old columns were blank: the history panel read flat legacy keys
(``njr["base_model"]``, ``njr["seed"]``, ``njr["pack_name"]``) but a stored NJR v2.6 is
nested (``source`` / ``workload.config`` / ``stages`` / ``provenance``). Video jobs keep
their engine, frames, fps, seed and size under ``provenance.metadata.video_workflow``.
This module reads the nested shape first and the legacy flat keys as a fallback.

The same module also words a *live* job (QUEUE-JOB-DETAILS) for the Queue list, the Running Job card and the queue
status chip: ``Video · Wan2.2 TI2V (comfy) · 832×480 · 5.0 s clip (121 fr @ 24 fps) · about 12 min (rough)``. A field
the job does not hold is left out. The estimate comes from the duration history (``DurationStatsService.estimate_for_facts``);
a job with no similar history says ``time unknown`` and adds nothing to the queue total, which never contains an
invented number.

Read-only: it never touches storage and imports nothing from tkinter.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import PurePath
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
from src.queue.serial_attempt import read_choice, worker_words

_GENERIC_SOURCE_NAMES = {"video workflow", "svd", "cli", "reprocess", "image edit", "training"}
_VIDEO_STAGES = ("video_workflow", "svd_native", "animatediff")
_STATUS_MARKS = {
    "success": "✓ OK",
    "failed": "✗ Failed",
    "cancelled": "⊘ Cancelled",
    "interrupted": "! Interrupted",
}


@dataclass(frozen=True)
class JobSummary:
    """Display facts for one job. Empty string means unknown (callers show a dash)."""

    kind: str  # image | video | upscale | img2img | adetailer | movie | training | job
    type_label: str
    model: str
    size: str
    output: str
    name: str
    seed: str
    steps_line: str
    position: str  # "row 3 · variant 2 · batch 1" or ""
    source_label: str

    def details_lines(self) -> list[str]:
        """Settings/seed/position lines for a details area (no folder, no ids)."""
        lines = []
        if self.steps_line:
            lines.append(self.steps_line)
        if self.seed:
            lines.append(f"Seed {self.seed}")
        if self.position:
            lines.append(self.position)
        if self.source_label:
            lines.append(f"Source: {self.source_label}")
        return lines


def _m(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _njr(snapshot: Mapping[str, Any] | None) -> Mapping[str, Any]:
    data = _m(snapshot)
    return _m(data.get("normalized_job")) or data


def _config_value(njr: Mapping[str, Any], *keys: str) -> Any:
    config = _m(_m(njr.get("workload")).get("config")) or _m(njr.get("config"))
    for scope in (config, *(_m(config.get(n)) for n in ("txt2img", "img2img", "svd_native"))):
        for key in keys:
            value = scope.get(key)
            if value not in (None, "", []):
                return value
    for key in keys:  # legacy flat NJR
        value = njr.get(key)
        if value not in (None, "", []):
            return value
    return None


def _enabled_stages(njr: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [s for s in (njr.get("stages") or []) if isinstance(s, Mapping) and s.get("enabled")]


def _video_meta(njr: Mapping[str, Any]) -> Mapping[str, Any]:
    meta = _m(_m(njr.get("provenance")).get("metadata")).get("video_workflow")
    if isinstance(meta, Mapping):
        return meta
    for stage in _enabled_stages(njr):
        if stage.get("stage_type") == "video_workflow":
            return _m(stage.get("extra"))
    return {}


def _kind(njr: Mapping[str, Any]) -> tuple[str, str]:
    stage_types = [str(s.get("stage_type")) for s in _enabled_stages(njr)]
    workload_kind = str(njr.get("workload_kind") or "")
    if workload_kind == "training" or "train_lora" in stage_types:
        return "training", "training"
    if workload_kind == "video" or any(t in _VIDEO_STAGES for t in stage_types):
        if "svd_native" in stage_types:
            return "video", "video (SVD)"
        if stage_types and all(t == "movie_assembly" for t in stage_types):
            return "movie", "movie"
        return "video", "video"
    if "txt2img" in stage_types:
        return "image", "image"
    for stage, label in (
        ("upscale", "upscale"),
        ("img2img", "img2img"),
        ("adetailer", "adetailer"),
    ):
        if stage in stage_types:
            return stage, label
    return "job", "job" if not stage_types else stage_types[0]


def _model(njr: Mapping[str, Any], kind: str) -> str:
    if kind == "video":
        meta = _video_meta(njr)
        name = meta.get("display_name") or meta.get("workflow_id")
        if name:
            return str(name)
        inference = _m(
            _m(_m(_m(njr.get("workload")).get("config")).get("svd_native")).get("inference")
        )
        if inference.get("model_id"):
            return str(inference["model_id"]).rsplit("/", 1)[-1]
    for stage in _enabled_stages(njr):
        if stage.get("model"):
            return PurePath(str(stage["model"])).stem
    value = _config_value(njr, "model", "model_name", "base_model", "sd_model_checkpoint")
    return PurePath(str(value)).stem if value else ""


def _dims(mapping: Mapping[str, Any]) -> str:
    width, height = mapping.get("width"), mapping.get("height")
    return f"{int(width)}×{int(height)}" if width and height else ""


def _size(njr: Mapping[str, Any], kind: str) -> str:
    if kind == "video":
        meta = _video_meta(njr)
        found = _dims(_m(meta.get("target_dimensions"))) or _dims(
            _m(_m(meta.get("source_preparation")).get("target_dimensions"))
        )
        if found:
            return found
    width, height = _config_value(njr, "width"), _config_value(njr, "height")
    return _dims({"width": width, "height": height})


def _clip_seconds(njr: Mapping[str, Any]) -> float | None:
    meta = _video_meta(njr)
    frames, fps = meta.get("frame_count"), meta.get("fps")
    if not (frames and fps):
        inference = _m(
            _m(_m(_m(njr.get("workload")).get("config")).get("svd_native")).get("inference")
        )
        frames, fps = inference.get("num_frames"), inference.get("fps")
    try:
        if frames and fps:
            return float(frames) / float(fps)
        if meta.get("approximate_seconds"):
            return float(meta["approximate_seconds"])
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    return None


def format_output(kind: str, njr: Mapping[str, Any], output_count: int | None) -> str:
    """'4 img' for image work, '5.0 s clip' for video; planned count when no result yet."""
    if kind in ("video", "movie"):
        seconds = _clip_seconds(njr)
        return f"{seconds:.1f} s clip" if seconds else ("1 clip" if output_count else "")
    if output_count is None:
        if not njr:
            return ""
        prov = _m(njr.get("provenance"))
        per = int(_m(njr.get("workload")).get("images_per_prompt") or 1)
        output_count = per * int(prov.get("variant_total") or 1) * int(prov.get("batch_total") or 1)
    return f"{output_count} img" if output_count else ""


def _seed(njr: Mapping[str, Any], result: Mapping[str, Any]) -> str:
    meta = _m(result.get("metadata")) if isinstance(result.get("metadata"), Mapping) else {}
    seeds = _m(meta.get("seeds"))
    for value in (
        seeds.get("final_seed"),
        meta.get("actual_seed"),
        meta.get("final_seed"),
        result.get("actual_seed"),
        result.get("final_seed"),
        _m(njr.get("provenance")).get("seed"),
        _video_meta(njr).get("seed"),
        njr.get("actual_seed"),
        njr.get("seed"),
    ):
        if value is not None and value != -1:
            return str(value)
    return ""


def _name(njr: Mapping[str, Any], job_id: str) -> str:
    source = _m(njr.get("source"))
    display = str(source.get("display_name") or "").strip()
    if source.get("kind") == "prompt_pack" and display:
        return display
    legacy = njr.get("prompt_pack_name") or njr.get("pack_name")
    if legacy:
        return str(legacy)
    # The only recipe name a producer writes: a model batch's cell (``provenance.metadata.batch.cell.recipe.label``).
    meta = _m(_m(njr.get("provenance")).get("metadata"))
    label = _m(_m(_m(meta.get("batch")).get("cell")).get("recipe")).get("label")
    if isinstance(label, str) and label.strip():
        return label.strip()
    if display and display.lower() not in _GENERIC_SOURCE_NAMES:
        return display
    prompt = str(_m(njr.get("workload")).get("positive_prompt") or njr.get("positive_prompt") or "")
    prompt = " ".join(prompt.split())
    if prompt:
        return prompt if len(prompt) <= 40 else prompt[:39] + "…"
    return (job_id or "unknown")[:8]


def _steps_line(njr: Mapping[str, Any], kind: str) -> str:
    parts = []
    if kind == "video":
        meta = _video_meta(njr)
        if meta.get("fps"):
            parts.append(f"{meta['fps']} fps")
        if meta.get("frame_count"):
            parts.append(f"{meta['frame_count']} frames")
        if meta.get("workflow_id"):
            parts.append(str(meta["workflow_id"]))
        return " · ".join(parts)
    stage = next((s for s in _enabled_stages(njr) if s.get("stage_type") == "txt2img"), {})
    steps = stage.get("steps") or _config_value(njr, "steps")
    cfg = stage.get("cfg_scale") or _config_value(njr, "cfg_scale")
    sampler = stage.get("sampler_name") or _config_value(njr, "sampler_name", "sampler")
    if steps:
        parts.append(f"{steps} steps")
    if cfg:
        parts.append(f"CFG {cfg}")
    if sampler:
        parts.append(str(sampler))
    extra = [str(s["stage_type"]) for s in _enabled_stages(njr) if s.get("stage_type") != "txt2img"]
    if extra:
        parts.append("+" + ", ".join(extra))
    return " · ".join(parts)


def _position(njr: Mapping[str, Any]) -> str:
    prov = _m(njr.get("provenance"))
    parts = []
    row = _m(njr.get("source")).get("row_index")
    if row is not None:
        parts.append(f"row {int(row) + 1}")
    if int(prov.get("variant_total") or 1) > 1:
        parts.append(f"variant {int(prov.get('variant_index') or 0) + 1}/{prov['variant_total']}")
    if int(prov.get("batch_total") or 1) > 1:
        parts.append(f"batch {int(prov.get('batch_index') or 0) + 1}/{prov['batch_total']}")
    return " · ".join(parts)


def summarize_job(
    snapshot: Mapping[str, Any] | None,
    result: Mapping[str, Any] | None = None,
    *,
    job_id: str = "",
    output_count: int | None = None,
) -> JobSummary:
    """Summarize one job; tolerant of missing or legacy fields (never raises on data)."""
    njr = _njr(snapshot)
    res = _m(result)
    kind, label = _kind(njr)
    worker = worker_words(
        read_choice(_m(njr.get("provenance")).get("metadata"), str(njr.get("job_id") or job_id))
    )
    label = f"{label} · {worker}" if worker else label
    source = _m(njr.get("source"))
    return JobSummary(
        kind=kind,
        type_label=label,
        model=_model(njr, kind),
        size=_size(njr, kind),
        output=format_output(kind, njr, output_count),
        name=_name(njr, job_id),
        seed=_seed(njr, res),
        steps_line=_steps_line(njr, kind),
        position=_position(njr),
        source_label=str(source.get("kind") or "").replace("_", " "),
    )


def format_completed(value: datetime | str | None, now: datetime | None = None) -> str:
    """'13:30' if today, else '12-18 13:30'; '-' when unknown."""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return "-"
    if not isinstance(value, datetime):
        return "-"
    if value.tzinfo is not None:
        value = value.astimezone()
    today = now or datetime.now()
    if value.date() == today.date():
        return value.strftime("%H:%M")
    return value.strftime("%m-%d %H:%M")


def status_mark(display_status: str) -> str:
    """Compact status text for a narrow column."""
    return _STATUS_MARKS.get(display_status.strip().lower(), display_status or "-")


def or_dash(value: str) -> str:
    return value if value else "-"


# Job History table: every column carries information for nearly every job.
# Row/variant/batch, seed and folder live in the details area instead.
HISTORY_COLUMNS = ("time", "type", "model", "size", "output", "duration", "status", "name")
HISTORY_HEADINGS = {
    "time": "Completed",
    "type": "Type",
    "model": "Model / engine",
    "size": "Size",
    "output": "Output",
    "duration": "Duration",
    "status": "Status",
    "name": "Name",
}
# (initial width, minimum width) in pixels; sized so nothing is cut off at normal width.
HISTORY_COLUMN_WIDTHS = {
    "time": (96, 90),
    "type": (84, 70),
    "model": (170, 110),
    "size": (80, 70),
    "output": (80, 70),
    "duration": (72, 64),
    "status": (84, 76),
    "name": (160, 100),
}


# --- Queue, Running Job and chip words: what a live job is, and its history estimate (QUEUE-JOB-DETAILS) ---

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
    if note := str(getattr(job, "queue_note", "") or ""):
        text = f"{text} · {note}"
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
