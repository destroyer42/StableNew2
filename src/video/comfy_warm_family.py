"""Which held Comfy process a job may reuse across workflows (WARM-FAMILY-64).

The warm hold stays keyed by the workflow id and version that armed it, so a job's record names the holder.  A job
may claim another workflow's key only when both declare the same resident runtime: workflow family, model files and
digests, loader settings and sampling shift, launch flags and launch attention.  Anything missing or different keeps
the job's own key, so the held process is released and the job starts cold.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from src.video.workflow_catalog_wan_animate2 import is_cache_version
from src.video.workflow_launch_attention import launch_attention

_COMFY = "comfy"


def resident_identity(spec: Any) -> tuple[Any, ...] | None:
    """What a warm process for ``spec`` holds and how it was launched; ``None`` when it may not be shared."""

    defaults = getattr(spec, "backend_defaults", None) or {}
    policy = defaults.get("runtime_policy")
    if not isinstance(policy, Mapping) or is_cache_version(spec.workflow_id, spec.workflow_version):
        return None
    grace = policy.get("keep_warm_between_jobs_seconds")
    if policy.get("release_owned_runtime_after_job") is not True or not grace:
        return None
    family = defaults.get("workflow_family")
    digests = (defaults.get("provenance") or {}).get("files") or {}
    models = sorted({d.locator for d in spec.dependency_specs if d.dependency_kind == "model_file"})
    graph = defaults.get("prompt_template") or {}
    if not family or not models or not graph or any(not digests.get(name) for name in models):
        return None
    # Links between nodes (lists) and LoRA strengths (re-applied patches) do not change what is loaded.
    loaders = sorted(
        (
            str(node.get("class_type")),
            sorted(
                (name, repr(value))
                for name, value in node.get("inputs", {}).items()
                if not isinstance(value, list) and not name.startswith("strength")
            ),
        )
        for node in graph.values()
        if "Loader" in str(node.get("class_type")) or "ModelSampling" in str(node.get("class_type"))
    )
    return (
        family,
        [(name, digests[name]) for name in models],
        loaders,
        sorted(policy.get("required_launch_flags") or ()),
        launch_attention(spec),
    )


def claim_key(spec: Any, hold: Any, registry: Any) -> tuple[str, str]:
    """The key ``spec``'s job claims with: the holder's when the held process serves it, else its own."""

    own = (str(spec.workflow_id), str(spec.workflow_version))
    held = hold.snapshot()
    if held is None or held["runtime"] != _COMFY or len(held["key"]) != 2:
        return own
    try:
        holder = registry.get(*held["key"], allow_experimental=True)
    except KeyError:
        return own
    wanted = resident_identity(spec)
    if wanted is None or wanted != resident_identity(holder):
        return own
    return str(holder.workflow_id), str(holder.workflow_version)


__all__ = ["claim_key", "resident_identity"]
