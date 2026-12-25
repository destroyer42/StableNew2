"""CPU face and hand detection for the ComfyUI face pass (COMFY-FACEPASS, section 2).

The two detector files are the ones Forge uses, converted once to ONNX by ``tools/runtime/convert_face_detectors.py``.
``config/face_pass_detectors.json`` names them, pins both the source and the converted SHA-256 and says where the converted
files live: a folder under ``models/StableNewAux`` of the configured WebUI root, outside the repository. The app never
converts by itself and never downloads. A missing or changed file raises ``DetectorUnavailable`` with a reason code, so the
caller can refuse the pass with that reason.

A picture is resized so its long side is 640, padded to the next multiple of 32 with grey 114, scored, and the boxes are
mapped back to picture pixels. Nothing here draws a mask or changes a picture.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

from src.config.webui_root import resolve_webui_root

CONTRACT_PATH = Path(__file__).resolve().parents[2] / "config" / "face_pass_detectors.json"
CONTRACT_SCHEMA = "stablenew.face-pass-detectors.v1"
INPUT_SIZE = 640
STRIDE = 32
PAD_VALUE = 114
NMS_OVERLAP = 0.7
MAX_DETECTIONS = 300

REASON_UNSUPPORTED = "unsupported_detector"
REASON_NO_ROOT = "no_webui_root"
REASON_MISSING = "detector_missing"
REASON_MISMATCH = "detector_hash_mismatch"
REASON_RUNTIME = "detector_runtime_missing"
REASON_CONTRACT = "detector_contract_invalid"
REASON_OUTPUT = "detector_output_invalid"


class DetectorUnavailable(RuntimeError):
    """The pass cannot detect; ``reason`` is a stable code and the message says what to do."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class DetectorSpec:
    model: str
    source_sha256: str
    converted_name: str
    converted_sha256: str
    placement: str


@dataclass(frozen=True, slots=True)
class Detection:
    """One box as ``(x0, y0, x1, y1)`` in picture pixels, with its score."""

    box: tuple[float, float, float, float]
    score: float


@dataclass(frozen=True, slots=True)
class Geometry:
    """How a picture was fitted into the network input, so boxes can be mapped back."""

    width: int
    height: int
    gain: float
    left: int
    top: int
    #: What is subtracted when a box is mapped back. Forge takes it from the unrounded resized size, so it can be one
    #: input pixel more than ``left`` / ``top``, where the picture was really placed.
    back_left: int
    back_top: int
    input_width: int
    input_height: int


def load_specs(path: Path = CONTRACT_PATH) -> dict[str, DetectorSpec]:
    """The pinned detectors by the ``ad_model`` name they replace."""

    try:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
        if document["schema"] != CONTRACT_SCHEMA:
            raise ValueError("schema")
        placement = str(document["placement"])
        return {
            str(model): DetectorSpec(
                model=str(model),
                source_sha256=str(entry["source_sha256"]),
                converted_name=str(entry["converted_name"]),
                converted_sha256=str(entry["converted_sha256"]),
                placement=placement,
            )
            for model, entry in document["detectors"].items()
        }
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise DetectorUnavailable(
            REASON_CONTRACT, "The face detector contract cannot be read."
        ) from exc


def read_verified_model(spec: DetectorSpec, webui_root: Path | str | None = None) -> bytes:
    """The converted file's bytes, only when they have the pinned SHA-256.

    The session is built from these bytes, so the file cannot change between the check and the use.
    """

    root = resolve_webui_root(webui_root)
    if root is None:
        raise DetectorUnavailable(
            REASON_NO_ROOT, "No WebUI folder is configured, so the face detector cannot be found."
        )
    path = root / spec.placement / spec.converted_name
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise DetectorUnavailable(
            REASON_MISSING,
            f"The converted detector {spec.converted_name} is missing from {spec.placement} in the WebUI folder. "
            "It is made once with tools/runtime/convert_face_detectors.py; the app never converts or downloads it.",
        ) from exc
    if hashlib.sha256(data).hexdigest() != spec.converted_sha256:
        raise DetectorUnavailable(
            REASON_MISMATCH,
            f"The converted detector {spec.converted_name} does not have its pinned SHA-256; it is refused.",
        )
    return data


@lru_cache(maxsize=16)
def _verified(spec: DetectorSpec, root: Path, size: int, mtime_ns: int) -> bool:
    """``read_verified_model`` as yes or no, hashed again only when the file's size or time changed."""

    try:
        read_verified_model(spec, root)
    except DetectorUnavailable:
        return False
    return True


def installed_detectors(webui_root: Path | str | None = None) -> tuple[str, ...]:
    """The ``ad_model`` names ComfyUI's pass can use now: the converted file is on disk with its pinned SHA-256.

    For a list on the screen. It reads files only, so it needs no running engine; the compile and the pass itself still
    verify the bytes they use.
    """

    root = resolve_webui_root(webui_root)
    if root is None:
        return ()
    try:
        specs = load_specs()
    except DetectorUnavailable:
        return ()
    found = []
    for model, spec in specs.items():
        try:
            stat = (root / spec.placement / spec.converted_name).stat()
        except OSError:
            continue
        if _verified(spec, root, stat.st_size, stat.st_mtime_ns):
            found.append(model)
    return tuple(found)


