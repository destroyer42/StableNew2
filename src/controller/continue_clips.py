"""Continue several clips with one action (PC-CATCH-UP-1), Tk-free: the desktop's side of the phone's batch Continue.

:func:`plan_continuations` reads every clip and says what each would do or why it cannot be continued; it writes and
queues nothing. :func:`queue_continuations` then queues the planned ones, each through
:func:`src.controller.continue_clip.continue_clip` like a single Continue. A clip whose engine cannot make Storyboard
takes becomes an ordinary Make Video of its chosen frame, submitted as the tab submits one (``submit``), with the same
values the phone gives it. There is no second compiler or queue path.
"""

from __future__ import annotations

import secrets
import shutil
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.app.site_phone_video import make_video_spec, phone_specs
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
from src.video.ltx25_loras import LTX_LORAS_KEY, carry_ltx_loras
from src.video.motion_intent import (
    MOTION_INTENT_FIELD,
    compose_prompt,
    frames_for_duration,
    length_policy,
    motion_intent_record,
)
from src.video.scene_prompt_clean import typed_video_words
from src.video.storyboard_root import StoryboardRootError, clip_last_frame
from src.video.wan_helper_loras import HELPER_LORAS_KEY, carry_helper_loras
from src.video.workflow_frame_count import frame_count_policy

NO_WORDS = "It has no words of its own; type what happens next."
ONE_LENGTH = "Its engine has one length; choose each clip's own length."
NO_FRAMES = "It has no frames to continue from."
FRAMES_FOLDER = "continue_frames"
#: ``(source picture, form)`` -> the queued job's id (the Video Workflow controller's Make Video submit).
Submit = Callable[[str, dict[str, Any]], str]


@dataclass(frozen=True)
class ManyChoices:
    """What applies to every clip. An empty text and a ``seconds`` of ``None`` keep each clip's own."""

    motion: str = ""
    prompt: str = ""
    negative: str = ""
    pick: str = DEFAULT_PICK
    seconds: float | None = None
    #: Helper LoRA slots for all of them; ``None`` keeps each clip's own and ``()`` uses none.
    helpers: tuple[Mapping[str, Any], ...] | None = None


@dataclass(frozen=True)
class NewClip:
    """The Make Video a clip that cannot join a Storyboard is started as."""

    workflow_id: str
    workflow_version: str
    label: str
    frame_count: int
    seconds: float


@dataclass(frozen=True)
class PlannedContinuation:
    clip: ClipContinuation
    handoff: Handoff
    frame_count: int | None
    new_clip: NewClip | None = None
    #: What the clip will not take along, and why.
    notes: tuple[str, ...] = ()

    @property
    def line(self) -> str:
        if self.new_clip is None:
            where = "its Storyboard" if self.clip.storyboard_id else "a new Storyboard"
            said = f"{self.clip.workflow_label}, from {self.handoff.describe()}, in {where}"
        else:
            said = (
                f"its engine cannot continue in a Storyboard: a new clip from {self.handoff.describe()} "
                f"with {self.new_clip.label}, {self.new_clip.seconds:.1f} s"
            )
        return " ".join((said + ".", *self.notes)) if self.notes else said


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


def _video_words(typed: str, own: str) -> str:
    """What was typed, else the clip's own, as a video model gets it. Typed words that are all syntax keep the own."""

    return typed_video_words(" ".join(typed.split())) or typed_video_words(own)


def _sent_notes(
    clip: ClipContinuation, choices: ManyChoices, words: tuple[str, str, str]
) -> list[str]:
    """The words as they are sent, for the plan, where picture-prompt syntax was removed from them."""

    scene, motion, negative = words
    typed = (choices.prompt, choices.motion, choices.negative)
    own = (clip.prompt, clip.motion_phrase, clip.negative_prompt)
    before = [" ".join((new or old or "").split()) for new, old in zip(typed, own, strict=True)]
    changed = [was != " ".join(now.split()) for was, now in zip(before, words, strict=True)]
    notes = []
    if changed[0] or changed[1]:
        notes.append(f"Sends: {compose_prompt(scene, motion)}")
    if changed[2]:
        notes.append(f"Avoid sends: {negative or 'the engine default'}")
    return notes


def _words(clip: ClipContinuation, choices: ManyChoices) -> tuple[str, str, str]:
    """``(scene, motion, negative)`` the clip would run with, picture-prompt syntax removed."""

    motion = _video_words(choices.motion, clip.motion_phrase)
    scene = _video_words(choices.prompt, clip.prompt)
    negative = _video_words(choices.negative, clip.negative_prompt)
    if not compose_prompt(scene, motion).strip():
        raise ContinueRefused(NO_WORDS)
    return scene, motion, negative


def _new_clip(
    service: StoryboardSubmissionService, clip: ClipContinuation, seconds: float | None
) -> tuple[Any, NewClip]:
    spec = make_video_spec(phone_specs(service.registry))
    if spec is None:
        raise ContinueRefused(clip.reason)
    declared = frame_count_policy(spec)
    policy = length_policy(declared) if declared else None
    if policy is None:
        raise ContinueRefused(clip.reason)
    wanted = clip.seconds if seconds is None else seconds
    count = policy.default if wanted is None else frames_for_duration(wanted, policy).frames
    label = str(spec.display_name or spec.workflow_id)
    return spec, NewClip(
        spec.workflow_id, spec.workflow_version, label, count, policy.seconds(count)
    )


