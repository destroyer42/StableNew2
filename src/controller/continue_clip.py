"""Continue a clip (V1-6, ``docs/work_packages/V1_motion_controls.md`` section 15): one facade for desktop and phone.

:func:`inspect_continuation` reads a finished Comfy clip job and writes nothing: its engine, length, prompt and recorded
frames, the Storyboard it already belongs to, and why it cannot make a Storyboard take when it cannot.
:func:`continue_clip` queues one sequential take through :class:`StoryboardSubmissionService`, from the clip's last
generated frame (or a chosen earlier one), extending the clip's Storyboard or creating one (D6). There is no second
builder, queue or lineage store here. CONT-EDIT: :func:`continuation_frames` and :func:`choose_handoff` pick that
frame (``src/video/handoff_frame.py``). :func:`branch_take` queues an alternative of the take that made a clip.

CONT-1 (``docs/work_packages/CONT-1_continue_keeps_identity.md``): what made the clip that clip goes with it. The
scene prompt stays and new words replace only the motion phrase, which is recorded so the next continuation can do the
same; the helper LoRAs, negative prompt and length are the clip's own, not the Storyboard's.

All functions read and write files; call them from a worker thread, never from Tk.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Final

from src.controller.storyboard_submission_service import (
    ContinueRequest,
    ContinueResult,
    ContinueRow,
    StoryboardSubmissionService,
)
from src.pipeline.njr_core_v26 import thaw_json
from src.utils.image_metadata import extract_embedded_metadata, resolve_scene_prompt
from src.video.clip_finishing import FINISHING_KEY, LOOP_OFF, ClipFinishError, normalize_finishing
from src.video.handoff_frame import Handoff, choose
from src.video.ltx25_loras import LTX_LORAS_KEY, carry_ltx_loras
from src.video.motion_intent import (
    MOTION_INTENT_FIELD,
    LengthPolicy,
    compose_prompt,
    frames_for_duration,
    length_policy,
    motion_intent_record,
    split_composed_prompt,
)
from src.video.sequence_plan import ROOT_PARENT, STAGE_VIDEO_WORKFLOW
from src.video.storyboard_motion import PROMPT_ENGINE_FOR_DRIVEN_ROOT, MotionTake
from src.video.storyboard_root import (
    StoryboardRootError,
    check_clip_job,
    decode_job_frames,
    read_root_frames,
    recorded_clip_frames,
)
from src.video.storyboard_tree import StoryboardTree, Take
from src.video.wan_helper_loras import HELPER_LORAS_KEY, carry_helper_loras
from src.video.workflow_frame_count import frame_count_policy

_TITLE_WORDS: Final = 48


class ContinueRefused(ValueError):
    """The clip cannot be continued; the message says why."""


@dataclass(frozen=True)
class ClipContinuation:
    """What a finished clip offers to continue from (read only)."""

    job_id: str
    #: Empty: the continuation is a Storyboard take.  Otherwise why it cannot be one.
    reason: str
    workflow_id: str
    workflow_version: str
    workflow_label: str
    experimental: bool
    policy: LengthPolicy | None
    #: The default length of the continuation: the clip's own, on the continuation engine's nearest legal count.
    frame_count: int
    #: The scene prompt and the motion phrase the clip (or its take) was queued with.
    prompt: str
    motion_phrase: str
    #: The Storyboard the clip already belongs to ("" when none) and the node to continue.
    storyboard_id: str
    parent_id: str
    #: The clip's generated frames in order when they are on disk, else empty (then only the last frame is offered).
    frame_paths: tuple[str, ...]
    #: That Storyboard's title, for the Run summary line.
    storyboard_title: str = ""
    #: The negative prompt the clip's own generation ran with.
    negative_prompt: str = ""
    #: The clip's frozen helper LoRA record, the slots a continuation on ``workflow_id`` keeps, and why it keeps none.
    helper_record: tuple[Mapping[str, Any], ...] = ()
    helper_loras: tuple[Mapping[str, Any], ...] = ()
    helpers_dropped: str = ""
    #: Likewise the clip's frozen LTX-2 LoRA, what a continuation keeps of it, and why it keeps none.
    ltx_lora_record: tuple[Mapping[str, Any], ...] = ()
    ltx_loras: tuple[Mapping[str, Any], ...] = ()
    ltx_lora_dropped: str = ""
    #: The clip's own length in seconds (``None`` when it records none), and whether the engine's limits moved it.
    seconds: float | None = None
    length_clamped: bool = False
    #: CONT-EDIT, to place a time of the published video on its generated frames: their rate, what was trimmed off
    #: the start, and whether the video was looped (then no time can be placed).
    fps: float = 0.0
    trim_start: float = 0.0
    looped: bool = False
    #: STORY-MIX, on :func:`branch_view` only: the driving clip another version of a motion-driven take follows again.
    motion: MotionTake | None = None

    @property
    def takes_storyboard(self) -> bool:
        return not self.reason


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _read_clip(repository: Any, job_id: str) -> tuple[Any, dict[str, Any]]:
    job = repository.get_job_model(job_id)
    if job is None:
        raise ContinueRefused(f"Job {job_id} was not found.")
    status = str(getattr(job.status, "value", job.status) or "")
    if status != "completed":
        raise ContinueRefused(f"Job {job_id} has not completed (it is {status}).")
    njr = getattr(job, "_normalized_record", None)
    stages = {stage.stage_type: stage for stage in getattr(njr, "stage_chain", ())}
    if STAGE_VIDEO_WORKFLOW not in stages:
        raise ContinueRefused("Only a clip made by a Comfy video workflow can be continued.")
    return njr, dict(thaw_json(stages[STAGE_VIDEO_WORKFLOW].extra) or {})


def find_clip_in_storyboards(
    service: StoryboardSubmissionService, job_id: str
) -> tuple[StoryboardTree, str] | None:
    """The newest Storyboard that holds ``job_id`` as a take's current attempt, else as its root clip."""

    as_root: tuple[StoryboardTree, str] | None = None
    for tree in service.store.trees():
        # Only the current attempt: an older attempt's clip is not what the take's cut holds.
        takes = [take for take in tree.takes if take.attempts and take.attempts[-1] == job_id]
        if takes:  # a sequential chain ends at its last position
            return tree, max(takes, key=lambda take: take.chain_position).take_id
        if as_root is None and tree.root.job_id == job_id:
            as_root = (tree, ROOT_PARENT)
    return as_root


