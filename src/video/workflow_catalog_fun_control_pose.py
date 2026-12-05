"""FUN-POSE: the pinned Fun Control 5B graph fed an identity-neutral pose map instead of Canny edges.

A trial workflow beside ``wan22_fun_control_5b_canny_i2v_v1`` (never in place of it).  The sampler, conditioning node,
geometry, frame policy and resource policy are the Canny trial's; only the control video differs.  The driving clip
passes through stock nodes of the pinned ComfyUI v0.38.0 inside the one job graph (no pre-rendering, no custom node):

    LoadVideo -> GetVideoComponents -> ResizeImageMaskNode -> RTDETR_detect (people boxes)
                                                          \\-> SDPoseKeypointExtractor -> SDPoseDrawKeypoints
                                                                                          -> Wan22FunControlToVideo.control_video

The extraction chain is the one in the pinned blueprint "Video to Pose Map (SDPose Multi-Person)".  Two small weight
files are added to the Fun Control set; they come from a second upstream repository and are pinned by revision,
size and SHA-256 under ``asset_integrity.additional_sources``.  Nothing here downloads, installs or qualifies anything.
"""

import hashlib
import json
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import replace
from typing import Any

from src.video.workflow_contracts import (
    WORKFLOW_GOVERNANCE_EXPERIMENTAL,
    WorkflowDependencySpec,
    WorkflowSpec,
)

FUN_POSE_ID = "wan22_fun_control_5b_pose_i2v_v1"
FUN_POSE_VERSION = "1.0.0"

SDPOSE_REPOSITORY = "Comfy-Org/SDPose"
# Repository head read from Hugging Face metadata on 2026-12-05 (no file was downloaded).
SDPOSE_REVISION = "acb43fbe8142b54d9ebd52b720b81dd4e14c8d81"
SDPOSE_MODEL = "sdpose_wholebody_fp16.safetensors"
RTDETR_MODEL = "rt_detr_v4-x-hgnet_fp16.safetensors"
SDPOSE_ASSETS = {
    SDPOSE_MODEL: {
        "folder": "checkpoints",
        "size": 1916645792,
        "sha256": "63d01f9a7494560693b24767f4469d59c9d3266b31ff0a253e74d1e611442721",
    },
    RTDETR_MODEL: {
        "folder": "diffusion_models",
        "size": 123968978,
        "sha256": "581f9af9bbabb664d1891cbccd823308b176ecd409146f954dfa39af3bec2476",
    },
}
# Open question carried into every surface that names the licence: the SDPose card says MIT, but SDPose is a fine-tune of
# a Stable Diffusion 2 U-Net and whether the SD2 base adds terms has not been verified.
SDPOSE_LICENCE_NOTE = (
    "SDPose weights: MIT per the Comfy-Org/SDPose card. OPEN QUESTION: SDPose fine-tunes a Stable Diffusion 2 U-Net and "
    "whether the SD2 base licence adds terms is NOT VERIFIED."
)

# Stock-node settings, from the pinned blueprint "Video to Pose Map (SDPose Multi-Person)" unless noted.
# The extractor sees the frames with their longer edge at 1024 px (blueprint default).
POSE_LONGER_EDGE = 1024
POSE_DETECT_THRESHOLD = 0.5
# The blueprint default is 2; one reference subject is driven, so at most one skeleton is drawn.
POSE_MAX_PEOPLE = 1
POSE_STICK_WIDTH = 4
POSE_FACE_POINT_SIZE = 2
POSE_SCORE_THRESHOLD = 0.5


def pose_extraction_nodes() -> dict[str, dict[str, Any]]:
    """The extraction subgraph that replaces the Canny node 14 (ids 14-19, numbered in flow order)."""

    return {
        "14": {
            "class_type": "ResizeImageMaskNode",
            "inputs": {
                "input": ["13", 0],
                "resize_type": "scale longer dimension",
                "resize_type.longer_size": POSE_LONGER_EDGE,
                "scale_method": "lanczos",
            },
        },
        "15": {
            "class_type": "RTDETR_detect",
            "inputs": {
                "model": ["19", 0],
                "image": ["14", 0],
                "threshold": POSE_DETECT_THRESHOLD,
                "class_name": "person",
                "max_detections": POSE_MAX_PEOPLE,
            },
        },
        "16": {
            "class_type": "SDPoseKeypointExtractor",
            "inputs": {
                "model": ["18", 0],
                "vae": ["18", 2],
                "image": ["14", 0],
                "batch_size": 16,
                "bboxes": ["15", 0],
            },
        },
        "17": {
            "class_type": "SDPoseDrawKeypoints",
            "inputs": {
                "keypoints": ["16", 0],
                "draw_body": True,
                "draw_hands": True,
                "draw_face": True,
                "draw_feet": True,
                "stick_width": POSE_STICK_WIDTH,
                "face_point_size": POSE_FACE_POINT_SIZE,
                "score_threshold": POSE_SCORE_THRESHOLD,
                "draw_head": True,
            },
        },
        "18": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": SDPOSE_MODEL}},
        "19": {
            "class_type": "UNETLoader",
            "inputs": {"unet_name": RTDETR_MODEL, "weight_dtype": "default"},
        },
    }


