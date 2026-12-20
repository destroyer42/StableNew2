"""Face identity scores for pictures and clips (LORA-ID-01A). Model-free: a ``detector`` supplies the faces.

A score is the cosine similarity between a face embedding and the centroid of 1 to 8 reference pictures. It is a flag and a
pre-sort, never the verdict. Every identity number is kept per head-angle bucket (absolute yaw: ``front`` up to 20 degrees,
``three_quarter`` above 20 up to 50, ``side`` above 50 up to 90) and is never averaged across buckets. A face with no yaw or a
yaw above 90 is scored but belongs to no bucket. No pass threshold has a default.

A reference picture with no face, or with more than one, is refused by name (:class:`ReferenceRefused`): which face is meant
is never guessed. In a scored picture with more than one face the biggest face is scored and the picture is flagged.

A ``detector`` is any callable taking an ``(h, w, 3)`` uint8 BGR array and returning a list of :class:`Face`.
"""

from __future__ import annotations

import hashlib
import math
import statistics
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageOps

SCHEMA = "stablenew.ident_score/1"
BUCKETS = ("front", "three_quarter", "side")
_BUCKET_TOP = (20.0, 50.0, 90.0)
MAX_REFERENCES = 8
FLAG_NO_FACE = "no_face"
FLAG_MULTIPLE = "multiple_faces"
WORST_SHARE = 0.10
CROP_PX = 224

Array = np.ndarray[Any, Any]
Threshold = float | Mapping[str, float] | None
Picture = str | Path


@dataclass(frozen=True)
class Face:
    """One detected face: box ``(x0, y0, x1, y1)`` in pixels, identity embedding, head angles in degrees."""

    box: tuple[float, float, float, float]
    embedding: Array
    yaw: float | None
    pitch: float | None
    det_score: float = 1.0


Detector = Callable[[Array], list[Face]]


class ReferenceRefused(ValueError):
    """The reference set cannot be used; the message names the picture and the reason."""


@dataclass(frozen=True)
class ReferenceSet:
    centroid: Array
    pictures: tuple[dict[str, Any], ...]


def bucket_of(yaw: float | None) -> str | None:
    if yaw is None or not math.isfinite(yaw):
        return None
    for name, top in zip(BUCKETS, _BUCKET_TOP, strict=True):
        if abs(yaw) <= top:
            return name
    return None


def unit(vector: Array) -> Array:
    values = np.asarray(vector, dtype=np.float64).ravel()
    norm = float(np.linalg.norm(values))
    if not norm > 0.0 or not math.isfinite(norm):
        raise ValueError("an embedding with no length cannot be compared")
    result: Array = values / norm
    return result


def centroid_of(embeddings: Sequence[Array]) -> Array:
    """The unit mean of the unit embeddings, so every reference picture weighs the same."""
    return unit(np.mean([unit(item) for item in embeddings], axis=0))


def similarity(embedding: Array, centroid: Array) -> float:
    return float(np.dot(unit(embedding), centroid))


def read_picture(path: Picture) -> Array:
    with Image.open(path) as opened:
        rgb = ImageOps.exif_transpose(opened).convert("RGB")
    return np.asarray(rgb)[:, :, ::-1].copy()


def _area(face: Face) -> float:
    x0, y0, x1, y1 = face.box
    return max(0.0, x1 - x0) * max(0.0, y1 - y0)


def _face_fields(face: Face) -> dict[str, Any]:
    x0, y0, x1, y1 = face.box
    return {
        "yaw": None if face.yaw is None else round(float(face.yaw), 1),
        "pitch": None if face.pitch is None else round(float(face.pitch), 1),
        "bucket": bucket_of(face.yaw),
        "box": {"x": round(x0), "y": round(y0), "w": round(x1 - x0), "h": round(y1 - y0)},
        "det_score": round(float(face.det_score), 3),
    }


def crop_of(image: Array, face: Face | None) -> Image.Image:
    """The face with a margin (the whole picture when there is no face), for the contact sheet."""
    rgb = Image.fromarray(np.ascontiguousarray(image[:, :, ::-1]))
    if face is not None:
        x0, y0, x1, y1 = face.box
        half = max(x1 - x0, y1 - y0) * 0.75
        cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
        rgb = rgb.crop((round(cx - half), round(cy - half), round(cx + half), round(cy + half)))
    rgb.thumbnail((CROP_PX, CROP_PX), Image.Resampling.LANCZOS)
    return rgb


