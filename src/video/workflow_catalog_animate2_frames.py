"""ANIMATE2-FRAMES-OUT: Animate-2 driving-video versions that save their frames.

Every published Animate-2 version ends in ``SaveVideo``, so the passes that read frames (SeedVR2, RelayVSR, FILM and
Deflicker) cannot follow it.  Each version here is a copy of one published version in which ``SaveImage`` replaces
``CreateVideo``/``SaveVideo``; every node before that, the controls, the model files and the launch profile are the same,
and StableNew encodes the clip (``frames_out``) at the same 24 fps.

They are experimental, never the picker's version and have no physical run.  The job builder uses one when a job asks for
a pass that needs frames (:func:`form_with_frames_version`); every other job keeps the version it named.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import replace
from typing import Any, Final

from src.video.workflow_contracts import (
    WORKFLOW_GOVERNANCE_EXPERIMENTAL,
    WorkflowDependencySpec,
    WorkflowSpec,
)

_DRIVE_ID: Final = "wan_animate2_drive_i2v_v1"
#: (workflow id, version that saves a video) -> (workflow id, its copy that saves frames)
FRAMES_VARIANTS: Final[Mapping[tuple[str, str], tuple[str, str]]] = {
    (_DRIVE_ID, "1.6.0"): (_DRIVE_ID, "1.8.0"),
    (_DRIVE_ID, "1.7.0"): (_DRIVE_ID, "1.9.0"),  # with the pose cache
}
_VIDEO_NODES: Final = ("CreateVideo", "SaveVideo")


def frames_variant(workflow_id: str, workflow_version: str) -> tuple[str, str] | None:
    """The same workflow saving its frames, or ``None`` when this version has no such copy."""

    return FRAMES_VARIANTS.get((str(workflow_id), str(workflow_version)))


def video_variant(identity: tuple[object, object]) -> tuple[object, object]:
    """The version a frames copy was made from, or the identity given when it is not one."""

    return next((base for base, copy in FRAMES_VARIANTS.items() if copy == identity), identity)


def _needs_frames(form: Mapping[str, Any]) -> bool:
    finishing, smoothing = form.get("finishing"), form.get("interpolation")
    return bool(
        (
            isinstance(finishing, Mapping)
            and (finishing.get("upscale") or finishing.get("deflicker"))
        )
        or (
            isinstance(smoothing, Mapping)
            and smoothing.get("enabled")
            and smoothing.get("method") == "film"
        )
    )


def form_with_frames_version(form: Mapping[str, Any]) -> Mapping[str, Any]:
    """``form`` on the frames version when it asks for a pass that needs frames, else ``form`` itself.

    Asking for the pass is the per-job opt-in to that experimental version: the job freezes it and records its
    warning, as each pass's own block does."""

    if not _needs_frames(form):
        return form
    variant = frames_variant(
        str(form.get("workflow_id") or "").strip(), str(form.get("workflow_version") or "").strip()
    )
    if variant is None:
        return form
    return {**form, "workflow_version": variant[1], "experimental_opt_in": True}


def _frames_copy(base: WorkflowSpec, version: str) -> WorkflowSpec:
    defaults = deepcopy(dict(base.backend_defaults))
    graph = defaults["prompt_template"]
    (create_id,) = (key for key, node in graph.items() if node["class_type"] == "CreateVideo")
    (save_id,) = (key for key, node in graph.items() if node["class_type"] == "SaveVideo")
    create, save = graph.pop(create_id)["inputs"], graph[save_id]["inputs"]
    graph[save_id] = {
        "class_type": "SaveImage",
        "inputs": {"images": create["images"], "filename_prefix": save["filename_prefix"]},
    }
    defaults["picker_default"] = False
    defaults["output_policy"] = {"mode": "frames", "fps": int(create["fps"])}
    defaults["operator_projection"]["fixed_settings"]["output"] = (
        "lossless PNG frames from Comfy; StableNew encodes the clip (CRF 16, BT.709) and can finish it"
    )
    summary = (
        f"NOT QUALIFIED: {base.workflow_version} saving its frames instead of a video "
        "(ANIMATE2-FRAMES-OUT); offline tests only, no physical run"
    )
    defaults["provenance"]["qualification"] = summary
    return replace(
        base,
        workflow_version=version,
        display_name=base.display_name.replace("(Experimental)", "(Experimental, saves frames)"),
        governance_state=WORKFLOW_GOVERNANCE_EXPERIMENTAL,
        pinned_revision=f"catalog:{base.workflow_id}@{version}",
        governance_notes=f"EXPERIMENTAL, per-job opt-in only. {summary}.",
        dependency_specs=(
            *(
                dep
                for dep in base.dependency_specs
                if not (dep.dependency_kind == "stock_node" and dep.locator in _VIDEO_NODES)
            ),
            WorkflowDependencySpec(
                dependency_id="node_saveimage",
                dependency_kind="stock_node",
                locator="SaveImage",
                description="Stock ComfyUI node SaveImage",
            ),
        ),
        backend_defaults=defaults,
    )


def build_animate2_frames_specs(published: Sequence[WorkflowSpec]) -> tuple[WorkflowSpec, ...]:
    by_key = {spec.registry_key: spec for spec in published}
    return tuple(_frames_copy(by_key[base], copy[1]) for base, copy in FRAMES_VARIANTS.items())


__all__ = [
    "FRAMES_VARIANTS",
    "build_animate2_frames_specs",
    "form_with_frames_version",
    "frames_variant",
    "video_variant",
]
