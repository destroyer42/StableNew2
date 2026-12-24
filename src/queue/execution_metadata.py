"""Serialization of the existing repository execution-metadata column."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict
from typing import Any

from src.queue.interrupt_marks import InterruptMarks
from src.queue.job_model import JobExecutionMetadata, RetryAttempt, StageCheckpoint
from src.queue.serial_attempt import SerialAttempt


def execution_metadata_to_dict(metadata: JobExecutionMetadata) -> dict[str, Any]:
    return {
        "external_pids": list(metadata.external_pids),
        "retry_attempts": [asdict(item) for item in metadata.retry_attempts],
        "stage_checkpoints": [asdict(item) for item in metadata.stage_checkpoints],
        "last_control_action": metadata.last_control_action,
        "return_to_queue_count": metadata.return_to_queue_count,
        **(
            {"serial_attempt": metadata.serial_attempt.to_dict()} if metadata.serial_attempt else {}
        ),
        **({"free_start_return_used": True} if metadata.free_start_return_used else {}),
        **({"memory_retry_used": True} if metadata.memory_retry_used else {}),
        **({"interrupt": metadata.interrupt.to_dict()} if metadata.interrupt else {}),
    }


def execution_metadata_from_dict(raw: Mapping[str, Any] | None) -> JobExecutionMetadata:
    data = dict(raw or {})
    retries = []
    for item in data.get("retry_attempts") or []:
        if not isinstance(item, Mapping):
            continue
        retries.append(
            RetryAttempt(
                stage=str(item.get("stage") or "pipeline"),
                attempt_index=int(item.get("attempt_index") or 0),
                max_attempts=int(item.get("max_attempts") or 0),
                reason=str(item.get("reason") or ""),
                timestamp=float(item.get("timestamp") or 0.0),
            )
        )
    checkpoints = []
    for item in data.get("stage_checkpoints") or []:
        if not isinstance(item, Mapping):
            continue
        checkpoints.append(
            StageCheckpoint(
                stage_name=str(item.get("stage_name") or ""),
                completed_at=float(item.get("completed_at") or 0.0),
                output_paths=[str(path) for path in item.get("output_paths") or [] if path],
                metadata=dict(item.get("metadata") or {}),
            )
        )
    return JobExecutionMetadata(
        external_pids=[int(pid) for pid in data.get("external_pids") or []],
        retry_attempts=retries,
        stage_checkpoints=checkpoints,
        last_control_action=(
            str(data["last_control_action"]) if data.get("last_control_action") else None
        ),
        return_to_queue_count=int(data.get("return_to_queue_count") or 0),
        serial_attempt=(
            SerialAttempt.from_dict(data["serial_attempt"]) if "serial_attempt" in data else None
        ),
        interrupt=InterruptMarks.from_dict(data.get("interrupt")),
        free_start_return_used=data.get("free_start_return_used") is True,
        memory_retry_used=data.get("memory_retry_used") is True,
    )
