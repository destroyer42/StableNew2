"""The four CONT-5 API graphs (pure: the catalog specs are compiled, nothing is sent).

``bernini_hold`` is the Bernini trial's new-clip graph plus the hold-frames node on both models; its fallback setting B also
gives the held pictures to Bernini-R as a source video. ``motion`` and the Continue
step of ``redraw`` are the product's own catalog specs compiled by the product's compiler. ``redraw`` first runs the Qwen
still-picture edit. Every uploaded file has a name of this run's own, and each graph has exactly one save node.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from tools.qualification.bernini_trial import graphs as bernini_graphs
from tools.qualification.bernini_trial import plan as bernini_plan
from tools.qualification.cont5_identity import plan as plan_mod
from tools.qualification.qwen_edit_graph import build_qwen_edit_graph, graph_digest

Graph = dict[str, dict[str, Any]]

HOLD_CLASS = "StableNewHoldStartFrames"
#: The hold arm's two settings: A is the node alone, B adds the held pictures as ``source_video``.
SETTING_A, SETTING_B = "A", "B"
#: The one node whose output is collected, per kind of graph. An input loader also reports files in the history.
SAVE_CLASS = {
    "bernini_hold": "SaveVideo",
    "motion": "SaveVideo",
    "redraw": "SaveImage",
    "edit": "SaveImage",
    # any graph that was made to save frames where its kind saves a video (CONT-6)
    "frames": "SaveImage",
}

__all__ = [
    "HOLD_CLASS",
    "SAVE_CLASS",
    "SETTING_A",
    "SETTING_B",
    "Graph",
    "bernini_graph",
    "build_graph",
    "continue_graph",
    "edit_graph",
    "graph_digest",
    "graph_problems",
    "motion_graph",
    "name_of",
]


def graph_problems(graph: Mapping[str, Any], object_info: Mapping[str, Any]) -> list[str]:
    """The trial's fail-closed check, with dotted inputs (dynamic and autogrow slots) judged by their base name."""

    flat: Graph = {}
    problems = []
    for node_id, node in graph.items():
        info = object_info.get(node["class_type"]) or {}
        known = {
            name
            for group in ("required", "optional")
            for name in (info.get("input") or {}).get(group) or {}
        }
        inputs = {}
        for name, value in node["inputs"].items():
            base, dot, _rest = name.partition(".")
            if not dot:
                inputs[name] = value
            elif info and base not in known:
                problems.append(f"node {node_id} ({node['class_type']}): unknown input {name}")
        flat[node_id] = {"class_type": node["class_type"], "inputs": inputs}
    return problems + bernini_graphs.graph_problems(flat, object_info)


def name_of(case: str, what: str, suffix: str = ".png") -> str:
    """The name an uploaded file gets in ComfyUI's input folder."""

    return f"cont5_{case}_{what}{suffix}"


def _link(node: str, index: int = 0) -> list[Any]:
    return [node, index]


# ------------------------------------------------------------------ bernini_hold


def bernini_graph(plan: Mapping[str, Any], clip: plan_mod.Clip, setting: str = SETTING_A) -> Graph:
    if setting not in (SETTING_A, SETTING_B):
        raise ValueError(f"the hold arm has settings A and B, not {setting!r}")
    arm, case = plan["arms"]["bernini_hold"], plan_mod.case_of(plan, clip.case)
    prompt = arm["prompt"]
    adapted = {
        "size": plan["size"],
        "frames": arm["frames"],
        "fps": arm["fps"],
        "recipe": arm["recipe"],
        "models": {
            "high_noise": plan["models"]["bernini_high"],
            "low_noise": plan["models"]["bernini_low"],
            "lora": plan["models"]["bernini_lora"],
            "text_encoder": plan["models"]["bernini_text_encoder"],
            "vae": plan["models"]["bernini_vae"],
        },
        "prompt": {
            "motion": "",
            "system_lines": {"r2v": prompt["system_line"]},
            "part_1": {"r2v": prompt["part_1"]},
            "part_2": {"r2v": prompt["part_2"].replace("{prompt}", "{scene}")},
        },
        "cases": [{"case": clip.case, "seed": clip.seed, "scene": case["prompt"], "detail": ""}],
    }
    inner = bernini_plan.Clip(clip.clip_id, clip.case, "r2v", clip.seed, clip.frames)
    graph = bernini_graphs.build_graph(adapted, inner)
    graph["9"]["inputs"]["image"] = name_of(clip.case, "picture")
    graph["20"]["inputs"]["filename_prefix"] = f"video/cont5_{clip.clip_id}"

    loads = []
    for offset, index in enumerate(arm["held_lead"]):
        node = str(40 + offset)
        graph[node] = {
            "class_type": "LoadImage",
            "inputs": {"image": name_of(clip.case, f"lead{index:02d}")},
        }
        loads.append(node)
    frames = loads[0]
    for offset, node in enumerate(loads[1:]):
        batch = str(50 + offset)
        graph[batch] = {
            "class_type": "ImageBatch",
            "inputs": {"image1": _link(frames), "image2": _link(node)},
        }
        frames = batch
    graph["60"] = {
        "class_type": "VAEEncode",
        "inputs": {"pixels": _link(frames), "vae": _link("2")},
    }
    for node, model in (("61", "5"), ("62", "6")):
        graph[node] = {
            "class_type": HOLD_CLASS,
            "inputs": {"model": _link(model), "held": _link("60")},
        }
    graph["16"]["inputs"]["model"] = _link("61")
    graph["17"]["inputs"]["model"] = _link("62")
    if setting == SETTING_B:
        graph["12"]["inputs"]["source_video"] = _link(frames)
    return graph


