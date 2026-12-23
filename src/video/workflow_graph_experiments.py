"""VIDEO-ADAPT-130: reviewed video graphs registered and compared as explicit experiments.

A graph becomes a runnable revision only here, from a review committed with the code: the API-format
export, its hash, the exact node and port allowlist, the approved model files and the binding of every
declared input. ComfyUI editor JSON is inspection data; nothing imported at run time is ever run.

Each job of such a revision freezes a pin (implementation, export, baseline and picture hashes). Queue,
compile, upload and output handling check that pin. The revision stays experimental whatever its runs do.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from src.pipeline.njr_core_v26 import thaw_json
from src.pipeline.policy_warnings import ACCEPTED_WARNINGS_KEY
from src.video.workflow_contracts import (
    WORKFLOW_GOVERNANCE_EXPERIMENTAL,
    CompiledWorkflowRequest,
    WorkflowDependencySpec,
    WorkflowSpec,
)

if TYPE_CHECKING:
    from src.video.video_backend_types import VideoExecutionRequest

GRAPH_VARIABLE: Final = "workflow_graph"
GRAPH_VARIABLE_LABEL: Final = "Workflow graph"
PIN_KEY: Final = "graph_experiment"
PIN_SCHEMA: Final = "stablenew.graph-experiment.v1"
_EXPORT_DIR: Final = Path(__file__).with_name("graph_experiments")
_SOURCE_FIELDS: Final = ("original_path", "original_sha256", "prepared_path", "prepared_sha256")
_TEMPLATE_REF: Final = re.compile(r"\{\{\s*([a-zA-Z0-9_.-]+)\s*\}\}")
_MASK: Final = "<graph under test>"


class GraphExperimentRefused(ValueError):
    """The graph is outside its review; it is not registered and nothing runs."""


@dataclass(frozen=True)
class GraphReview:
    """One reviewed API export: the evidence registration needs, and what the operator is told."""

    workflow_id: str
    base_version: str
    version: str
    export_name: str
    api_sha256: str
    bindings: Mapping[tuple[str, str], str]
    summary: str
    output_meaning: str
    warnings: tuple[str, ...]


DIRECT_VIDEO_5B: Final = GraphReview(
    workflow_id="wan22_ti2v_5b_i2v_v1",
    base_version="1.7.0",
    version="1.9.0",
    export_name="wan22_ti2v_5b_direct_video.api.json",
    api_sha256="fe56f47ad55746012d5f68e01f19bf8f7918d8ecc45b96a32e6a44e7886f252b",
    bindings={
        ("5", "text"): "{{input.prompt}}",
        ("6", "text"): "{{input.negative_prompt}}",
        ("7", "image"): "{{input.source_image}}",
        ("8", "width"): "{{input.target_width}}",
        ("8", "height"): "{{input.target_height}}",
        ("8", "length"): "{{input.frame_count}}",
        ("9", "seed"): "{{input.seed}}",
        ("12", "filename_prefix"): "stablenew/wan22_{{request.job_id}}",
    },
    summary="direct video: ComfyUI writes the MP4",
    output_meaning=(
        "Output: the baseline saves lossless PNG frames and StableNew encodes the clip (CRF 16, BT.709); "
        "this version's MP4 is encoded by ComfyUI and no PNG frames are kept."
    ),
    warnings=(
        "This version is experimental: queueing it records your opt-in on that job only.",
        "This exact graph has not been run on ComfyUI 0.48.2.",
        "Colour and compression can differ from the baseline even where the picture is the same.",
    ),
)
GRAPH_REVIEWS: Final[tuple[GraphReview, ...]] = (DIRECT_VIDEO_5B,)
_BY_KEY: Final = {(review.workflow_id, review.version): review for review in GRAPH_REVIEWS}

# The node and port allowlist. A port is a link type (upper case) or a kind of literal value.
_NODES: Final[dict[str, tuple[dict[str, str], tuple[str, ...]]]] = {
    "UNETLoader": ({"unet_name": "file", "weight_dtype": "text"}, ("MODEL",)),
    "CLIPLoader": ({"clip_name": "file", "type": "text"}, ("CLIP",)),
    "VAELoader": ({"vae_name": "file"}, ("VAE",)),
    "ModelSamplingSD3": ({"model": "MODEL", "shift": "number"}, ("MODEL",)),
    "CLIPTextEncode": ({"text": "text", "clip": "CLIP"}, ("CONDITIONING",)),
    "LoadImage": ({"image": "path"}, ("IMAGE", "MASK")),
    "Wan22ImageToVideoLatent": (
        {
            "vae": "VAE",
            "width": "whole",
            "height": "whole",
            "length": "whole",
            "batch_size": "whole",
            "start_image": "IMAGE",
        },
        ("LATENT",),
    ),
    "KSampler": (
        {
            "model": "MODEL",
            "seed": "whole",
            "steps": "whole",
            "cfg": "number",
            "sampler_name": "text",
            "scheduler": "text",
            "positive": "CONDITIONING",
            "negative": "CONDITIONING",
            "latent_image": "LATENT",
            "denoise": "number",
        },
        ("LATENT",),
    ),
    "VAEDecode": ({"samples": "LATENT", "vae": "VAE"}, ("IMAGE",)),
    "CreateVideo": ({"images": "IMAGE", "fps": "number"}, ("VIDEO",)),
    "SaveVideo": (
        {"video": "VIDEO", "filename_prefix": "path", "format": "text", "codec": "text"},
        (),
    ),
}
_OUTPUT_NODE: Final = "SaveVideo"


def canonical_sha256(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _file_sha256(path: str) -> str:
    with Path(path).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


# -------------------------------------------------------------------- registration


def load_api_export(review: GraphReview) -> dict[str, Any]:
    """The committed API-format export of ``review`` (example values at the bound ports)."""

    export: dict[str, Any] = json.loads(
        (_EXPORT_DIR / review.export_name).read_text(encoding="utf-8")
    )
    return export


def _is_editor_json(graph: Any) -> bool:
    return isinstance(graph, Mapping) and isinstance(graph.get("nodes"), list)


def inspect_editor_json(graph: Mapping[str, Any]) -> dict[str, Any]:
    """What a ComfyUI editor file contains. It is never converted, registered or run."""

    if not _is_editor_json(graph):
        raise GraphExperimentRefused("This is not ComfyUI editor JSON.")
    types = {str(node.get("type")) for node in graph["nodes"] if isinstance(node, Mapping)}
    return {
        "runnable": False,
        "node_types": sorted(types),
        "links": len(graph.get("links") or ()),
    }


def _check_path(where: str, value: str) -> None:
    """Only a plain relative name: no drive, URL, root, parent folder or Windows separator."""

    if (
        not value
        or value.startswith("/")
        or any(mark in value for mark in ("\\", ":", "\0"))
        or any(part in ("", ".", "..") for part in value.split("/"))
    ):
        raise GraphExperimentRefused(f"{where} has a disallowed path: {value!r}")


def _check_literal(where: str, kind: str, value: Any, approved_file: str | None) -> None:
    if kind.isupper():
        raise GraphExperimentRefused(f"{where} needs a link, not a value")
    if kind in ("whole", "number"):
        allowed = (int,) if kind == "whole" else (int, float)
        if type(value) not in allowed:  # a boolean is never a number
            raise GraphExperimentRefused(f"{where} needs a number, not {value!r}")
        return
    if not isinstance(value, str):
        raise GraphExperimentRefused(f"{where} needs text, not {value!r}")
    if kind in ("file", "path"):
        _check_path(where, value)
    if kind == "file" and value != approved_file:
        raise GraphExperimentRefused(f"{where} is not a reviewed file: {value!r}")


def _check_link(graph: Mapping[str, Any], where: str, kind: str, link: list[Any]) -> str:
    if len(link) != 2 or not isinstance(link[0], str) or type(link[1]) is not int:
        raise GraphExperimentRefused(f"{where} has a malformed link: {link!r}")
    source: str = link[0]
    index: int = link[1]
    if source not in graph:
        raise GraphExperimentRefused(f"{where} links to the missing node {source!r}")
    outputs = _NODES[graph[source]["class_type"]][1]
    if not 0 <= index < len(outputs):
        raise GraphExperimentRefused(f"{where}: node {source} has no output {index}")
    if outputs[index] != kind:
        raise GraphExperimentRefused(f"{where} needs {kind}, node {source} gives {outputs[index]}")
    return source


def _check_graph(graph: Any, approved_files: Mapping[str, str]) -> None:
    if not isinstance(graph, dict) or not graph:
        raise GraphExperimentRefused("The export is not an API-format graph.")
    for key, node in graph.items():
        if not isinstance(node, dict) or not {"class_type", "inputs"} <= set(node):
            raise GraphExperimentRefused(f"Node {key} is not an API-format node.")
        if set(node) - {"class_type", "inputs", "_meta"}:
            raise GraphExperimentRefused(f"Node {key} has unknown fields.")
        if node["class_type"] not in _NODES:
            raise GraphExperimentRefused(f"Node {key}: {node['class_type']!r} is not allowed.")
        if not isinstance(node["inputs"], dict) or set(node["inputs"]) != set(
            _NODES[node["class_type"]][0]
        ):
            raise GraphExperimentRefused(f"Node {key} does not have exactly the reviewed ports.")
    parents: dict[str, list[str]] = {}
    for key, node in graph.items():
        name = node["class_type"]
        parents[key] = []
        for port, kind in _NODES[name][0].items():
            value, where = node["inputs"][port], f"Node {key} {name}.{port}"
            if isinstance(value, list) and kind.isupper():
                parents[key].append(_check_link(graph, where, kind, value))
            else:
                _check_literal(where, kind, value, approved_files.get(f"{name}.{port}"))
    outputs = [key for key, node in graph.items() if node["class_type"] == _OUTPUT_NODE]
    if len(outputs) != 1:
        raise GraphExperimentRefused(f"The graph needs exactly one {_OUTPUT_NODE}.")
    reached: set[str] = set()

    def walk(key: str, path: tuple[str, ...]) -> None:
        if key in path:
            raise GraphExperimentRefused(f"The graph is cyclic at node {key}.")
        if key not in reached:
            for parent in parents[key]:
                walk(parent, (*path, key))
            reached.add(key)

    walk(outputs[0], ())
    if reached != set(graph):
        # A loop outside the output's branch is refused here too: it is not connected to the output.
        raise GraphExperimentRefused(
            f"The graph has disconnected nodes: {sorted(set(graph) - reached)}"
        )


def _bind(graph: Mapping[str, Any], review: GraphReview, inputs: Sequence[str]) -> dict[str, Any]:
    """The export with each bound literal replaced by its declared input."""

    template = {
        key: {"class_type": node["class_type"], "inputs": deepcopy(node["inputs"])}
        for key, node in graph.items()
    }
    allowed = {f"input.{name}" for name in inputs} | {"request.job_id"}
    used: set[str] = set()
    for (key, port), text in review.bindings.items():
        ports = (template.get(key) or {}).get("inputs") or {}
        if port not in ports or isinstance(ports[port], list):
            raise GraphExperimentRefused(
                f"Binding {key}.{port} names a missing port; only a plain value can be bound."
            )
        names = set(_TEMPLATE_REF.findall(text))
        if not names or names - allowed:
            raise GraphExperimentRefused(f"Binding {key}.{port} uses an undeclared input: {text!r}")
        used |= names
        ports[port] = text
    unbound = sorted(allowed - used)
    if unbound:
        raise GraphExperimentRefused(f"The graph leaves these inputs unbound: {unbound}")
    return template


def build_graph_experiment_spec(
    base: WorkflowSpec, review: GraphReview, export: Any
) -> WorkflowSpec:
    """The experimental revision for a matching review; ``GraphExperimentRefused`` for anything else."""

    if _is_editor_json(export):
        raise GraphExperimentRefused(
            "ComfyUI editor JSON is inspection data only; registration needs the API export."
        )
    if base.registry_key != (review.workflow_id, review.base_version) or base.is_experimental:
        raise GraphExperimentRefused(
            f"The reviewed baseline is {review.workflow_id} {review.base_version}, approved; "
            f"got {base.workflow_id} {base.workflow_version}."
        )
    if canonical_sha256(export) != review.api_sha256:
        raise GraphExperimentRefused("The API export does not match its reviewed hash.")
    _check_graph(
        export,
        {
            item.version_hint: item.locator
            for item in base.dependency_specs
            if item.dependency_kind == "model_file"
        },
    )
    template = _bind(export, review, [item.binding_name for item in base.input_bindings])
    defaults = deepcopy(dict(base.backend_defaults))
    defaults.pop("output_policy", None)  # no PNG frames: ComfyUI's own MP4 is the output
    defaults["picker_default"] = False
    defaults["prompt_template"] = template
    defaults["operator_projection"]["fixed_settings"]["output"] = (
        "MP4 encoded by ComfyUI (24 fps, its own settings); no PNG frames are kept"
    )
    defaults["provenance"]["qualification"] = (
        f"NOT QUALIFIED: VIDEO-ADAPT-130 graph experiment beside {review.base_version}; "
        "offline tests only, it has not been run"
    )
    nodes = dict.fromkeys(node["class_type"] for node in template.values())
    return replace(
        base,
        workflow_version=review.version,
        description=f"{base.description} Graph experiment, {review.summary}.",
        dependency_specs=(
            *(item for item in base.dependency_specs if item.dependency_kind != "stock_node"),
            *(
                WorkflowDependencySpec(
                    dependency_id=f"node_{node.lower()}",
                    dependency_kind="stock_node",
                    locator=node,
                    description=f"Stock ComfyUI node {node}",
                )
                for node in nodes
            ),
        ),
        governance_state=WORKFLOW_GOVERNANCE_EXPERIMENTAL,
        pinned_revision=f"catalog:{review.workflow_id}@{review.version}",
        governance_notes=(
            f"EXPERIMENTAL, per-job opt-in only (VIDEO-ADAPT-130): {review.base_version} with "
            f"{review.summary}. NOT QUALIFIED: it has not been run."
        ),
        backend_defaults=defaults,
    )


def build_graph_experiment_specs(published: Sequence[WorkflowSpec]) -> tuple[WorkflowSpec, ...]:
    by_key = {spec.registry_key: spec for spec in published}
    return tuple(
        build_graph_experiment_spec(
            by_key[(review.workflow_id, review.base_version)], review, load_api_export(review)
        )
        for review in GRAPH_REVIEWS
    )


# -------------------------------------------------------------------- what the operator sees


@dataclass(frozen=True)
class GraphExperimentDescription:
    differences: tuple[str, ...]
    warnings: tuple[str, ...]


def _value_words(value: Any) -> str:
    return f"node {value[0]}" if isinstance(value, list) else str(value)


def _graph_changes(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[str]:
    changes = []
    for key in sorted({*before, *after}, key=lambda item: (len(item), item)):
        old, new = before.get(key), after.get(key)
        if old == new:
            continue
        if new is None:
            changes.append(f"Node {key}: {before[key]['class_type']} is removed.")
            continue
        if old is not None and old["class_type"] == new["class_type"]:
            for port in sorted({*old["inputs"], *new["inputs"]}):
                was, now = old["inputs"].get(port), new["inputs"].get(port)
                if was != now:
                    changes.append(
                        f"Node {key}: {new['class_type']} {port} changes from "
                        f"{_value_words(was)} to {_value_words(now)}."
                    )
            continue
        ports = ", ".join(f"{port} {_value_words(value)}" for port, value in new["inputs"].items())
        ports = ports.replace("{{request.job_id}}", "<job>")
        verb = "is added" if old is None else f"replaces {old['class_type']}"
        changes.append(f"Node {key}: {new['class_type']} {verb} ({ports}).")
    return changes


def implementation_sha256(spec: WorkflowSpec) -> str:
    """Everything that decides what runs; display, governance and picker fields are not part of it."""

    defaults = spec.backend_defaults
    return canonical_sha256(
        {
            "backend_id": spec.backend_id,
            "workflow_id": spec.workflow_id,
            "workflow_version": spec.workflow_version,
            "inputs": [item.to_dict() for item in spec.input_bindings],
            "outputs": [item.to_dict() for item in spec.output_bindings],
            "template": defaults["prompt_template"],
            "files": defaults["provenance"]["files"],
            "nodes": sorted(
                item.locator
                for item in spec.dependency_specs
                if item.dependency_kind == "stock_node"
            ),
            "source_preparation": defaults["source_preparation"],
            "output_policy": defaults.get("output_policy"),
        }
    )


@dataclass(frozen=True)
class _Registered:
    review: GraphReview
    base_sha256: str
    implementation_sha256: str
    template_json: str
    description: GraphExperimentDescription


@cache
def _registered(key: tuple[str, str]) -> _Registered:
    """The catalog's own revision and baseline, reduced to immutable values."""

    from src.video.workflow_registry import build_default_workflow_registry

    review = _BY_KEY[key]
    registry = build_default_workflow_registry()
    base = registry.get(review.workflow_id, review.base_version)
    spec = registry.get(*key, allow_experimental=True)
    template = spec.backend_defaults["prompt_template"]
    return _Registered(
        review=review,
        base_sha256=implementation_sha256(base),
        implementation_sha256=implementation_sha256(spec),
        template_json=json.dumps(template),
        description=GraphExperimentDescription(
            differences=(
                review.output_meaning,
                *_graph_changes(base.backend_defaults["prompt_template"], template),
            ),
            warnings=review.warnings,
        ),
    )


