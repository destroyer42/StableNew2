"""The pure planner of a motion scene: its ordered parts become the segments of one Animate-2 job (MOTION-SCENE-1).

``docs/work_packages/MOTION-SCENE_design.md`` has the reasons. Each part follows its own driver clip, so this fills the
whole-driver plan (``whole_driver_plan.py``) part by part instead of cutting one long driver. Part 1 starts from the
picture; every later segment carries one frame and re-reads the picture. A part longer than one engine clip is split
evenly. Lengths are ``4n+1``, rounded down to what the part's movement really holds, so no pose is held at an end.

It reads no file, clock or queue.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from src.video.motion_intent import LengthPolicy
from src.video.motion_library.scenes import MIN_PARTS, MotionSceneError, ScenePart
from src.video.sequence_plan import (
    DEFAULT_OVERLAP_CARRY,
    MAX_SEQUENCE_SEGMENTS,
    MAX_SEQUENCE_TOTAL_FRAMES,
)
from src.video.whole_driver_plan import PlannedSegment, WholeDriverPlan, split_units

#: Minutes one 121-frame segment took on the owner's card, shortest and longest.
MINUTES_PER_CLIP: Final = (7, 10)
_TIMED_FRAMES: Final = 121


@dataclass(frozen=True, slots=True)
class SceneSegment:
    """What segment ``k`` of ``MotionScenePlan.whole`` follows."""

    part: int
    sha256: str
    #: Seconds into the driver clip.
    start: float
    words: str


@dataclass(frozen=True, slots=True)
class MotionScenePlan:
    whole: WholeDriverPlan
    segments: tuple[SceneSegment, ...]
    parts: int
    #: MOTION-SCENE-3: the picture each part re-reads; ``""`` is the job's own.
    pictures: tuple[str, ...]

    @property
    def minutes(self) -> tuple[int, int]:
        clips = self.whole.generated_frames / _TIMED_FRAMES
        low, high = MINUTES_PER_CLIP
        return math.ceil(clips * low), math.ceil(clips * high)

    def summary(self) -> str:
        """Parts, seconds of film and expected time, for the screen before Queue."""

        low, high = self.minutes
        return f"{self.parts} parts, {self.whole.total_seconds:.1f} s of film, about {low} to {high} minutes."


def plan_motion_scene(
    parts: Sequence[ScenePart],
    policy: LengthPolicy,
    *,
    first: tuple[str, str],
    continuation: tuple[str, str],
    pictures: Sequence[str] = (),
) -> MotionScenePlan:
    """The deterministic plan of ``parts``; :class:`MotionSceneError` says in plain words why there is none."""

    if len(parts) < MIN_PARTS:
        raise MotionSceneError("A motion scene has two or more parts.")
    if pictures and len(pictures) != len(parts):
        raise MotionSceneError("Give one picture per part, or none.")
    chosen = tuple(pictures) or ("",) * len(parts)
    planned: list[PlannedSegment] = []
    follows: list[SceneSegment] = []
    fits = 0
    longest = (policy.maximum - policy.offset) // policy.step
    shortest = (policy.minimum - policy.offset) // policy.step
    start = played = generated = 0
    for number, part in enumerate(parts):
        part.check()
        held = math.floor((part.frames - 1) * policy.fps / part.fps + 1e-6) + 1
        units = (held - policy.offset) // policy.step
        if units < shortest:
            raise MotionSceneError(
                f"Part {number + 1} holds {part.frames / part.fps:.1f} s of movement; a part is at least "
                f"{policy.minimum / policy.fps:.1f} s."
            )
        inside = 0
        for piece, steps in enumerate(split_units(units, longest)):
            frames = steps * policy.step + policy.offset
            overlap = DEFAULT_OVERLAP_CARRY if planned else 0
            blend = part.join_blend_frames if planned and not piece else 0
            if blend >= frames - overlap:
                raise MotionSceneError(f"The join blend before part {number + 1} is too long.")
            planned.append(
                PlannedSegment(
                    index=len(planned),
                    workflow_id=(continuation if planned else first)[0],
                    workflow_version=(continuation if planned else first)[1],
                    frame_count=frames,
                    overlap_frames=overlap,
                    window_start=start,
                    window_end=start + frames,
                    output_start=played,
                    output_frames=frames - overlap,
                    blend_frames=blend,
                )
            )
            follows.append(
                SceneSegment(
                    part=number,
                    sha256=part.sha256,
                    start=round(part.start_frame / part.fps + inside / policy.fps, 6),
                    words=part.words,
                )
            )
            inside += frames - DEFAULT_OVERLAP_CARRY
            start += frames - DEFAULT_OVERLAP_CARRY
            played += frames - overlap
            generated += frames
        if len(planned) <= MAX_SEQUENCE_SEGMENTS and generated <= MAX_SEQUENCE_TOTAL_FRAMES:
            fits = number + 1
    if fits < len(parts):
        raise MotionSceneError(
            f"This scene has {len(parts)} parts and one job cannot hold them all: the first {fits} fit. "
            "Nothing was queued."
        )
    whole = WholeDriverPlan(
        fps=policy.fps,
        segments=tuple(planned),
        total_frames=played,
        driver_frames=played,
        join_blend_frames=max(segment.blend_frames for segment in planned),
        cache=False,
        notes=(),
        advisory="",
    )
    return MotionScenePlan(whole, tuple(follows), len(parts), chosen)


__all__ = ["MINUTES_PER_CLIP", "MotionScenePlan", "SceneSegment", "plan_motion_scene"]
