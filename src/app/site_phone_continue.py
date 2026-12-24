"""The phone's ``continue_clip`` (V1-6): what continuing a published video would queue, compiled on the PC.

The video's job is found only by repository evidence (``resolve_published_clip``) and read through the V1-6 facade
(``src.controller.continue_clip``). Nothing is written or queued while preparing a Storyboard continuation; its take is
built when the request is admitted, through the admission the caller gives (``admit_phone_records``). A clip whose
engine cannot make Storyboard takes is offered as an ordinary Make Video of its last frame instead, and the summary
says so. Refusals are the schema's closed detail codes (``SiteOutputError``). Worker-safe; never Tk.

CONT-1: the words typed on the phone replace only the clip's motion phrase; the scene prompt stays, and the clip's
negative prompt, helper LoRAs and length go with it. The summary shows the whole prompt and says what is carried.

CONT-EDIT: the phone may edit the scene, negative and motion words, and the continuation starts from the sharpest of
the last frames, the last one, or the frame that was on screen (``src/video/handoff_frame.py``).
RECIPES-2: the phone may choose the helper LoRAs; without a choice the source clip's go with it.
"""

from __future__ import annotations

import hashlib
import shutil
import tempfile
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Final

from src.app.phone_control import clip_helpers, continue_motion
from src.app.phone_control.clip_sets import SETTINGS_VERSION
from src.app.phone_control.continue_sets import ContinueAsk, ask_changes, resolve_words
from src.app.site_media_files import SiteOutputError, inside
from src.app.site_phone_admission import PhonePreviewInput
from src.controller.continue_clip import (
    ClipContinuation,
    ContinueRefused,
    choose_handoff,
    continuation_frames,
    continue_clip,
    inspect_continuation,
)
from src.controller.ports.default_runtime_ports import DefaultWorkflowRegistryPort
from src.controller.storyboard_submission_service import StoryboardSubmissionService
from src.pipeline.policy_warnings import PolicyWarning
from src.video.handoff_frame import Handoff
from src.video.ltx25_loras import carry_ltx_loras, ltx_lora_text
from src.video.motion_intent import compose_prompt, frames_for_duration, length_policy
from src.video.storyboard_import import resolve_published_clip
from src.video.storyboard_root import StoryboardRootError, clip_last_frame
from src.video.video_workflow_njr_builder import VideoWorkflowNjrBuilder
from src.video.wan_helper_loras import carry_helper_loras, helper_slots
from src.video.workflow_frame_count import frame_count_policy
from src.video.workflow_warnings import accepted_workflow_warnings

#: Where a fallback's decoded last frame is kept, under the Output root.
FRAMES_FOLDER: Final = "continue_frames"
_PROMPT_SHOWN: Final = 120
#: ``KnownClip.cause -> detail``; anything else is ``provenance_unverified``.
_NO_JOB: Final = {
    "unfinished": "clip_job_unfinished",
    "unknown_job": "clip_job_unknown",
    "not_generated": "clip_not_generated",
    "unreadable": "app_busy",
}

#: ``njrs -> admitted job ids``, crossing ``JobService.submit_njrs`` once.
AdmitRecords = Callable[[list[Any]], Sequence[str]]
#: ``(output root, image, its sha256, prompt, seed, **the clip's own) -> (spec, preview input)``:
#: ``site_phone_video.gateway_make_video``.
MakeVideo = Callable[..., tuple[Any, Any]]
#: ``(frame, its SHA-256, prompt, negative prompt, the clip's length)`` -> the ``Clip`` to the end picture.
ToPicture = Callable[[Path, str, str, str, float | None], Any]


