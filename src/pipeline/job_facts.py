"""QUEUE-JOB-DETAILS: the facts a queued job holds about itself, read once from its NJR (no Tk, no I/O).

One ``JobFacts`` serves the Queue and Running Job panels, the phone, and the duration history (the same key names a
job's past runs are grouped by), so what the row says and what the estimate is based on cannot drift apart. A field
the job does not hold is ``""`` or ``0``; callers leave such a field out and never print ``unknown`` or ``0x0``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import PureWindowsPath
from typing import Any

KIND_IMAGE = "image"
KIND_VIDEO = "video"
KIND_UPSCALE = "upscale"
KIND_TRAINING = "training"


@dataclass(frozen=True)
class JobFacts:
    kind: str = KIND_IMAGE
    chain: tuple[str, ...] = ()
    engine: str = ""  # checkpoint (file name without extension) or the video engine's display name
    backend: str = ""  # video backend id, e.g. "comfy"
    width: int = 0
    height: int = 0
    images: int = 1
    steps: int = 0
    frames: int = 0
    fps: float = 0.0
    worker: str = "local"  # the computer it runs on: its past times count for that one only

    @property
    def seconds(self) -> float:
        """Length of the clip in seconds (0.0 when frames or fps are not both known)."""

        return self.frames / self.fps if self.frames > 0 and self.fps > 0 else 0.0


def _int(value: Any) -> int:
    try:
        return max(0, int(float(value)))
    except (TypeError, ValueError):
        return 0


def _float(value: Any) -> float:
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return 0.0


def _map(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def model_label(name: Any) -> str:
    """A checkpoint path or file name as its bare name (``C:\\m\\juggernautXL.safetensors`` -> ``juggernautXL``)."""

    text = str(name or "").strip()
    if not text or text.lower() == "unknown":
        return ""
    stem = PureWindowsPath(text.replace("/", "\\")).name
    for suffix in (".safetensors", ".ckpt", ".gguf", ".pt"):
        if stem.lower().endswith(suffix):
            return stem[: -len(suffix)]
    return stem


def _video_facts(record: Any) -> dict[str, Any]:
    config = _map(getattr(record, "config", None))
    block = _map(config.get("video_workflow"))
    metadata = _map(_map(getattr(record, "extra_metadata", None)).get("video_workflow"))
    execution = _map(block.get("video_execution"))
    prep = _map(block.get("source_preparation") or metadata.get("source_preparation"))
    target = _map(prep.get("target_dimensions"))
    engine = (
        str(metadata.get("display_name") or "").strip()
        or str(block.get("workflow_id") or metadata.get("workflow_id") or "").strip()
    )
    return {
        "engine": engine,
        "backend": str(execution.get("backend_id") or block.get("backend_id") or "").strip(),
        "width": _int(target.get("width")) or _int(block.get("width")),
        "height": _int(target.get("height")) or _int(block.get("height")),
        "frames": _int(block.get("frame_count")),
        "fps": _float(block.get("fps")),
    }


def job_facts(record: Any) -> JobFacts:
    """The facts of a ``NormalizedJobRecord`` (anything else gives empty facts; never raises)."""

    from src.queue.serial_attempt import worker_of  # the queue package imports this module

    worker = "local"
    try:
        worker = worker_of(record)
        chain = tuple(str(label) for label in (getattr(record, "stage_chain_labels", None) or ()))
        kind_value = getattr(getattr(record, "workload_kind", None), "value", "image")
        if kind_value == KIND_VIDEO:
            video = _video_facts(record)
            return JobFacts(kind=KIND_VIDEO, chain=chain, worker=worker, **video)
        if kind_value == KIND_TRAINING:
            return JobFacts(
                kind=KIND_TRAINING,
                chain=chain,
                engine=model_label(getattr(record, "base_model", "")),
                worker=worker,
            )
        kind = KIND_UPSCALE if chain and set(chain) == {"upscale"} else KIND_IMAGE
        return JobFacts(
            kind=kind,
            chain=chain,
            engine=model_label(getattr(record, "base_model", "")),
            width=_int(getattr(record, "width", 0)),
            height=_int(getattr(record, "height", 0)),
            images=max(1, _int(record.estimated_image_count())),
            steps=_int(getattr(record, "steps", 0)),
            worker=worker,
        )
    except (
        AttributeError,
        TypeError,
        ValueError,
        KeyError,
    ):  # a record that cannot be read gives empty facts
        return JobFacts(worker=worker)


def facts_of(job: Any) -> JobFacts:
    """Facts of an NJR, or of a ``UnifiedJobSummary`` (which carries them), or empty facts."""

    held = getattr(job, "facts", None)
    if isinstance(held, JobFacts):
        return held
    if hasattr(job, "workload_kind"):
        return job_facts(job)
    return JobFacts(
        chain=tuple(getattr(job, "stage_chain_labels", None) or ()),
        engine=model_label(getattr(job, "base_model", "")),
        width=_int(getattr(job, "width", 0)),
        height=_int(getattr(job, "height", 0)),
        images=max(1, _int(getattr(job, "estimated_image_count", 1))),
        steps=_int(getattr(job, "steps", 0)),
    )