def build_fun_control_pose_spec(trial: WorkflowSpec) -> WorkflowSpec:
    """The pose-map sibling of the Fun Control trial (``trial`` is the 1.1.0 spec; it is not modified)."""

    defaults = deepcopy(trial.backend_defaults)
    graph = defaults["prompt_template"]
    graph.update(pose_extraction_nodes())  # replaces the Canny node 14 and adds 15-19
    graph["8"]["inputs"]["control_video"] = ["17", 0]  # the drawn pose frames, not Canny edges
    graph_hash = _graph_sha256(graph)

    defaults["resource_readiness"] = {
        "policy": "wan22_fun_control_5b_pose_trial",
        "qualification_status": "trial_unqualified",
        # The Canny trial's provisional floors.  The extractor's own memory and time are unmeasured (the GPU plan in
        # docs/work_packages/FUN-POSE_pose_map_fun_control.md records them); these are warnings, never refusals.
        "min_available_to_comfy_vram_mib": 10000,
        "min_available_ram_gb": 16.0,
    }
    integrity = defaults["asset_integrity"]
    integrity["additional_sources"] = [
        {
            "repository": SDPOSE_REPOSITORY,
            "revision": SDPOSE_REVISION,
            "files": deepcopy(SDPOSE_ASSETS),
        }
    ]
    provenance = defaults["provenance"]
    provenance["additional_sources"] = [
        {
            "repository": SDPOSE_REPOSITORY,
            "revision": SDPOSE_REVISION,
            "files": {name: asset["sha256"] for name, asset in SDPOSE_ASSETS.items()},
        }
    ]
    provenance.update(
        qualification="TRIAL, NOT QUALIFIED: offline stock-node verification only (FUN-POSE); no physical run yet",
        qualified_graph_sha256=graph_hash,
        pose_blueprint="Video to Pose Map (SDPose Multi-Person), ComfyUI v0.38.0 blueprints/",
        pose_weights_license=SDPOSE_LICENCE_NOTE,
    )
    projection = defaults["operator_projection"]
    fixed = projection["fixed_settings"]
    fixed.pop("canny", None)
    fixed.update(
        workflow_identity="Wan2.2 Fun Control 5B; reference appearance + driving-video pose map (SDPose)",
        pose_map=(
            f"SDPose whole-body keypoints (body, hands, face, feet) drawn on black, one person; frames shown to the "
            f"extractor at a {POSE_LONGER_EDGE} px long edge (fixed)"
        ),
        hardware=(
            "TRIAL: VRAM floor 10000 MiB (warning only), RAM advisory 16 GB; the pose extractor's own memory and "
            "time are not yet measured"
        ),
    )
    projection["trial_unqualified"] = True
    projection.pop("admission_block_reason", None)

    nodes = sorted({node["class_type"] for node in graph.values()})
    kept = tuple(d for d in trial.dependency_specs if d.dependency_kind != "stock_node")
    bindings = tuple(
        replace(
            binding,
            description="Driving / Control Video: ordered frames become a drawn pose map (SDPose keypoints on black); "
            "clothing, hair, outline and background of the driver are not carried.",
        )
        if binding.binding_name == "pose_video"
        else binding
        for binding in trial.input_bindings
    )
    return replace(
        trial,
        workflow_id=FUN_POSE_ID,
        workflow_version=FUN_POSE_VERSION,
        display_name="Wan2.2 Fun Control 5B Pose I2V (Experimental)",
        description="Uses the reference image to guide appearance and a pose map drawn from the driving video "
        "(person detection, SDPose whole-body keypoints) to guide movement. Requires compatible local models and "
        "explicit experimental opt-in. Identity preservation is not guaranteed. Trial: not qualified.",
        input_bindings=bindings,
        dependency_specs=(
            *kept,
            WorkflowDependencySpec(
                "sdpose_checkpoint",
                "model_file",
                SDPOSE_MODEL,
                version_hint="CheckpointLoaderSimple.ckpt_name",
                description=f"{SDPOSE_MODEL} (sha256 {SDPOSE_ASSETS[SDPOSE_MODEL]['sha256']})",
            ),
            WorkflowDependencySpec(
                "rtdetr_detector",
                "model_file",
                RTDETR_MODEL,
                version_hint="UNETLoader.unet_name",
                description=f"{RTDETR_MODEL} (sha256 {SDPOSE_ASSETS[RTDETR_MODEL]['sha256']})",
            ),
            *(WorkflowDependencySpec(f"node_{node.lower()}", "stock_node", node) for node in nodes),
        ),
        backend_defaults=defaults,
        governance_state=WORKFLOW_GOVERNANCE_EXPERIMENTAL,
        pinned_revision=f"catalog:{FUN_POSE_ID}@{FUN_POSE_VERSION}",
        governance_notes="EXPERIMENTAL TRIAL, per-job opt-in only. Same Fun Control 5B model as the Canny trial with a "
        "pose-map control video; visual quality, repeatability and the pose extractor's memory use are NOT QUALIFIED. "
        "No exact start/end anchor or identity guarantee; no automatic downloads. "
        + SDPOSE_LICENCE_NOTE,
    )


def _graph_sha256(graph: Mapping[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(graph, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


__all__ = [
    "FUN_POSE_ID",
    "FUN_POSE_VERSION",
    "RTDETR_MODEL",
    "SDPOSE_ASSETS",
    "SDPOSE_LICENCE_NOTE",
    "SDPOSE_MODEL",
    "SDPOSE_REPOSITORY",
    "SDPOSE_REVISION",
    "build_fun_control_pose_spec",
    "pose_extraction_nodes",
]
