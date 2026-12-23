"""The three arms' ComfyUI graphs, all derived from the app's own plain A14B template.

The plain graph is rendered by ``WorkflowCompiler``, so the ``words`` arm sends what the app sends. ``uni3c`` adds the core
``ModelPatchLoader`` and ``WanUni3CControlnetApply`` nodes to it; ``fun`` swaps in the Fun-Camera experts, the
lightx2v v1 pair its ComfyUI template names, and the core ``WanCameraEmbedding`` and ``WanCameraImageToVideo`` nodes.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from src.video.video_backend_types import VideoExecutionRequest
from src.video.workflow_compiler import WorkflowCompiler
from tools.qualification.camera_control import plan as plan_mod
from tools.qualification.wan_move.plan import a14b_spec

UNI3C_FILE = "Wan21_Uni3C_controlnet_fp16.safetensors"
HIGH, LOW = "high_noise", "low_noise"


def plain_graph(plan: Mapping[str, Any], clip: plan_mod.Clip) -> dict[str, Any]:
    entry = plan_mod.picture_of(plan, clip.picture)
    width, height = entry["size"]
    spec = a14b_spec()
    request = VideoExecutionRequest(
        backend_id=spec.backend_id,
        stage_name="video_workflow",
        stage_config={
            "seed": clip.seed,
            "frame_count": plan["frames"],
            "source_preparation": {"target_dimensions": {"width": width, "height": height}},
        },
        output_dir=Path("camera_control"),
        input_image_path=Path(plan_mod.prepared_name(entry)),
        prompt=plan_mod.prompt_for(plan, clip),
        negative_prompt=spec.backend_defaults["default_negative_prompt"],
        job_id=clip.clip_id,
        workflow_id=spec.workflow_id,
        workflow_version=spec.workflow_version,
        workflow_inputs={},
    )
    compiled = WorkflowCompiler().compile(spec, request).backend_payload["prompt"]
    return json.loads(json.dumps(compiled))


def only(graph: Mapping[str, Any], class_type: str) -> str:
    """The id of the one node of a class."""

    found = [key for key, node in graph.items() if node["class_type"] == class_type]
    if len(found) != 1:
        raise ValueError(f"the plain graph has {len(found)} {class_type} nodes, not one")
    return found[0]


def _samplers(graph: Mapping[str, Any]) -> tuple[str, str]:
    """``(high, low)`` sampler node ids: the one that adds noise comes first."""

    found = {
        node["inputs"]["add_noise"]: key
        for key, node in graph.items()
        if node["class_type"] == "KSamplerAdvanced"
    }
    return found["enable"], found["disable"]


def add_uni3c(
    graph: dict[str, Any], guide_file: str, *, strength: float, experts: list[str]
) -> dict[str, Any]:
    vae = only(graph, "VAELoader")
    graph["u_video"] = {"class_type": "LoadVideo", "inputs": {"file": guide_file}}
    graph["u_frames"] = {"class_type": "GetVideoComponents", "inputs": {"video": ["u_video", 0]}}
    graph["u_patch"] = {"class_type": "ModelPatchLoader", "inputs": {"name": UNI3C_FILE}}
    high, low = _samplers(graph)
    for expert, sampler in ((HIGH, high), (LOW, low)):
        if expert.split("_")[0] not in experts:
            continue
        node = f"u_apply_{expert}"
        graph[node] = {
            "class_type": "WanUni3CControlnetApply",
            "inputs": {
                "model": graph[sampler]["inputs"]["model"],
                "model_patch": ["u_patch", 0],
                "vae": [vae, 0],
                "render_video": ["u_frames", 0],
                "strength": strength,
                "start_percent": 0.0,
                "end_percent": 1.0,
            },
        }
        graph[sampler]["inputs"]["model"] = [node, 0]
    return graph


def fun_camera(graph: dict[str, Any], clip: plan_mod.Clip) -> dict[str, Any]:
    for node in graph.values():
        inputs = node["inputs"]
        if node["class_type"] == "UNETLoader":
            expert = HIGH if HIGH in inputs["unet_name"] else LOW
            inputs["unet_name"] = f"wan2.2_fun_camera_{expert}_14B_fp8_scaled.safetensors"
        elif node["class_type"] == "LoraLoaderModelOnly":
            expert = HIGH if HIGH in inputs["lora_name"] else LOW
            inputs["lora_name"] = f"wan2.2_i2v_lightx2v_4steps_lora_v1_{expert}.safetensors"
    target = only(graph, "WanImageToVideo")
    before = graph[target]["inputs"]
    graph["c_camera"] = {
        "class_type": "WanCameraEmbedding",
        "inputs": {
            "camera_pose": plan_mod.FUN_POSE[clip.move],
            "width": before["width"],
            "height": before["height"],
            "length": before["length"],
            "speed": clip.speed,
        },
    }
    graph[target] = {
        "class_type": "WanCameraImageToVideo",
        "inputs": {**before, "camera_conditions": ["c_camera", 0]},
    }
    return graph


def build_graph(plan: Mapping[str, Any], clip: plan_mod.Clip) -> dict[str, Any]:
    graph = plain_graph(plan, clip)
    if clip.arm == plan_mod.ARM_FUN:
        return fun_camera(graph, clip)
    if clip.arm == plan_mod.ARM_UNI3C:
        entry = plan_mod.picture_of(plan, clip.picture)
        return add_uni3c(
            graph,
            plan_mod.guide_name(entry, clip.move),
            strength=plan["uni3c"]["strength"],
            experts=plan["uni3c"]["experts"],
        )
    return graph