def describe_graph_experiment(review: GraphReview) -> GraphExperimentDescription:
    """What a registered revision changes and warns about; readable without any opt-in."""

    return _registered((review.workflow_id, review.version)).description


def graph_review(workflow_id: str, version: str) -> GraphReview | None:
    return _BY_KEY.get((workflow_id, version))


def reviews_for(workflow_id: str, base_version: str) -> tuple[GraphReview, ...]:
    return tuple(
        review
        for review in GRAPH_REVIEWS
        if (review.workflow_id, review.base_version) == (workflow_id, base_version)
    )


def graph_controls(spec: WorkflowSpec) -> list[dict[str, Any]]:
    """The "Vary" choice for a baseline with registered graph experiments, else nothing."""

    versions = [review.version for review in reviews_for(spec.workflow_id, spec.workflow_version)]
    if not versions:
        return []
    return [
        {
            "name": GRAPH_VARIABLE,
            "label": GRAPH_VARIABLE_LABEL,
            "kind": "choice",
            "choices": versions,
            "help": "Compare this version's graph with a reviewed experimental one.",
        }
    ]


def graph_value(spec: WorkflowSpec) -> str:
    """An arm's value: the version and the start of the graph's own hash."""

    digest = canonical_sha256(spec.backend_defaults["prompt_template"])
    return f"{spec.workflow_version} (graph {digest[:12]})"