def build_reference_set(pictures: Sequence[Picture], detector: Detector) -> ReferenceSet:
    paths = [Path(item) for item in pictures]
    if not 1 <= len(paths) <= MAX_REFERENCES:
        raise ReferenceRefused(f"need 1 to {MAX_REFERENCES} reference pictures, got {len(paths)}")
    embeddings: list[Array] = []
    records: list[dict[str, Any]] = []
    for path in paths:
        try:
            image = read_picture(path)
        except (OSError, ValueError) as exc:
            raise ReferenceRefused(f"reference {path.name}: cannot be read ({exc})") from exc
        faces = detector(image)
        if len(faces) != 1:
            found = "no face" if not faces else f"{len(faces)} faces"
            raise ReferenceRefused(f"reference {path.name}: {found} (need exactly one)")
        embeddings.append(faces[0].embedding)
        records.append(
            {
                "name": path.as_posix(),
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                **_face_fields(faces[0]),
            }
        )
    return ReferenceSet(centroid_of(embeddings), tuple(records))


def _score_one(
    image: Array, reference: ReferenceSet, detector: Detector
) -> tuple[dict[str, Any], Face | None]:
    faces = detector(image)
    flags = [FLAG_NO_FACE] if not faces else [FLAG_MULTIPLE] if len(faces) > 1 else []
    record: dict[str, Any] = {"faces": len(faces), "flags": flags, "score": None}
    if not faces:
        record.update(yaw=None, pitch=None, bucket=None, box=None, det_score=None)
        return record, None
    face = max(faces, key=_area)
    record.update(_face_fields(face))
    record["score"] = round(similarity(face.embedding, reference.centroid), 4)
    return record, face


def _threshold_for(threshold: Threshold, bucket: str) -> float | None:
    if isinstance(threshold, Mapping):
        value = threshold.get(bucket)
    else:
        value = threshold
    return None if value is None else float(value)


def summarise(records: Sequence[Mapping[str, Any]], threshold: Threshold) -> dict[str, Any]:
    """Per bucket: count, median, minimum, and the share below that bucket's threshold (``None`` without one)."""
    if isinstance(threshold, Mapping) and set(threshold) - set(BUCKETS):
        raise ValueError(f"unknown bucket in threshold: {sorted(set(threshold) - set(BUCKETS))}")
    result: dict[str, Any] = {}
    for bucket in BUCKETS:
        scores = [r["score"] for r in records if r["bucket"] == bucket]
        limit = _threshold_for(threshold, bucket)
        under = None
        if scores and limit is not None:
            under = round(sum(score < limit for score in scores) / len(scores), 4)
        result[bucket] = {
            "n": len(scores),
            "median": round(statistics.median(scores), 4) if scores else None,
            "min": min(scores) if scores else None,
            "threshold": limit,
            "share_under": under,
        }
    return result


def _report(
    kind: str,
    reference: ReferenceSet,
    records: list[dict[str, Any]],
    threshold: Threshold,
) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "kind": kind,
        "reference": list(reference.pictures),
        "items": records,
        "buckets": summarise(records, threshold),
        "counts": {
            "items": len(records),
            FLAG_NO_FACE: sum(FLAG_NO_FACE in r["flags"] for r in records),
            FLAG_MULTIPLE: sum(FLAG_MULTIPLE in r["flags"] for r in records),
            "unbucketed_faces": sum(r["faces"] > 0 and r["bucket"] is None for r in records),
        },
    }


def _resolve(reference_set: ReferenceSet | Sequence[Picture], detector: Detector) -> ReferenceSet:
    if isinstance(reference_set, ReferenceSet):
        return reference_set
    return build_reference_set(reference_set, detector)


def _default_detector() -> Detector:
    from tools.qualification.ident_score.models import load_detector

    return load_detector()


