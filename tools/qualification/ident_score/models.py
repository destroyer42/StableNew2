"""The real detector: three hash-pinned buffalo_l ONNX files on the CPU.

Only ``det_10g`` (detection), ``w600k_r50`` (embedding) and ``1k3d68`` (3D landmarks, for head angle) are loaded, each after
its size and SHA-256 match the pins in ``src.assets.controlnet_identity``. ``FaceAnalysis`` is deliberately not used: it loads
every file in the folder and downloads a missing pack. Nothing here downloads and no pickle is loaded, including insightface's
``meanshape_68.pkl``; head angle therefore comes from the landmarks' own left-right and eyes-to-mouth axes.

onnxruntime, insightface and OpenCV are imported inside :func:`load_detector` only (the Forge venv has them).
"""

from __future__ import annotations

import hashlib
import math
import os
from pathlib import Path
from typing import Any

import numpy as np

from src.assets.controlnet_identity import IDENTITY_MODELS, ROOT_FORGE_INSIGHTFACE, PinnedFile
from tools.qualification.ident_score.score import Detector, Face

#: insightface's data folder inside the managed Forge (it holds ``models/buffalo_l``).
DEFAULT_DATA_DIR = (
    Path(os.environ.get("LOCALAPPDATA", ""))
    / "StableNew/Forge/neo-d70373eb/data/models/insightface"
)
DETECTION = "det_10g.onnx"
RECOGNITION = "w600k_r50.onnx"
LANDMARKS = "1k3d68.onnx"
USED_FILES = (DETECTION, RECOGNITION, LANDMARKS)
DET_SIZE = (640, 640)
DET_THRESHOLD = 0.5

#: Degrees added to the eyes-to-mouth pitch: a mouth sits further forward than the eyes, so the raw axis is tilted.
#: Matched against insightface's mean-shape pitch on 16 generated pictures (LORA-ID-01A).
PITCH_OFFSET = -16.5

# Left/right partners in the 68-point layout, image-left first for a frontal face.
_PAIRS = (
    [(i, 16 - i) for i in range(8)]
    + [(17, 26), (18, 25), (19, 24), (20, 23), (21, 22), (31, 35), (32, 34)]
    + [(36, 45), (37, 44), (38, 43), (39, 42), (40, 47), (41, 46)]
    + [(48, 54), (49, 53), (50, 52), (59, 55), (58, 56), (60, 64), (61, 63), (67, 65)]
)


class ModelRefused(RuntimeError):
    """A model file is missing or is not the pinned one; nothing was loaded."""


def pinned_files() -> dict[str, PinnedFile]:
    pins = {
        item.relative.removeprefix("buffalo_l/"): item
        for model in IDENTITY_MODELS.values()
        for item in model.files
        if item.root == ROOT_FORGE_INSIGHTFACE and item.relative.startswith("buffalo_l/")
    }
    return {name: pins[name] for name in USED_FILES}


def verify_models(data_dir: Path, pins: dict[str, PinnedFile] | None = None) -> dict[str, Path]:
    """The path of every file that will be loaded, once all of them match their pins."""
    paths: dict[str, Path] = {}
    for name, pin in (pins or pinned_files()).items():
        path = Path(data_dir) / "models" / pin.relative
        if not path.is_file():
            raise ModelRefused(f"{name}: missing at {path} (this tool never downloads)")
        if path.stat().st_size != pin.size:
            raise ModelRefused(f"{name}: size differs from the pinned file")
        with path.open("rb") as handle:
            digest = hashlib.file_digest(handle, "sha256").hexdigest()
        if digest != pin.sha256:
            raise ModelRefused(f"{name}: SHA-256 differs from the pinned file")
        paths[name] = path
    return paths


def head_angles(points: np.ndarray[Any, Any]) -> tuple[float, float]:
    """``(yaw, pitch)`` in degrees of 68 landmarks ``(x, y, z)`` in image axes; signs as insightface's ``pose``."""
    across = np.sum([points[b] - points[a] for a, b in _PAIRS], axis=0)
    across = across / np.linalg.norm(across)
    down = points[48:68].mean(axis=0) - points[36:48].mean(axis=0)
    down = down - across * float(np.dot(down, across))
    down = down / np.linalg.norm(down)
    forward = np.cross(across, down)
    # The landmark network's depth runs the other way to insightface's mean shape, hence the signs on z.
    yaw = math.atan2(across[2], math.hypot(across[0], across[1]))
    pitch = math.atan2(-down[2], forward[2])
    return math.degrees(yaw), math.degrees(pitch) + PITCH_OFFSET


def load_detector(data_dir: Path | None = None, *, threads: int = 4) -> Detector:
    """Verify, then load the three files with the CPU provider and at most ``threads`` threads."""
    paths = verify_models(data_dir or DEFAULT_DATA_DIR)

    import cv2
    import onnxruntime
    from insightface.model_zoo.arcface_onnx import ArcFaceONNX
    from insightface.model_zoo.scrfd import SCRFD
    from insightface.utils import face_align

    cv2.setNumThreads(threads)
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = threads
    options.inter_op_num_threads = 1

    def session(name: str) -> Any:
        return onnxruntime.InferenceSession(
            str(paths[name]), sess_options=options, providers=["CPUExecutionProvider"]
        )

    detection = SCRFD(model_file=str(paths[DETECTION]), session=session(DETECTION))
    detection.prepare(0, input_size=DET_SIZE, det_thresh=DET_THRESHOLD)
    recognition = ArcFaceONNX(model_file=str(paths[RECOGNITION]), session=session(RECOGNITION))
    landmarks = session(LANDMARKS)
    landmark_input = landmarks.get_inputs()[0]
    side = int(landmark_input.shape[2])

    def angles(image: np.ndarray[Any, Any], box: np.ndarray[Any, Any]) -> tuple[float, float]:
        width, height = box[2] - box[0], box[3] - box[1]
        centre = (box[2] + box[0]) / 2, (box[3] + box[1]) / 2
        aligned, matrix = face_align.transform(
            image, centre, side, side / (max(width, height) * 1.5), 0
        )
        # This pinned file normalises inside the graph: the input is raw RGB (mean 0, std 1).
        blob = cv2.dnn.blobFromImage(aligned, 1.0, (side, side), (0, 0, 0), swapRB=True)
        points = landmarks.run(None, {landmark_input.name: blob})[0][0].reshape((-1, 3))[-68:]
        points[:, :2] += 1
        points *= side // 2
        return head_angles(face_align.trans_points(points, cv2.invertAffineTransform(matrix)))

    def detect(image: np.ndarray[Any, Any]) -> list[Face]:
        boxes, keypoints = detection.detect(image, max_num=0, metric="default")
        faces: list[Face] = []
        for index, row in enumerate(boxes):
            crop = face_align.norm_crop(image, landmark=keypoints[index], image_size=112)
            yaw, pitch = angles(image, row[:4])
            x0, y0, x1, y1 = (float(v) for v in row[:4])
            faces.append(
                Face(
                    (x0, y0, x1, y1), recognition.get_feat(crop).ravel(), yaw, pitch, float(row[4])
                )
            )
        return faces

    return detect
