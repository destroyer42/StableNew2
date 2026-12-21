"""Freeze reviewed single-image 5B semantics in the existing immutable video stage.

VIDEO-ADAPT-110: no target discovery, translation, endpoint or execution ownership.
Records without this extension retain the existing legacy/replay contract. New
translators and external targets need their own reviewed admission policy.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

from src.pipeline.njr_core_v26 import thaw_json
from src.video.video_adapter_contract import project_single_image_5b, validate_projection
from src.video.video_backend_types import VideoExecutionRequest
from src.video.video_graph_compatibility import _reviewed_spec

CONTRACT_KEY = "admission_contract"
CONTRACT_SCHEMA = "stablenew.video-admission.v1"
# Exactly the implementations reviewed by VIDEO-ADAPT-100. No picker/default changes.
REVIEWED_IMPLEMENTATIONS = frozenset(
    {("wan22_ti2v_5b_i2v_v1", "1.6.0"), ("wan22_ti2v_5b_i2v_v1", "1.7.0")}
)
_LOCAL_POLICY = {"version": 1, "mode": "local_only", "backend_id": "comfy"}
_POSTPROCESSING = ("interpolation", "finishing")


def _sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _implementation(key: tuple[str, str]) -> dict[str, Any]:
    spec = _reviewed_spec(key)
    # Includes bindings, graph, model digests and preparation/output constraints.
    # Display, governance and picker defaults are not execution identity.
    identity = {
        "backend_id": spec.backend_id,
        "workflow_id": spec.workflow_id,
        "workflow_version": spec.workflow_version,
        "inputs": [item.to_dict() for item in spec.input_bindings],
        "outputs": [item.to_dict() for item in spec.output_bindings],
        "template": spec.backend_defaults["prompt_template"],
        "files": spec.backend_defaults["provenance"]["files"],
        "source_preparation": spec.backend_defaults["source_preparation"],
        "output_policy": spec.backend_defaults["output_policy"],
    }
    encoded = json.dumps(identity, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return {
        "backend_id": spec.backend_id,
        "workflow_id": spec.workflow_id,
        "workflow_version": spec.workflow_version,
        "sha256": hashlib.sha256(encoded.encode()).hexdigest(),
    }


def _projection(request: VideoExecutionRequest, prepared_sha256: str) -> dict[str, Any]:
    # The 100 projection owns generation only. Postprocessing has its own frozen
    # mirror below; it is never offered to a graph translator as generation intent.
    generation = deepcopy(request.stage_config)
    for name in _POSTPROCESSING:
        generation.pop(name, None)
    generation["video_execution"].pop(CONTRACT_KEY, None)
    projected = project_single_image_5b(
        replace(request, stage_config=generation), prepared_sha256=prepared_sha256
    )
    problems = validate_projection(
        projected, (request.workflow_id or "", request.workflow_version or "")
    )
    if problems:
        raise ValueError("Incompatible video admission: " + ", ".join(p.field for p in problems))
    data = asdict(projected)
    data["fps"] = {"numerator": projected.fps.numerator, "denominator": projected.fps.denominator}
    # Canonical JSON containers match immutable NJR thawing and snapshot restoration.
    return dict(json.loads(json.dumps(data, allow_nan=False)))


def _request(stage: dict[str, Any], source_path: str) -> VideoExecutionRequest:
    block = stage["video_execution"]
    return VideoExecutionRequest(
        backend_id=stage["backend_id"],
        stage_name="video_workflow",
        stage_config=stage,
        input_image_path=Path(source_path),
        output_dir=Path("output"),
        job_id="admission",
        prompt=stage["prompt"],
        negative_prompt=stage["negative_prompt"],
        workflow_id=stage["workflow_id"],
        workflow_version=stage["workflow_version"],
        task=block["task"],
        requested_controls=tuple(block["controls"]),
        experimental_opt_in=block.get("experimental_opt_in") is True,
    )


def freeze_video_contract(stage: dict[str, Any], source_identity: Mapping[str, Any]) -> None:
    """Add an extension for a newly built reviewed clip; never retrofit stored work."""
    key = (stage["workflow_id"], stage["workflow_version"])
    if key not in REVIEWED_IMPLEMENTATIONS or "sequence_metadata" in stage:
        return
    source = {
        name: source_identity[name]
        for name in ("original_path", "original_sha256", "prepared_path", "prepared_sha256")
    }
    request = _request(stage, source["prepared_path"])
    contract = {
        "schema": CONTRACT_SCHEMA,
        "intent": _projection(request, source["prepared_sha256"]),
        "source": source,
        "postprocessing": {name: deepcopy(stage.get(name)) for name in _POSTPROCESSING},
        "allowed_implementations": [_implementation(key)],
        "target_policy": dict(_LOCAL_POLICY),
    }
    stage["video_execution"][CONTRACT_KEY] = contract


def require_video_request_contract(request: VideoExecutionRequest) -> None:
    """Validate the complete frozen request and changing input bytes before backend use."""
    _validate_request(request, _LOCAL_POLICY)


def _validate_request(request: VideoExecutionRequest, policy: dict[str, Any]) -> None:
    stage = request.stage_config
    block = stage.get("video_execution") or {}
    if CONTRACT_KEY not in block:
        return
    contract = block[CONTRACT_KEY]
    if not isinstance(contract, Mapping) or contract.get("schema") != CONTRACT_SCHEMA:
        raise ValueError("Unknown video admission contract schema")
    expected_keys = {
        "schema",
        "intent",
        "source",
        "postprocessing",
        "allowed_implementations",
        "target_policy",
    }
    if set(contract) != expected_keys:
        raise ValueError("Unexpected video admission contract fields")
    if contract["target_policy"] != policy:
        raise ValueError("Unsupported frozen video target policy")
    key = (request.workflow_id or "", request.workflow_version or "")
    if key not in REVIEWED_IMPLEMENTATIONS or contract["allowed_implementations"] != [
        _implementation(key)
    ]:
        raise ValueError("Frozen video implementation identity or digest changed")
    source = contract["source"]
    if not isinstance(source, Mapping) or set(source) != {
        "original_path",
        "original_sha256",
        "prepared_path",
        "prepared_sha256",
    }:
        raise ValueError("Invalid frozen video source identity")
    if str(request.input_image_path) != source["prepared_path"]:
        raise ValueError("Conflicting frozen video input path")
    if contract["intent"] != _projection(request, source["prepared_sha256"]):
        raise ValueError("Conflicting frozen video intent")
    if contract["intent"]["prepared"]["original_path"] != source["original_path"]:
        raise ValueError("Conflicting frozen original source path")
    if contract["postprocessing"] != {name: stage.get(name) for name in _POSTPROCESSING}:
        raise ValueError("Conflicting frozen video postprocessing")
    for side in ("original", "prepared"):
        try:
            actual = _sha256_file(source[f"{side}_path"])
        except (OSError, TypeError) as exc:
            raise ValueError(f"Frozen video {side} input is missing or unreadable") from exc
        if actual != source[f"{side}_sha256"]:
            raise ValueError(f"Frozen video {side} input bytes changed")


def require_video_admission_contract(record: Any) -> None:
    """Check canonical workload/stage mirrors at JobService's existing admission boundary."""
    _validated_admission(record, _LOCAL_POLICY)


