"""The pose-map library for CNET-POSE-QUAL: drawn maps (the "Make pose set" renderer) and maps made from output pictures.

Everything is saved into the app's OpenPose library (``<webui root>/models/OpenPose/poseset-qual/``) under the ``poseset-qual-``
prefix, with ``poseset-qual-index.json`` listing each map (source kind, size, skeleton, keypoints). Drawn maps use
``pose_draw.draw``, the function ``make_pose_set`` calls, so the pixels equal what the dialog makes (a test checks it). Maps from
pictures use the app's own ``ReferenceMapService`` ("Create map from image") and ``library.save_map``. Pictures are chosen by
file size and by DWPose's own keypoints (one person, whole body inside the frame); nobody looks at them and no file or report
describes one. Existing library files are never changed, renamed or deleted.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import numpy as np

FOLDER = "poseset-qual"
PREFIX = "poseset-qual-"
INDEX_NAME = f"{PREFIX}index.json"
SIZES = ((832, 1216), (1216, 832), (1024, 1024))  # SDXL sizes
BODIES = ("stand", "apose", "wave", "walk", "seated", "threeq")
#: Extra angled drawings at 832x1216: (body, yaw).
ANGLED = (("wave", 30), ("stand", -30), ("threeq", 45), ("walk", -30))
#: The maps the GPU run uses: the six bodies at 832x1216, one square drawing, then pictures (see ``mark_qual``).
QUAL_DRAWN_PORTRAIT = BODIES
QUAL_DRAWN_SQUARE = (("seated", 0),)
IMAGE_MAPS_PER_SIZE = {(832, 1216): 2, (1024, 1024): 1}
#: OpenPose-18 body order built from COCO-WholeBody indices; 17 stands for the neck (mean of the two shoulders).
OPENPOSE_FROM_COCO = (0, 17, 6, 8, 10, 5, 7, 9, 12, 14, 16, 11, 13, 15, 2, 1, 4, 3)
NECK, R_HIP, R_KNEE, R_ANKLE, L_HIP, L_KNEE, L_ANKLE = 1, 8, 9, 10, 11, 12, 13
SCORE_MIN = 0.5
MIN_HEIGHT_FRACTION = 0.6
MAX_WIDTH_FRACTION = 0.85
SKIP_PARTS = ("video", "clip", "frame", "movie", "animatediff", "best examples")


def map_id_drawn(body: str, yaw: int, size: tuple[int, int]) -> str:
    angle = "" if yaw == 0 else f"-yaw{'m' if yaw < 0 else ''}{abs(yaw)}"
    return f"d-{body}{angle}-{size[0]}x{size[1]}"


def library_folder(root: Path) -> Path:
    return Path(root) / FOLDER


def body18(person: Any) -> tuple[np.ndarray, np.ndarray]:
    """``(18 x 2 points, 18 scores)`` in OpenPose order for one DWPose ``PosePerson`` (neck derived)."""

    points = np.vstack([person.points[:17], (person.points[5] + person.points[6]) / 2.0])
    scores = np.concatenate([person.scores[:17], [min(person.scores[5], person.scores[6])]])
    order = list(OPENPOSE_FROM_COCO)
    return points[order], scores[order]


def is_full_body(person: Any, width: int, height: int) -> bool:
    """Whole body in the frame: neck, hips, knees and ankles confident and inside, tall enough, not wider than the frame."""

    points, scores = body18(person)
    needed = (NECK, R_HIP, R_KNEE, R_ANKLE, L_HIP, L_KNEE, L_ANKLE)
    if any(scores[i] < SCORE_MIN for i in needed):
        return False
    shown = points[[i for i in range(18) if scores[i] >= SCORE_MIN]]
    if len(shown) < 14:
        return False
    if not ((shown[:, 0] >= 0).all() and (shown[:, 0] < width).all() and (shown[:, 1] >= 0).all()):
        return False
    if (shown[:, 1] >= height).any():
        return False
    span_y = float(shown[:, 1].max() - shown[:, 1].min())
    span_x = float(shown[:, 0].max() - shown[:, 0].min())
    return span_y >= MIN_HEIGHT_FRACTION * height and span_x <= MAX_WIDTH_FRACTION * width


def _sha_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _entry_from_png(
    root: Path,
    name: str,
    *,
    kind: str,
    detail: str,
    keypoints: Sequence[Sequence[float]],
    source: str,
) -> dict[str, Any]:
    from src.conditioning.openpose_library import validate_image_bytes

    path = library_folder(root) / name
    data = path.read_bytes()
    width, height, _ = validate_image_bytes(data)
    return {
        "map_id": "",
        "kind": kind,
        "detail": detail,
        "source": source,
        "width": width,
        "height": height,
        "identity": f"{FOLDER}/{name}",
        "sha256": hashlib.sha256(data).hexdigest(),
        "keypoints": [[round(float(v), 2) for v in point] for point in keypoints],
        "qual": False,
    }


def _write_png(path: Path, image: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    image.save(temporary, format="PNG")
    os.replace(temporary, path)


def build_drawn(root: Path) -> list[dict[str, Any]]:
    """Draw the bodies at the three SDXL sizes, plus angled variants at 832x1216, with the "Make pose set" renderer."""

    from src.conditioning import pose_draw

    wanted: list[tuple[str, int, tuple[int, int]]] = [
        (body, 0, size) for size in SIZES for body in BODIES
    ]
    wanted += [(body, yaw, SIZES[0]) for body, yaw in ANGLED]
    entries = []
    for body, yaw, size in wanted:
        map_id = map_id_drawn(body, yaw, size)
        image = pose_draw.draw(body, yaw, 0, size)
        _write_png(library_folder(root) / f"{PREFIX}{map_id}.png", image)
        sx, sy = size[0] / pose_draw.BASE_SIZE[0], size[1] / pose_draw.BASE_SIZE[1]
        points = [
            [min(x * sx, size[0] - 0.001), min(y * sy, size[1] - 0.001), 1.0]
            for x, y in pose_draw.keypoints(body, yaw, 0)
        ]
        entry = _entry_from_png(
            root,
            f"{PREFIX}{map_id}.png",
            kind="drawn",
            detail=f"{body} yaw{yaw} (Make pose set renderer)",
            keypoints=points,
            source="pose_draw",
        )
        entry["map_id"] = map_id
        entries.append(entry)
    return entries


def candidates_by_size(
    output_root: Path, sizes: Sequence[tuple[int, int]], limit: int
) -> dict[tuple[int, int], list[Path]]:
    """Pictures of each exact size under ``output_root`` in ONE walk (headers only).

    The walk visits folders in sorted order and stops once every size has ``limit`` pictures, so a large output folder
    is not read through twice; each size's pictures come back in a stable pseudo-random (hash) order.
    """

    from PIL import Image

    found: dict[tuple[int, int], list[Path]] = {size: [] for size in sizes}
    for folder, dirs, files in os.walk(output_root):
        dirs.sort()
        if any(part in folder.lower() for part in SKIP_PARTS):
            continue
        for name in sorted(files):
            if not name.lower().endswith(".png"):
                continue
            path = Path(folder) / name
            try:
                with Image.open(path) as image:
                    size = image.size
            except (OSError, ValueError):
                continue
            if size in found and len(found[size]) < limit:
                found[size].append(path)
        if all(len(paths) >= limit for paths in found.values()):
            break
    for paths in found.values():
        paths.sort(key=lambda p: hashlib.sha256(str(p).encode()).hexdigest())
    return found


def candidate_pictures(output_root: Path, size: tuple[int, int], limit: int) -> list[Path]:
    """Pictures of exactly ``size`` under ``output_root`` (see ``candidates_by_size``), at most ``limit``."""

    return candidates_by_size(output_root, [size], limit)[size]


def _default_context() -> Any:
    from src.assets import AssetRegistry
    from src.conditioning.reference_map.providers import Context, bounded_runner

    return Context(registry=AssetRegistry(), cancel=lambda: False, runner=bounded_runner)


def detect(images: Sequence[np.ndarray], context: Any | None = None) -> Any:
    """DWPose people of each RGB image (the app's contained worker)."""

    from src.conditioning.reference_map.providers import detect_keypoints

    return detect_keypoints(images, context or _default_context())


def pick_full_body(
    paths: Sequence[Path],
    wanted: int,
    *,
    detector: Callable[[Sequence[np.ndarray]], Any] | None = None,
    batch: int = 8,
) -> list[tuple[Path, Any]]:
    """The first ``wanted`` pictures (in the given order) that show exactly one whole-body person, with that person."""

    from PIL import Image

    run = detector or detect
    chosen: list[tuple[Path, Any]] = []
    for start in range(0, len(paths), batch):
        group = list(paths[start : start + batch])
        arrays = []
        for path in group:
            with Image.open(path) as image:
                arrays.append(np.asarray(image.convert("RGB")))
        found = run(arrays)
        for path, array, people in zip(group, arrays, found.people, strict=True):
            strong = [p for p in people if getattr(p, "detection_score", 1.0) >= 0.5]
            if len(strong) == 1 and is_full_body(strong[0], array.shape[1], array.shape[0]):
                chosen.append((path, strong[0]))
                if len(chosen) >= wanted:
                    return chosen
    return chosen


def build_from_images(
    root: Path,
    output_root: Path,
    *,
    detector: Callable[[Sequence[np.ndarray]], Any] | None = None,
    service: Any | None = None,
    wanted: dict[tuple[int, int], int] | None = None,
    candidates_per_size: int = 200,
) -> list[dict[str, Any]]:
    """Make maps from output pictures with "Create map from image" (``ReferenceMapService`` + ``save_map``)."""

    from src.assets import AssetRegistry
    from src.conditioning.openpose_library import library_root
    from src.conditioning.reference_map import library as map_library
    from src.conditioning.reference_map.contracts import MapRequest
    from src.conditioning.reference_map.service import ReferenceMapService

    service = service or ReferenceMapService(registry_factory=AssetRegistry)
    entries: list[dict[str, Any]] = []
    wanted = wanted or IMAGE_MAPS_PER_SIZE
    pool = candidates_by_size(output_root, list(wanted), candidates_per_size)
    for size, count in wanted.items():
        paths = pool[size]
        picked = pick_full_body(paths, count, detector=detector)
        for number, (path, person) in enumerate(picked, start=1):
            prepared = service.prepare(MapRequest(path, MODALITY))
            with tempfile.TemporaryDirectory(prefix="poseset-qual-") as staging:
                saved = map_library.save_map(prepared, staging)
                made = library_root(staging) / saved.identity
                name = f"{PREFIX}i-{size[0]}x{size[1]}-{number:02d}.png"
                target = library_folder(root) / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(made, target)
                sidecar = made.with_name(made.stem + map_library.SIDECAR_SUFFIX)
                if sidecar.is_file():
                    shutil.copyfile(
                        sidecar, target.with_name(target.stem + map_library.SIDECAR_SUFFIX)
                    )
            points, scores = body18(person)
            keypoints = [[*points[i], scores[i]] for i in range(18)]
            entry = _entry_from_png(
                root,
                name,
                kind="image",
                detail="made from an output picture (Create map from image)",
                keypoints=keypoints,
                source="reference_map_service",
            )
            entry["map_id"] = f"i-{size[0]}x{size[1]}-{number:02d}"
            entry["source_picture_sha256"] = prepared.source.file_sha256[:16]
            entries.append(entry)
    return entries


MODALITY = "openpose"


def mark_qual(entries: list[dict[str, Any]]) -> None:
    """Flag the maps the GPU run uses: six bodies at 832x1216, a square drawing, and every picture-made map."""

    wanted = {map_id_drawn(b, 0, SIZES[0]) for b in QUAL_DRAWN_PORTRAIT}
    wanted |= {map_id_drawn(b, y, SIZES[2]) for b, y in QUAL_DRAWN_SQUARE}
    for entry in entries:
        entry["qual"] = entry["map_id"] in wanted or entry["kind"] == "image"


def write_index(
    root: Path, entries: Sequence[dict[str, Any]], *, notes: Sequence[str] = ()
) -> Path:
    from src.utils.atomic_io import atomic_write_json

    path = library_folder(root) / INDEX_NAME
    atomic_write_json(
        path,
        {"study": "cnet-pose-qual", "prefix": PREFIX, "notes": list(notes), "maps": list(entries)},
        indent=1,
    )
    return path


def read_index(path: Path) -> list[dict[str, Any]]:
    return list(json.loads(Path(path).read_text(encoding="utf-8"))["maps"])


def qual_maps(entries: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """The GPU run's maps in a stable order: drawn first (index order), then pictures."""

    return [e for e in entries if e.get("qual")]


def check_canvas(entries: Sequence[dict[str, Any]]) -> list[str]:
    """Problems with the index: a drawn map whose size is not in its id, a file that no longer matches its hash."""

    problems = []
    for entry in entries:
        if entry["kind"] == "drawn" and not entry["map_id"].endswith(
            f"{entry['width']}x{entry['height']}"
        ):
            problems.append(
                f"{entry['map_id']}: canvas {entry['width']}x{entry['height']} differs from its name"
            )
    return problems
