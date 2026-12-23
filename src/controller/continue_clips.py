"""Continue several clips with one action (PC-CATCH-UP-1), Tk-free: the desktop's side of the phone's batch Continue.

:func:`plan_continuations` reads every clip and says what each would do or why it cannot be continued; it writes and
queues nothing. :func:`queue_continuations` then queues the planned ones, each through
:func:`src.controller.continue_clip.continue_clip` like a single Continue. There is no second compiler or queue path.
"""

from __future__ import annotations

import tempfile
from collections.abc import Sequence
from dataclasses import dataclass

from src.controller.continue_clip import (
    ClipContinuation,
    ContinueRefused,
    choose_handoff,
    continuation_frames,
    continue_clip,
    inspect_continuation,
)
from src.controller.storyboard_submission_service import StoryboardSubmissionService
from src.video.handoff_frame import DEFAULT_PICK, Handoff
from src.video.motion_intent import compose_prompt, frames_for_duration

NO_WORDS = "It has no words of its own; type what happens next."
ONE_LENGTH = "Its engine has one length; choose each clip's own length."
NO_FRAMES = "It has no frames to continue from."


@dataclass(frozen=True)
class ManyChoices:
    """What applies to every clip. An empty text and a ``seconds`` of ``None`` keep each clip's own."""

    motion: str = ""
    prompt: str = ""
    negative: str = ""
    pick: str = DEFAULT_PICK
    seconds: float | None = None


@dataclass(frozen=True)
class PlannedContinuation:
    clip: ClipContinuation
    handoff: Handoff
    frame_count: int | None

    @property
    def line(self) -> str:
        where = "its Storyboard" if self.clip.storyboard_id else "a new Storyboard"
        return f"{self.clip.workflow_label}, from {self.handoff.describe()}, in {where}"


@dataclass(frozen=True)
class NotContinued:
    job_id: str
    reason: str


@dataclass(frozen=True)
class ContinuationPlan:
    choices: ManyChoices
    ready: tuple[PlannedContinuation, ...]
    refused: tuple[NotContinued, ...]


@dataclass(frozen=True)
class ManyResult:
    job_ids: tuple[str, ...]
    refused: tuple[NotContinued, ...]


def _words(clip: ClipContinuation, choices: ManyChoices) -> tuple[str, str, str]:
    """``(scene, motion, negative)`` the clip would run with."""

    motion = " ".join(choices.motion.split()) or clip.motion_phrase
    scene = " ".join(choices.prompt.split()) or clip.prompt
    negative = " ".join(choices.negative.split()) or clip.negative_prompt
    if not compose_prompt(scene, motion).strip():
        raise ContinueRefused(NO_WORDS)
    return scene, motion, negative


def _planned(
    service: StoryboardSubmissionService, job_id: str, choices: ManyChoices
) -> PlannedContinuation:
    clip = inspect_continuation(service, job_id)
    if not clip.takes_storyboard:
        raise ContinueRefused(clip.reason)
    _words(clip, choices)
    frame_count = None
    if choices.seconds is not None:
        if clip.policy is None:
            raise ContinueRefused(ONE_LENGTH)
        frame_count = frames_for_duration(choices.seconds, clip.policy).frames
    with tempfile.TemporaryDirectory(prefix="stablenew-continue-") as scratch:
        frames = continuation_frames(service, clip, scratch)
        if not frames:
            raise ContinueRefused(NO_FRAMES)
        handoff = choose_handoff(clip, frames, choices.pick)
    return PlannedContinuation(clip, handoff, frame_count)


def plan_continuations(
    service: StoryboardSubmissionService, job_ids: Sequence[str], choices: ManyChoices
) -> ContinuationPlan:
    """What continuing each of ``job_ids`` would do; one clip that cannot be continued does not stop the others."""

    ready: list[PlannedContinuation] = []
    refused: list[NotContinued] = []
    for job_id in dict.fromkeys(job_ids):
        try:
            ready.append(_planned(service, job_id, choices))
        except (ValueError, RuntimeError, OSError, KeyError) as exc:
            refused.append(NotContinued(job_id, str(exc) or "It could not be read."))
    return ContinuationPlan(choices, tuple(ready), tuple(refused))


def queue_continuations(service: StoryboardSubmissionService, plan: ContinuationPlan) -> ManyResult:
    """Queue every planned clip, with a new seed each. One that is refused now is reported; the others still run."""

    job_ids: list[str] = []
    refused: list[NotContinued] = []
    for item in plan.ready:
        clip = item.clip
        try:
            fresh = inspect_continuation(
                service, clip.job_id
            )  # an earlier one may have added to its Storyboard
            scene, motion, negative = _words(fresh, plan.choices)
            result = continue_clip(
                service,
                fresh,
                prompt=scene,
                motion_phrase=motion,
                negative_prompt=negative,
                frame_count=item.frame_count,
                ltx_loras=clip.ltx_loras,  # the planned one: refused, not dropped, if its file went
                handoff=item.handoff,
                experimental_opt_in=clip.experimental,
            )
        except (ValueError, RuntimeError, OSError, KeyError) as exc:
            refused.append(NotContinued(clip.job_id, str(exc) or "It could not be queued."))
            continue
        job_ids.extend(result.job_ids)
    return ManyResult(tuple(job_ids), tuple(refused))


__all__ = [
    "ContinuationPlan",
    "ManyChoices",
    "ManyResult",
    "NotContinued",
    "PlannedContinuation",
    "plan_continuations",
    "queue_continuations",
]
