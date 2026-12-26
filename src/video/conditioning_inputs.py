"""The files a workflow's conditioning needs, made or checked just before its graph is compiled.

Moved out of ``comfy_workflow_backend``: the depth map of a depth-conditioned workflow, and the guide video of a camera
move (UNI3C-MORE-MOVES).  Each is taken only where the spec declares it; nothing branches on a workflow name.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from src.video import camera_guide
from src.video.comfy_dependency_probe import _contains_locator, _has_model_inventory
from src.video.depth_map_resolver import DepthMapResolver
from src.video.video_backend_types import VideoExecutionRequest
from src.video.workflow_frame_count import frame_count_policy, parse_frame_count


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def resolve_conditioning_inputs(
    spec: Any,
    request: VideoExecutionRequest,
    object_info: Mapping[str, Any] | None,
    *,
    depth_resolver: DepthMapResolver,
) -> dict[str, Any]:
    stage_config = _mapping(request.stage_config)
    camera_intent = _mapping(stage_config.get("camera_intent"))
    controlnet = _mapping(stage_config.get("controlnet"))
    depth_input = _mapping(stage_config.get("depth_input"))
    if camera_guide.declared(spec):
        _make_camera_guide(spec, request)

    requires_depth_map = any(
        binding.source_field == "stage_config.depth_input.resolved_path"
        for binding in spec.input_bindings
    )
    if not requires_depth_map:
        return {
            "camera_intent": camera_intent,
            "controlnet": controlnet,
            "depth_input": depth_input,
        }

    selected_controlnet_model = str(controlnet.get("model") or "depth").strip() or "depth"
    controlnet.setdefault("model", selected_controlnet_model)
    _ensure_controlnet_model_available(spec, selected_controlnet_model, object_info)
    depth_resolution = depth_resolver.resolve(
        source_image_path=request.input_image_path,
        depth_input=depth_input,
        output_dir=request.output_dir,
    )
    depth_input.update(depth_resolution.to_stage_config())
    stage_config["camera_intent"] = camera_intent
    stage_config["controlnet"] = controlnet
    stage_config["depth_input"] = depth_input
    request.stage_config = stage_config
    return {
        "camera_intent": camera_intent,
        "controlnet": controlnet,
        "depth_input": depth_input,
    }


def _make_camera_guide(spec: Any, request: VideoExecutionRequest) -> None:
    stage_config = _mapping(request.stage_config)
    policy = frame_count_policy(spec)
    target = _mapping(_mapping(stage_config.get("source_preparation")).get("target_dimensions"))
    if request.input_image_path is None or policy is None or not target:
        raise ValueError("A camera move needs a start picture, a clip length and a clip size.")
    video = camera_guide.make_guide_video(
        Path(request.input_image_path),
        _mapping(stage_config.get("operator_controls")),
        size=(int(target["width"]), int(target["height"])),
        count=parse_frame_count(spec, stage_config.get("frame_count")),
        fps=int(policy["fps"]),
        output_dir=Path(request.output_dir),
        stem=f"camera_guide_{request.job_id}",
    )
    stage_config["camera_guide"] = {"video_path": str(video)}
    request.stage_config = stage_config


def _ensure_controlnet_model_available(
    spec: Any, controlnet_model: str, object_info: Mapping[str, Any] | None
) -> None:
    payload = dict(object_info or {})
    if not payload or not _has_model_inventory(payload):
        return
    locator = str(controlnet_model or "").strip() or "depth"
    if _contains_locator(payload, locator):
        return
    raise RuntimeError(
        f"Workflow '{spec.workflow_id}' missing required Comfy ControlNet model/checkpoint '{locator}'. "
        "Install the required ControlNet model, refresh ComfyUI model inventory, and restart ComfyUI before running the conditioned video_workflow stage."
    )
