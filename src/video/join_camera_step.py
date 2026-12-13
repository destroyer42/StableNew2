"""JOIN-CAM-2: carry the camera of the cut so far into a finished motion-driven segment, before the segment is recorded.

A motion-driven segment starts from one carried frame, so a moving camera stops dead at the join.
:func:`carry_camera` reads the end of the cut and the segment's first kept frames (``join_camera``), and when the
camera can be carried on it writes the moved frames beside the originals' names and returns them as the segment's frames.
Its last one becomes the segment's final frame, so the next segment, the cut manifest, the movie and any take
continued from it all start from the picture that is shown. The backend's own frames and MP4 are never changed.

It never fails a finished segment: whatever goes wrong (no OpenCV, an unreadable frame, a full disk) leaves the segment
exactly as it was and is recorded. ``processing["camera_join"]`` always says what was decided and why.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, Final

import numpy as np
from PIL import Image

from src.video.join_camera import (
    CARRY_ON,
    JOIN_SECONDS,
    PLAN_SCHEMA,
    apply_treatment,
    measure_join,
    plan_treatment,
)
from src.video.sequence_frames import SegmentArtifacts, trim_overlap
from src.video.sequence_ledger import FileRecord, FinalFrame

logger = logging.getLogger(__name__)

#: Where the moved frames go, under the run's ``sequence`` folder.
CAMERA_JOIN_FOLDER: Final = "camera_join"
#: The segment's ``processing`` key that records the decision.
CAMERA_JOIN_KEY: Final = "camera_join"
#: What is recorded, beside ``join_camera``'s own outcomes, when the step could not run.
FAILED: Final = "failed"


def carry_camera(
    artifacts: SegmentArtifacts,
    *,
    cut_frames: Sequence[Path],
    cut_fps: float,
    fps: float,
    overlap_frames: int,
    segment_index: int,
    run_dir: Path,
) -> SegmentArtifacts:
    """``artifacts`` with the camera of ``cut_frames`` (the cut up to this segment) carried on, and the decision recorded.

    ``fps`` is the segment's own rate: this runs before any frame-rate conversion."""

    folder = run_dir / "sequence" / CAMERA_JOIN_FOLDER / f"seg_{segment_index:02d}"
    frames, final = artifacts.frames, artifacts.final_frame
    try:
        shutil.rmtree(folder, ignore_errors=True)  # a crashed attempt's
        kept = trim_overlap(frames, overlap_frames)
        plan = _plan(cut_frames, cut_fps, kept, fps)
        if plan["action"] == CARRY_ON:
            shown = _write_moved(kept, plan, folder)
            # Last of all, so an error before it leaves the segment's own final frame in place.
            final = _final_frame(shown[-1], kept[-1], final)
            frames = (*frames[:overlap_frames], *shown)
    except Exception as exc:  # noqa: BLE001 - a finished segment is worth more than its camera
        shutil.rmtree(folder, ignore_errors=True)
        reason = f"{type(exc).__name__}: {exc}"[:500]
        logger.warning(
            "Segment %s: the camera before the join was not carried on: %s", segment_index, reason
        )
        plan = {"schema": PLAN_SCHEMA, "action": FAILED, "reason": reason, "fps": float(fps)}
        frames, final = artifacts.frames, artifacts.final_frame
    return replace(
        artifacts,
        frames=frames,
        final_frame=final,
        processing={**artifacts.processing, CAMERA_JOIN_KEY: plan},
    )


def _plan(
    cut_frames: Sequence[Path], cut_fps: float, kept: Sequence[Path], fps: float
) -> dict[str, Any]:
    """The plan of this join, reading only the frames on each side that the measurement looks at."""

    before = cut_frames[-(round(JOIN_SECONDS * cut_fps) + 1) :]
    after = kept[: round(JOIN_SECONDS * fps) + 1]
    movements = measure_join(_read(before), cut_fps, _read(after), fps)
    plan = plan_treatment(*movements, fps)
    json.dumps(plan, allow_nan=False)  # it is recorded in the ledger, so it must be plain data
    return plan


def _read(paths: Sequence[Path]) -> list[np.ndarray]:
    """The frames as the BGR arrays ``join_camera`` takes (Pillow reads any Windows path; ``cv2.imread`` does not)."""

    found = []
    for path in paths:
        with Image.open(path) as image:
            found.append(np.ascontiguousarray(np.asarray(image.convert("RGB"))[:, :, ::-1]))
    return found


def _write_moved(kept: Sequence[Path], plan: dict[str, Any], folder: Path) -> tuple[Path, ...]:
    """``kept`` with every moved frame written to ``folder`` under its own file name; an unmoved one stays its own file.

    The names matter: a resume copies all of a segment's frames into one folder."""

    originals = _read(kept)
    folder.mkdir(parents=True, exist_ok=True)
    shown = []
    for path, before, after in zip(kept, originals, apply_treatment(originals, plan), strict=True):
        if after is before:
            shown.append(path)
            continue
        target = folder / path.name
        Image.fromarray(after[:, :, ::-1]).save(target, format="PNG", compress_level=1)
        shown.append(target)
    return tuple(shown)


def _final_frame(shown: Path, original: Path, recorded: FinalFrame) -> FinalFrame:
    """The moved last frame as the segment's final frame, at the same path and byte for byte the cut's last frame."""

    if shown == original:
        return recorded
    anchor = Path(recorded.file.path)
    staged = anchor.with_name(f"{anchor.stem}_moved{anchor.suffix}")
    try:
        shutil.copyfile(shown, staged)
        moved = replace(FileRecord.of(staged), path=recorded.file.path)  # read before the swap
        os.replace(staged, anchor)
    finally:
        staged.unlink(missing_ok=True)
    return replace(
        recorded,
        file=moved,
        detail={
            **recorded.detail,
            "source": str(shown),
            "camera_join": CARRY_ON,
            "before_camera_join": {"source": str(original), "sha256": recorded.file.sha256},
        },
    )


__all__ = ["CAMERA_JOIN_FOLDER", "CAMERA_JOIN_KEY", "FAILED", "carry_camera"]