def _source_picture(njr: Any, stage: Mapping[str, Any]) -> str:
    """The picture a clip was made from: the operator's own file, else the job's input ("" when none)."""

    prepared = _mapping(stage.get("source_preparation")).get("original_source_path")
    inputs = tuple(getattr(njr, "input_image_paths", ()) or ())
    return str(prepared or (inputs[0] if inputs else ""))


def _scene_prompt(repository: Any, prompt: str, picture: str, tree: StoryboardTree | None) -> str:
    """``prompt``, or the source picture's own where the clip carries the face prompt of its ADetailer pass.

    A Storyboard's takes start from hand-off frames, so the picture is the one its root began with. One that is gone,
    or records nothing, leaves the prompt as it is.
    """

    if tree is not None:
        picture = tree.root.image_path
        if tree.root.job_id:
            try:
                picture = _source_picture(*_read_clip(repository, tree.root.job_id))
            except ContinueRefused:
                return prompt
    if not prompt or not picture:
        return prompt
    return resolve_scene_prompt(extract_embedded_metadata(Path(picture)).payload, prompt)


def _own_seconds(stage: Mapping[str, Any]) -> float | None:
    """How long the clip's own generation is: its last segment's for a take or sequence, else the job's."""

    plan = _mapping(stage.get("sequence_metadata"))
    segments = plan.get("segments") or ()
    own = _mapping(segments[-1]) if segments else stage
    frames = int(own.get("frame_count") or stage.get("frame_count") or 0)
    fps = float(own.get("fps") or plan.get("fps") or stage.get("fps") or 0)
    return frames / fps if frames > 0 and fps > 0 else None