def mask_graph(node: Any, version: str, hits: list[bool]) -> Any:
    """Copy a job without the fields that follow from its graph version; all else must stay equal."""

    if isinstance(node, list):
        return [mask_graph(item, version, hits) for item in node]
    if not isinstance(node, dict):
        return node
    out = {}
    for key, value in node.items():
        if key in _FOLLOWS_GRAPH:
            continue
        if key == "workflow_version":
            hits.append(value == version)
            value = _MASK
        out[key] = mask_graph(value, version, hits)
    return out


_FOLLOWS_GRAPH: Final = frozenset(
    {
        PIN_KEY,
        ACCEPTED_WARNINGS_KEY,
        "admission_contract",
        "experimental_opt_in",
        "display_name",
        "governance_state",
    }
)


# -------------------------------------------------------------------- the pin on each job


def _identity(registered: _Registered) -> dict[str, Any]:
    review = registered.review
    return {
        "schema": PIN_SCHEMA,
        "workflow_id": review.workflow_id,
        "workflow_version": review.version,
        "implementation_sha256": registered.implementation_sha256,
        "api_export_sha256": review.api_sha256,
        "baseline": {
            "workflow_version": review.base_version,
            "implementation_sha256": registered.base_sha256,
        },
    }


def freeze_graph_pin(stage: dict[str, Any], source_identity: Mapping[str, Any]) -> None:
    """Pin a newly built job of a graph experiment; any other job is left exactly as it is."""

    key = (stage["workflow_id"], stage["workflow_version"])
    if key not in _BY_KEY:
        return
    if "sequence_metadata" in stage:
        raise GraphExperimentRefused("A graph experiment runs single clips, not sequences.")
    registered = _registered(key)
    stage[PIN_KEY] = {
        **_identity(registered),
        "changes": list(registered.description.differences),
        "source": {name: source_identity[name] for name in _SOURCE_FIELDS},
    }