@dataclass(frozen=True)
class PhoneContinuation:
    """One compiled ``continue_clip``: what the summary shows and how it is admitted.

    Exactly one of ``build`` (a Storyboard take, built on admission) and ``video`` (the fallback's Make Video) is set.
    """

    lines: tuple[str, ...]
    warnings: tuple[PolicyWarning, ...]
    #: Everything that decides what would be queued, without ids or the seed.
    identity: tuple[str, ...]
    build: Callable[[AdmitRecords], list[str]] | None = None
    video: Any = None
    #: PHONE-CONTROL, when a length was asked: the new one and the clip's own ("5.1 s"), and whether the engine's
    #: limits moved it. Empty for an engine with one length.
    length: str = ""
    length_before: str = ""
    length_clamped: bool = False
    #: CONT-EDIT: the clip's own words (what fills the sheet), and what the phone changed.
    own: Mapping[str, str] = field(default_factory=dict)
    changes: tuple[Mapping[str, str], ...] = ()
    values: Mapping[str, Any] = field(default_factory=dict)
    #: STORY-MIX-2: the sheet's entries for the kinds of take this clip can have (``continue_motion.offer``).
    offer: Sequence[dict[str, Any]] = ()


class ContinueNeedsPrompt(SiteOutputError):
    """Neither the clip nor the phone gives any words; ``own`` fills the sheet so some can be typed."""

    def __init__(self, own: Mapping[str, str]) -> None:
        super().__init__("prompt_required")
        self.own = own
        self.offer: Sequence[dict[str, Any]] = ()


def phone_storyboard_service(
    repository: Any,
    root: Path,
    jobs: Callable[[], Any],
    new_id: Callable[[], str] = lambda: uuid.uuid4().hex,
) -> StoryboardSubmissionService:
    """The desktop's Storyboard service over the same repository and store, with its own builder: the gateway's
    worker never reaches into the tab's controller."""

    registry = DefaultWorkflowRegistryPort()
    return StoryboardSubmissionService(
        njr_builder=VideoWorkflowNjrBuilder(
            workflow_registry=registry, output_dir_provider=lambda: str(root)
        ),
        workflow_registry=registry,
        job_service=jobs,
        repository=lambda: repository,
        output_root=lambda: str(root),
        new_id=new_id,
    )


def published_clip_job(repository: Any, path: Path) -> str:
    """The job that made the published video at ``path``, or a refusal saying why there is none."""

    known = resolve_published_clip(path, repository=repository)
    if known.job_id is None:
        raise SiteOutputError(_NO_JOB.get(known.cause, "provenance_unverified"))
    return str(known.job_id)


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def shown_prompt(prompt: str, motion: str) -> str:
    """The prompt in one summary line; a long one is shortened in its scene, so what happens next still shows."""

    text, words = " ".join(prompt.split()), " ".join(motion.split())
    if len(text) <= _PROMPT_SHOWN or not words or not text.endswith(words) or text == words:
        return _cut(text, _PROMPT_SHOWN)
    head = max(_PROMPT_SHOWN - len(words) - 2, 30)
    return f"{text[:head].rstrip(' ,')}… {_cut(words, _PROMPT_SHOWN - head - 2)}"


def carried_lines(
    clip: ClipContinuation,
    *,
    length: str,
    helpers: Sequence[Mapping[str, Any]],
    dropped: str,
    replaced: frozenset[str] = frozenset(),
    lora: Sequence[Mapping[str, Any]] = (),
    lora_dropped: str = "",
) -> tuple[str, ...]:
    """The summary's lines saying what of the clip goes with the continuation, and what cannot."""

    kept = [
        part
        for part in (
            "scene prompt" if clip.prompt and "prompt" not in replaced else "",
            "negative prompt" if clip.negative_prompt and "negative" not in replaced else "",
            f"length {length}" if length else "",
            f"helpers {clip_helpers.text(helpers)}" if helpers else "",
            f"LoRA {ltx_lora_text(lora)}" if lora else "",
        )
        if part
    ]
    lines = [f"Carried from this clip: {', '.join(kept)}."] if kept else []
    if dropped:
        lines.append(f"Not carried: helpers {clip_helpers.text(clip.helper_record)}. {dropped}")
    if lora_dropped:
        lines.append(f"Not carried: LoRA {ltx_lora_text(clip.ltx_lora_record)}. {lora_dropped}")
    return tuple(lines)


def _length(clip: ClipContinuation, frames: int) -> str:
    if clip.policy is None:
        return ""
    return f"{clip.policy.seconds(frames):.1f} s"


@dataclass(frozen=True)
class _Plan:
    """What a continuation would run with: the clip's own words, replaced by whatever the phone changed."""

    clip: ClipContinuation
    own: Mapping[str, str]
    scene: str
    negative: str
    motion: str
    prompt: str
    replaced: frozenset[str]
    changes: tuple[Mapping[str, str], ...]
    values: Mapping[str, Any]
    #: The helper slots the phone chose; ``None``: the clip's own.
    helpers: Sequence[Mapping[str, Any]] | None = None


