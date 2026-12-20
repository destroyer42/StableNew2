"""Offline comparison of resolved video intent with reviewed frames-out translations.

No target selection or dispatch. A graph match says nothing about a machine's
qualification, installed assets, or permission to execute.
"""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from src.video.video_backend_types import VideoExecutionRequest
from src.video.workflow_catalog import WAN22_WORKFLOW_ID
from src.video.workflow_compiler import WorkflowCompiler
from src.video.workflow_contracts import CompiledWorkflowRequest, WorkflowSpec
from src.video.workflow_frame_count import parse_frame_count
from src.video.workflow_registry import build_default_workflow_registry
from src.video.workflow_source_preparation import resolve_declared_target

type GraphKey = tuple[str, str]

# Node roles below are reviewed for this exact template. Registration alone
# (including a matching workflow name) cannot authorize a new translator.
_FRAMES_GRAPH = "035e4ff88706e6b4bae8bcba02b4b4eebfa0e9fcc89af629496abfd81fbd651e"
_REVIEWED = {
    (WAN22_WORKFLOW_ID, "1.7.0"): _FRAMES_GRAPH,
    (WAN22_WORKFLOW_ID, "1.6.0"): _FRAMES_GRAPH,
}
# ReprocessJobBuilder's generic stage fields survive PipelineRunner's flattening.
# Only these placeholders mean the graph owns the corresponding settings.
_STAGE_DEFAULTS = {
    "stage_type": "video_workflow",
    "steps": 1,
    "cfg_scale": 1.0,
    "denoising_strength": 0.0,
    "sampler_name": "workflow",
    "scheduler": None,
    "model": None,
    "vae": None,
}


@dataclass(frozen=True, slots=True)
class VideoOutputRequirements:
    directory: Path
    mode: str
    format: str
    fps: int
    frame_count: int


@dataclass(frozen=True, slots=True)
class VideoRequirements:
    """Read-only comparison values. The resolved NJR request still owns execution."""

    task: str
    controls: tuple[str, ...]
    original: str
    prepared: str
    source_size: tuple[int, int]
    size: tuple[int, int]
    preparation: str
    prompt: str
    negative_prompt: str
    seed: int
    assets: tuple[tuple[str, str], ...]
    model: str
    weight_dtype: str
    sampler: str
    scheduler: str
    steps: int
    cfg: float
    denoise: float
    shift: float
    output: VideoOutputRequirements


def _reviewed_spec(key: GraphKey) -> WorkflowSpec:
    if key not in _REVIEWED:
        raise ValueError(f"No reviewed 5B graph implementation for {key}")
    # Resolve a fresh built-in registration, never caller-supplied graph JSON.
    spec = build_default_workflow_registry().get(*key)
    template = spec.backend_defaults["prompt_template"]
    encoded = json.dumps(template, sort_keys=True, separators=(",", ":")).encode()
    if hashlib.sha256(encoded).hexdigest() != _REVIEWED[key]:
        raise ValueError(f"Graph template changed for {key}")
    return spec


def _size(value: object) -> tuple[int, int]:
    if isinstance(value, dict) and set(value) == {"width", "height"}:
        w, h = value["width"], value["height"]
        if type(w) is int and type(h) is int and min(w, h) > 0:
            return w, h
    raise ValueError("Invalid frozen source dimensions")


def _fixed_settings(spec: WorkflowSpec) -> dict[str, Any]:
    defaults = spec.backend_defaults
    graph = defaults["prompt_template"]
    loader = graph["1"]["inputs"]
    sampler = graph["9"]["inputs"]
    return {
        "assets": tuple(sorted(defaults["provenance"]["files"].items())),
        "model": loader["unet_name"],
        "weight_dtype": loader["weight_dtype"],
        "sampler": sampler["sampler_name"],
        "scheduler": sampler["scheduler"],
        "steps": sampler["steps"],
        "cfg": sampler["cfg"],
        "denoise": sampler["denoise"],
        "shift": graph["4"]["inputs"]["shift"],
    }


