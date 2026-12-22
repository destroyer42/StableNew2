"""Check declared Comfy workflow dependencies against reported stock nodes and loader options."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from src.video.comfy_api_client import ComfyApiClient
from src.video.owned_comfy_nodes import OWNED_NODE_KIND, load_owned_nodes, owned_node_problem
from src.video.workflow_contracts import WorkflowSpec


def _contains_locator(payload: Any, locator: str) -> bool:
    needle = str(locator or "").strip().lower()
    if not needle:
        return False
    if isinstance(payload, Mapping):
        for key, value in payload.items():
            if needle in str(key).lower() or _contains_locator(value, locator):
                return True
        return False
    if isinstance(payload, (list, tuple, set)):
        return any(_contains_locator(item, locator) for item in payload)
    return needle in str(payload).lower()


def _has_model_inventory(payload: Any) -> bool:
    if isinstance(payload, Mapping):
        for key, value in payload.items():
            normalized = str(key or "").strip().lower()
            if normalized in {"models", "checkpoints", "loras", "vae"}:
                return True
            if _has_model_inventory(value):
                return True
        return False
    if isinstance(payload, (list, tuple, set)):
        return any(_has_model_inventory(item) for item in payload)
    return False


def _node_accepts_input(payload: Mapping[str, Any], node_name: str, input_name: str) -> bool:
    """Whether a stock node declares ``input_name`` as a required or optional input."""

    node = payload.get(node_name) if isinstance(payload, Mapping) else None
    inputs = node.get("input") if isinstance(node, Mapping) else None
    if not isinstance(inputs, Mapping):
        return False
    return any(
        isinstance(inputs.get(section), Mapping) and input_name in inputs[section]
        for section in ("required", "optional")
    )


def _loader_options(payload: Mapping[str, Any], loader: str, input_name: str) -> list[str] | None:
    """Enumerated choices a stock loader node advertises for ``input_name`` (None if unknown)."""

    node = payload.get(loader) if isinstance(payload, Mapping) else None
    inputs = node.get("input") if isinstance(node, Mapping) else None
    if not isinstance(inputs, Mapping):
        return None
    for section in ("required", "optional"):
        spec = (inputs.get(section) or {}).get(input_name) if isinstance(inputs, Mapping) else None
        if isinstance(spec, (list, tuple)) and spec:
            first = spec[0]
            if isinstance(first, (list, tuple)):
                return [str(item) for item in first]
            if first == "COMBO" and len(spec) > 1 and isinstance(spec[1], Mapping):
                return [str(item) for item in spec[1].get("options") or []]
    return None


def _listed_loras(object_info: Mapping[str, Any] | None) -> dict[str, str]:
    """ComfyUI's own spelling of each LoRA name, keyed with ``/``; ComfyUI on Windows lists subfolders with ``\\``."""

    names = _loader_options(object_info or {}, "LoraLoaderModelOnly", "lora_name") or []
    return {name.replace("\\", "/"): name for name in names}


def unlisted_lora_names(
    names: Iterable[str], object_info: Mapping[str, Any] | None
) -> tuple[str, ...]:
    """The ``names`` the running ComfyUI does not offer, whichever folder separator either side uses."""

    listed = _listed_loras(object_info)
    return tuple(name for name in names if name.replace("\\", "/") not in listed)


def use_listed_lora_names(
    prompt: dict[str, Any], object_info: Mapping[str, Any] | None
) -> dict[str, Any]:
    """``prompt`` with each LoRA name as ComfyUI lists it: it refuses the same file with the other separator."""

    listed = _listed_loras(object_info)
    for node in prompt.values():
        if isinstance(node, dict) and node.get("class_type") == "LoraLoaderModelOnly":
            name = (node.get("inputs") or {}).get("lora_name")
            if isinstance(name, str):
                node["inputs"]["lora_name"] = listed.get(name.replace("\\", "/"), name)
    return prompt


@dataclass(frozen=True, slots=True)
class DependencyProbeResult:
    ready: bool
    present: tuple[str, ...] = ()
    missing_required: tuple[str, ...] = ()
    missing_optional: tuple[str, ...] = ()
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ready": bool(self.ready),
            "present": list(self.present),
            "missing_required": list(self.missing_required),
            "missing_optional": list(self.missing_optional),
            "details": dict(self.details or {}),
        }


