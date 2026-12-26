"""Camera moves for Wan2.2 I2V-A14B with Uni3C (UNI3C-MORE-MOVES): the moves, their limits and the guide video.

Uni3C follows a guide video: the start picture, turned into points by the installed Depth Anything V2 Small model and seen
by a moving camera (``tools/qualification/camera_control`` rated dolly in, dolly out and truck left that way). Truck right
did not follow its own guide, so it runs as a truck left of the mirrored picture and the finished frames are mirrored
back. Camera coordinates are x right, y down, z forward; the first camera is the origin. Parts no point reaches stay
black. The depth model is read from disk, runs on the CPU and is never downloaded here.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from src.config.webui_root import resolve_webui_root
from src.video.depth_map_resolver import local_depth_model_dir
from src.video.frames_out import encode_frames_out

if TYPE_CHECKING:  # numpy and Pillow load when a guide is made: the compiler imports this module
    import numpy as np
    from PIL import Image

NEAR, FAR = 1.0, 2.0
VERTICAL_FOV_DEGREES = 50.0
#: Camera travel over the clip at "how far" 1, as a share of the distance to the subject (the rated trial's values).
DOLLY, TRUCK = 0.35, 0.25
DEPTH_MODEL_FOLDER = "depth-anything-v2-small-hf"

MOVE_CONTROL = "camera_move"
DISTANCE_CONTROL = "camera_distance"
SPEED_CONTROL = "camera_speed"
MIN_DISTANCE = 0.2
MIN_SPEED, MAX_SPEED = 1.0, 2.0


@dataclass(frozen=True)
class CameraMove:
    move_id: str
    label: str
    #: The most "how far" allows, and what an empty "how far" takes (UNI3C-MORE-MOVES limits, two pictures).
    maximum: float
    usual: float


MOVES: tuple[CameraMove, ...] = (
    CameraMove("dolly_in", "Dolly in", 1.0, 1.0),
    CameraMove("dolly_out", "Dolly out", 2.5, 1.0),
    CameraMove("truck_left", "Truck left", 0.65, 0.65),
    CameraMove("truck_right", "Truck right", 0.65, 0.65),
)
DEFAULT_MOVE = "dolly_out"
#: A move made as another move of the mirrored picture, with the finished frames mirrored back.
MIRRORED: Mapping[str, str] = {"truck_right": "truck_left"}
MIRROR_NODE = "ImageFlip"
_MIRROR_METHOD = "y-axis: horizontally"


def missing_depth_message() -> str:
    return (
        "A camera move needs the Depth Anything V2 Small model, which is not complete on this PC, and a job never "
        f"downloads it. Put it under <WebUI root>/models/StableNewAux/{DEPTH_MODEL_FOLDER}/ (Debug Hub, Model "
        "Resources names the files)."
    )


def depth_model_dir() -> Path | None:
    """The whole depth model on this PC: the Model Resources folder, else the Hugging Face cache.  File checks only."""

    root = resolve_webui_root()
    if root is not None:
        found = local_depth_model_dir(
            str(Path(root) / "models" / "StableNewAux" / DEPTH_MODEL_FOLDER)
        )
        if found is not None:
            return found
    return local_depth_model_dir()


def estimate_disparity(picture: Image.Image, model_dir: Path | None = None) -> np.ndarray:
    """Relative inverse depth (larger is nearer), the picture's size.  CPU only."""

    import numpy as np

    model_dir = model_dir or depth_model_dir()
    if model_dir is None:
        raise RuntimeError(missing_depth_message())
    import torch
    from transformers import AutoImageProcessor, AutoModelForDepthEstimation

    processor = AutoImageProcessor.from_pretrained(model_dir, local_files_only=True)
    model = AutoModelForDepthEstimation.from_pretrained(model_dir, local_files_only=True).eval()
    inputs = processor(images=picture.convert("RGB"), return_tensors="pt")
    with torch.no_grad():
        predicted = model(**inputs).predicted_depth
    sized = torch.nn.functional.interpolate(
        predicted.unsqueeze(1), size=picture.size[::-1], mode="bicubic", align_corners=False
    )
    return sized.squeeze().numpy().astype(np.float32)