def _finishing(stage: Mapping[str, Any]) -> tuple[float, bool]:
    """``(seconds trimmed off the start, whether looped)`` of the job's own finished video."""

    try:
        asked = normalize_finishing(stage.get(FINISHING_KEY))
    except ClipFinishError:
        return 0.0, True  # unreadable: no time of that video can be trusted
    if asked is None:
        return 0.0, False
    return asked.trim_start_seconds, asked.loop_mode != LOOP_OFF


def continuation_frames(
    service: StoryboardSubmissionService, clip: ClipContinuation, scratch: str
) -> tuple[str, ...]:
    """The frames a continuation of ``clip`` starts among, in order. A clip with none on disk is read into
    ``scratch`` (the caller's temporary folder). Empty when they cannot be read; nothing else is written.
    """

    if clip.frame_paths:
        return clip.frame_paths
    try:
        repository = service.job_repository()
        if not clip.takes_storyboard:
            return recorded_clip_frames(repository, clip.job_id) or decode_job_frames(
                repository, clip.job_id, scratch
            )
        if clip.storyboard_id:
            return ()
        return read_root_frames(
            repository=repository,
            job_id=clip.job_id,
            folder=scratch,
            output_root=service.output_root(),
            registry=service.registry,
        )
    except (StoryboardRootError, OSError):
        return ()


def choose_handoff(
    clip: ClipContinuation, frames: Sequence[str], pick: str, at_seconds: float | None = None
) -> Handoff:
    """Which of ``frames`` the continuation of ``clip`` starts from; raises ``HandoffError`` (see ``choose``)."""

    return choose(
        frames,
        pick,
        fps=clip.fps,
        at_seconds=at_seconds,
        trim_start=clip.trim_start,
        looped=clip.looped,
    )