def _plan(clip: ClipContinuation, text: str, ask: ContinueAsk) -> _Plan:
    own = {"prompt": clip.prompt, "negative": clip.negative_prompt, "motion": clip.motion_phrase}
    words, cut = resolve_words(ask.words, own)
    # ``motion`` as edited; else the words typed in the one box of an older page; else the clip's own.
    motion = words["motion"] if "motion" in words else text.strip() or clip.motion_phrase
    scene = words.get("prompt") or clip.prompt
    negative = words.get("negative") or clip.negative_prompt
    prompt = compose_prompt(scene, motion)
    if not prompt:
        raise ContinueNeedsPrompt(own)
    changes, values = ask_changes(ask, words, own, cut)
    replaced = frozenset(change["key"].removesuffix("_removed") for change in changes)
    return _Plan(clip, own, scene, negative, motion, prompt, replaced, changes, values, ask.helpers)


def _chosen_helpers(
    plan: _Plan, spec: Any
) -> tuple[list[dict[str, Any]] | None, tuple[Mapping[str, str], ...], Mapping[str, Any]]:
    """``(the slots the phone chose for ``spec``, or None for the clip's own; the summary's change; its value)``.

    A choice the workflow cannot run is refused in the validator's words, never dropped."""

    if plan.helpers is None:
        return None, plan.changes, plan.values
    record = clip_helpers.checked("continue_clip", spec, plan.helpers, SETTINGS_VERSION)
    now, was = clip_helpers.text(record), clip_helpers.text(plan.clip.helper_record)
    if now == was:
        return helper_slots(record), plan.changes, plan.values
    change = {"key": "helpers", "label": "Helpers", "from": was, "to": now}
    return helper_slots(record), (*plan.changes, change), {**plan.values, "helpers": now}


def _digest(frames: Sequence[str], handoff: Handoff) -> str:
    if handoff.index is None:
        return ""
    return hashlib.sha256(Path(frames[handoff.index]).read_bytes()).hexdigest()