def _validated_admission(record: Any, policy: dict[str, Any]) -> VideoExecutionRequest | None:
    stage = record.config.get("video_workflow") or {}
    extra_contracts = [
        item.extra.get("video_execution") or {}
        for item in getattr(record, "stages", ())
        if item.stage_type == "video_workflow"
    ]
    if CONTRACT_KEY not in (stage.get("video_execution") or {}) and not any(
        CONTRACT_KEY in block for block in extra_contracts
    ):
        return None
    stages = [
        item for item in record.stages if item.stage_type == "video_workflow" and item.enabled
    ]
    if len(stages) != 1 or thaw_json(stages[0].extra) != stage:
        raise ValueError("Conflicting workload and stage video configuration")
    if (
        record.positive_prompt != stage["prompt"]
        or record.negative_prompt != stage["negative_prompt"]
    ):
        raise ValueError("Conflicting workload and stage video prompts")
    if len(record.input_image_paths) != 1:
        raise ValueError("Frozen video admission requires exactly one prepared image")
    source = (record.extra_metadata.get("video_workflow") or {}).get("source_identity") or {}
    contract = stage.get("video_execution", {}).get(CONTRACT_KEY)
    if not isinstance(contract, Mapping):
        raise ValueError("Invalid frozen video admission contract")
    frozen_source = contract.get("source")
    if not isinstance(frozen_source, Mapping):
        raise ValueError("Invalid frozen video source identity")
    if any(source.get(name) != value for name, value in frozen_source.items()):
        raise ValueError("Conflicting video source provenance")
    flattened = stages[0].to_dict()
    flattened.update(flattened.pop("extra"))
    request = _request(flattened, record.input_image_paths[0])
    _validate_request(request, policy)
    return request