def inspect_continuation(service: StoryboardSubmissionService, job_id: str) -> ClipContinuation:
    """Read what continuing ``job_id`` would do; nothing is created, written or queued."""

    job_id = str(job_id or "").strip()
    if not job_id:
        raise ContinueRefused("Choose a finished clip to continue.")
    repository = service.job_repository()
    njr, stage = _read_clip(repository, job_id)
    found = find_clip_in_storyboards(service, job_id)
    settings: Mapping[str, Any] = stage if found is None else found[0].root.to_dict()["settings"]
    if found is None and stage.get("pose_video_path"):  # STORY-MIX: what its Storyboard would run
        settings = dict(
            zip(("workflow_id", "workflow_version"), PROMPT_ENGINE_FOR_DRIVEN_ROOT, strict=True)
        )
    workflow_id = str(settings.get("workflow_id") or "")
    version = str(settings.get("workflow_version") or "")
    try:
        spec = service.registry.get(workflow_id, version or None)
    except KeyError:
        spec = None
    reason = ""
    if found is None:
        try:
            check_clip_job(repository, job_id, service.registry)
        except StoryboardRootError as exc:
            reason = str(exc)
    elif spec is None:
        reason = f"{workflow_id} {version} is not available on this PC."

    recorded = _mapping(
        _mapping(thaw_json(getattr(njr, "extra_metadata", {}) or {})).get("video_workflow")
    )
    phrase = str(_mapping(recorded.get(MOTION_INTENT_FIELD)).get("motion_phrase") or "")
    segments = _mapping(stage.get("sequence_metadata")).get("segments") or ()
    own = _mapping(segments[-1]) if segments else stage
    prompt = str(own.get("prompt") or "")
    # A driven engine's negative prompt says nothing about the engine that continues it: the Storyboard's is used.
    followed = bool(own.get("driver") if segments else stage.get("pose_video_path"))
    negative = "" if followed else str(own.get("negative_prompt") or "")
    frames: tuple[str, ...] = ()
    storyboard_id, parent_id = "", ROOT_PARENT
    if found is not None:
        tree, parent_id = found
        storyboard_id = tree.storyboard_id
        if parent_id != ROOT_PARENT:
            take = next(take for take in tree.takes if take.take_id == parent_id)
            prompt = take.prompt
            negative = take.negative_prompt if followed else negative
        cut = service.parent_cut(tree, parent_id)
        frames = () if cut is None else tuple(frame.path for frame in cut.frames)
    elif not segments:
        frames = recorded_clip_frames(repository, job_id)
    prompt, phrase = split_composed_prompt(prompt, phrase)
    prompt = _scene_prompt(
        repository, prompt, _source_picture(njr, stage), None if found is None else found[0]
    )
    declared = None if spec is None else frame_count_policy(spec)
    policy = None if declared is None else length_policy(declared)
    seconds = _own_seconds(stage)
    frames_wanted = int(settings.get("frame_count") or stage.get("frame_count") or 0)
    clamped = False
    if policy is not None and seconds is not None:
        choice = frames_for_duration(seconds, policy)
        frames_wanted, clamped = choice.frames, bool(choice.clamped)
    record = tuple(item for item in stage.get(HELPER_LORAS_KEY) or () if isinstance(item, Mapping))
    slots, dropped = carry_helper_loras(spec, record)
    lora = tuple(item for item in stage.get(LTX_LORAS_KEY) or () if isinstance(item, Mapping))
    lora_slots, lora_dropped = carry_ltx_loras(spec, lora)
    rate: int | float | None = (declared or {}).get("fps")
    if found is not None:
        rate = found[0].root.fps
    elif followed:
        rate = own.get("fps") or stage.get("fps") or rate
    trim_start, looped = _finishing(stage)
    return ClipContinuation(
        job_id=job_id,
        reason=reason,
        workflow_id=workflow_id,
        workflow_version=version,
        workflow_label=str(getattr(spec, "display_name", "") or workflow_id),
        experimental=bool(getattr(spec, "is_experimental", False)),
        policy=policy,
        frame_count=frames_wanted,
        prompt=prompt,
        motion_phrase=phrase,
        storyboard_id=storyboard_id,
        parent_id=parent_id,
        frame_paths=frames,
        storyboard_title="" if found is None else str(found[0].title or ""),
        negative_prompt=negative,
        helper_record=record,
        helper_loras=tuple(slots),
        helpers_dropped=dropped,
        ltx_lora_record=lora,
        ltx_loras=tuple(lora_slots),
        ltx_lora_dropped=lora_dropped,
        seconds=seconds,
        length_clamped=clamped,
        fps=float(rate or own.get("fps") or stage.get("fps") or 0),
        trim_start=trim_start,
        looped=looped,
    )