def fit_picture(rgb: np.ndarray) -> tuple[np.ndarray, Geometry]:
    """The network input ``(1, 3, h, w)`` for an ``(h, w, 3)`` RGB ``uint8`` picture."""

    try:
        import cv2
    except ImportError as exc:
        raise DetectorUnavailable(REASON_RUNTIME, "Face detection needs OpenCV.") from exc
    if rgb.ndim != 3 or rgb.shape[2] != 3 or rgb.dtype != np.uint8 or min(rgb.shape[:2]) < 1:
        raise ValueError("expected an (h, w, 3) uint8 picture")
    height, width = rgb.shape[:2]
    gain = min(INPUT_SIZE / height, INPUT_SIZE / width)
    new_width, new_height = max(1, round(width * gain)), max(1, round(height * gain))
    resized = rgb
    if (new_width, new_height) != (width, height):
        resized = cv2.resize(rgb, (new_width, new_height), interpolation=cv2.INTER_LINEAR)
    # Padding is split between the two sides; an odd pixel goes to the right and bottom.
    pad_x = (-new_width) % STRIDE
    pad_y = (-new_height) % STRIDE
    left, top = pad_x // 2, pad_y // 2
    input_width, input_height = new_width + pad_x, new_height + pad_y
    canvas = np.full((input_height, input_width, 3), PAD_VALUE, dtype=np.uint8)
    canvas[top : top + new_height, left : left + new_width] = resized
    blob = np.ascontiguousarray(canvas.transpose(2, 0, 1)[None].astype(np.float32) / 255.0)
    back_left = round((input_width - width * gain) / 2 - 0.1)
    back_top = round((input_height - height * gain) / 2 - 0.1)
    return blob, Geometry(
        width, height, gain, left, top, back_left, back_top, input_width, input_height
    )


def suppress(boxes: np.ndarray, scores: np.ndarray, overlap: float, limit: int) -> list[int]:
    """Greedy box suppression: best score first, drop a box overlapping a kept one by more than ``overlap``."""

    order = np.argsort(-scores, kind="stable")
    areas = np.clip(boxes[:, 2] - boxes[:, 0], 0, None) * np.clip(
        boxes[:, 3] - boxes[:, 1], 0, None
    )
    keep: list[int] = []
    while order.size and len(keep) < limit:
        best, order = int(order[0]), order[1:]
        keep.append(best)
        width = np.clip(
            np.minimum(boxes[best, 2], boxes[order, 2])
            - np.maximum(boxes[best, 0], boxes[order, 0]),
            0,
            None,
        )
        height = np.clip(
            np.minimum(boxes[best, 3], boxes[order, 3])
            - np.maximum(boxes[best, 1], boxes[order, 1]),
            0,
            None,
        )
        shared = width * height
        union = areas[best] + areas[order] - shared
        order = order[
            np.divide(shared, union, out=np.zeros_like(shared), where=union > 0) <= overlap
        ]
    return keep


def decode(output: np.ndarray, confidence: float, geometry: Geometry) -> list[Detection]:
    """Boxes at or above ``confidence`` from a one-class YOLOv8 output ``(1, 5, anchors)``, best score first."""

    if output.ndim != 3 or output.shape[0] != 1 or output.shape[1] != 5:
        raise DetectorUnavailable(REASON_OUTPUT, "The face detector returned an unexpected shape.")
    rows = output[0].T.astype(np.float64)
    rows = rows[np.isfinite(rows).all(axis=1) & (rows[:, 4] >= confidence)]
    if not rows.size:
        return []
    centre, size = rows[:, :2], rows[:, 2:4]
    boxes = np.concatenate((centre - size / 2.0, centre + size / 2.0), axis=1)
    kept = suppress(boxes, rows[:, 4], NMS_OVERLAP, MAX_DETECTIONS)
    offset = np.array([geometry.back_left, geometry.back_top] * 2, dtype=np.float64)
    limits = np.array([geometry.width, geometry.height] * 2, dtype=np.float64)
    mapped = np.clip((boxes[kept] - offset) / geometry.gain, 0.0, limits)
    return [
        Detection((float(box[0]), float(box[1]), float(box[2]), float(box[3])), float(score))
        for box, score in zip(mapped, rows[kept, 4], strict=True)
    ]


class FaceDetector:
    """One loaded detector. ``session`` has the ``onnxruntime.InferenceSession`` shape."""

    def __init__(self, spec: DetectorSpec, session: Any) -> None:
        self.spec = spec
        self._session = session

    def detect(self, rgb: np.ndarray, confidence: float) -> list[Detection]:
        blob, geometry = fit_picture(rgb)
        name = self._session.get_inputs()[0].name
        return decode(np.asarray(self._session.run(None, {name: blob})[0]), confidence, geometry)


def _cpu_session(data: bytes) -> Any:
    try:
        import onnxruntime as ort
    except ImportError as exc:
        raise DetectorUnavailable(REASON_RUNTIME, "Face detection needs ONNX Runtime.") from exc
    options = ort.SessionOptions()
    options.log_severity_level = 3
    return ort.InferenceSession(data, sess_options=options, providers=["CPUExecutionProvider"])


def load_detector(
    model: str,
    *,
    webui_root: Path | str | None = None,
    contract_path: Path = CONTRACT_PATH,
    session_factory: Callable[[bytes], Any] = _cpu_session,
) -> FaceDetector:
    """The detector that stands for Forge's ``model`` (for example ``face_yolov8n.pt``)."""

    spec = load_specs(contract_path).get(model)
    if spec is None:
        raise DetectorUnavailable(
            REASON_UNSUPPORTED, f"ComfyUI has no detector for {model}; this pass stays on Forge."
        )
    return FaceDetector(spec, session_factory(read_verified_model(spec, webui_root)))


__all__ = [
    "CONTRACT_PATH",
    "Detection",
    "DetectorSpec",
    "DetectorUnavailable",
    "FaceDetector",
    "Geometry",
    "decode",
    "fit_picture",
    "load_detector",
    "load_specs",
    "read_verified_model",
    "suppress",
]
