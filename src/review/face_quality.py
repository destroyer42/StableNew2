"""FACE-QUALITY-CHECK: an advisory, CPU-only screen for coloured eye whites (sclera) in stills and clip frames.

It finds faces with the repository's pinned YuNet model (``src/refinement/assets``; nothing is downloaded) and uses
YuNet's two eye landmarks to look at the strips of eye white left and right of each iris. When most of those pixels carry
the iris's own saturated hue, and that hue is not the skin's, the face is flagged ``sclera_colour``.

The answer is closed: per face a box, the flags (words from :data:`FLAGS`), and numbers. There is no free text, and
nothing here deletes, hides, moves or rates a picture; the flag is advice for a person or a later screen. It is
deterministic and bounded: one image decode, at most :data:`MAX_FACES` faces, no worker pool.

Limits, stated plainly: it cannot say a face "looks bad", only that the eye whites are coloured. It needs an eye
distance of at least :data:`MIN_EYE_DISTANCE_PX` pixels to judge; smaller faces come back ``assessable=False`` with no
flag, which is not the same as clean. Red eyes share the skin's hue and are not caught.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from src.refinement.detectors.opencv_face_detector import MODEL_PATH, MODEL_SHA256, MODEL_SIZE

FLAG_SCLERA_COLOUR = "sclera_colour"
FLAGS: tuple[str, ...] = (FLAG_SCLERA_COLOUR,)

MAX_FACES = 8
MIN_FACE_SCORE = 0.7
MAX_DETECT_EDGE = 1280
MIN_EYE_DISTANCE_PX = 24.0
#: A flank pixel counts as coloured when saturated, not dark, close to the iris hue and away from the skin hue.
MIN_PIXEL_SATURATION = 0.30
MIN_PIXEL_VALUE = 0.25
MAX_IRIS_HUE_DIFF_DEG = 30.0
MIN_SKIN_HUE_DIFF_DEG = 25.0
#: The iris itself must be coloured, else there is no colour for the whites to share.
MIN_IRIS_SATURATION = 0.20
#: Fraction of flank pixels (mean over both eyes) that must be coloured to flag. Chosen from the backtest.
SCLERA_FLAG_FRACTION = 0.35


@dataclass(frozen=True, slots=True)
class FaceFinding:
    """One face: ``box`` is (x, y, w, h) in the picture's own pixels."""

    box: tuple[int, int, int, int]
    confidence: float
    assessable: bool
    flags: tuple[str, ...]
    scores: Mapping[str, float]


_detector: Any = None


def _load_detector() -> Any:
    global _detector
    if _detector is not None:
        return _detector
    if not hasattr(cv2, "FaceDetectorYN"):
        raise RuntimeError("face quality needs the pinned opencv-python with FaceDetectorYN")
    data = MODEL_PATH.read_bytes()
    if len(data) != MODEL_SIZE or hashlib.sha256(data).hexdigest() != MODEL_SHA256:
        raise RuntimeError("YuNet model asset is missing or does not match its pinned digest")
    _detector = cv2.FaceDetectorYN.create(
        model=str(MODEL_PATH),
        config="",
        input_size=(320, 320),
        score_threshold=MIN_FACE_SCORE,
        nms_threshold=0.3,
        top_k=50,
        backend_id=cv2.dnn.DNN_BACKEND_OPENCV,
        target_id=cv2.dnn.DNN_TARGET_CPU,
    )
    return _detector


def _hue_diff(a: float, b: float) -> float:
    d = abs(a - b) % 360.0
    return min(d, 360.0 - d)


def _hsv_deg(bgr_pixels: np.ndarray) -> np.ndarray:
    """(n, 3) float array of hue degrees, saturation 0..1, value 0..1 for (n, 3) uint8 BGR pixels."""
    hsv = cv2.cvtColor(bgr_pixels.reshape(-1, 1, 3).astype(np.uint8), cv2.COLOR_BGR2HSV).reshape(
        -1, 3
    )
    return np.stack([hsv[:, 0] * 2.0, hsv[:, 1] / 255.0, hsv[:, 2] / 255.0], axis=1)


def _median_hue(hsv: np.ndarray) -> tuple[float, float]:
    """Circular-safe median hue (via unit vectors) and median saturation of a pixel set."""
    rad = np.deg2rad(hsv[:, 0])
    hue = (
        math.degrees(math.atan2(float(np.median(np.sin(rad))), float(np.median(np.cos(rad)))))
        % 360.0
    )
    return hue, float(np.median(hsv[:, 1]))


def _window(image: np.ndarray, cx: float, cy: float, half: float) -> tuple[np.ndarray, int, int]:
    x0, y0 = max(0, int(cx - half)), max(0, int(cy - half))
    x1, y1 = min(image.shape[1], int(cx + half) + 1), min(image.shape[0], int(cy + half) + 1)
    return image[y0:y1, x0:x1], x0, y0