def continue_clip(
    service: StoryboardSubmissionService,
    clip: ClipContinuation,
    *,
    prompt: str,
    motion_phrase: str = "",
    frame_count: int | None = None,
    seed: str = "",
    negative_prompt: str = "",
    frame_index: int | None = None,
    handoff: Handoff | None = None,
    experimental_opt_in: bool = False,
    motion_intent: Mapping[str, Any] | None = None,
    helper_loras: Sequence[Mapping[str, Any]] | None = None,
    ltx_loras: Sequence[Mapping[str, Any]] | None = None,
    admit: Callable[[list[Any]], Sequence[str]] | None = None,
    smooth: bool = True,
    recipe: Mapping[str, Any] | None = None,
    motion: MotionTake | None = None,
) -> ContinueResult:
    """Queue one take that continues ``clip`` from its last frame, ``frame_index`` (0-based) or a chosen ``handoff``,
    which also records how it was picked.

    ``motion`` makes it a motion-driven take (STORY-MIX), with that take's own engine and length.

    ``prompt`` is the scene and ``motion_phrase`` what happens next; a caller keeping the clip's scene passes
    ``clip.prompt``. A blank ``seed`` draws a new one. A ``frame_count`` of ``None``, a blank ``negative_prompt`` and
    ``helper_loras`` or ``ltx_loras`` of ``None`` are the clip's own (an empty one asks for none). ``admit`` is the phone's
    admission (see :meth:`StoryboardSubmissionService.submit`).
    """

    if not clip.takes_storyboard:
        raise ContinueRefused(clip.reason)
    text = compose_prompt(prompt, motion_phrase)
    if not text.strip():
        raise ContinueRefused("Say what happens next; a continuation needs a prompt.")
    parent_id = clip.parent_id
    if clip.storyboard_id:
        tree = service.store.load(clip.storyboard_id)
    else:
        # Read again: a second Queue of the same clip must not make a second Storyboard.
        found = find_clip_in_storyboards(service, clip.job_id)
        if found is None:
            words = " ".join(str(motion_phrase or prompt or text).split())[:_TITLE_WORDS]
            tree = service.create_from_clip(clip.job_id, f"Continued: {words}")
        else:
            tree, parent_id = found
    cut = service.parent_cut(tree, parent_id)
    if cut is None:
        raise ContinueRefused("This clip has no frames to continue from.")
    if handoff is not None:
        frame_index = handoff.index
    index = len(cut.frames) - 1 if frame_index is None else frame_index
    if frame_count is None and motion is None and clip.policy is not None and clip.frame_count:
        frame_count = clip.frame_count
    if motion_intent is None:
        motion_intent = _said(clip, motion_phrase, "continued")
    negative = negative_prompt.strip() or clip.negative_prompt
    helpers = clip.helper_loras if helper_loras is None else tuple(helper_loras)
    return service.submit(
        ContinueRequest(
            storyboard_id=tree.storyboard_id,
            expected_revision=tree.revision,
            parent_id=parent_id,
            handoff_index=index,
            mode="sequential",
            rows=(ContinueRow(prompt=text, negative_prompt=negative, seed=seed, motion=motion),),
            experimental_opt_in=experimental_opt_in,
            frame_count=frame_count,
            motion_intent=motion_intent,
            ltx_loras=clip.ltx_loras if ltx_loras is None else tuple(ltx_loras),
            helper_loras=helpers,  # () is an explicit none; only None leaves it to the root
            handoff=None if handoff is None else handoff.record(),
            smooth=smooth,
            recipe=recipe,
        ),
        admit=admit,
    )


def branched_take(
    service: StoryboardSubmissionService, clip: ClipContinuation
) -> tuple[StoryboardTree, Take]:
    """The take that made ``clip``, with its Storyboard; refused when the clip is no Storyboard take."""

    if not clip.takes_storyboard:
        raise ContinueRefused(clip.reason)
    if not clip.storyboard_id or clip.parent_id == ROOT_PARENT:
        raise ContinueRefused("Only a take in a Storyboard can be branched.")
    tree = service.store.load(clip.storyboard_id)
    take = next((item for item in tree.takes if item.take_id == clip.parent_id), None)
    if take is None:
        raise ContinueRefused("That take is no longer in its Storyboard.")
    return tree, take


def branch_view(
    service: StoryboardSubmissionService, clip: ClipContinuation, take: Take
) -> ClipContinuation:
    """``clip`` as a branch of ``take`` runs it: a motion-driven take's own engine, length and driving clip (STORY-MIX).

    A prompt-driven take's branch runs the Storyboard's engine, so ``clip`` comes back as it is."""

    motion = take.motion
    if motion is None:
        return clip
    try:
        spec = service.registry.get(motion.workflow_id, motion.workflow_version)
    except KeyError as exc:
        raise ContinueRefused(
            f"{motion.workflow_id} {motion.workflow_version} is not available on this PC."
        ) from exc
    declared = frame_count_policy(spec)
    return replace(
        clip,
        workflow_id=motion.workflow_id,
        workflow_version=motion.workflow_version,
        workflow_label=str(getattr(spec, "display_name", "") or motion.workflow_id),
        experimental=bool(getattr(spec, "is_experimental", False)),
        policy=None if declared is None else length_policy(declared),
        frame_count=motion.frame_count,
        negative_prompt=take.negative_prompt,
        helper_loras=(),
        helpers_dropped="",
        ltx_loras=(),
        ltx_lora_dropped="",
        motion=motion,
    )


