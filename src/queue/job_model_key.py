# Subsystem: Queue
# Role: Names the one model a queued job runs on, for a hold that covers one model only (BRAKE-PER-MODEL).

"""The model of a queued job, read from its frozen record alone."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from src.pipeline.job_facts import model_label
from src.pipeline.model_synchronizer import normalize_model_name


def job_model(job: Any) -> tuple[str, str]:
    """``(key, label)``: equal keys are the same model. Both are empty when the record names none.

    A picture runs on its checkpoint. A clip names no checkpoint: its workflow and version fix the model files.
    """

    record = getattr(job, "_normalized_record", None)
    if record is None:
        return "", ""
    block: Any = record.config
    for name in ("video_workflow", "video_execution"):
        block = block.get(name) if isinstance(block, Mapping) else None
    if isinstance(block, Mapping):
        workflow = str(block.get("workflow_id") or "").strip()
        version = str(block.get("workflow_version") or "").strip()
        return (f"workflow:{workflow}@{version}", workflow) if workflow else ("", "")
    label = model_label(record.base_model)
    return (f"model:{normalize_model_name(record.base_model)}", label) if label else ("", "")


__all__ = ["job_model"]
