"""The phone's ``continue_clip`` (V1-6): what continuing a published video would queue, compiled on the PC.

The video's job is found only by repository evidence (``resolve_published_clip``) and read through the V1-6 facade
(``src.controller.continue_clip``). Nothing is written or queued while preparing a Storyboard continuation; its take is
built when the request is admitted, through the admission the caller gives (``admit_phone_records``). A clip whose
engine cannot make Storyboard takes is offered as an ordinary Make Video of its last frame instead, and the summary
says so. Refusals are the schema's closed detail codes (``SiteOutputError``). Worker-safe; never Tk.

CONT-1: the words typed on the phone replace only the clip's motion phrase; the scene prompt stays, and the clip's
negative prompt, helper LoRAs and length go with it. The summary shows the whole prompt and says what is carried.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from src.app.phone_control import clip_helpers
from src.app.site_media_files import SiteOutputError, inside
from src.controller.continue_clip import (
    ClipContinuation,
    ContinueRefused,
    continue_clip,
    inspect_continuation,
)
from src.controller.ports.default_runtime_ports import DefaultWorkflowRegistryPort
from src.controller.storyboard_submission_service import StoryboardSubmissionService
from src.pipeline.policy_warnings import PolicyWarning
from src.video.licence_attestation import attestation_record, declared_attestation
from src.video.motion_intent import compose_prompt, frames_for_duration, length_policy
from src.video.storyboard_import import resolve_published_clip
from src.video.storyboard_root import StoryboardRootError, clip_last_frame
from src.video.video_workflow_njr_builder import VideoWorkflowNjrBuilder
from src.video.wan_helper_loras import carry_helper_loras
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


def phone_storyboard_service(
    repository: Any, root: Path, jobs: Callable[[], Any]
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
    )


def published_clip_job(repository: Any, path: Path) -> str:
    """The job that made the published video at ``path``, or a refusal saying why there is none."""

    known = resolve_published_clip(path, repository=repository)
    if known.job_id is None:
        raise SiteOutputError(_NO_JOB.get(known.cause, "provenance_unverified"))
    return str(known.job_id)


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _shown(prompt: str, motion: str) -> str:
    """The prompt in one summary line; a long one is shortened in its scene, so what happens next still shows."""

    text, words = " ".join(prompt.split()), " ".join(motion.split())
    if len(text) <= _PROMPT_SHOWN or not words or not text.endswith(words) or text == words:
        return _cut(text, _PROMPT_SHOWN)
    head = max(_PROMPT_SHOWN - len(words) - 2, 30)
    return f"{text[:head].rstrip(' ,')}… {_cut(words, _PROMPT_SHOWN - head - 2)}"


def _carried(
    clip: ClipContinuation, *, length: str, helpers: Sequence[Mapping[str, Any]], dropped: str
) -> tuple[str, ...]:
    """The summary's lines saying what of the clip goes with the continuation, and what cannot."""

    kept = [
        part
        for part in (
            "scene prompt" if clip.prompt else "",
            "negative prompt" if clip.negative_prompt else "",
            f"length {length}" if length else "",
            f"helpers {clip_helpers.text(helpers)}" if helpers else "",
        )
        if part
    ]
    lines = [f"Carried from this clip: {', '.join(kept)}."] if kept else []
    if dropped:
        lines.append(f"Not carried: helpers {clip_helpers.text(clip.helper_record)}. {dropped}")
    return tuple(lines)