def _eye_fraction(
    image: np.ndarray,
    centre: tuple[float, float],
    d: float,
    skin_hue: float,
    axis: tuple[float, float],
) -> float | None:
    """Fraction of eye-white flank pixels that carry the iris's colour; ``None`` when the iris has none."""
    cx, cy = centre
    ux, uy = axis
    patch, x0, y0 = _window(image, cx, cy, 0.30 * d)
    if patch.size == 0:
        return None
    h, w = patch.shape[:2]
    ys, xs = np.mgrid[0:h, 0:w]
    dx = xs + x0 - cx
    dy = ys + y0 - cy
    along = dx * ux + dy * uy
    across = -dx * uy + dy * ux
    radial = np.hypot(dx, dy)
    iris_mask = (radial >= 0.04 * d) & (radial <= 0.09 * d)
    flank_mask = (
        (np.abs(along) >= 0.12 * d) & (np.abs(along) <= 0.22 * d) & (np.abs(across) <= 0.045 * d)
    )
    if iris_mask.sum() < 6 or flank_mask.sum() < 6:
        return None
    iris = _hsv_deg(patch[iris_mask])
    iris = iris[iris[:, 2] >= MIN_PIXEL_VALUE]
    if len(iris) < 4:
        return None
    iris_hue, iris_sat = _median_hue(iris)
    if iris_sat < MIN_IRIS_SATURATION:
        return None
    flank = _hsv_deg(patch[flank_mask])
    hue_gap_iris = np.abs((flank[:, 0] - iris_hue + 180.0) % 360.0 - 180.0)
    hue_gap_skin = np.abs((flank[:, 0] - skin_hue + 180.0) % 360.0 - 180.0)
    coloured = (
        (flank[:, 1] >= MIN_PIXEL_SATURATION)
        & (flank[:, 2] >= MIN_PIXEL_VALUE)
        & (hue_gap_iris <= MAX_IRIS_HUE_DIFF_DEG)
        & (hue_gap_skin >= MIN_SKIN_HUE_DIFF_DEG)
    )
    return float(coloured.mean())


def _skin_hue(
    image: np.ndarray, eyes: list[tuple[float, float]], d: float, axis: tuple[float, float]
) -> float:
    """Median hue of the cheek patches under each eye (perpendicular to the eye line)."""
    px = []
    for ex, ey in eyes:
        cx, cy = ex - axis[1] * 0.55 * d, ey + axis[0] * 0.55 * d
        patch, _, _ = _window(image, cx, cy, 0.12 * d)
        if patch.size:
            px.append(patch.reshape(-1, 3))
    if not px:
        return 20.0
    return _median_hue(_hsv_deg(np.concatenate(px)))[0]


def assess_face(image: np.ndarray, row: np.ndarray) -> FaceFinding:
    x, y, w, h = (float(v) for v in row[0:4])
    box = (int(round(x)), int(round(y)), int(round(w)), int(round(h)))
    conf = float(row[14])
    # YuNet lists the subject's right eye first (image left); order the two by image x.
    pts = sorted([(float(row[4]), float(row[5])), (float(row[6]), float(row[7]))])
    (lx, ly), (rx, ry) = pts
    d = math.hypot(rx - lx, ry - ly)
    if not math.isfinite(d) or d < MIN_EYE_DISTANCE_PX:
        return FaceFinding(
            box, conf, False, (), {"eye_distance_px": round(d if math.isfinite(d) else 0.0, 1)}
        )
    axis = ((rx - lx) / d, (ry - ly) / d)
    skin = _skin_hue(image, pts, d, axis)
    fractions = [_eye_fraction(image, c, d, skin, axis) for c in pts]
    scored = [f for f in fractions if f is not None]
    mean = float(np.mean(scored)) if scored else 0.0
    flags = (FLAG_SCLERA_COLOUR,) if len(scored) == 2 and mean >= SCLERA_FLAG_FRACTION else ()
    scores = {
        "eye_distance_px": round(d, 1),
        "sclera_colour": round(mean, 3),
        "sclera_colour_max_eye": round(max(scored), 3) if scored else 0.0,
        "eyes_scored": float(len(scored)),
    }
    return FaceFinding(box, conf, bool(scored), flags, scores)


def find_faces(image: np.ndarray) -> list[np.ndarray]:
    """YuNet's rows for a decoded BGR picture, in its own pixels: largest first, at most :data:`MAX_FACES`."""
    if image is None or image.ndim != 3 or image.shape[2] != 3 or min(image.shape[:2]) < 1:
        raise ValueError("image must be a decoded BGR array")
    detector = _load_detector()
    h, w = image.shape[:2]
    scale = min(1.0, MAX_DETECT_EDGE / max(w, h))
    small = (
        image
        if scale == 1.0
        else cv2.resize(image, (max(1, round(w * scale)), max(1, round(h * scale))))
    )
    detector.setInputSize((small.shape[1], small.shape[0]))
    try:
        _, faces = detector.detect(small)
    except cv2.error as exc:
        raise ValueError("face detector could not read this picture") from exc
    if faces is None:
        return []
    rows = sorted((r for r in faces if len(r) == 15), key=lambda r: -float(r[2] * r[3]))[:MAX_FACES]
    out = []
    for row in rows:
        scaled = np.array(row, dtype=np.float64)
        scaled[0:14] /= scale
        out.append(scaled)
    return out


def assess_image(image: np.ndarray) -> tuple[FaceFinding, ...]:
    """Assess a decoded BGR picture; faces sorted largest first, at most :data:`MAX_FACES`."""
    return tuple(assess_face(image, row) for row in find_faces(image))


def assess_path(path: str | Path) -> tuple[FaceFinding, ...]:
    """Assess one picture file; raises ``ValueError`` when it cannot be decoded."""
    image = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("picture cannot be decoded")
    return assess_image(image)


def assess_video_frame(path: str | Path, frame_index: int) -> tuple[FaceFinding, ...]:
    """Assess one frame of a clip (read-only); raises ``ValueError`` when the frame cannot be read."""
    cap = cv2.VideoCapture(str(path))
    try:
        cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, int(frame_index)))
        ok, frame = cap.read()
    finally:
        cap.release()
    if not ok:
        raise ValueError("frame cannot be read")
    return assess_image(frame)