def compile_continuation(
    service: StoryboardSubmissionService,
    root: Path,
    path: Path,
    digest: str,
    text: str,
    seed: int,
    *,
    video: MakeVideo,
    seconds: float | None = None,
    ask: ContinueAsk | None = None,
    motion: continue_motion.MotionAsk | None = None,
    library: Any = None,
    onto: ToPicture | None = None,
) -> PhoneContinuation:
    """Continue the clip at ``path`` (already re-hashed as ``digest``): its scene prompt with ``text`` or the edited
    words of ``ask``, from the frame ``ask`` chooses.

    ``seconds`` asks for another length than the clip's own: the engine's nearest legal one (V1 5.3). Raises
    ``SiteOutputError`` (:class:`ContinueNeedsPrompt` when there are no words), ``HandoffError`` when the frame asked
    for cannot be placed, and ``SettingError`` for words that may not be used.

    ``motion`` makes it a motion-driven take that follows one of ``library``'s (the video lane) movements; it is never
    made prompt-driven instead, and what stops it is raised as an ``ActionRefused`` that says why.

    ``onto`` (PHONE-END-PICTURE) makes the clip from the chosen frame to an end picture: a clip of its own, never a
    Storyboard take, as the PC makes it.
    """

    repository = service.job_repository()
    job_id = published_clip_job(repository, path)
    try:
        clip = inspect_continuation(service, job_id)
    except ContinueRefused as exc:
        raise SiteOutputError("operation_unsupported") from exc
    ask = ask or ContinueAsk()
    offer = continue_motion.offer(service.registry, clip, library)
    try:
        plan = _plan(clip, text, ask)
    except ContinueNeedsPrompt as empty:
        empty.offer = offer
        raise
    with tempfile.TemporaryDirectory(prefix="stablenew-continue-") as scratch:
        # A clip not yet in a Storyboard is read for this only; preparing publishes and queues nothing.
        frames = continuation_frames(service, clip, scratch)
        handoff = choose_handoff(clip, frames, ask.pick, ask.at_seconds)
        try:
            frame_digest = _digest(frames, handoff)
        except OSError as exc:
            raise SiteOutputError("operation_unsupported") from exc
        if onto is not None:
            chosen = None if handoff.index is None else Path(frames[handoff.index])
            made = _onto_picture(service, root, plan, handoff, chosen, Path(scratch), onto)
            return replace(made, offer=offer)
        if motion is not None:
            if not clip.takes_storyboard:
                raise continue_motion.refused(
                    "operation_unsupported", continue_motion.NO_STORYBOARD
                )
            frame = "" if handoff.index is None else frames[handoff.index]
            driven = _motion_driven(
                service,
                plan,
                motion,
                library,
                handoff,
                frame,
                seed=seed,
                text=text,
                ask=ask,
                digests=(digest, frame_digest),
            )
            return replace(driven, offer=offer)
        if not clip.takes_storyboard:
            chosen = None if handoff.index is None else Path(frames[handoff.index])
            fresh = _from_frame(
                service, root, plan, handoff, chosen, Path(scratch), seed, video, seconds
            )
            return replace(fresh, offer=offer)
    asked = None
    if seconds is not None and clip.policy is not None:
        asked = frames_for_duration(seconds, clip.policy)
    frame_count = clip.frame_count if asked is None else asked.frames
    spec = service.registry.get(clip.workflow_id, clip.workflow_version or None)
    slots, changes, values = _chosen_helpers(plan, spec)
    helpers = clip.helper_loras if slots is None else tuple(slots)

    def build(admit: AdmitRecords) -> list[str]:
        fresh = inspect_continuation(service, job_id)
        now = _plan(fresh, text, ask)
        result = continue_clip(
            service,
            fresh,
            prompt=now.scene,
            motion_phrase=now.motion,
            negative_prompt=now.negative,
            seed=str(seed),
            frame_count=None if asked is None else asked.frames,
            ltx_loras=clip.ltx_loras,  # the one the summary named: refused, not dropped, if its file went
            helper_loras=None if slots is None else tuple(slots),
            handoff=handoff,
            experimental_opt_in=clip.experimental,
            admit=admit,
        )
        return list(result.job_ids)

    where = "its Storyboard" if clip.storyboard_id else "a new Storyboard"
    own = "" if asked is not None else _length(clip, frame_count)
    if own and clip.length_clamped:
        own += " (the engine's limit)"
    return PhoneContinuation(
        lines=(
            f"Continues from {handoff.describe()}, in {where}.",
            " · ".join(
                part
                for part in (clip.workflow_label, _length(clip, frame_count), "new seed")
                if part
            ),
            f"Prompt: {shown_prompt(plan.prompt, plan.motion)}",
            *carried_lines(
                clip,
                length=own,
                helpers=clip.helper_loras if slots is None else (),
                dropped=clip.helpers_dropped if slots is None else "",
                replaced=plan.replaced,
                lora=clip.ltx_loras,
                lora_dropped=clip.ltx_lora_dropped,
            ),
            *(() if slots is None else (f"Helpers: {clip_helpers.text(helpers)}.",)),
        ),
        warnings=accepted_workflow_warnings(spec, opted_in=clip.experimental),
        identity=(
            "continue_clip",
            job_id,
            clip.workflow_id,
            clip.workflow_version,
            str(frame_count),
            plan.prompt,
            plan.negative,
            clip_helpers.text(helpers),
            *((str(clip.ltx_loras),) if clip.ltx_loras else ()),
            digest,
            handoff.pick,
            str(handoff.index),
            frame_digest,
        ),
        build=build,
        length="" if asked is None else _length(clip, asked.frames),
        length_before=_length(clip, clip.frame_count),
        length_clamped=bool(asked is not None and asked.clamped),
        own=plan.own,
        changes=changes,
        values=values,
        offer=offer,
    )