def _length(clip: ClipContinuation, frames: int) -> str:
    if clip.policy is None:
        return ""
    return f"{clip.policy.seconds(frames):.1f} s"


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
) -> PhoneContinuation:
    """Continue the clip at ``path`` (already re-hashed as ``digest``): its scene prompt with ``text`` as what happens
    next, or its own prompt when blank.

    ``seconds`` asks for another length than the clip's own: the engine's nearest legal one (V1 5.3).
    """

    repository = service.job_repository()
    job_id = published_clip_job(repository, path)
    try:
        clip = inspect_continuation(service, job_id)
    except ContinueRefused as exc:
        raise SiteOutputError("operation_unsupported") from exc
    typed = text.strip()
    motion = typed or clip.motion_phrase
    prompt = compose_prompt(clip.prompt, motion)
    if not prompt:
        raise SiteOutputError("prompt_required")
    if not clip.takes_storyboard:
        return _from_last_frame(service, root, clip, motion, seed, video=video, seconds=seconds)
    asked = None
    if seconds is not None and clip.policy is not None:
        asked = frames_for_duration(seconds, clip.policy)
    frame_count = clip.frame_count if asked is None else asked.frames
    spec = service.registry.get(clip.workflow_id, clip.workflow_version or None)
    # VID-CAND-LTX25: the phone's confirm of a summary that states the sentence is the operator's attestation.
    attestation = declared_attestation(clip.workflow_id)

    def build(admit: AdmitRecords) -> list[str]:
        fresh = inspect_continuation(service, job_id)
        result = continue_clip(
            service,
            fresh,
            prompt=fresh.prompt,
            motion_phrase=typed or fresh.motion_phrase,
            seed=str(seed),
            frame_count=None if asked is None else asked.frames,
            experimental_opt_in=clip.experimental,
            admit=admit,
            licence_attestation=None if attestation is None else attestation_record(attestation),
        )
        return list(result.job_ids)

    where = "its Storyboard" if clip.storyboard_id else "a new Storyboard"
    own = "" if asked is not None else _length(clip, frame_count)
    if own and clip.length_clamped:
        own += " (the engine's limit)"
    return PhoneContinuation(
        lines=(
            f"Continues from the clip's last frame, in {where}.",
            " · ".join(
                part
                for part in (clip.workflow_label, _length(clip, frame_count), "new seed")
                if part
            ),
            f"Prompt: {_shown(prompt, motion)}",
            *_carried(clip, length=own, helpers=clip.helper_loras, dropped=clip.helpers_dropped),
            *(() if attestation is None else (attestation.text,)),
        ),
        warnings=accepted_workflow_warnings(spec, opted_in=clip.experimental),
        identity=(
            "continue_clip",
            job_id,
            clip.workflow_id,
            clip.workflow_version,
            str(frame_count),
            prompt,
            clip.negative_prompt,
            clip_helpers.text(clip.helper_loras),
            digest,
            *(() if attestation is None else (attestation.version,)),
        ),
        build=build,
        length="" if asked is None else _length(clip, asked.frames),
        length_before=_length(clip, clip.frame_count),
        length_clamped=bool(asked is not None and asked.clamped),
    )


def _from_last_frame(
    service: StoryboardSubmissionService,
    root: Path,
    clip: ClipContinuation,
    motion: str,
    seed: int,
    *,
    video: MakeVideo,
    seconds: float | None = None,
) -> PhoneContinuation:
    folder = root / FRAMES_FOLDER / clip.job_id
    try:
        frame = Path(clip_last_frame(service.job_repository(), clip.job_id, folder))
        inside(root, frame)
        frame_digest = hashlib.sha256(frame.read_bytes()).hexdigest()
    except (StoryboardRootError, OSError) as exc:
        raise SiteOutputError("operation_unsupported") from exc
    prompt = compose_prompt(clip.prompt, motion)
    wanted = clip.seconds if seconds is None else seconds
    spec, preview = video(
        root,
        frame,
        frame_digest,
        prompt,
        seed,
        seconds=wanted,
        negative_prompt=clip.negative_prompt,
        motion_phrase=motion,
        helper_loras=clip.helper_record,
    )
    helpers, dropped = carry_helper_loras(spec, clip.helper_record)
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
            "Makes a new clip from its last frame instead.",
            " · ".join(part for part in (spec.display_name, length, "new seed") if part),
            f"Prompt: {_shown(prompt, motion)}",
            *_carried(clip, length=own, helpers=helpers, dropped=dropped),
        ),
        warnings=(),
        identity=(
            "continue_clip",
            clip.job_id,
            *spec.registry_key,
            prompt,
            clip.negative_prompt,
            clip_helpers.text(helpers),
            frame_digest,
            length,
        ),
        video=preview,
        length="" if seconds is None else length,
        length_before="" if seconds is None else before or length,
        length_clamped=seconds is not None and clamped,
    )


__all__ = [
    "AdmitRecords",
    "PhoneContinuation",
    "compile_continuation",
    "phone_storyboard_service",
]