class ComfyDependencyProbe:
    def __init__(self, client: ComfyApiClient | None = None) -> None:
        self._client = client

    def probe_workflow(
        self,
        spec: WorkflowSpec,
        *,
        object_info: Mapping[str, Any] | None = None,
        launched_owned_nodes: Mapping[str, str] | None = None,
    ) -> DependencyProbeResult:
        payload: Mapping[str, Any]
        if object_info is not None:
            payload = object_info
        elif self._client is not None:
            payload = self._client.get_object_info()
        else:
            raise ValueError(
                "ComfyDependencyProbe requires a client or explicit object_info payload"
            )

        present: list[str] = []
        missing_required: list[str] = []
        missing_optional: list[str] = []
        details: dict[str, Any] = {}

        for dependency in spec.dependency_specs:
            problem = ""
            if dependency.dependency_kind == "stock_node":
                # Exact class-name match on the node registry, not a substring search.
                found = dependency.locator in payload
                verifiable = True
            elif dependency.dependency_kind == "model_file":
                # ``version_hint`` names the stock loader input ("UNETLoader.unet_name") whose
                # advertised choices must contain the exact pinned file.  A file that the
                # loader cannot list is missing, never assumed present.
                loader, _, input_name = str(dependency.version_hint or "").partition(".")
                options = _loader_options(payload, loader, input_name)
                found = options is not None and dependency.locator in options
                verifiable = True
            elif dependency.dependency_kind == "node_option":
                # ``version_hint`` names a stock node input ("ModelAttentionBackend.attention") whose
                # advertised choices must contain the exact option the graph sets.  A node that would
                # accept an unlisted value and silently fall back is refused here, never assumed capable.
                node_name, _, input_name = str(dependency.version_hint or "").partition(".")
                options = _loader_options(payload, node_name, input_name)
                found = options is not None and dependency.locator in options
                verifiable = True
            elif dependency.dependency_kind == "node_input":
                # ``version_hint`` names a stock node ("WanImageToVideo") that must declare the input the graph
                # sets (``locator``, e.g. "ref_pad_image"); an older build without it would reject the prompt.
                found = _node_accepts_input(
                    payload, str(dependency.version_hint or ""), dependency.locator
                )
                verifiable = True
            elif dependency.dependency_kind == OWNED_NODE_KIND:
                # ``version_hint`` names the file in ``comfy_nodes/stablenew/``.  The class must come from that
                # file, at the hash the contract lists now, in a ComfyUI that StableNew itself started.
                problem = owned_node_problem(
                    payload,
                    dependency.locator,
                    str(dependency.version_hint or ""),
                    launched_owned_nodes or {},
                    load_owned_nodes(),
                )
                found = not problem
                verifiable = True
            else:
                found = _contains_locator(payload, dependency.locator)
                verifiable = True
                if dependency.dependency_kind == "checkpoint":
                    verifiable = _has_model_inventory(payload)
            details[dependency.dependency_id] = {
                "found": found,
                "locator": dependency.locator,
                "dependency_kind": dependency.dependency_kind,
                "required": bool(dependency.required),
                "verifiable": verifiable,
            }
            if problem:
                details[dependency.dependency_id]["problem"] = problem
            if found:
                present.append(dependency.dependency_id)
            elif not verifiable:
                details[dependency.dependency_id]["status"] = "unverified"
            elif dependency.required:
                missing_required.append(dependency.dependency_id)
            else:
                missing_optional.append(dependency.dependency_id)

        return DependencyProbeResult(
            ready=not missing_required,
            present=tuple(sorted(present)),
            missing_required=tuple(sorted(missing_required)),
            missing_optional=tuple(sorted(missing_optional)),
            details=details,
        )


def missing_dependency_message(spec: Any, dependency_result: Any) -> str:
    """The refusal text for a workflow whose required dependencies are not all present."""

    missing_entries: list[str] = []
    spec_by_id = {dependency.dependency_id: dependency for dependency in spec.dependency_specs}
    for dependency_id in dependency_result.missing_required:
        dependency = spec_by_id.get(dependency_id)
        if dependency is None:
            missing_entries.append(str(dependency_id))
            continue
        description = str(dependency.description or dependency.locator or "").strip()
        problem = (dependency_result.details.get(dependency_id) or {}).get("problem")
        if problem:
            description = f"{dependency.locator}: {problem}"
        if description:
            missing_entries.append(f"{dependency_id} ({description})")
        else:
            missing_entries.append(str(dependency_id))
    missing_text = ", ".join(missing_entries) if missing_entries else "unknown"
    return (
        f"Workflow '{spec.workflow_id}' missing required Comfy dependencies: {missing_text}. "
        "Install the required workflow nodes/models for this workflow and restart ComfyUI before running the video_workflow stage."
    )


__all__ = ["ComfyDependencyProbe", "DependencyProbeResult", "missing_dependency_message"]
