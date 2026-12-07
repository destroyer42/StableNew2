"""The pure planner for "follow the whole driving video" (ANIM-LONG).

A driving video longer than one Animate-2 clip is followed as one job of several Animate-2 segments.  This module turns
"the driver holds N frames at the clip's rate" into the segments of that job: how many, how long each, which driver
window each follows, and what reaches the clip.  It reads no file or clock and imports nothing from the GUI, queue,
controller or NJR layers; the controller facade ``src/controller/whole_driver_clip.py`` builds the job from it.

Arithmetic (all lengths are Wan's ``4n+1``)
    A clip made of segments that each drop the one frame carried from the segment before holds ``4K + 1`` frames in all,
    where ``K`` is the sum of each segment's ``(frames - 1) / 4``.  The planner takes the largest ``K`` the driver (and
    :data:`WHOLE_DRIVER_MAX_FRAMES`, the cap of about 20 s) allows, uses the fewest segments that each fit the engine's
    longest clip, and splits ``K`` **evenly** between them, so no segment is much shorter than another (the earlier
    segments take the one extra step when ``K`` does not divide).  The cap is 481 frames (20.04 s at 24 fps): exactly
    four 121-frame segments.

Windows
    Segment ``k`` follows the driven timeline's frames ``[start_k, end_k)``.  ``start_0`` is 0 and ``start_k`` is the
    last frame of the window before it, ``end_{k-1} - 1``, because the carried frame (generated frame 0 of segment
    ``k``) is conditioned on that driver frame and is then dropped at the join (``overlap_frames`` 1).  So the first
    frame segment ``k`` keeps is the next unused driver frame, and the driver is followed once, in order, with no gap and
    no repeat.

Join blend
    ``join_blend_frames`` (0 = off) is the VUX-9c seam blend: the first N kept frames of each later segment dissolve
    from the frame before them.  It is frozen in the plan, per segment.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from src.video.motion_intent import LengthPolicy
from src.video.sequence_plan import (
    DEFAULT_OVERLAP_CARRY,
    MAX_SEAM_BLEND_FRAMES,
    MAX_SEQUENCE_SEGMENTS,
    MAX_SEQUENCE_TOTAL_FRAMES,
)

#: The longest whole-driver clip: 481 frames, 20.04 s at 24 fps (four 121-frame segments).  A longer driver is followed
#: for this long and the rest is not used (said in the plan's notes).
WHOLE_DRIVER_MAX_FRAMES: Final = 481
#: The most frames of join blend (a dissolve over a few frames around each join; 0 is a hard cut).
MAX_JOIN_BLEND_FRAMES: Final = min(8, MAX_SEAM_BLEND_FRAMES)

#: Shown above the single-clip maximum, in the style of the engine's own long-clip advisory.
LONG_CLIP_ADVISORY: Final = (
    "Longer than one clip: it is made in parts, each starting from the last frame of the one before and re-anchored "
    "on your picture. Expect a long run and more RAM, and watch the joins; this has not been run on the GPU yet."
)


class WholeDriverRefused(ValueError):
    """The request cannot be planned.  ``code`` is stable; the message is written for the operator.

    Codes: ``request``, ``driver``, ``too_short``, ``blend``, ``too_long``."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class PlannedSegment:
    index: int
    workflow_id: str
    workflow_version: str
    #: Frames the engine generates (``4n+1``).
    frame_count: int
    #: Leading frames dropped at the join (the carried frame); 0 for the first segment.
    overlap_frames: int
    #: The driven timeline's frames this segment follows, end exclusive.
    window_start: int
    window_end: int
    #: Where this segment's first kept frame lands in the clip, and how many it keeps.
    output_start: int
    output_frames: int
    #: Frames dissolved from the frame before (0 for the first segment, and when the blend is off).
    blend_frames: int


