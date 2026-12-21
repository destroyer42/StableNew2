"""Pose adherence, scored automatically: re-detect the pose in each result and measure its distance to the reference skeleton.

The app's own DWPose worker (CPU, contained) finds the people in a result; the person closest to the reference skeleton is
compared point by point (OpenPose-18 body points, neck derived). ``pck`` is the share of the reference's points found within
``PCK_RADIUS`` of the reference person's height (a PCK@0.1 on the person height); ``mean_error`` is the mean distance of the
found points, in the same unit. A result with no person scores ``found = 0``. The score says how closely the skeleton was
followed, not whether the picture is good: the blind sitting decides that.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np

from tools.qualification.cnet_pose.library import SCORE_MIN, body18

PCK_RADIUS = 0.1


def reference_points(entry: Mapping[str, Any]) -> tuple[np.ndarray, np.ndarray]:
    """``(18 x 2 points, 18 confidences)`` of an index entry's reference skeleton."""

    raw = np.asarray(entry["keypoints"], dtype=float)
    return raw[:, :2], raw[:, 2]


def person_height(points: np.ndarray, scores: np.ndarray) -> float:
    shown = points[scores >= SCORE_MIN]
    if len(shown) < 2:
        return 1.0
    return max(1.0, float(shown[:, 1].max() - shown[:, 1].min()))


def score_person(
    ref: tuple[np.ndarray, np.ndarray], found_points: np.ndarray, found_scores: np.ndarray
) -> dict[str, Any]:
    """Compare one detected person with the reference skeleton."""

    points, scores = ref
    height = person_height(points, scores)
    usable = [i for i in range(18) if scores[i] >= SCORE_MIN]
    seen = [i for i in usable if found_scores[i] >= SCORE_MIN]
    errors = [float(np.linalg.norm(found_points[i] - points[i])) / height for i in seen]
    # a point not found counts as a miss for pck; mean_error covers the found points only
    hits = sum(e <= PCK_RADIUS for e in errors)
    return {
        "found": len(seen),
        "reference_points": len(usable),
        "pck": round(hits / len(usable), 3) if usable else None,
        "mean_error": round(float(np.mean(errors)), 4) if errors else None,
    }


def score_people(ref: tuple[np.ndarray, np.ndarray], people: Sequence[Any]) -> dict[str, Any]:
    """The best-matching person (highest pck, then lowest error) of ``people``; ``found = 0`` when there is none."""

    best: dict[str, Any] | None = None
    for person in people:
        found_points, found_scores = body18(person)
        row = score_person(ref, found_points, found_scores)
        key = (row["pck"] or 0.0, -(row["mean_error"] if row["mean_error"] is not None else 9.0))
        if best is None or key > best["_key"]:
            best = {**row, "_key": key}
    if best is None:
        return {
            "found": 0,
            "reference_points": int((ref[1] >= SCORE_MIN).sum()),
            "pck": 0.0,
            "mean_error": None,
            "people": 0,
        }
    best.pop("_key")
    best["people"] = len(people)
    return best


def score_pictures(
    pictures: Mapping[str, Path],
    references: Mapping[str, tuple[np.ndarray, np.ndarray]],
    *,
    detector: Callable[[Sequence[np.ndarray]], Any] | None = None,
    batch: int = 8,
) -> dict[str, dict[str, Any]]:
    """Score every picture (``{job id: path}``) against its reference (``{job id: skeleton}``)."""

    from PIL import Image

    from tools.qualification.cnet_pose.library import detect

    run = detector or detect
    ids = list(pictures)
    out: dict[str, dict[str, Any]] = {}
    for start in range(0, len(ids), batch):
        group = ids[start : start + batch]
        arrays = []
        for job_id in group:
            with Image.open(pictures[job_id]) as image:
                arrays.append(np.asarray(image.convert("RGB")))
        found = run(arrays)
        for job_id, people in zip(group, found.people, strict=True):
            out[job_id] = score_people(references[job_id], people)
    return out


def summarize(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Mean pck, mean error and count over scored rows."""

    pcks = [r["pck"] for r in rows if r.get("pck") is not None]
    errors = [r["mean_error"] for r in rows if r.get("mean_error") is not None]
    return {
        "n": len(rows),
        "mean_pck": round(sum(pcks) / len(pcks), 3) if pcks else None,
        "min_pck": round(min(pcks), 3) if pcks else None,
        "max_pck": round(max(pcks), 3) if pcks else None,
        "mean_error": round(sum(errors) / len(errors), 4) if errors else None,
        "no_person": sum(1 for r in rows if not r.get("found")),
    }