def require_graph_pin(
    stage: Mapping[str, Any], workflow_id: str | None, workflow_version: str | None
) -> dict[str, Any] | None:
    """The job's checked pin, or ``None`` for a job of any other workflow version."""

    key = (workflow_id or "", workflow_version or "")
    pin = thaw_json(stage.get(PIN_KEY))
    if key not in _BY_KEY:
        if pin is not None:
            raise GraphExperimentRefused(
                f"This job pins a graph experiment but names {key[0]} {key[1]}."
            )
        return None
    if not isinstance(pin, dict):
        raise GraphExperimentRefused(
            f"{key[0]} {key[1]} is a graph experiment and this job does not pin its exact graph. "
            "Build it again from the form."
        )
    expected = _identity(_registered(key))
    source = pin.get("source")
    if (
        set(pin) != {*expected, "changes", "source"}
        or any(pin[name] != value for name, value in expected.items())
        or not isinstance(source, dict)
        or set(source) != set(_SOURCE_FIELDS)
        or not all(isinstance(value, str) and value for value in source.values())
    ):
        raise GraphExperimentRefused(
            "This job's pinned graph experiment is not the registered revision any more."
        )
    return pin


def is_graph_experiment(request: VideoExecutionRequest) -> bool:
    key = (request.workflow_id or "", request.workflow_version or "")
    return key in _BY_KEY or PIN_KEY in (request.stage_config or {})