def _motion_driven(
    service: StoryboardSubmissionService,
    plan: _Plan,
    wanted: continue_motion.MotionAsk,
    library: Any,
    handoff: Handoff,
    frame: str,
    *,
    seed: int,
    text: str,
    ask: ContinueAsk,
    digests: tuple[str, str],
) -> PhoneContinuation:
    """The motion-driven take of ``plan``'s clip (STORY-MIX-2). ``frame`` is the frame it continues from, if it is
    read; ``digests`` are the clip's and that frame's."""

    clip = plan.clip
    if plan.helpers is not None:
        raise continue_motion.refused("setting_invalid", continue_motion.NO_HELPERS)
    spec = continue_motion.motion_spec(service.registry)
    found = continue_motion.movement(library, wanted)
    take = continue_motion.take(spec, wanted, found, int(clip.fps))
    notes = continue_motion.preview_notes(
        service,
        clip,
        take,
        prompt=plan.prompt,
        negative=plan.negative,
        frame_index=handoff.index,
        frame=frame,
    )

    def build(admit: AdmitRecords) -> list[str]:
        fresh = inspect_continuation(service, clip.job_id)
        now = _plan(fresh, text, ask)
        try:
            result = continue_clip(
                service,
                fresh,
                prompt=now.scene,
                motion_phrase=now.motion,
                negative_prompt=now.negative,
                seed=str(seed),
                handoff=handoff,
                experimental_opt_in=True,  # the summary showed the warning; this Queue is the opt-in
                admit=admit,
                motion=take,
            )
        except (ValueError, OSError) as exc:  # the driven window is cut now; say what stopped it
            raise continue_motion.plain_refusal(exc) from exc
        return list(result.job_ids)

    length = f"{take.end - take.start:.1f} s"
    where = "its Storyboard" if clip.storyboard_id else "a new Storyboard"
    changes, values = continue_motion.recorded(clip, wanted, take)
    return PhoneContinuation(
        lines=(
            continue_motion.follows(found.name, take),
            f"Continues from {handoff.describe()}, in {where}.",
            f"{spec.display_name} · {length} · new seed",
            f"Prompt: {shown_prompt(plan.prompt, plan.motion)}",
            *carried_lines(
                clip,
                length="",
                helpers=(),
                dropped=continue_motion.NO_HELPERS if clip.helper_record else "",
                replaced=plan.replaced,
            ),
            *notes,
        ),
        warnings=accepted_workflow_warnings(spec, opted_in=True),
        identity=(
            "continue_clip",
            clip.job_id,
            take.workflow_id,
            take.workflow_version,
            str(take.frame_count),
            f"{take.start:g}",
            take.driver_sha256,
            plan.prompt,
            plan.negative,
            digests[0],
            handoff.pick,
            str(handoff.index),
            digests[1],
        ),
        build=build,
        own=plan.own,
        changes=(*changes, *plan.changes),
        values={**plan.values, **values},
    )


def _kept_frame(
    service: StoryboardSubmissionService,
    root: Path,
    job_id: str,
    handoff: Handoff,
    chosen: Path | None,
    scratch: Path,
) -> Path:
    """The still a Make Video starts from, under the Output root: where it is, or a kept copy of a decoded frame."""

    folder = root / FRAMES_FOLDER / job_id
    if chosen is None or handoff.index is None:
        return Path(clip_last_frame(service.job_repository(), job_id, folder))
    if not chosen.resolve().is_relative_to(scratch.resolve()):
        return chosen
    last = handoff.index == handoff.frame_count - 1
    kept = folder / ("last_frame.png" if last else f"frame_{handoff.index + 1:04d}.png")
    kept.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(chosen, kept)
    return kept


def _onto_picture(
    service: StoryboardSubmissionService,
    root: Path,
    plan: _Plan,
    handoff: Handoff,
    chosen: Path | None,
    scratch: Path,
    onto: ToPicture,
) -> PhoneContinuation:
    clip = plan.clip
    try:
        frame = _kept_frame(service, root, clip.job_id, handoff, chosen, scratch)
        inside(root, frame)
        frame_digest = hashlib.sha256(frame.read_bytes()).hexdigest()
    except (StoryboardRootError, OSError) as exc:
        raise SiteOutputError("operation_unsupported") from exc
    made = onto(frame, frame_digest, plan.prompt, plan.negative, clip.seconds)
    length = f"{made.seconds:.1f} s"
    asked = made.was.get("duration_seconds", ("", ""))
    return PhoneContinuation(
        lines=(
            f"Makes a new clip from {handoff.describe()} to the end picture, outside any Storyboard.",
            f"{made.shown['workflow_id']} · {length} · new seed",
            f"Prompt: {shown_prompt(plan.prompt, plan.motion)}",
        ),
        warnings=made.warnings,
        identity=("continue_clip", clip.job_id, frame_digest, *made.identity),
        video=PhonePreviewInput("Continue clip", (made.record,), made.require_current),
        length=length,
        length_before="" if clip.seconds is None else f"{clip.seconds:.1f} s",
        length_clamped=asked[1] == "clamped",
        own=plan.own,
        changes=(
            *plan.changes,
            {
                "key": "end_picture",
                "label": "End picture",
                "from": "none",
                "to": made.shown["end_picture"],
            },
        ),
        values={**plan.values, "end_picture": made.shown["end_picture"]},
    )