def _helpers(spec: Any, clip: ClipContinuation, choices: ManyChoices) -> tuple[list[Any], str]:
    """The helper slots ``clip`` runs with on ``spec``, and why it keeps none of its own. A chosen helper the engine
    cannot take refuses the clip, as on the phone."""

    if choices.helpers is None:
        return carry_helper_loras(spec, clip.helper_record)
    slots, why = carry_helper_loras(spec, choices.helpers)
    if why:
        raise ContinueRefused(why)
    return slots, ""


def _planned(
    service: StoryboardSubmissionService, job_id: str, choices: ManyChoices
) -> PlannedContinuation:
    clip = inspect_continuation(service, job_id)
    notes = _sent_notes(clip, choices, _words(clip, choices))
    frame_count = None
    new_clip = None
    if clip.takes_storyboard:
        if choices.seconds is not None:
            if clip.policy is None:
                raise ContinueRefused(ONE_LENGTH)
            frame_count = frames_for_duration(choices.seconds, clip.policy).frames
        if choices.helpers is None:
            dropped, lora_dropped = clip.helpers_dropped, clip.ltx_lora_dropped
        else:
            if choices.helpers:
                spec = service.registry.get(clip.workflow_id, clip.workflow_version)
                _helpers(spec, clip, choices)
            dropped, lora_dropped = "", clip.ltx_lora_dropped
    else:
        spec, new_clip = _new_clip(service, clip, choices.seconds)
        _slots, dropped = _helpers(spec, clip, choices)
        _lora, lora_dropped = carry_ltx_loras(spec, clip.ltx_lora_record)
    if dropped:
        notes.append(f"Its helper LoRAs are not carried: {dropped}")
    if lora_dropped:
        notes.append(f"Its LoRA is not carried: {lora_dropped}")
    with tempfile.TemporaryDirectory(prefix="stablenew-continue-") as scratch:
        frames = continuation_frames(service, clip, scratch)
        if not frames:
            raise ContinueRefused(clip.reason or NO_FRAMES)
        handoff = choose_handoff(clip, frames, choices.pick)
    return PlannedContinuation(clip, handoff, frame_count, new_clip, tuple(notes))


def _kept_frame(
    service: StoryboardSubmissionService, clip: ClipContinuation, handoff: Handoff
) -> str:
    """The chosen frame as a file that stays, under the Output root (where a single Continue keeps it)."""

    folder = Path(service.output_root()) / FRAMES_FOLDER / clip.job_id
    with tempfile.TemporaryDirectory(prefix="stablenew-continue-") as scratch:
        frames = continuation_frames(service, clip, scratch)
        if handoff.index is None or handoff.index >= len(frames):
            try:
                return str(clip_last_frame(service.job_repository(), clip.job_id, folder))
            except StoryboardRootError as exc:
                raise ContinueRefused(NO_FRAMES) from exc
        folder.mkdir(parents=True, exist_ok=True)
        kept = folder / f"frame_{handoff.index + 1:04d}.png"
        source = Path(frames[handoff.index])
        if source != kept:
            shutil.copyfile(source, kept)
    return str(kept)


def _queue_new_clip(
    service: StoryboardSubmissionService,
    item: PlannedContinuation,
    choices: ManyChoices,
    submit: Submit,
) -> str:
    new = item.new_clip
    assert new is not None
    clip = item.clip
    scene, motion, negative = _words(clip, choices)
    spec = service.registry.get(new.workflow_id, new.workflow_version)
    form: dict[str, Any] = {
        "workflow_id": new.workflow_id,
        "workflow_version": new.workflow_version,
        "experimental_opt_in": False,
        "frame_count": new.frame_count,
        "interpolation": {"enabled": True},
        "prompt": compose_prompt(scene, motion),
        "negative_prompt": negative,
        "seed": secrets.randbelow(2**31),
    }
    if motion.strip():
        form[MOTION_INTENT_FIELD] = motion_intent_record(
            intent="continue_clip",
            preset=None,
            preset_modified=False,
            motion_phrase=motion,
            duration=None,
            basis={},
        )
    helpers, _why = _helpers(spec, clip, choices)
    if helpers:
        form[HELPER_LORAS_KEY] = helpers
    lora, _why = carry_ltx_loras(spec, clip.ltx_lora_record)
    if lora:
        form[LTX_LORAS_KEY] = lora
    return submit(_kept_frame(service, clip, item.handoff), form)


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


def queue_continuations(
    service: StoryboardSubmissionService, plan: ContinuationPlan, submit: Submit | None = None
) -> ManyResult:
    """Queue every planned clip, with a new seed each. One that is refused now is reported; the others still run."""

    job_ids: list[str] = []
    refused: list[NotContinued] = []
    for item in plan.ready:
        clip = item.clip
        try:
            if item.new_clip is not None:
                if submit is None:
                    raise ContinueRefused(clip.reason)
                job_ids.append(_queue_new_clip(service, item, plan.choices, submit))
                continue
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
                helper_loras=plan.choices.helpers,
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
    "NewClip",
    "NotContinued",
    "PlannedContinuation",
    "plan_continuations",
    "queue_continuations",
]
