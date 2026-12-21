"""Read-only adapter over the app's own registries (the only module here that imports ``src``).

It reads the image model policies and exact profiles and the video workflow registry.  It never builds a backend,
never opens a job database and never reads a model folder.
"""

from __future__ import annotations

import dataclasses
import importlib
from dataclasses import dataclass
from typing import Any

MODE_FEATURES = ("txt2img", "img2img")
POLICY_FEATURES = ("negative_prompt", "lora", "hires", "adetailer", "upscale")


@dataclass(frozen=True)
class ImageProduct:
    policy_id: str
    display_name: str
    refusal: str
    note: str
    modes: tuple[str, ...]
    #: feature -> (support word, note)
    features: dict[str, tuple[str, str]]
    required_files: tuple[str, ...]


@dataclass(frozen=True)
class VideoWorkflow:
    workflow_id: str
    version: str
    governance_state: str
    tags: tuple[str, ...]
    model_files: tuple[str, ...]


def _load_ref(ref: str) -> Any:
    module_name, _, attribute = ref.partition(":")
    value = getattr(importlib.import_module(module_name), attribute)
    return value[-1] if isinstance(value, tuple) else value


def _asset_files(profile: Any) -> tuple[str, ...]:
    """File names of the profile's required assets; its LoRA lists are optional extras, never required."""

    names: list[str] = []
    for item in dataclasses.fields(profile):
        if item.name in ("loras", "lora", "magic_lora"):
            continue
        value = getattr(profile, item.name)
        filename = getattr(value, "filename", None)
        if isinstance(filename, str) and filename:
            names.append(filename)
        elif item.name == "components" and isinstance(value, tuple):
            # Diffusers layouts: only the weight files identify an install (config files are shared names).
            names += sorted({c.filename for c in value if c.filename.endswith(".safetensors")})
    return tuple(names)


def _from_policy(policy: Any, files: tuple[str, ...]) -> ImageProduct:
    features: dict[str, tuple[str, str]] = {}
    for name in POLICY_FEATURES:
        features[name] = (policy.feature(name).support.value, policy.note)
    return ImageProduct(
        policy_id=policy.policy_id,
        display_name=policy.display_name,
        refusal=policy.refusal,
        note=policy.note,
        modes=tuple(policy.modes),
        features=features,
        required_files=files,
    )


def image_product(source: dict[str, Any]) -> ImageProduct:
    from src.image_backends import model_policy

    registry = source["registry"]
    if registry == "sdxl_registry_policy":
        policy = model_policy.sdxl_policy_with_evidence(model_policy.EVIDENCE_REGISTRY)
        return _from_policy(policy, ())
    if registry == "profile":
        profile = _load_ref(source["ref"])
        return _from_policy(model_policy.policy_for_profile(profile), _asset_files(profile))
    raise ValueError(f"not an image registry: {registry}")


def _video_registry() -> Any:
    from src.video.workflow_registry import build_default_workflow_registry

    return build_default_workflow_registry()


def registered_workflow_ids() -> tuple[str, ...]:
    return tuple(sorted(_video_registry().list_workflow_ids()))


def video_workflows(workflow_ids: list[str]) -> list[VideoWorkflow]:
    registry = _video_registry()
    found: list[VideoWorkflow] = []
    for workflow_id in workflow_ids:
        version = registry.list_versions(workflow_id)[-1]
        spec = registry.get(workflow_id, version, allow_experimental=True)
        files = tuple(
            d.locator
            for d in spec.dependency_specs
            if d.dependency_kind == "model_file" and d.required
        )
        found.append(
            VideoWorkflow(
                workflow_id=workflow_id,
                version=str(version),
                governance_state=spec.governance_state,
                tags=tuple(spec.capability_tags),
                model_files=files,
            )
        )
    return found