def validate_graph_translation(
    spec: WorkflowSpec, request: VideoExecutionRequest, compiled: CompiledWorkflowRequest
) -> None:
    """Compare the real compiler result, revision and picture with the pin before anything is sent."""

    if spec.registry_key not in _BY_KEY and not is_graph_experiment(request):
        return
    from src.video.workflow_compiler import _render_template_value

    pin = require_graph_pin(request.stage_config, *spec.registry_key)
    assert pin is not None  # a registered revision always returns its pin or refuses
    if spec.registry_key != (request.workflow_id, request.workflow_version):
        raise GraphExperimentRefused("A graph experiment cannot run as another version.")
    if implementation_sha256(spec) != pin["implementation_sha256"]:
        raise GraphExperimentRefused("The graph experiment's registered graph changed.")
    source = pin["source"]
    if str(request.input_image_path) != source["prepared_path"] or (
        _file_sha256(source["prepared_path"]) != source["prepared_sha256"]
    ):
        raise GraphExperimentRefused("The graph experiment's source picture changed after Queue.")
    expected = _render_template_value(
        json.loads(_registered(spec.registry_key).template_json),
        {
            "input": compiled.compiled_inputs,
            "output": compiled.compiled_outputs,
            "request": {"job_id": request.job_id},
        },
    )
    if canonical_sha256(compiled.backend_payload.get("prompt")) != canonical_sha256(expected):
        raise GraphExperimentRefused("The compiled graph is not the pinned graph experiment.")
    compiled.compiler_metadata[PIN_KEY] = {
        **pin,
        "rendered_graph_sha256": canonical_sha256(expected),
    }


