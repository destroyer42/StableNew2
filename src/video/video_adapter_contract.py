"""Typed projection of one single-image Wan 2.2 5B video request, plus a field-level validator.

VIDEO-ADAPT-100. Pure and offline: nothing here reads a file, opens a client, selects a target or
changes how a job is stored or replayed. The projection is read from an already resolved
``VideoExecutionRequest`` (never from graph JSON) by building on ``video_graph_compatibility``,
which owns the reviewed-template check and the request/spec comparison. A projection that
validates says nothing about a machine's qualification, installed assets or permission to run.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from src.utils import shared_ranges as ranges
from src.video.video_backend_types import VideoExecutionRequest
from src.video.video_graph_compatibility import (
    GraphKey,
    _fixed_settings,
    _reviewed_spec,
    video_requirements,
)
from src.video.workflow_contracts import CompiledWorkflowRequest
from src.video.workflow_frame_count import parse_frame_count
from src.video.workflow_source_preparation import resolve_declared_target

_SHA256 = re.compile(r"[0-9a-f]{64}")
MAX_ADMITTED_SEED = (
    ranges.MAX_VIDEO_SEED
)  # existing 31-bit admission; a wider seed is a separate decision

# StableNew's own finishing of the PNG frames the graph returns (VIDEO_PIPELINE, matched test step 4).
FINISHING_CONTAINER = "mp4"
FINISHING_CRF = 16
FINISHING_COLOR_MATRIX = "bt709"

# Which projected fields the operator picks and which the graph or catalog fixes.
OPERATOR_CHOICES = frozenset({"prepared", "prompt", "negative_prompt", "seed", "frame_count"})
CONSTRAINTS = frozenset(
    {"task", "controls", "models", "sampling", "fps", "output_mode", "output_format", "finishing"}
)

# Node roles of the reviewed 5B template (same numbering as the registered graph).
_MODEL_NODES = (
    ("diffusion_model", "1", "unet_name"),
    ("text_encoder", "2", "clip_name"),
    ("vae", "3", "vae_name"),
)


@dataclass(frozen=True, slots=True)
class PreparedInput:
    """Identity of the image that actually runs. ``path`` is relative to the job, never a share."""

    path: str
    sha256: str
    original_path: str
    source_size: tuple[int, int]
    size: tuple[int, int]
    crop_policy: str


@dataclass(frozen=True, slots=True)
class ModelAsset:
    role: str
    file: str
    sha256: str


@dataclass(frozen=True, slots=True)
class Sampling:
    sampler: str
    scheduler: str
    steps: int
    cfg: float
    denoise: float
    shift: float


@dataclass(frozen=True, slots=True)
class Finishing:
    container: str
    crf: int
    color_matrix: str


@dataclass(frozen=True, slots=True)
class VideoRequestProjection:
    task: str
    controls: tuple[str, ...]
    prepared: PreparedInput
    prompt: str
    negative_prompt: str
    seed: int
    models: tuple[ModelAsset, ...]
    sampling: Sampling
    frame_count: int
    fps: Fraction
    output_mode: str
    output_format: str
    finishing: Finishing

    def operator_choices(self) -> dict[str, Any]:
        return {name: getattr(self, name) for name in sorted(OPERATOR_CHOICES)}

    def constraints(self) -> dict[str, Any]:
        return {name: getattr(self, name) for name in sorted(CONSTRAINTS)}


@dataclass(frozen=True, slots=True)
class Incompatibility:
    field: str
    required: object
    actual: object
    reason: str


def reviewed_models(implementation: GraphKey) -> tuple[ModelAsset, ...]:
    """Resolve the ordered loader roles, filenames and hashes from the reviewed catalog."""
    spec = _reviewed_spec(implementation)
    graph = spec.backend_defaults["prompt_template"]
    files = spec.backend_defaults["provenance"]["files"]
    return tuple(
        ModelAsset(role, graph[node]["inputs"][key], files[graph[node]["inputs"][key]])
        for role, node, key in _MODEL_NODES
    )


def project_single_image_5b(
    request: VideoExecutionRequest, *, prepared_sha256: str
) -> VideoRequestProjection:
    """Project one resolved, prepared job. Raises ValueError for a malformed request or digest.

    ``prepared_sha256`` is the digest the job froze for its prepared image; it is passed in so
    this function never opens the file."""

    if not isinstance(prepared_sha256, str) or not _SHA256.fullmatch(prepared_sha256):
        raise ValueError("prepared_sha256 must be 64 lowercase hex characters")
    required = video_requirements(request)
    models = reviewed_models((request.workflow_id or "", request.workflow_version or ""))
    return VideoRequestProjection(
        task=required.task,
        controls=required.controls,
        prepared=PreparedInput(
            required.prepared,
            prepared_sha256,
            required.original,
            required.source_size,
            required.size,
            required.preparation,
        ),
        prompt=required.prompt,
        negative_prompt=required.negative_prompt,
        seed=required.seed,
        models=models,
        sampling=Sampling(
            required.sampler,
            required.scheduler,
            required.steps,
            float(required.cfg),
            float(required.denoise),
            float(required.shift),
        ),
        frame_count=required.output.frame_count,
        fps=Fraction(required.output.fps, 1),
        output_mode=required.output.mode,
        output_format=required.output.format,
        finishing=Finishing(FINISHING_CONTAINER, FINISHING_CRF, FINISHING_COLOR_MATRIX),
    )


def validate_projection(
    projection: VideoRequestProjection,
    implementation: GraphKey,
    *,
    compiled: CompiledWorkflowRequest | None = None,
    observed_prepared_sha256: str | None = None,
) -> tuple[Incompatibility, ...]:
    """Every field-level mismatch between ``projection`` and the registered ``implementation``.

    Empty means compatible. Never raises for a bad projection, never reads files or the network,
    never mutates its arguments. ``compiled`` (from the existing compiler) additionally proves the
    rendered graph carries the projected values, so a swapped prompt or source cannot pass on
    graph identity alone. ``observed_prepared_sha256`` is the digest of the bytes about to be used."""

    spec = _reviewed_spec(implementation)
    defaults = spec.backend_defaults
    fixed = _fixed_settings(spec)
    found: list[Incompatibility] = []

    def need(field: str, required: object, actual: object, reason: str) -> None:
        if required != actual:
            found.append(Incompatibility(field, required, actual, reason))

    need("task", "image_to_video", projection.task, "unsupported task")
    need(
        "controls",
        tuple(spec.accepted_controls),
        tuple(projection.controls),
        "controls dropped or added",
    )
    seed = projection.seed
    if type(seed) is not int or not 0 <= seed <= MAX_ADMITTED_SEED:
        found.append(
            Incompatibility(
                "seed", f"0..{MAX_ADMITTED_SEED}", seed, "seed outside 31-bit admission"
            )
        )
    for name in ("prompt", "negative_prompt"):
        value = getattr(projection, name)
        if not isinstance(value, str) or not value.strip():
            found.append(Incompatibility(name, "non-empty text", value, "missing prompt"))

    prepared = projection.prepared
    if not isinstance(prepared.sha256, str) or not _SHA256.fullmatch(prepared.sha256):
        found.append(
            Incompatibility("prepared.sha256", "64 hex", prepared.sha256, "invalid digest")
        )
    if observed_prepared_sha256 is not None:
        need(
            "prepared.sha256",
            prepared.sha256,
            observed_prepared_sha256,
            "prepared image bytes changed",
        )
    policy = defaults["source_preparation"]
    need(
        "prepared.crop_policy",
        policy["resize_policy"],
        prepared.crop_policy,
        "unsupported crop policy",
    )
    try:
        _, target, _ = resolve_declared_target(policy, *prepared.source_size)
        need(
            "prepared.size",
            (target["width"], target["height"]),
            tuple(prepared.size),
            "dimensions not allowed for source",
        )
    except (ValueError, TypeError):
        found.append(
            Incompatibility(
                "prepared.size", "valid source size", prepared.source_size, "invalid source size"
            )
        )

    expected_models = {m.role: m for m in _expected_models(spec)}
    actual_models = {m.role: m for m in projection.models}
    for role, expected in expected_models.items():
        got = actual_models.get(role)
        if got is None:
            found.append(
                Incompatibility(f"models.{role}", expected.file, None, "required model missing")
            )
        elif got != expected:
            found.append(
                Incompatibility(f"models.{role}", expected, got, "model file or digest differs")
            )
    for role in sorted(set(actual_models) - set(expected_models)):
        found.append(
            Incompatibility(f"models.{role}", None, actual_models[role], "unexpected model")
        )

    sampling = projection.sampling
    for name in ("sampler", "scheduler", "steps", "cfg", "denoise", "shift"):
        need(f"sampling.{name}", fixed[name], getattr(sampling, name), "sampling setting differs")

    try:
        parse_frame_count(spec, projection.frame_count)
    except (ValueError, TypeError):
        found.append(
            Incompatibility(
                "frame_count",
                defaults["frame_count_policy"],
                projection.frame_count,
                "frame count not allowed",
            )
        )
    need("fps", Fraction(defaults["output_policy"]["fps"], 1), projection.fps, "fps differs")
    need(
        "output_mode",
        defaults["output_policy"]["mode"],
        projection.output_mode,
        "graph must return frames",
    )
    need("output_format", "png", projection.output_format, "lossless PNG frames required")
    need(
        "finishing",
        Finishing(FINISHING_CONTAINER, FINISHING_CRF, FINISHING_COLOR_MATRIX),
        projection.finishing,
        "finishing policy differs",
    )

    if compiled is not None:
        found.extend(_check_compiled(projection, compiled))
    return tuple(found)


def _expected_models(spec: Any) -> tuple[ModelAsset, ...]:
    graph = spec.backend_defaults["prompt_template"]
    files = spec.backend_defaults["provenance"]["files"]
    return tuple(
        ModelAsset(role, graph[node]["inputs"][key], files[graph[node]["inputs"][key]])
        for role, node, key in _MODEL_NODES
    )


def _check_compiled(
    projection: VideoRequestProjection, compiled: CompiledWorkflowRequest
) -> list[Incompatibility]:
    graph = compiled.backend_payload.get("prompt")
    if not isinstance(graph, dict):
        return [Incompatibility("compiled.prompt", "graph", None, "no rendered graph")]
    out: list[Incompatibility] = []

    def node_input(node: str, key: str) -> object:
        entry = graph.get(node)
        inputs = entry.get("inputs") if isinstance(entry, dict) else None
        return inputs.get(key) if isinstance(inputs, dict) else None

    width, height = projection.prepared.size
    checks = (
        ("compiled.prompt", projection.prompt, node_input("5", "text")),
        ("compiled.negative_prompt", projection.negative_prompt, node_input("6", "text")),
        ("compiled.prepared.path", projection.prepared.path, node_input("7", "image")),
        ("compiled.width", width, node_input("8", "width")),
        ("compiled.height", height, node_input("8", "height")),
        ("compiled.frame_count", projection.frame_count, node_input("8", "length")),
        ("compiled.seed", projection.seed, node_input("9", "seed")),
        ("compiled.sampler", projection.sampling.sampler, node_input("9", "sampler_name")),
        ("compiled.scheduler", projection.sampling.scheduler, node_input("9", "scheduler")),
        ("compiled.steps", projection.sampling.steps, node_input("9", "steps")),
        ("compiled.cfg", projection.sampling.cfg, node_input("9", "cfg")),
        ("compiled.denoise", projection.sampling.denoise, node_input("9", "denoise")),
        ("compiled.shift", projection.sampling.shift, node_input("4", "shift")),
    )
    for field, required, actual in checks:
        if required != actual:
            out.append(
                Incompatibility(field, required, actual, "rendered graph differs from request")
            )
    by_role = {m.role: m for m in projection.models}
    for role, node, key in _MODEL_NODES:
        model = by_role.get(role)
        if model is not None and node_input(node, key) != model.file:
            out.append(
                Incompatibility(
                    f"compiled.models.{role}",
                    model.file,
                    node_input(node, key),
                    "rendered model differs",
                )
            )
    save = graph.get("11")
    if not isinstance(save, dict) or save.get("class_type") != "SaveImage":
        out.append(
            Incompatibility(
                "compiled.output", "SaveImage frames", save, "graph must save frames, not video"
            )
        )
    return out