def video_requirements(request: VideoExecutionRequest) -> VideoRequirements:
    """Project one resolved, prepared job. Never complete missing fields from picker defaults."""
    if not request.workflow_id or not request.workflow_version:
        raise ValueError("Exact workflow identity required")
    spec = _reviewed_spec((request.workflow_id, request.workflow_version))
    stage = request.stage_config
    intent = stage.get("video_execution")
    if not isinstance(intent, dict) or stage.get("enabled") is not True:
        raise ValueError("Enabled explicit video_execution required")
    extra_intent = intent.keys() - {
        "task",
        "controls",
        "workflow_id",
        "workflow_version",
        "backend_id",
        "experimental_opt_in",
        "admission_contract",
    }
    if extra_intent:
        raise ValueError(f"Unsupported video_execution fields: {sorted(extra_intent)}")
    for field in ("workflow_id", "workflow_version", "backend_id"):
        if stage.get(field) != getattr(spec, field) or intent.get(field) != getattr(spec, field):
            raise ValueError(f"Conflicting {field}")
    if request.backend_id != spec.backend_id or request.stage_name != "video_workflow":
        raise ValueError("Unexpected backend or stage")
    if request.task != intent.get("task") or intent.get("controls") != list(
        request.requested_controls
    ):
        raise ValueError("Conflicting task or controls")
    for field, default in _STAGE_DEFAULTS.items():
        if field in stage and stage[field] != default:
            raise ValueError(f"Unsupported stage override: {field}")
    extra = (
        stage.keys()
        - _STAGE_DEFAULTS.keys()
        - {
            "enabled",
            "workflow_id",
            "workflow_version",
            "backend_id",
            "video_execution",
            "seed",
            "frame_count",
            "fps",
            "prompt",
            "negative_prompt",
            "source_preparation",
        }
    )
    if extra:
        raise ValueError(f"Unsupported stage fields: {sorted(extra)}")
    if (
        request.backend_options
        or request.workflow_inputs
        or request.motion_profile
        or request.start_anchor_path
        or request.end_anchor_path
        or request.mid_anchor_paths
    ):
        raise ValueError("Unsupported options or anchors")
    for field in ("prompt", "negative_prompt"):
        value = getattr(request, field)
        if not isinstance(value, str) or not value or value != stage.get(field):
            raise ValueError(f"Missing or conflicting {field}")
    prep = stage.get("source_preparation")
    if (
        not isinstance(prep, dict)
        or not request.input_image_path
        or (prep.get("prepared_image_path") != str(request.input_image_path))
    ):
        raise ValueError("Missing or conflicting prepared image")
    original = prep.get("original_source_path")
    extra_prep = prep.keys() - {
        "original_source_path",
        "prepared_image_path",
        "source_dimensions",
        "target_dimensions",
        "prepared_dimensions",
        "orientation",
        "orientation_rule",
        "policy",
    }
    if extra_prep:
        raise ValueError(f"Unsupported preparation fields: {sorted(extra_prep)}")
    if not isinstance(original, str) or not original:
        raise ValueError("Missing original source")
    source = _size(prep.get("source_dimensions"))
    size = _size(prep.get("target_dimensions"))
    policy = spec.backend_defaults["source_preparation"]
    orientation, target, rule = resolve_declared_target(policy, *source)
    if (
        size != _size(target)
        or size != _size(prep.get("prepared_dimensions"))
        or prep.get("orientation") != orientation
        or prep.get("orientation_rule") != rule
        or prep.get("policy") != policy["resize_policy"]
    ):
        raise ValueError("Incompatible source preparation")
    for field in ("seed", "frame_count", "fps"):
        if type(stage.get(field)) is not int:
            raise ValueError(f"Frozen integer {field} required")
    if not request.job_id or not request.output_dir:
        raise ValueError("Job identity and output directory required")
    requirements = VideoRequirements(
        request.task,
        tuple(request.requested_controls),
        original,
        str(request.input_image_path),
        source,
        size,
        prep["policy"],
        request.prompt,
        request.negative_prompt,
        stage["seed"],
        output=VideoOutputRequirements(
            request.output_dir, "frames", "png", stage["fps"], stage["frame_count"]
        ),
        **_fixed_settings(spec),
    )
    _check(requirements, spec)
    return requirements


def _check(required: VideoRequirements, spec: WorkflowSpec) -> None:
    if type(required.seed) is not int or not 0 <= required.seed < 2**31:
        raise ValueError("Invalid frozen seed")
    if not required.prompt or not required.negative_prompt or not required.prepared:
        raise ValueError("Missing prompt or prepared image")
    if required.task != "image_to_video" or required.controls != spec.accepted_controls:
        raise ValueError("Unsupported task or controls")
    defaults = spec.backend_defaults
    policy = defaults["source_preparation"]
    _, target, _ = resolve_declared_target(policy, *required.source_size)
    if required.size != _size(target) or required.preparation != policy["resize_policy"]:
        raise ValueError("Unsupported dimensions or preparation")
    for field, value in _fixed_settings(spec).items():
        if getattr(required, field) != value:
            raise ValueError(f"Incompatible {field}")
    output = required.output
    if type(output.frame_count) is not int or type(output.fps) is not int:
        raise ValueError("Frozen frame_count and fps required")
    parse_frame_count(spec, output.frame_count)
    if (
        defaults["output_policy"] != {"mode": output.mode, "fps": output.fps}
        or output.format != "png"
        or defaults["frame_count_policy"]["fps"] != output.fps
    ):
        raise ValueError("Unsupported output contract or fps")


def require_compatible_graph(required: VideoRequirements, implementation: GraphKey) -> None:
    """Pure graph check. Raise with the unsupported requirement, without fallback."""
    _check(required, _reviewed_spec(implementation))


def compile_video_graph(
    request: VideoExecutionRequest, implementation: GraphKey
) -> CompiledWorkflowRequest:
    """Offline translation only. Preserve source identity separately from the compiled graph."""
    required = video_requirements(request)
    spec = _reviewed_spec(implementation)
    _check(required, spec)
    comparison = request
    if implementation != (request.workflow_id, request.workflow_version):
        # An offline comparison is not dispatch authority. Keep the original
        # admission contract intact; production compilation still enforces its
        # exact allowed implementation. No alternate is queued by this helper.
        stage = deepcopy(request.stage_config)
        stage["video_execution"].pop("admission_contract", None)
        comparison = replace(request, stage_config=stage)
    compiled = WorkflowCompiler().compile(spec, comparison)
    # A reviewed template still needs the correct bindings. In particular a
    # swapped prompt or source must never pass on graph identity alone.
    if compiled.compiled_inputs != {
        "source_image": required.prepared,
        "target_width": required.size[0],
        "target_height": required.size[1],
        "frame_count": required.output.frame_count,
        "prompt": required.prompt,
        "negative_prompt": required.negative_prompt,
        "seed": required.seed,
    } or compiled.compiled_outputs != {"output_dir": str(required.output.directory)}:
        raise ValueError("Graph bindings changed the requested inputs or outputs")
    compiled.compiler_metadata.update(
        requested_workflow_id=request.workflow_id,
        requested_workflow_version=request.workflow_version,
        implementation_graph_sha256=_REVIEWED[implementation],
        implementation_revision=spec.pinned_revision,
    )
    return compiled