def graph_input_hashes(request: VideoExecutionRequest) -> dict[str, str]:
    """The pinned hash of the picture, rechecked by the normal upload."""

    if not is_graph_experiment(request):
        return {}
    source = request.stage_config[PIN_KEY]["source"]
    return {source["prepared_path"]: source["prepared_sha256"]}


def validate_graph_queue_prompt(
    request: VideoExecutionRequest, compiled: CompiledWorkflowRequest, prompt: Mapping[str, Any]
) -> None:
    """The upload may change only ``LoadImage.image``."""

    if not is_graph_experiment(request):
        return
    expected = deepcopy(compiled.backend_payload["prompt"])
    for key, node in expected.items():
        if node["class_type"] == "LoadImage":
            image = ((prompt.get(key) or {}).get("inputs") or {}).get("image")
            if not isinstance(image, str) or not image:
                raise GraphExperimentRefused("The upload did not return a picture name.")
            node["inputs"]["image"] = image
    if canonical_sha256(dict(prompt)) != canonical_sha256(expected):
        raise GraphExperimentRefused("The graph changed between the pinned revision and ComfyUI.")


def validate_graph_output(request: VideoExecutionRequest, outputs: Mapping[str, Any]) -> None:
    """Direct video means one MP4, under whichever history key ComfyUI lists it."""

    if not is_graph_experiment(request):
        return
    videos = [str(path) for path in outputs.get("video_paths") or ()]
    if (
        len(videos) != 1
        or not videos[0].lower().endswith(".mp4")
        or outputs.get("frame_paths")
        or outputs.get("gif_paths")
    ):
        raise GraphExperimentRefused("This graph experiment must return exactly one MP4.")