def depth_from_disparity(disparity: np.ndarray) -> np.ndarray:
    """Depth between :data:`NEAR` and :data:`FAR` from a relative disparity (outliers clipped)."""

    import numpy as np

    low, high = np.percentile(disparity, (1, 99))
    share = np.clip((disparity - low) / max(float(high - low), 1e-6), 0.0, 1.0)
    return 1.0 / (1.0 / FAR + share * (1.0 / NEAR - 1.0 / FAR))


def pivot_of(depth: np.ndarray) -> float:
    """The distance to what is in the middle of the picture."""

    import numpy as np

    height, width = depth.shape
    return float(
        np.median(depth[height * 3 // 10 : height * 7 // 10, width * 3 // 10 : width * 7 // 10])
    )


def eased_share(index: int, count: int, speed: float = 1.0) -> float:
    """How much of the move frame ``index`` has made: eased in and out; faster moves arrive early and hold."""

    t = min(1.0, index / max(count - 1, 1) * speed)
    return t * t * (3 - 2 * t)


def camera_path(
    move: str, count: int, pivot: float, *, distance: float = 1.0, speed: float = 1.0
) -> list[tuple[np.ndarray, np.ndarray]]:
    """``(rotation, centre)`` of each frame for a dolly or a truck (rotation is camera to world)."""

    import numpy as np

    axis, travel = {
        "dolly_in": (2, DOLLY),
        "dolly_out": (2, -DOLLY),
        "truck_left": (0, -TRUCK),
        "truck_right": (0, TRUCK),
    }[move]
    path = []
    for index in range(count):
        centre = np.zeros(3)
        centre[axis] = travel * distance * pivot * eased_share(index, count, speed)
        path.append((np.eye(3), centre))
    return path


def render(
    colours: np.ndarray, depth: np.ndarray, rotation: np.ndarray, centre: np.ndarray
) -> np.ndarray:
    """The picture's points seen from a camera; nearer points cover farther ones, holes are black."""

    import numpy as np

    height, width = depth.shape
    focal = height / (2.0 * np.tan(np.radians(VERTICAL_FOV_DEGREES) / 2.0))
    u, v = np.meshgrid(np.arange(width), np.arange(height))
    points = np.stack(
        [(u - (width - 1) / 2) / focal * depth, (v - (height - 1) / 2) / focal * depth, depth],
        axis=-1,
    ).reshape(-1, 3)
    seen = (points - centre) @ rotation
    front = seen[:, 2] > 0.05
    seen, source = seen[front], colours.reshape(-1, 3)[front]
    x = seen[:, 0] / seen[:, 2] * focal + (width - 1) / 2
    y = seen[:, 1] / seen[:, 2] * focal + (height - 1) / 2
    # each point covers a 2x2 block, so a slightly enlarged view has no pin holes
    base_x, base_y = np.rint(x).astype(int), np.rint(y).astype(int)
    offsets = ((0, 0), (0, 1), (1, 0), (1, 1))
    px = np.concatenate([base_x + dx for dx, _ in offsets])
    py = np.concatenate([base_y + dy for _, dy in offsets])
    exact = np.repeat([1, 0, 0, 0], len(base_x))
    # written far to near, and at one depth a point's own pixel after its neighbours' blocks
    order = np.lexsort((exact, -np.tile(seen[:, 2], len(offsets))))
    px, py, source = px[order], py[order], np.tile(source, (len(offsets), 1))[order]
    inside = (px >= 0) & (px < width) & (py >= 0) & (py < height)
    out = np.zeros_like(colours)
    out[py[inside], px[inside]] = source[inside]
    return out


def write_guide_frames(
    picture: Image.Image,
    move: str,
    count: int,
    folder: Path,
    *,
    distance: float = 1.0,
    speed: float = 1.0,
    estimate: Callable[[Image.Image], np.ndarray] = estimate_disparity,
) -> list[Path]:
    """``count`` PNG frames of the move in ``folder``; the first is the picture itself."""

    import numpy as np
    from PIL import Image

    colours = np.asarray(picture.convert("RGB"))
    depth = depth_from_disparity(estimate(picture))
    folder.mkdir(parents=True, exist_ok=True)
    path = camera_path(move, count, pivot_of(depth), distance=distance, speed=speed)
    frames = []
    for index, (rotation, centre) in enumerate(path):
        shown = colours if index == 0 else render(colours, depth, rotation, centre)
        target = folder / f"{index:05d}.png"
        Image.fromarray(shown).save(target, compress_level=1)
        frames.append(target)
    return frames


def declared(spec: Any) -> Mapping[str, Any] | None:
    """The spec's ``camera_guide`` block ({mirror_image: [node, input], mirror_frames: [node, input]}), if it takes one."""

    block = (getattr(spec, "backend_defaults", None) or {}).get("camera_guide")
    return block if isinstance(block, Mapping) else None


def chosen_move(controls: Mapping[str, Any] | None) -> str:
    return str((controls or {}).get(MOVE_CONTROL) or DEFAULT_MOVE)


def make_guide_video(
    source: Path,
    controls: Mapping[str, Any],
    *,
    size: tuple[int, int],
    count: int,
    fps: int,
    output_dir: Path,
    stem: str,
    estimate: Callable[[Image.Image], np.ndarray] = estimate_disparity,
) -> Path:
    """The guide video of a job's frozen camera controls, at the clip's size and frame count."""

    from PIL import Image, ImageOps

    move = chosen_move(controls)
    known = {item.move_id: item for item in MOVES}
    distance = float(controls.get(DISTANCE_CONTROL) or known[move].usual)
    with Image.open(source) as opened:
        picture = ImageOps.fit(opened.convert("RGB"), size, Image.Resampling.LANCZOS)
    if move in MIRRORED:
        picture, move = ImageOps.mirror(picture), MIRRORED[move]
    folder = output_dir / "conditioning" / stem
    frames = write_guide_frames(
        picture,
        move,
        count,
        folder,
        distance=distance,
        speed=float(controls.get(SPEED_CONTROL) or MIN_SPEED),
        estimate=estimate,
    )
    record = encode_frames_out(
        frame_paths=frames,
        output_dir=folder.parent,
        stem=stem,
        fps=fps,
        expected_frame_count=count,
    )
    for frame in frames:
        frame.unlink(missing_ok=True)
    folder.rmdir()
    return Path(record.video_path).resolve()


def apply_mirror(
    spec: Any, prompt: Mapping[str, Any], controls: Mapping[str, Any] | None
) -> dict[str, Any]:
    """For a mirrored move, flip the picture on its way in and the frames on their way out; else the graph as it is."""

    graph = {node_id: dict(node) for node_id, node in prompt.items()}
    block = declared(spec)
    if block is None or chosen_move(controls) not in MIRRORED:
        return graph
    for name in ("mirror_image", "mirror_frames"):
        node_id, input_name = block[name]
        flip_id = f"{name}_{node_id}"
        inputs = dict(graph[node_id]["inputs"])
        graph[flip_id] = {
            "class_type": MIRROR_NODE,
            "inputs": {"image": inputs[input_name], "flip_method": _MIRROR_METHOD},
        }
        inputs[input_name] = [flip_id, 0]
        graph[node_id]["inputs"] = inputs
    return graph


__all__ = [
    "DEFAULT_MOVE",
    "DISTANCE_CONTROL",
    "DOLLY",
    "MAX_SPEED",
    "MIN_DISTANCE",
    "MIN_SPEED",
    "MIRRORED",
    "MIRROR_NODE",
    "MOVES",
    "MOVE_CONTROL",
    "SPEED_CONTROL",
    "TRUCK",
    "CameraMove",
    "apply_mirror",
    "camera_path",
    "chosen_move",
    "declared",
    "depth_from_disparity",
    "depth_model_dir",
    "eased_share",
    "estimate_disparity",
    "make_guide_video",
    "missing_depth_message",
    "pivot_of",
    "render",
    "write_guide_frames",
]