def score_images(
    reference_set: ReferenceSet | Sequence[Picture],
    pictures: Sequence[Picture],
    *,
    threshold: Threshold = None,
    detector: Detector | None = None,
    crops: list[Image.Image] | None = None,
) -> dict[str, Any]:
    """Score still pictures. ``items[i]`` belongs to ``pictures[i]``; ``crops``, if given, receives one image per item."""
    detector = detector or _default_detector()
    reference = _resolve(reference_set, detector)
    records: list[dict[str, Any]] = []
    for path in map(Path, pictures):
        image = read_picture(path)
        record, face = _score_one(image, reference, detector)
        records.append({"name": path.as_posix(), **record})
        if crops is not None:
            crops.append(crop_of(image, face))
    return _report("pictures", reference, records, threshold)


def video_frames(path: Picture) -> Iterator[Array]:
    """Every frame of a video file, in order (OpenCV, imported here)."""
    import cv2

    capture = cv2.VideoCapture(str(path))
    try:
        if not capture.isOpened():
            raise ValueError(f"cannot open clip {Path(path).name}")
        while True:
            ok, frame = capture.read()
            if not ok:
                return
            yield frame
    finally:
        capture.release()


def sample_frames(frames: Iterable[Array], every_nth: int) -> Iterator[tuple[int, Array]]:
    """Frames 0, n, 2n, ... and always the last one, so first-to-last drift covers the whole clip."""
    if every_nth < 1:
        raise ValueError("every_nth_frame must be 1 or more")
    last: tuple[int, Array] | None = None
    for index, frame in enumerate(frames):
        if index % every_nth == 0:
            yield index, frame
            last = None
        else:
            last = (index, frame)
    if last is not None:
        yield last


def _worst_frames(records: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    ordered = sorted(records, key=lambda r: (r["score"], r["frame"]))
    count = math.ceil(len(ordered) * WORST_SHARE - 1e-9)
    return [{"frame": r["frame"], "score": r["score"]} for r in ordered[:count]]


def _drift(first: Mapping[str, Any], last: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "first_frame": first["frame"],
        "last_frame": last["frame"],
        "first_score": first["score"],
        "last_score": last["score"],
        "change": round(last["score"] - first["score"], 4),
    }


def score_clip(
    reference_set: ReferenceSet | Sequence[Picture],
    clip: Picture | Iterable[Array],
    every_nth_frame: int,
    *,
    threshold: Threshold = None,
    detector: Detector | None = None,
    crops: list[Image.Image] | None = None,
) -> dict[str, Any]:
    """Score a clip (a video path, or decoded BGR frames) on every ``every_nth_frame``-th frame and the last one.

    Each bucket also gets ``worst_frames`` (its lowest 10%, at least one) and ``drift`` (its first scored frame against its
    last). ``first_to_last`` compares the clip's first and last sampled faces: ``face_to_face`` is their similarity to each
    other, and ``change`` in the score to the reference is given only when both are in the same bucket.
    """
    detector = detector or _default_detector()
    reference = _resolve(reference_set, detector)
    is_path = isinstance(clip, (str, Path))
    frames = video_frames(clip) if isinstance(clip, (str, Path)) else clip
    records: list[dict[str, Any]] = []
    ends: list[Face | None] = []
    for index, image in sample_frames(frames, every_nth_frame):
        record, face = _score_one(image, reference, detector)
        records.append({"frame": index, **record})
        ends = [ends[0] if ends else face, face]
        if crops is not None:
            crops.append(crop_of(image, face))
    if not records:
        raise ValueError("the clip has no frames")
    report = _report("clip", reference, records, threshold)
    report["clip"] = Path(str(clip)).as_posix() if is_path else None
    report["every_nth_frame"] = every_nth_frame
    for bucket in BUCKETS:
        own = [r for r in records if r["bucket"] == bucket]
        report["buckets"][bucket]["worst_frames"] = _worst_frames(own)
        report["buckets"][bucket]["drift"] = _drift(own[0], own[-1]) if len(own) > 1 else None
    first, last = records[0], records[-1]
    start, end = ends
    face_to_face = None
    if len(records) > 1 and start is not None and end is not None:
        face_to_face = round(similarity(start.embedding, unit(end.embedding)), 4)
    same = first["bucket"] is not None and first["bucket"] == last["bucket"]
    report["first_to_last"] = {
        "first_frame": first["frame"],
        "last_frame": last["frame"],
        "first_bucket": first["bucket"],
        "last_bucket": last["bucket"],
        "change": round(last["score"] - first["score"], 4) if same and len(records) > 1 else None,
        "face_to_face": face_to_face,
    }
    return report