# -------------------------------------------------------------------- the arms of a comparison


def graph_arms(
    base: WorkflowSpec,
    form: Mapping[str, Any],
    candidates: Sequence[Any],
    *,
    most: int,
    opt_in_field: str,
    spec_for: Callable[[Mapping[str, Any]], WorkflowSpec],
) -> tuple[list[tuple[str, dict[str, Any]]], GraphExperimentDescription]:
    """The baseline's form and one form per registered revision, with what they change."""

    if not 1 <= len(candidates) <= most:
        raise GraphExperimentRefused(f"Provide 1 to {most} graph versions beside the baseline.")
    versions = [str(item).strip() for item in candidates]
    if len(set(versions)) != len(versions):
        raise GraphExperimentRefused("Every graph version must be distinct.")
    differences: list[str] = []
    warnings: list[str] = []
    arms = [(graph_value(base), dict(form))]
    for version in versions:
        review = graph_review(base.workflow_id, version)
        if review is None:
            raise GraphExperimentRefused(
                f"{base.workflow_id} {version or '(blank)'} is not a registered graph experiment."
            )
        if review.base_version != base.workflow_version:
            raise GraphExperimentRefused(
                f"Graph {version} compares with version {review.base_version}, "
                f"not {base.workflow_version}."
            )
        described = describe_graph_experiment(review)
        if form.get(opt_in_field) is not True:
            raise GraphExperimentRefused(
                f"Graph {version} needs your explicit opt-in. {' '.join(described.warnings)}"
            )
        prefix = f"{version}: " if len(versions) > 1 else ""
        differences.extend(prefix + text for text in described.differences)
        warnings.extend(prefix + text for text in described.warnings)
        arm_form = {**form, "workflow_version": version}
        arms.append((graph_value(spec_for(arm_form)), arm_form))
    return arms, GraphExperimentDescription(tuple(differences), tuple(warnings))


__all__ = [
    "DIRECT_VIDEO_5B",
    "GRAPH_REVIEWS",
    "GRAPH_VARIABLE",
    "GRAPH_VARIABLE_LABEL",
    "PIN_KEY",
    "GraphExperimentDescription",
    "GraphExperimentRefused",
    "GraphReview",
    "build_graph_experiment_spec",
    "build_graph_experiment_specs",
    "canonical_sha256",
    "describe_graph_experiment",
    "freeze_graph_pin",
    "graph_arms",
    "graph_controls",
    "graph_input_hashes",
    "graph_value",
    "implementation_sha256",
    "inspect_editor_json",
    "is_graph_experiment",
    "load_api_export",
    "mask_graph",
    "require_graph_pin",
    "validate_graph_output",
    "validate_graph_queue_prompt",
    "validate_graph_translation",
]
