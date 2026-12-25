"""Saving one frame of a clip as a picture from the PC's Review tab.

The picture is the one the phone's **Frame** writes (``clip_frames.keep_frame``): the same folder, name and lineage, one
file per frame, never overwritten. Everything here is blocking file work; run it off the Tk thread.
"""

from __future__ import annotations

from collections.abc import Mapping
from fractions import Fraction
from pathlib import Path
from typing import Any

from src.review.clip_frames import (
    ClipFrame,
    ClipFrameError,
    keep_frame,
    read_lineage,
    usable_recorded_frame,
)
from src.review.clip_job import clip_source_job
from src.review.review_evidence import file_sha256
from src.video.driving_video_inspection import inspect_driving_video

FRAME_PROBLEMS: Mapping[str, str] = {
    "variable_frame_rate": "This clip's frame rate varies, so only its last frame can be saved.",
    "frame_rate_unknown": "The clip does not say its frame rate, so its frames cannot be counted.",
    "ffmpeg_unavailable": "FFmpeg was not found, so no frame can be read.",
    "clip_unreadable": "The clip could not be read.",
    "source_changed": "The clip is gone or was changed since it was shown. Open it again.",
}
FRAME_FAILED = "The frame could not be saved."


class ClipFrameNotSaved(Exception):
    """No picture was written; the text can be shown as it is."""


def save_clip_frame(clip: Path, frame: int | None, output_root: Path, repository: Any) -> ClipFrame:
    """Keep frame ``frame`` (counted from 0), or the last one for ``None``, as a picture under ``output_root``."""

    digest = file_sha256(clip)
    if digest is None:
        raise ClipFrameNotSaved(FRAME_PROBLEMS["source_changed"])
    facts = inspect_driving_video(clip, frame_count=0).facts
    if facts is None or not facts.frame_count:
        raise ClipFrameNotSaved(FRAME_PROBLEMS["clip_unreadable"])
    try:
        rate = Fraction(
            facts.fps_rational or Fraction(str(facts.reported_fps or 0)).limit_denominator(1001)
        )
    except (ValueError, ZeroDivisionError):
        rate = Fraction(0)
    if rate <= 0:
        raise ClipFrameNotSaved(FRAME_PROBLEMS["frame_rate_unknown"])
    last = frame is None or frame == facts.frame_count - 1
    if not last and facts.fps_is_variable_suspected:
        raise ClipFrameNotSaved(FRAME_PROBLEMS["variable_frame_rate"])
    number = facts.frame_count - 1 if frame is None else frame
    if not 0 <= number < facts.frame_count:
        raise ClipFrameNotSaved(FRAME_FAILED)
    job = clip_source_job(clip, repository=repository)
    recorded = usable_recorded_frame(repository, job, clip, number, facts.frame_count)
    try:
        return keep_frame(
            output_root,
            clip,
            artifact_sha256=digest,
            frame=number,
            rate=rate,
            last=last,
            job_id=job,
            recorded=recorded,
        )
    except ClipFrameError as error:
        raise ClipFrameNotSaved(FRAME_PROBLEMS.get(error.code, FRAME_FAILED)) from error


def frame_origin_text(picture: Path, clip_names: Mapping[str, str]) -> str:
    """``Frame 12 of walk.mp4`` for a picture saved from a clip, else empty. ``clip_names`` is by SHA-256."""

    lineage = read_lineage(picture)
    if not lineage:
        return ""
    digest, job = str(lineage.get("artifact_sha256") or ""), str(lineage.get("job_id") or "")
    name = clip_names.get(digest) or (
        f"the clip of job {job[:8]}" if job else f"clip {digest[:16]}"
    )
    return f"Frame {lineage.get('frame')} of {name} (the first frame is 0)"


__all__ = [
    "FRAME_FAILED",
    "FRAME_PROBLEMS",
    "ClipFrameNotSaved",
    "frame_origin_text",
    "save_clip_frame",
]