# ------------------------------------------------------------------ compiled product specs


def _compile(spec: Any, request: Any) -> Graph:
    from src.video.workflow_compiler import WorkflowCompiler

    return dict(WorkflowCompiler().compile(spec, request).to_dict()["backend_payload"]["prompt"])


def _request(
    clip: plan_mod.Clip, stage_config: dict, image: str, prompt: str, negative: str
) -> Any:
    from src.video.video_backend_types import VideoExecutionRequest

    return VideoExecutionRequest(
        backend_id="comfy",
        stage_name="video",
        stage_config=stage_config,
        output_dir=Path("cont5"),
        input_image_path=Path(image),
        prompt=prompt,
        negative_prompt=negative,
        job_id=f"cont5_{clip.clip_id}",
    )


def _dimensions(plan: Mapping[str, Any]) -> dict[str, int]:
    return {"width": int(plan["size"][0]), "height": int(plan["size"][1])}


def continue_graph(plan: Mapping[str, Any], clip: plan_mod.Clip, image: str | None = None) -> Graph:
    """Today's Continue from the redrawn frame, or from ``image`` (saves frames, not a video file)."""

    from src.video.workflow_catalog_wan_a14b import (
        WAN_A14B_DEFAULT_NEGATIVE,
        build_wan_a14b_full_picture_ck_spec,
    )

    case = plan_mod.case_of(plan, clip.case)
    stage_config = {
        "seed": clip.seed,
        "frame_count": clip.frames,
        "source_preparation": {"target_dimensions": _dimensions(plan)},
    }
    request = _request(
        clip,
        stage_config,
        image or name_of(clip.case, "redrawn"),
        case["prompt"],
        WAN_A14B_DEFAULT_NEGATIVE,
    )
    return _compile(build_wan_a14b_full_picture_ck_spec(), request)


def animate_spec(plan: Mapping[str, Any]) -> Any:
    from src.video.workflow_catalog_wan_animate2 import build_wan_animate2_specs

    wanted = tuple(plan["arms"]["motion"]["workflow"])
    for spec in build_wan_animate2_specs():
        if (spec.workflow_id, spec.workflow_version) == wanted:
            return spec
    raise KeyError(f"the catalog has no workflow {wanted}")


def motion_graph(
    plan: Mapping[str, Any], clip: plan_mod.Clip, reference: str | None = None
) -> Graph:
    """The motion-driven clip; ``reference`` names an upload other than the original picture."""

    from src.video.workflow_catalog_wan_animate2 import WAN_ANIMATE2_DEFAULT_NEGATIVE

    arm, case = plan["arms"]["motion"], plan_mod.case_of(plan, clip.case)
    stage_config = {
        "seed": clip.seed,
        "frame_count": clip.frames,
        # the node's own default: the motion prompt is the prompt
        "operator_controls": {
            "pose_prompt": case["prompt"],
            **{key: float(value) for key, value in arm["controls"].items()},
        },
        "pose_video_path": name_of(case["driver"], "driver", ".mp4"),
        "source_preparation": {
            "target_dimensions": _dimensions(plan),
            "prepared_image_path": reference or name_of(clip.case, "picture"),
        },
    }
    request = _request(
        clip,
        stage_config,
        name_of(clip.case, "handoff"),
        case["prompt"],
        WAN_ANIMATE2_DEFAULT_NEGATIVE,
    )
    return _compile(animate_spec(plan), request)


# ------------------------------------------------------------------ the redraw's still edit


def edit_graph(plan: Mapping[str, Any], case_name: str) -> Graph:
    edit, models = plan["arms"]["redraw"]["edit"], plan["models"]
    case = plan_mod.case_of(plan, case_name)
    return build_qwen_edit_graph(
        unet=models["qwen_unet"]["filename"],
        clip=models["qwen_text_encoder"]["filename"],
        vae=models["qwen_vae"]["filename"],
        lora=models["qwen_lora"]["filename"],
        images=[name_of(case_name, "handoff_large"), name_of(case_name, "picture")],
        prompt=plan["arms"]["redraw"]["edit_prompt"],
        seed=int(case["seed"]),
        width=int(edit["width"]),
        height=int(edit["height"]),
        prefix=f"cont5/edit_{case_name}",
        steps=int(edit["steps"]),
        cfg=float(edit["cfg"]),
        sampler=edit["sampler"],
        scheduler=edit["scheduler"],
        shift=float(edit["shift"]),
        cfg_norm=float(edit["cfg_norm"]),
        lora_strength=float(edit["lora_strength"]),
        negative=edit["negative"],
        latent="empty",
    )


def build_graph(plan: Mapping[str, Any], clip: plan_mod.Clip, setting: str = SETTING_A) -> Graph:
    """The graph that makes the clip itself (the redraw arm's still edit is ``edit_graph``).

    ``setting`` matters for the hold arm only.
    """

    if clip.arm == "bernini_hold":
        return bernini_graph(plan, clip, setting)
    builders = {"redraw": continue_graph, "motion": motion_graph}
    return builders[clip.arm](plan, clip)
