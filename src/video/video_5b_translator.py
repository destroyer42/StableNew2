"""Local frames-out 5B translation for jobs with the v1 admission contract.

Registered templates only. Compare typed, named-port topology independently of node
IDs, then verify every rendered binding. This introduces no workflow identity,
endpoint, model selection, lifecycle or output encoder.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from copy import deepcopy
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from src.video.workflow_compiler import WorkflowCompiler
    from src.video.workflow_registry import WorkflowRegistry

from src.video.video_backend_types import VideoExecutionRequest
from src.video.workflow_contracts import CompiledWorkflowRequest, WorkflowSpec
from src.video.workflow_graph_experiments import (
    graph_input_hashes,
    is_graph_experiment,
    validate_graph_output,
    validate_graph_queue_prompt,
    validate_graph_translation,
)


def uses_5b_contract(request: VideoExecutionRequest) -> bool:
    return "admission_contract" in (request.stage_config.get("video_execution") or {})


def _topology(graph: Any) -> Any:
    """Rooted named ports encode roles/types; strict equality includes every literal.

    A link's output index and destination input name are part of its type. Reject
    dangling/cyclic links and disconnected nodes, including undeclared dependencies.
    No graph from a request or editor import is accepted by this translator.
    """
    if not isinstance(graph, dict) or len(graph) != 11:
        raise ValueError("5B graph requires exactly 11 reviewed nodes")
    if any(not isinstance(node, dict) for node in graph.values()):
        raise ValueError("5B graph contains a malformed node")
    roots = [key for key, node in graph.items() if node.get("class_type") == "SaveImage"]
    if len(roots) != 1:
        raise ValueError("5B output requires one SaveImage frames port")
    visited: set[str] = set()

    def node_at(key: str, ancestors: frozenset[str]) -> Any:
        if key in ancestors or key not in graph:
            raise ValueError("5B graph has a cyclic or missing dependency")
        node = graph[key]
        if set(node) != {"class_type", "inputs"} or not isinstance(node["inputs"], dict):
            raise ValueError("5B graph has unknown node fields or missing ports")
        visited.add(key)
        ports: dict[str, Any] = {}
        for name, value in node["inputs"].items():
            if isinstance(value, list):
                if len(value) != 2 or not isinstance(value[0], str) or type(value[1]) is not int:
                    raise ValueError("5B graph has an invalid typed link")
                ports[name] = ("link", value[1], node_at(value[0], ancestors | {key}))
            else:
                # Preserve scalar type too: booleans must never stand in for integers.
                ports[name] = (type(value).__name__, value)
        return node["class_type"], ports

    topology = node_at(roots[0], frozenset())
    if visited != set(graph):
        raise ValueError("5B graph has disconnected dependencies")
    return topology


def _reference(spec: WorkflowSpec) -> WorkflowSpec:
    from src.video.video_graph_compatibility import _reviewed_spec

    reference = _reviewed_spec(spec.registry_key)
    if (
        spec.backend_id != reference.backend_id
        or spec.pinned_revision != reference.pinned_revision
        or spec.input_bindings != reference.input_bindings
        or spec.output_bindings != reference.output_bindings
        or spec.dependency_specs != reference.dependency_specs
        or spec.capability_tags != reference.capability_tags
    ):
        raise ValueError("5B registered bindings, types or dependencies changed")
    # Runtime lifecycle remains the backend's responsibility; compare only the
    # execution semantics reviewed at admission, with an ID-independent graph.
    for name in ("provenance", "source_preparation", "output_policy", "frame_count_policy"):
        if spec.backend_defaults.get(name) != reference.backend_defaults.get(name):
            raise ValueError(f"5B registered {name} changed")
    if _topology(spec.backend_defaults.get("prompt_template")) != _topology(
        reference.backend_defaults["prompt_template"]
    ):
        raise ValueError("5B named ports, model roles or graph literals changed")
    return reference


def validate_5b_translation(
    spec: WorkflowSpec,
    request: VideoExecutionRequest,
    compiled: CompiledWorkflowRequest,
) -> None:
    """Validate the actual compiler result before runtime preparation or POST."""
    validate_graph_translation(spec, request, compiled)  # VIDEO-ADAPT-130
    if not uses_5b_contract(request):
        return
    from src.video.video_admission_contract import require_video_request_contract
    from src.video.workflow_compiler import _render_template_value

    require_video_request_contract(request)
    if spec.registry_key != (request.workflow_id, request.workflow_version):
        raise ValueError("5B translator cannot substitute a workflow identity")
    reference = _reference(spec)
    stage = request.stage_config
    size = stage["source_preparation"]["target_dimensions"]
    inputs = {
        "source_image": str(request.input_image_path),
        "target_width": size["width"],
        "target_height": size["height"],
        "frame_count": stage["frame_count"],
        "prompt": request.prompt,
        "negative_prompt": request.negative_prompt,
        "seed": stage["seed"],
    }
    outputs = {"output_dir": str(request.output_dir)}
    if compiled.compiled_inputs != inputs or compiled.compiled_outputs != outputs:
        raise ValueError("5B compiler changed the requested bindings")
    if (
        (compiled.workflow_id, compiled.workflow_version) != spec.registry_key
        or compiled.backend_id != spec.backend_id
        or compiled.dependency_snapshot
        != {item.dependency_id: item.to_dict() for item in reference.dependency_specs}
    ):
        raise ValueError("5B compiler changed implementation or dependency identity")
    expected = _render_template_value(
        reference.backend_defaults["prompt_template"],
        {"input": inputs, "output": outputs, "request": {"job_id": request.job_id}},
    )
    payload = compiled.backend_payload
    if payload.get("output_policy") != {"mode": "frames", "fps": 24}:
        raise ValueError("5B compiler changed the frames output contract")
    if _topology(payload.get("prompt")) != _topology(expected):
        raise ValueError("5B rendered graph changed named ports or requested values")
    compiled.compiler_metadata["video_translator"] = "stablenew.local-5b.v1"


def validate_5b_dispatch(
    spec: WorkflowSpec, request: VideoExecutionRequest, compiled: CompiledWorkflowRequest
) -> dict[str, str | None]:
    """Recheck bytes and payload immediately before normal upload; return frozen hashes."""
    validate_5b_translation(spec, request, compiled)
    if not uses_5b_contract(request):
        return dict(graph_input_hashes(request))
    source = request.stage_config["video_execution"]["admission_contract"]["source"]
    return {source["prepared_path"]: source["prepared_sha256"]}


def validate_5b_frames(request: VideoExecutionRequest, outputs: Mapping[str, Any]) -> None:
    """A direct movie cannot satisfy this translator's independent PNG frames contract."""
    validate_graph_output(request, outputs)
    if uses_5b_contract(request) and (
        outputs.get("video_paths")
        or outputs.get("gif_paths")
        or not outputs.get("frame_paths")
        or any(not str(path).lower().endswith(".png") for path in outputs["frame_paths"])
    ):
        raise ValueError(
            "5B output requires independent PNG frames, received another artifact kind"
        )