@dataclass(frozen=True, slots=True)
class WholeDriverPlan:
    fps: int
    segments: tuple[PlannedSegment, ...]
    total_frames: int
    driver_frames: int
    join_blend_frames: int
    cache: bool
    notes: tuple[str, ...]
    #: Set when the clip is longer than one engine clip (the long-clip advisory is shown).
    advisory: str

    @property
    def total_seconds(self) -> float:
        return self.total_frames / self.fps

    @property
    def single_clip(self) -> bool:
        """The whole driver fits in one clip: an ordinary single driven clip, not a sequence."""

        return len(self.segments) == 1

    @property
    def unused_driver_frames(self) -> int:
        return max(0, self.driver_frames - self.total_frames)

    @property
    def generated_frames(self) -> int:
        return sum(segment.frame_count for segment in self.segments)

    def timeline(self) -> tuple[str, ...]:
        fps = self.fps
        return tuple(
            f"{segment.output_start / fps:.1f}-{(segment.output_start + segment.output_frames) / fps:.1f} s: "
            f"segment {segment.index + 1}, driver frames {segment.window_start}-{segment.window_end - 1}"
            for segment in self.segments
        )


def split_units(total_units: int, per_segment_max: int) -> list[int]:
    """``total_units`` steps split evenly over the fewest segments of at most ``per_segment_max`` steps each.

    The earlier segments take the extra step when it does not divide."""

    segments = max(1, math.ceil(total_units / per_segment_max))
    base, extra = divmod(total_units, segments)
    return [base + 1 if index < extra else base for index in range(segments)]


def plan_whole_driver(
    driver_frames: int,
    policy: LengthPolicy,
    *,
    first: tuple[str, str],
    continuation: tuple[str, str],
    join_blend_frames: int = 0,
    cache: bool = False,
    max_frames: int = WHOLE_DRIVER_MAX_FRAMES,
    max_part_frames: int | None = None,
) -> WholeDriverPlan:
    """The deterministic plan for following ``driver_frames`` driver frames (at the clip's rate, after the operator's
    window and rate conversion).  ``policy`` is the first segment's engine; ``first`` and ``continuation`` are the
    ``(workflow_id, version)`` the first and every later segment run.  :class:`WholeDriverRefused` when it cannot be
    done.  ``max_part_frames`` caps each part below the engine's own longest clip (the phone's line-up works on at most 96
    frames, so its parts are 93 at most)."""

    if isinstance(driver_frames, bool) or not isinstance(driver_frames, int) or driver_frames < 1:
        raise WholeDriverRefused("driver", "The driving video has no frames to follow.")
    if policy.offset != 1 or (policy.minimum - 1) % policy.step:
        raise WholeDriverRefused(
            "request", "The engine does not generate lengths of the form 4n+1."
        )
    blend = _blend(join_blend_frames)
    usable = min(driver_frames, max_frames)
    units = (usable - policy.offset) // policy.step
    if units < (policy.minimum - policy.offset) // policy.step:
        raise WholeDriverRefused(
            "too_short",
            f"The driving video holds {driver_frames / policy.fps:.1f} s; a clip is at least "
            f"{policy.minimum / policy.fps:.1f} s.",
        )
    longest = policy.maximum if max_part_frames is None else min(policy.maximum, max_part_frames)
    per_segment = (longest - policy.offset) // policy.step
    if per_segment < 1:
        raise WholeDriverRefused(
            "request", "A part cannot be shorter than the engine's shortest clip."
        )
    parts = split_units(units, per_segment)
    if len(parts) > MAX_SEQUENCE_SEGMENTS:
        raise WholeDriverRefused(
            "too_long",
            f"This clip needs {len(parts)} segments; one job runs at most {MAX_SEQUENCE_SEGMENTS}.",
        )
    segments: list[PlannedSegment] = []
    start = played = 0
    for index, step_count in enumerate(parts):
        frames = step_count * policy.step + policy.offset
        overlap = DEFAULT_OVERLAP_CARRY if index else 0
        kept = frames - overlap
        segments.append(
            PlannedSegment(
                index=index,
                workflow_id=(first if index == 0 else continuation)[0],
                workflow_version=(first if index == 0 else continuation)[1],
                frame_count=frames,
                overlap_frames=overlap,
                window_start=start,
                window_end=start + frames,
                output_start=played,
                output_frames=kept,
                blend_frames=blend if index else 0,
            )
        )
        start += frames - DEFAULT_OVERLAP_CARRY
        played += kept
    generated = sum(segment.frame_count for segment in segments)
    if generated > MAX_SEQUENCE_TOTAL_FRAMES:
        raise WholeDriverRefused(
            "too_long",
            f"This clip generates {generated} frames; one job generates at most {MAX_SEQUENCE_TOTAL_FRAMES}.",
        )
    if blend and len(segments) > 1 and blend >= min(s.output_frames for s in segments[1:]):
        raise WholeDriverRefused("blend", "The join blend is longer than a segment.")
    notes: list[str] = []
    if driver_frames > played:
        unused = driver_frames - played
        notes.append(
            f"The last {unused} driver frame(s) are not used"
            + (
                f" (a whole-driver clip is at most {max_frames / policy.fps:.0f} s)."
                if driver_frames > max_frames
                else "."
            )
        )
    advisory = LONG_CLIP_ADVISORY if len(segments) > 1 else ""
    return WholeDriverPlan(
        fps=policy.fps,
        segments=tuple(segments),
        total_frames=played,
        driver_frames=driver_frames,
        join_blend_frames=blend,
        cache=bool(cache),
        notes=tuple(notes),
        advisory=advisory,
    )


