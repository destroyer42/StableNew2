"""UNI3C-MORE-MOVES: A14B with a chosen camera move (dolly in or out, truck left or right) through core Uni3C.

The approved 1.0.0 graph plus the stock ``ModelPatchLoader`` and one ``WanUni3CControlnetApply`` per expert at strength
2.0, fed a guide video that ``src/video/camera_guide.py`` makes from the start picture at run time.  Truck right is a
truck left of the mirrored picture with the finished frames mirrored back.  Ratings of 24 and 25 December 2026 (two
pictures, the research harness): dolly in, truck left and dolly out followed the request with the same person.

The 25 December trial also ran truck right by mirroring (6 of 6 clips went right, 3 pictures, 2 seeds) and speed 2 (dolly
works; sideways covers 66% and 91% of the distance left, 75% and 74% right, 2 pictures, 1 seed each).  Speeds between 1 and 2, dolly in below 1x and words in
the picture were not tried.

NOT QUALIFIED: the app path (this graph) has not been run on a GPU.  Its
own workflow id, so the picker lists it beside the approved engine; never recommended, per-job opt-in, no default
changes and every earlier workflow stays byte-identical.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from typing import Any

from src.video import camera_guide
from src.video import workflow_catalog_wan_a14b as a14b
from src.video.workflow_contracts import (
    WORKFLOW_GOVERNANCE_EXPERIMENTAL,
    WorkflowInputBinding,
    WorkflowSpec,
)

WAN_A14B_CAMERA_ID = "wan22_i2v_a14b_camera_v1"
WAN_A14B_CAMERA_VERSION = "1.0.0"
UNI3C_FILE = "Wan21_Uni3C_controlnet_fp16.safetensors"
UNI3C_REPO = "Kijai/WanVideo_comfy"
UNI3C_REVISION = "8260d429d19fd7a72304cad059160b95d843913f"
UNI3C_SHA256 = "d7dd1bfe5f34dea607a749d72f206908e76a908b9999cb28c53c3eb167ddd709"
UNI3C_STRENGTH = 2.0
WAN_A14B_CAMERA_STOCK_NODES = (
    "LoadVideo",
    "GetVideoComponents",
    "ModelPatchLoader",
    "WanUni3CControlnetApply",
    camera_guide.MIRROR_NODE,
)

_MOVE_HELP = (
    "Which way the camera goes. Truck moves sideways; dolly moves in or out. Truck right is made by mirroring the "
    "picture, moving left and mirroring the clip back, so left and right in your prompt swap for it."
)
_DISTANCE_HELP = (
    "1 is the distance the rated trial used. Empty takes the move's usual: 1 for dolly in and out, 0.65 for truck. "
    "Most: dolly in 1 (it can already cut the top of the head), dolly out 2.5, truck 0.65 (more pushes a close-up "
    "person out of the frame). Measured on two pictures."
)
_SPEED_HELP = (
    "1 moves over the whole clip. 2 gets there in half the clip and then holds; a sideways move then covers less "
    "of the distance. Between 1 and 2 has not been tried."
)


def _controls() -> list[dict[str, Any]]:
    return [
        {
            "name": camera_guide.MOVE_CONTROL,
            "kind": "choice",
            "label": "Camera move",
            "default": camera_guide.DEFAULT_MOVE,
            "choices": [[move.move_id, move.label] for move in camera_guide.MOVES],
            "help": _MOVE_HELP,
        },
        {
            "name": camera_guide.DISTANCE_CONTROL,
            "kind": "number",
            "label": "How far",
            "default": 1.0,
            "minimum": camera_guide.MIN_DISTANCE,
            "maximum": max(move.maximum for move in camera_guide.MOVES),
            "step": 0.05,
            "limits_by": camera_guide.MOVE_CONTROL,
            "limits": {
                move.move_id: {"maximum": move.maximum, "default": move.usual}
                for move in camera_guide.MOVES
            },
            "help": _DISTANCE_HELP,
        },
        {
            "name": camera_guide.SPEED_CONTROL,
            "kind": "number",
            "label": "How fast",
            "default": camera_guide.MIN_SPEED,
            "minimum": camera_guide.MIN_SPEED,
            "maximum": camera_guide.MAX_SPEED,
            "step": 0.25,
            "help": _SPEED_HELP,
        },
    ]


def _template() -> dict[str, Any]:
    graph = a14b._prompt_template()
    graph["30"] = {"class_type": "LoadVideo", "inputs": {"file": "{{input.camera_guide}}"}}
    graph["31"] = {"class_type": "GetVideoComponents", "inputs": {"video": ["30", 0]}}
    graph["32"] = {"class_type": "ModelPatchLoader", "inputs": {"name": UNI3C_FILE}}
    for node_id, sampling, sampler in (("33", "5", "13"), ("34", "6", "14")):
        graph[node_id] = {
            "class_type": "WanUni3CControlnetApply",
            "inputs": {
                "model": [sampling, 0],
                "model_patch": ["32", 0],
                "vae": ["8", 0],
                "render_video": ["31", 0],
                "strength": UNI3C_STRENGTH,
                "start_percent": 0.0,
                "end_percent": 1.0,
            },
        }
        graph[sampler]["inputs"]["model"] = [node_id, 0]
    graph["16"]["inputs"]["filename_prefix"] = "stablenew/wan_a14b_camera_{{request.job_id}}"
    return graph


def build_wan_a14b_camera_spec() -> WorkflowSpec:
    base = a14b.build_wan_a14b_spec()
    defaults = deepcopy(base.backend_defaults)
    defaults["make_video_default"] = False
    defaults["prompt_template"] = _template()
    #: Where a mirrored move flips the start picture and the decoded frames (camera_guide.apply_mirror).
    defaults["camera_guide"] = {
        "mirror_image": ["10", "start_image"],
        "mirror_frames": ["16", "images"],
    }
    defaults["operator_controls"] = _controls()
    change = (
        "core Uni3C at strength 2.0 on both experts, guided by a camera move of the start picture"
    )
    defaults["provenance"]["qualification"] = (
        f"NOT QUALIFIED: UNI3C-MORE-MOVES ({change}); the app path has no physical run"
    )
    fixed = defaults["operator_projection"]["fixed_settings"]
    fixed["camera"] = (
        f"{change}; Depth Anything V2 Small on the CPU makes the guide before the GPU part"
    )
    fixed["hardware"] = "NOT QUALIFIED; readiness floors are 1.0.0's (321F) and unmeasured here"
    bindings = (
        *base.input_bindings,
        WorkflowInputBinding(
            binding_name="camera_guide",
            source_field="stage_config.camera_guide.video_path",
            backend_key="camera_guide",
            description="The guide video the backend makes from the start picture before compiling.",
            required=False,
        ),
        *(
            WorkflowInputBinding(
                binding_name=control["name"],
                source_field=f"stage_config.operator_controls.{control['name']}",
                backend_key=control["name"],
                description=control["help"],
                required=False,
            )
            for control in _controls()
        ),
    )
    return replace(
        base,
        workflow_id=WAN_A14B_CAMERA_ID,
        workflow_version=WAN_A14B_CAMERA_VERSION,
        display_name="Wan2.2 camera move (Experimental)",
        description=(
            "Image-to-video where you pick the camera move (dolly in or out, truck left or right), how far and how "
            f"fast. The Wan2.2 I2V-A14B 4-step graph with {change}. Needs {UNI3C_FILE} in ComfyUI's model_patches "
            "folder and the Depth Anything V2 Small model."
        ),
        input_bindings=bindings,
        dependency_specs=a14b._dependency_specs(
            (
                *a14b.WAN_A14B_MODEL_FILES,
                (
                    "uni3c_model_patch",
                    UNI3C_FILE,
                    "ModelPatchLoader.name",
                    UNI3C_SHA256,
                    UNI3C_REPO,
                    UNI3C_REVISION,
                ),
            ),
            (*a14b.WAN_A14B_STOCK_NODES, *WAN_A14B_CAMERA_STOCK_NODES),
        ),
        governance_state=WORKFLOW_GOVERNANCE_EXPERIMENTAL,
        pinned_revision=f"catalog:{WAN_A14B_CAMERA_ID}@{WAN_A14B_CAMERA_VERSION}",
        governance_notes=(
            f"EXPERIMENTAL, per-job opt-in only (UNI3C-MORE-MOVES): {change}. Rated on two pictures in the research "
            "harness; NOT QUALIFIED in the app: offline tests only. Same keep-warm grace, --disable-pinned-memory "
            "launch requirement, source preparation and readiness floors as the approved 1.0.0."
        ),
        backend_defaults=defaults,
    )


def build_wan_a14b_camera_specs() -> tuple[WorkflowSpec, ...]:
    return (build_wan_a14b_camera_spec(),)