def validate_registered_request(
    registry: WorkflowRegistry,
    compiler: Callable[[], WorkflowCompiler],
    request: VideoExecutionRequest,
) -> None:
    """One preflight for registry governance, requested controls and 5B translation."""
    stage_config = dict(request.stage_config or {})
    workflow_id = str(request.workflow_id or stage_config.get("workflow_id") or "").strip()
    if not workflow_id:
        raise ValueError("video workflow requests require an explicit workflow_id")
    version = str(request.workflow_version or stage_config.get("workflow_version") or "")
    spec = registry.get(
        workflow_id,
        version.strip() or None,
        allow_experimental=bool(request.experimental_opt_in),
    )
    missing = sorted(set(request.requested_controls) - set(spec.accepted_controls))
    if missing:
        raise ValueError(
            f"workflow '{spec.workflow_id}' v{spec.workflow_version} does not declare "
            f"requested controls {missing}"
        )

    if uses_5b_contract(request) or is_graph_experiment(request):
        compiler().compile(spec, request)


def validate_5b_queue_prompt(
    request: VideoExecutionRequest, compiled: CompiledWorkflowRequest, prompt: Mapping[str, Any]
) -> None:
    """Normal upload may replace only LoadImage.image; schema coercion cannot alter semantics."""
    validate_graph_queue_prompt(request, compiled, prompt)
    if not uses_5b_contract(request):
        return
    expected = deepcopy(compiled.backend_payload["prompt"])
    for key, node in expected.items():
        if node["class_type"] == "LoadImage":
            image = prompt.get(key, {}).get("inputs", {}).get("image")
            if not isinstance(image, str) or not image:
                raise ValueError("5B upload did not return an image binding")
            node["inputs"]["image"] = image
    if _topology(dict(prompt)) != _topology(expected):
        raise ValueError("5B queue graph changed after input normalization")