def _from_frame(
    service: StoryboardSubmissionService,
    root: Path,
    plan: _Plan,
    handoff: Handoff,
    chosen: Path | None,
    scratch: Path,
    seed: int,
    video: MakeVideo,
    seconds: float | None,
) -> PhoneContinuation:
    clip = plan.clip
    try:
        frame = _kept_frame(service, root, clip.job_id, handoff, chosen, scratch)
        inside(root, frame)
        frame_digest = hashlib.sha256(frame.read_bytes()).hexdigest()
    except (StoryboardRootError, OSError) as exc:
        raise SiteOutputError("operation_unsupported") from exc
    wanted = clip.seconds if seconds is None else seconds
    spec, preview = video(
        root,
        frame,
        frame_digest,
        plan.prompt,
        seed,
        seconds=wanted,
        negative_prompt=plan.negative,
        motion_phrase=plan.motion,
        helper_loras=clip.helper_record if plan.helpers is None else plan.helpers,
        **({"ltx_loras": clip.ltx_lora_record} if clip.ltx_lora_record else {}),
    )
    lora, lora_dropped = carry_ltx_loras(spec, clip.ltx_lora_record)
    slots, changes, values = _chosen_helpers(plan, spec)
    helpers, dropped = (
        carry_helper_loras(spec, clip.helper_record) if slots is None else (slots, "")
    )
    # The fallback runs the Make Video workflow, so its legal lengths apply.
    policy = length_policy(frame_count_policy(spec))
    length = before = ""
    clamped = False
    if policy is not None:
        made = None if wanted is None else frames_for_duration(wanted, policy)
        length = f"{policy.seconds(policy.default if made is None else made.frames):.1f} s"
        clamped = bool(made is not None and made.clamped)
        before = "" if clip.seconds is None else f"{clip.seconds:.1f} s"
    own = "" if seconds is not None or clip.seconds is None else length
    if own and clamped:
        own += " (the engine's limit)"
    return PhoneContinuation(
        lines=(
            "This clip's engine cannot continue in a Storyboard.",
            f"Makes a new clip from {handoff.describe()} instead.",
            " · ".join(part for part in (spec.display_name, length, "new seed") if part),
            f"Prompt: {shown_prompt(plan.prompt, plan.motion)}",
            *carried_lines(
                clip,
                length=own,
                helpers=helpers if slots is None else (),
                dropped=dropped,
                replaced=plan.replaced,
                lora=lora,
                lora_dropped=lora_dropped,
            ),
            *(() if slots is None else (f"Helpers: {clip_helpers.text(helpers)}.",)),
        ),
        warnings=(),
        identity=(
            "continue_clip",
            clip.job_id,
            *spec.registry_key,
            plan.prompt,
            plan.negative,
            clip_helpers.text(helpers),
            *((str(lora),) if lora else ()),
            frame_digest,
            handoff.pick,
            str(handoff.index),
            length,
        ),
        video=preview,
        length="" if seconds is None else length,
        length_before="" if seconds is None else before or length,
        length_clamped=seconds is not None and clamped,
        own=plan.own,
        changes=changes,
        values=values,
    )


__all__ = [
    "AdmitRecords",
    "ContinueNeedsPrompt",
    "PhoneContinuation",
    "ToPicture",
    "carried_lines",
    "compile_continuation",
    "phone_storyboard_service",
    "published_clip_job",
    "shown_prompt",
]
