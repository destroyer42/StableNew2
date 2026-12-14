"""Line a driving clip up with a picture by itself, or say why the job runs without it (ALIGN-DEFAULT).

One Tk-free step for every surface that queues a driven clip with alignment on: the desktop's Queue (one clip,
two shots, the whole driver) and the phone's Follow.  The detector fit and the aligned preparation are the video
controller's own; nothing here chooses a transform, queues a job or contacts a runtime.  A line-up that cannot be
done is not an error: the caller gets the outcome and the reason and queues the movement as it is (N1).
Call it off the UI thread.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from src.video.motion_alignment import IDENTITY, AlignmentError, AlignmentIntent
from src.video.motion_alignment_preparation import MAX_UNIQUE_SOURCE_FRAMES
from src.video.motion_alignment_support import (
    OUTCOME_ALIGNED,
    OUTCOME_FAILED,
    OUTCOME_UNSUPPORTED,
    outcome_fields,
)
from src.video.motion_source_preparation import STATUS_CANCELLED

logger = logging.getLogger(__name__)

#: The detector reads only the first frame the clip will use.
DETECTOR_FRAMES = (0,)
#: The longest part of a lined-up whole-driver clip: an aligned preparation accepts at most
#: ``MAX_UNIQUE_SOURCE_FRAMES`` (121) distinct source frames, and a part is ``4n+1`` frames, so 121.
ALIGNED_MAX_PART_FRAMES = (MAX_UNIQUE_SOURCE_FRAMES - 1) // 4 * 4 + 1
_PREPARED_FIELD = "prepared_motion_source"
#: Said instead of an unexpected error's own text, which can hold local paths and also reaches the phone.
_UNEXPECTED = "Lining it up failed on the PC (see the log)."
_UNREADABLE = "The driving video could not be read for the line-up."
_UNPREPARED = "The lined-up frames could not be prepared."
#: The reasons an owner can act on, by code.  Never the outcome's own message: it can hold a local path.
_REASONS = {
    "too_many_frames": "The clip needs too many different frames to line up; choose a shorter length.",
    "frame_too_large": "The driving video's frames are too large to line up.",
    "unsupported_pixel_format": (
        "The driving video's pixel format cannot be lined up; re-encode it as standard 4:2:0."
    ),
    "file_missing": "The driving video file is missing on the PC.",
    "ffmpeg_unavailable": "FFmpeg was not found on the PC.",
    "timeout": "Reading the driving video for the line-up took too long.",
}


class LineUpCancelled(Exception):
    """The caller's ``cancel`` was set."""


class LineUpFailed(Exception):
    """The fit or the aligned preparation could not be done; the message is the short reason."""


@dataclass(frozen=True)
class DetectedFit:
    intent: Any
    target: Any
    fit: Any


@dataclass(frozen=True)
class LineUp:
    outcome: str
    record: Mapping[str, Any] | None = None
    reason: str = ""
    detected: DetectedFit | None = None

    def fields(self) -> dict[str, Any]:
        """The form fields this adds: the aligned record, or what happened instead."""

        if self.record is not None:
            return {_PREPARED_FIELD: self.record}
        return outcome_fields(self.outcome, self.reason)


def _stop(cancel: threading.Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise LineUpCancelled()


def _failure(outcome: Any, otherwise: str) -> LineUpFailed:
    """The short reason for frames that could not be had; the full one goes to the PC's log."""

    code = str(getattr(outcome, "code", "") or "")
    logger.warning(
        "Line-up frames unavailable (%s): %s", code or "no code", getattr(outcome, "message", "")
    )
    return LineUpFailed(_REASONS.get(code, otherwise))


def detect_fit(
    video: Any,
    form: Mapping[str, Any],
    window: Mapping[str, Any],
    cancel: threading.Event | None = None,
) -> DetectedFit:
    """The detector over the driver's first used frame.  Raises ``LineUpFailed``."""

    _stop(cancel)
    request = {**window, "intent": IDENTITY}
    loaded = video.load_alignment_frames(form, request, DETECTOR_FRAMES, cancel)
    _stop(cancel)
    if not getattr(loaded, "ok", False) or loaded.target is None:
        raise _failure(loaded, _UNREADABLE)
    fit = video.detect_alignment_fit(form, request, loaded, False, cancel)
    _stop(cancel)
    if fit.intent is None:
        raise LineUpFailed(str(fit.message or "No fit was found."))
    try:
        intent = fit.intent.normalized(loaded.target)
    except AlignmentError as error:
        raise LineUpFailed(str(error)) from error
    return DetectedFit(intent, loaded.target, fit)


def prepare_aligned(
    video: Any,
    form: Mapping[str, Any],
    window: Mapping[str, Any],
    intent: Any,
    cancel: threading.Event | None = None,
) -> Mapping[str, Any]:
    """The aligned driving clip's record.  Raises ``LineUpFailed``."""

    outcome = video.prepare_aligned_motion_source(form, {**window, "intent": intent}, cancel)
    if getattr(outcome, "status", "") == STATUS_CANCELLED:
        raise LineUpCancelled()
    record = getattr(outcome, "record", None)
    if not getattr(outcome, "prepared", False) or not record:
        raise _failure(outcome, _UNPREPARED)
    return record  # type: ignore[no-any-return]


def applied_intent(record: Mapping[str, Any]) -> AlignmentIntent:
    """The transform an aligned record was made with, to cut other windows of the same driver the same way."""

    try:
        intent = record["alignment"]["intent"]
        return AlignmentIntent(
            scale=float(intent["scale"]),
            translate_x=float(intent["translate_x"]),
            translate_y=float(intent["translate_y"]),
            mirror=bool(intent["mirror"]),
            origin=str(intent["origin"]),
        )
    except (KeyError, TypeError, ValueError) as error:
        raise LineUpFailed("The applied line-up could not be read.") from error


def line_up(
    video: Any,
    form: Mapping[str, Any],
    window: Mapping[str, Any],
    *,
    cancel: threading.Event | None = None,
) -> LineUp:
    """Fit the driver's person over the picture's and prepare that clip.  Raises only ``LineUpCancelled``."""

    try:
        support = video.motion_alignment_support(form)
        if not support.supported:
            return LineUp(OUTCOME_UNSUPPORTED, reason=support.reason)
        detected = detect_fit(video, form, window, cancel)
        record = prepare_aligned(video, form, window, detected.intent, cancel)
    except LineUpFailed as error:
        return LineUp(OUTCOME_FAILED, reason=str(error))
    except LineUpCancelled:
        raise
    except Exception:  # N1: whatever goes wrong while lining up, the job still queues unaligned
        logger.exception("Lining the driving video up failed")
        return LineUp(OUTCOME_FAILED, reason=_UNEXPECTED)
    return LineUp(OUTCOME_ALIGNED, record=record, detected=detected)


__all__ = [
    "ALIGNED_MAX_PART_FRAMES",
    "DETECTOR_FRAMES",
    "DetectedFit",
    "LineUp",
    "LineUpCancelled",
    "LineUpFailed",
    "applied_intent",
    "detect_fit",
    "line_up",
    "prepare_aligned",
]
