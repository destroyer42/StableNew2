"""EYE-REPAIR-PASS: what the eye repair needs from ComfyUI beside the face pass's redraw: the enlarged face.

One small graph runs the 4x-UltraSharp upscaler over the square around a face and brings it to the redraw size. The file
is found in ComfyUI's own upscaler folders by its SHA-256 (it goes by several names); it is never downloaded.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from src.image_backends.comfy_image_graphs import SAVE_NODE_ID, canonical_sha256
from src.pipeline.eye_repair import REDRAW_SIDE, SWITCH_LABEL

if TYPE_CHECKING:
    from PIL import Image

    from src.pipeline.eye_repair import FaceEyes

FOLDER_KIND = "upscale_models"
#: 4x-UltraSharp, the file the recipe was rated with (also pinned in ``config/managed_forge_runtime.json``).
UPSCALER_SHA256 = "a5812231fc936b42af08a5edba784195495d303d5b3248c24489ef0c4021fe01"
_NAME_PART = "ultrasharp"
_SUFFIXES = (".pth", ".pt", ".safetensors")
GRAPH_ID = "eye_enlarge"
GRAPH_VERSION = "1.0.0"


@dataclass(frozen=True, slots=True)
class Upscaler:
    comfy_name: str
    path: str


def _folders() -> Mapping[str, Sequence[Path]]:
    from src.image_backends.comfy_image_readiness import comfy_model_folders

    return comfy_model_folders((FOLDER_KIND,))


def find_upscaler(
    folders: Callable[[], Mapping[str, Sequence[Path]]] | None = None,
) -> Upscaler:
    """The upscaler file ComfyUI can load; refuses when there is none."""

    from src.image_backends.comfy_face_pass import FacePassError
    from src.image_backends.comfy_image_readiness import cached_sha256

    try:
        for root in dict.fromkeys(Path(item) for item in (folders or _folders)()[FOLDER_KIND]):
            if not root.is_dir():
                continue
            for path in sorted(root.rglob("*")):
                named = path.suffix.lower() in _SUFFIXES and _NAME_PART in path.stem.lower()
                if named and path.is_file() and cached_sha256(path) == UPSCALER_SHA256:
                    return Upscaler(path.relative_to(root).as_posix(), str(path))
    except (OSError, ValueError) as exc:
        raise FacePassError(
            f"{SWITCH_LABEL} cannot look for its upscaler, because ComfyUI's model folders cannot be read: {exc}"
        ) from exc
    raise FacePassError(
        f"{SWITCH_LABEL} needs the 4x-UltraSharp upscaler, and ComfyUI has no such file in its {FOLDER_KIND} "
        "folders. StableNew does not download it: put the file there, or add its folder to ComfyUI's "
        f"extra_model_paths.yaml. Or switch {SWITCH_LABEL} off."
    )


def find_eyes(picture: Image.Image) -> list[FaceEyes]:
    """The faces of a picture with their eye points, the largest first (YuNet, on the CPU)."""

    import numpy as np

    from src.pipeline.eye_repair import FaceEyes
    from src.review.face_quality import find_faces

    rows = find_faces(np.asarray(picture.convert("RGB"))[:, :, ::-1].copy())
    return [
        FaceEyes(
            box=(float(row[0]), float(row[1]), float(row[2]), float(row[3])),
            score=float(row[14]),
            eyes=((float(row[4]), float(row[5])), (float(row[6]), float(row[7]))),
        )
        for row in rows
    ]


def build_graph(*, image: str, upscaler: str, prefix: str) -> dict[str, dict[str, Any]]:
    def node(kind: str, **inputs: Any) -> dict[str, Any]:
        return {"class_type": kind, "inputs": inputs}

    return {
        "1": node("LoadImage", image=image),
        "2": node("UpscaleModelLoader", model_name=upscaler),
        "3": node("ImageUpscaleWithModel", upscale_model=["2", 0], image=["1", 0]),
        "4": node(
            "ImageScale",
            image=["3", 0],
            upscale_method="lanczos",
            width=REDRAW_SIDE,
            height=REDRAW_SIDE,
            crop="disabled",
        ),
        SAVE_NODE_ID: node("SaveImage", images=["4", 0], filename_prefix=prefix),
    }


def graph_reference() -> dict[str, str]:
    template = build_graph(image="<image>", upscaler="<upscaler>", prefix="<prefix>")
    return {
        "graph_id": GRAPH_ID,
        "version": GRAPH_VERSION,
        "template_sha256": canonical_sha256(template),
    }


def listed_name(info: Any, upscaler: Upscaler) -> tuple[str, list[str]]:
    """The upscaler's name as the running ComfyUI lists it, and what stops the graph from running on it."""

    from src.image_backends.comfy_image_readiness import listed_option

    if not isinstance(info, Mapping):
        return upscaler.comfy_name, ["ComfyUI returned no node information"]
    graph = build_graph(image="image", upscaler=upscaler.comfy_name, prefix="probe")
    problems = [
        f"ComfyUI has no '{kind}' node (the pinned runtime provides it)"
        for kind in sorted({node["class_type"] for node in graph.values()})
        if kind not in info
    ]
    found = listed_option(info, "UpscaleModelLoader", "model_name", upscaler.comfy_name)
    if found is None:
        problems.append(f"ComfyUI does not list the upscaler '{upscaler.comfy_name}'")
    return found or upscaler.comfy_name, problems


__all__ = [
    "FOLDER_KIND",
    "UPSCALER_SHA256",
    "Upscaler",
    "build_graph",
    "find_eyes",
    "find_upscaler",
    "graph_reference",
    "listed_name",
]