def _blend(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int | float) or value != int(value):
        raise WholeDriverRefused("blend", "The join blend is a whole number of frames.")
    blend = int(value)
    if not 0 <= blend <= MAX_JOIN_BLEND_FRAMES:
        raise WholeDriverRefused(
            "blend", f"The join blend is 0 (off) to {MAX_JOIN_BLEND_FRAMES} frames, not {blend}."
        )
    return blend


def driver_frames_at_rate(
    reported_frames: int | None,
    reported_fps: float | None,
    *,
    fps: int,
    start_s: float = 0.0,
    end_s: float | None = None,
    convert: bool = True,
) -> int | None:
    """How many frames at the clip's rate ``fps`` the driver supplies from ``start_s`` to ``end_s`` (or its end).

    With ``convert`` (the preparation's "real speed") frames are made at ``fps`` from the driver's own rate; without it
    each driver frame is one clip frame.  ``None`` when the driver says too little to know."""

    if not reported_frames or reported_frames < 1:
        return None
    if not convert:
        first = int(round(start_s * reported_fps)) if reported_fps else 0
        last = (
            reported_frames
            if end_s is None or not reported_fps
            else min(reported_frames, int(round(end_s * reported_fps)))
        )
        return max(0, last - first)
    if not reported_fps or reported_fps <= 0:
        return None
    seconds = reported_frames / reported_fps
    seconds = min(seconds, end_s) if end_s else seconds
    seconds = max(0.0, seconds - max(0.0, start_s))
    return int(math.floor(seconds * fps + 1e-6))


def segment_driver_requests(
    plan: WholeDriverPlan,
    base_request: Mapping[str, Any],
    *,
    start: float = 0.0,
    convert: bool = False,
) -> dict[int, dict[str, Any]]:
    """For each segment (by index), the preparation request that cuts its window from the driver.

    A driver already at the clip's rate (``convert`` false) is cut in its own frames: window ``[a, b)`` becomes
    ``start=a, end=b, unit=frames``, offset by the operator's own start (``start``, in driver frames).  A driver at
    another rate is cut in seconds with the preparation's real-speed conversion: the segment starts at
    ``start + a / fps`` (``start`` in seconds) and its length
    (the segment's own frame count) is the conversion's output, so the movement plays at its true speed."""

    requests: dict[int, dict[str, Any]] = {}
    for segment in plan.segments:
        request = {
            key: value
            for key, value in base_request.items()
            if key
            not in (
                "start",
                "end",
                "unit",
                "fps_conversion",
                "driver_length_mode",
                "driver_lead_in_s",
            )
        }
        if convert:
            request.update(
                start=round(start + segment.window_start / plan.fps, 6),
                end=None,
                unit="seconds",
                fps_conversion="workflow_rate",
            )
        else:
            first = int(round(start))
            request.update(
                start=first + segment.window_start,
                end=first + segment.window_end,
                unit="frames",
                fps_conversion="none",
            )
        requests[segment.index] = request
    return requests


__all__ = [
    "LONG_CLIP_ADVISORY",
    "MAX_JOIN_BLEND_FRAMES",
    "WHOLE_DRIVER_MAX_FRAMES",
    "PlannedSegment",
    "WholeDriverPlan",
    "WholeDriverRefused",
    "driver_frames_at_rate",
    "plan_whole_driver",
    "segment_driver_requests",
    "split_units",
]