def branch_take(
    service: StoryboardSubmissionService,
    clip: ClipContinuation,
    *,
    motion_phrase: str = "",
    seed: str = "",
    experimental_opt_in: bool = False,
    admit: Callable[[list[Any]], Sequence[str]] | None = None,
    prompt: str | None = None,
    negative_prompt: str | None = None,
    frame_count: int | None = None,
) -> ContinueResult:
    """Queue an alternative of the take that made ``clip``: a sibling from the same frame of the same parent.

    Without ``motion_phrase`` the take's prompt is used as it is; with one, it replaces only the motion words. The
    clip's negative prompt, length and helper LoRAs go with it; a blank ``seed`` draws a new one. A motion-driven take's
    branch follows the same driving clip, which must be unchanged.
    """

    tree, take = branched_take(service, clip)
    clip = branch_view(service, clip, take)
    if clip.ltx_lora_dropped:
        raise ContinueRefused(
            f"This take used a LoRA that cannot be used now. {clip.ltx_lora_dropped}"
        )
    own_length = clip.motion is None and clip.policy is not None and clip.frame_count
    index, _ = _branch_start(service, tree, take)
    phrase = " ".join(str(motion_phrase or "").split())
    return service.submit(
        ContinueRequest(
            storyboard_id=tree.storyboard_id,
            expected_revision=tree.revision,
            parent_id=take.parent_id,
            handoff_index=index,
            mode="parallel",
            rows=(
                ContinueRow(
                    prompt=prompt if prompt is not None else branch_prompt(clip, take, phrase),
                    negative_prompt=clip.negative_prompt
                    if negative_prompt is None
                    else negative_prompt,
                    seed=seed,
                    motion=clip.motion,
                ),
            ),
            experimental_opt_in=experimental_opt_in,
            frame_count=(frame_count or clip.frame_count) if own_length else None,
            motion_intent=_said(clip, phrase or clip.motion_phrase, "branched"),
            helper_loras=clip.helper_loras,
            ltx_loras=clip.ltx_loras,
        ),
        admit=admit,
    )


def branch_start_picture(service: StoryboardSubmissionService, clip: ClipContinuation) -> str:
    """The picture a branch of the take that made ``clip`` starts from: the frame that take started from."""

    tree, take = branched_take(service, clip)
    return _branch_start(service, tree, take)[1]


def _branch_start(
    service: StoryboardSubmissionService, tree: StoryboardTree, take: Take
) -> tuple[int | None, str]:
    """The parent frame a branch of ``take`` starts from, and that picture (the root's still when there is none)."""

    index = take.handoff_index
    cut = service.parent_cut(tree, take.parent_id)
    if cut is None:
        return index, tree.root.image_path
    # A later shot of a chain starts at its parent's last frame; only a first take of a still has no frame.
    if index is None:
        index = len(cut.frames) - 1
    if not 0 <= index < len(cut.frames):
        raise ContinueRefused("The frame that take started from is not there any more.")
    return index, cut.frames[index].path


def branch_prompt(clip: ClipContinuation, take: Take, motion_phrase: str) -> str:
    return compose_prompt(clip.prompt, motion_phrase) if motion_phrase.strip() else take.prompt


def _said(clip: ClipContinuation, phrase: str, what: str) -> Mapping[str, Any] | None:
    """Recorded so the next continuation can keep the scene and replace these words."""

    if not phrase.strip():
        return None
    return motion_intent_record(
        intent="continue_clip",
        preset=None,
        preset_modified=False,
        motion_phrase=phrase,
        duration=None,
        basis={"motion_phrase": f"Said when job {clip.job_id[:8]} was {what}."},
    )


__all__ = [
    "ClipContinuation",
    "ContinueRefused",
    "branch_prompt",
    "branch_take",
    "branch_view",
    "branched_take",
    "choose_handoff",
    "continuation_frames",
    "continue_clip",
    "find_clip_in_storyboards",
    "inspect_continuation",
]
