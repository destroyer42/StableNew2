"""ZIMAGE-POSE-LITE-ON: the lite pose guide for Z-Image Turbo on ComfyUI (pure but for reading the frozen map).

One pose map, rendered beforehand, guides a text-to-image picture through the core ``ZImageFunControlnet`` node with the
pinned lite Fun ControlNet Union file. It is the slot's ordinary Pose / Body Position unit: Z-Image has one pose guide,
so no ControlNet model is chosen, and the node has no start, end or control mode, so anything but the defaults is
refused. Rated on 24 December 2026: passed at strength 1.0, failed at 0.65.

The rating ran at 8 steps through ``KSampler``; jobs here keep the profile's own locked recipe (9 steps).
"""

from __future__ import annotations

import io
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.conditioning.controlnet import SLOT_FIELD, FrozenControlNet
from src.conditioning.openpose import (
    DEFAULT_CONTROL_MODE,
    DEFAULT_GUIDANCE_END,
    DEFAULT_GUIDANCE_START,
    OpenPoseSelection,
)
from src.conditioning.openpose_snapshot import FrozenOpenPose, verify_frozen
from src.image_backends.comfy_image_readiness import _input_options, comfy_model_folders
from src.image_backends.comfy_klein_graphs import _n
from src.image_backends.comfy_qwen_image_assets import ComfyModelAsset
from src.image_backends.comfy_zimage_profile import ZImageComfyProfileError

MODEL_FOLDER = "model_patches"
POSE_MODEL = ComfyModelAsset(
    "model_patch",
    MODEL_FOLDER,
    "Z-Image-Turbo-Fun-Controlnet-Union-2.1-lite-2602-8steps.safetensors",
    2_016_627_488,
    "3ea098db9bd145be525c7e2366920b6d76c5ffd46b3d7aa8169bbc943fdaee35",
)
RATED_STRENGTH = 1.0
NODE_CLASSES = ("LoadImage", "ModelPatchLoader", "ZImageFunControlnet")
GRAPH_SUFFIX = "_pose"


def pose_unit_problems(settings: OpenPoseSelection) -> list[str]:
    """What the pose node cannot do, for one authored or frozen unit."""

    problems = []
    if (settings.guidance_start, settings.guidance_end) != (
        DEFAULT_GUIDANCE_START,
        DEFAULT_GUIDANCE_END,
    ):
        problems.append("the pose guide runs the whole picture; set guidance to 0 and 1")
    if settings.control_mode != DEFAULT_CONTROL_MODE:
        problems.append(f"the pose guide has no control mode; choose '{DEFAULT_CONTROL_MODE}'")
    return problems


def frozen_pose_unit(config: Any) -> FrozenOpenPose | None:
    """The one pose map a Z-Image job froze, or ``None``; refuses any other conditioning rather than drop it."""

    if not isinstance(config, Mapping):
        return None
    if config.get("controlnet_openpose"):
        raise ZImageComfyProfileError(
            "Z-Image takes its pose from a Pose / Body Position unit; open the pack and save it again"
        )
    raw = config.get(SLOT_FIELD)
    if raw is None:
        return None
    units = FrozenControlNet.from_config(raw).units
    if len(units) != 1 or units[0].modality != "openpose":
        raise ZImageComfyProfileError("Z-Image takes exactly one Pose / Body Position unit")
    image = units[0].image
    if image.model != POSE_MODEL.filename:
        raise ZImageComfyProfileError(f"Z-Image's pose guide is {POSE_MODEL.filename} only")
    problems = pose_unit_problems(
        OpenPoseSelection(
            asset=image.asset,
            guidance_start=image.guidance_start,
            guidance_end=image.guidance_end,
            control_mode=image.control_mode,
        )
    )
    if problems:
        raise ZImageComfyProfileError("; ".join(problems))
    return image


def without_compiled_pose(config: Mapping[str, Any]) -> Mapping[str, Any]:
    """``config`` without a Z-Image pose unit the compiler froze (nothing else is taken out)."""

    try:
        pose = frozen_pose_unit(config)
    except ValueError:
        return config
    if pose is None:
        return config
    return {key: value for key, value in config.items() if key != SLOT_FIELD}


def require_pose_file() -> str:
    """The pose guide file ComfyUI will load, checked by name and size (no hashing); refuses when it is not there."""

    folders = comfy_model_folders((MODEL_FOLDER,))
    for root in folders.get(MODEL_FOLDER, ()):
        path = Path(root) / POSE_MODEL.filename
        if path.is_file() and path.stat().st_size == POSE_MODEL.size:
            return str(path)
    raise ZImageComfyProfileError(
        f"ComfyUI cannot run the Z-Image pose guide: {POSE_MODEL.filename} is not in its models/{MODEL_FOLDER} "
        "folder at the expected size (StableNew never downloads it)"
    )


@dataclass(frozen=True, slots=True)
class PreparedPoseMap:
    """The map at the picture's size, as it is uploaded."""

    data: bytes
    upload_name: str


def prepare_pose_map(image: FrozenOpenPose, width: int, height: int) -> PreparedPoseMap:
    """Fit the verified snapshot to the picture by the unit's resize mode (the node itself would only crop)."""

    from PIL import Image

    with Image.open(io.BytesIO(verify_frozen(image))) as opened:
        source = opened.convert("RGB")
    if image.resize_mode == "Just Resize":
        fitted = source.resize((width, height), Image.Resampling.LANCZOS)
    else:
        pick = max if image.resize_mode == "Crop and Resize" else min
        scale = pick(width / source.width, height / source.height)
        size = (max(1, round(source.width * scale)), max(1, round(source.height * scale)))
        scaled = source.resize(size, Image.Resampling.LANCZOS)
        fitted = Image.new("RGB", (width, height))  # a pose map's background is black
        fitted.paste(scaled, ((width - size[0]) // 2, (height - size[1]) // 2))
    out = io.BytesIO()
    fitted.save(out, format="PNG")
    name = f"stablenew_pose_{image.asset_sha256[:24]}_{width}x{height}_{image.resize_mode[0].lower()}.png"
    return PreparedPoseMap(out.getvalue(), name)


def with_pose(
    graph: Mapping[str, Mapping[str, Any]], *, picture: str, model_name: str, strength: float
) -> dict[str, dict[str, Any]]:
    """The text-to-image graph with the guider's model patched by the pose guide."""

    result = {key: {**node, "inputs": dict(node["inputs"])} for key, node in graph.items()}
    result["50"] = _n("LoadImage", image=picture)
    result["51"] = _n("ModelPatchLoader", name=model_name)
    result["52"] = _n(
        "ZImageFunControlnet",
        model=["4", 0],
        model_patch=["51", 0],
        vae=["3", 0],
        strength=float(strength),
        image=["50", 0],
    )
    result["6"]["inputs"]["model"] = ["52", 0]
    return result


def pose_probe(object_info: Any) -> list[str]:
    if not isinstance(object_info, Mapping):
        return ["ComfyUI returned no node information"]
    problems = [f"ComfyUI has no '{kind}' node" for kind in NODE_CLASSES if kind not in object_info]
    if "ModelPatchLoader" in object_info and POSE_MODEL.filename not in _input_options(
        object_info, "ModelPatchLoader", "name"
    ):
        problems.append(f"ComfyUI does not list the pose guide {POSE_MODEL.filename}")
    return problems
