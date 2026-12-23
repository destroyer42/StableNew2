"""Build the one NJR of a "follow the whole driving video" clip from an ANIM-LONG plan (VUX-9b machinery).

Tk-free.  The Video Workflow tab and the phone call it with a ``WholeDriverPlan`` from ``src/video/whole_driver_plan.py``.
It mirrors ``two_shot_clip``:

1. derives, for each segment, the preparation request that cuts that segment's driver window
   (:func:`driver_window_requests`) and prepares every window with the existing driver preparation, once per segment
   with that segment's own workflow (:func:`prepare_driver_windows`; each prepared clip is bounded to ComfyUI's upload
   limit on its own, so a long driver never has to fit one upload);
2. turns the plan into a sequence intent in which every segment carries its own driver block, every one with the job's
   operator controls (:func:`whole_driver_sequence_intent`);
3. builds the ONE NJR through ``build_sequence_njr`` (:func:`build_whole_driver_njr`), which freezes each segment's
   driver and the typed plan at admission.  Nothing is queued here.

Segment 0 runs the drive workflow the form named (1.4.0, or its cache version); every later segment runs that workflow's
continuation (``continuation_workflow``), which pins the carried frame and re-anchors on the original picture.  Every
segment is an Animate-2 drive-family workflow launched with the same attention profile, so a switch between them never
relaunches ComfyUI (the TI2V-5B to Animate-2 defect of VUX-9b does not apply).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from typing import Any

from src.video.motion_alignment_lineup import (
    DetectedFit,
    LineUpCancelled,
    LineUpFailed,
    applied_intent,
    detect_fit,
)
from src.video.motion_alignment_preparation import is_aligned_record
from src.video.motion_alignment_support import (
    OUTCOME_FAILED,
    OUTCOME_FIELD,
    OUTCOME_UNSUPPORTED,
    outcome_fields,
)
from src.video.motion_intent import length_policy
from src.video.motion_source_preparation import STATUS_CANCELLED, prepare_for_form
from src.video.sequence_job_build import build_sequence_njr
from src.video.sequence_plan import MAX_SEED_WORKFLOW
from src.video.video_workflow_intent import EXPERIMENTAL_OPT_IN_FIELD
from src.video.video_workflow_njr_builder import VideoWorkflowBuild, VideoWorkflowNjrBuilder
from src.video.whole_driver_plan import (
    SegmentClip,
    WholeDriverPlan,
    plan_whole_driver,
    segment_driver_requests,
)
from src.video.workflow_catalog_wan_animate2 import (
    WAN_ANIMATE2_DRIVE_ID,
    WAN_ANIMATE2_LONG_VERSION,
    cache_variant,
    continuation_workflow,
    uncached_workflow,
)
from src.video.workflow_frame_count import frame_count_policy

logger = logging.getLogger(__name__)

#: The preparation request keys that belong to a segment's own window and length, never to the operator's whole-driver
#: request (the facade sets them per segment).
PLAN_ORIGIN_KIND = "whole_driver"


class WholeDriverClipError(ValueError):
    """The whole-driver clip cannot be built; the message is written for the operator.  Nothing was queued."""


#: ``(spec, form, request, output_root, cancel) -> PreparationOutcome`` (``prepare_for_form``'s shape).
Preparer = Callable[..., Any]


def workflows_for(
    use_cache: bool, engine: tuple[str, str] | None = None
) -> tuple[tuple[str, str], tuple[str, str]]:
    """``(first segment's workflow, later segments' workflow)`` as ``(id, version)``, without or with the pose cache.

    ``engine`` is the driven workflow chosen for the clip (``None``: the picker's).  Its pose-cache setting is not
    taken from it: ``use_cache`` decides, so every segment stays on the chosen engine's runtime."""

    first = uncached_workflow(*(engine or (WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_LONG_VERSION)))
    if use_cache:
        cached = cache_variant(*first)
        if cached is None:  # pragma: no cover - the catalog always declares it
            raise WholeDriverClipError("The pose cache is not available for this engine.")
        first = cached
    later = continuation_workflow(*first)
    if later is None:  # pragma: no cover - the catalog always declares it
        raise WholeDriverClipError("This engine has no continuation segment.")
    return first, later


def plan_for_driver(
    registry: Any,
    driver_frames: int,
    *,
    join_blend_frames: int = 0,
    use_cache: bool = False,
    engine: tuple[str, str] | None = None,
) -> WholeDriverPlan:
    """The plan of a driver that supplies ``driver_frames`` frames at the clip's rate, from the catalog's own policy."""

    first, later = workflows_for(use_cache, engine)
    spec = registry.get(*first)
    policy = length_policy(frame_count_policy(spec))
    if policy is None:  # pragma: no cover - the catalog always declares it
        raise WholeDriverClipError(f"{spec.workflow_id} has no declared length policy.")
    return plan_whole_driver(
        driver_frames,
        policy,
        first=first,
        continuation=later,
        join_blend_frames=join_blend_frames,
        cache=use_cache,
    )


def driver_window_requests(
    plan: WholeDriverPlan,
    base_request: Mapping[str, Any],
    *,
    start: float = 0.0,
    convert: bool = False,
) -> dict[int, dict[str, Any]]:
    """For each segment (by index), the preparation request that cuts its window from the driver (see
    :func:`~src.video.whole_driver_plan.segment_driver_requests`)."""

    if plan.single_clip:
        raise WholeDriverClipError(
            "This driver fits in one clip: queue it as a normal clip. Nothing was queued."
        )
    return segment_driver_requests(plan, base_request, start=start, convert=convert)


def _window_requests(
    plan: WholeDriverPlan,
    base_request: Mapping[str, Any],
    *,
    start: float,
    convert: bool,
    clips: Mapping[int, SegmentClip] | None,
) -> dict[int, dict[str, Any]]:
    """The window requests; with ``clips`` each segment's window is cut from its own clip, at its true speed."""

    if clips is None:
        return driver_window_requests(plan, base_request, start=start, convert=convert)
    requests = driver_window_requests(plan, base_request, convert=True)
    for index, request in requests.items():
        request["start"] = clips[index].start
    return requests


def prepare_driver_windows(
    plan: WholeDriverPlan,
    *,
    registry: Any,
    form_data: Mapping[str, Any],
    base_request: Mapping[str, Any],
    output_root: str,
    start: float = 0.0,
    convert: bool = False,
    prepare: Preparer = prepare_for_form,
    cancel: Any = None,
    clips: Mapping[int, SegmentClip] | None = None,
) -> dict[int, Mapping[str, Any]]:
    """Prepare each segment's window with the existing driver preparation; one call per segment.

    ``form_data`` names the driver (``pose_video_path``), or ``clips`` one for each segment.  ``prepare`` is ``prepare_for_form``'s shape; a surface that
    lines the driver up with the picture (the phone's fit) passes its aligned preparer.  Returns the preparation
    record of each segment."""

    requests = _window_requests(plan, base_request, start=start, convert=convert, clips=clips)
    records: dict[int, Mapping[str, Any]] = {}
    for segment in plan.segments:
        spec = registry.get(segment.workflow_id, segment.workflow_version)
        segment_form = {
            **dict(form_data),
            "workflow_id": segment.workflow_id,
            "workflow_version": segment.workflow_version,
            "frame_count": segment.frame_count,
        }
        if clips is not None:
            segment_form["pose_video_path"] = clips[segment.index].path
        outcome = prepare(spec, segment_form, requests[segment.index], output_root, cancel)
        prepared = getattr(outcome, "prepared", None)
        if prepared is None:
            prepared = getattr(outcome, "status", "") == "prepared"
        if not prepared or getattr(outcome, "record", None) is None:
            message = str(getattr(outcome, "message", "") or "the driver could not be prepared")
            raise WholeDriverClipError(
                f"Segment {segment.index + 1}: {message} Nothing was queued."
            )
        records[segment.index] = outcome.record
    return records


def prepare_driver_windows_lined_up(
    plan: WholeDriverPlan,
    *,
    video: Any,
    registry: Any,
    form_data: Mapping[str, Any],
    source_image_path: str,
    base_request: Mapping[str, Any],
    output_root: str,
    start: float = 0.0,
    convert: bool = False,
    cancel: Any = None,
    on_fit: Callable[[DetectedFit], None] | None = None,
    clips: Mapping[int, SegmentClip] | None = None,
) -> tuple[dict[int, Mapping[str, Any]], dict[str, Any]]:
    """ALIGN-DEFAULT: every segment's window, lined up with the picture where the engine allows it.

    ``video`` is the video controller.  One transform serves every part: the applied alignment's, else one detector fit
    on the first part (``on_fit`` hears it).  A line-up that cannot be done prepares the parts as they are (N1).
    Returns the records and the form fields that say what happened instead of a line-up (none when it lined up, or the
    form had already decided)."""

    kwargs: dict[str, Any] = {
        "registry": registry,
        "form_data": form_data,
        "base_request": base_request,
        "output_root": output_root,
        "start": start,
        "convert": convert,
        "cancel": cancel,
        "clips": clips,
    }

    def plain(_spec: Any, form: Any, request: Any, _root: Any, token: Any) -> Any:
        return video.prepare_motion_source(form, request, token)

    fields: dict[str, Any] = {}
    if OUTCOME_FIELD not in form_data:
        first = plan.segments[0]
        first_form = {
            **dict(form_data),
            "workflow_id": first.workflow_id,
            "workflow_version": first.workflow_version,
            "frame_count": first.frame_count,
            "source_image_path": source_image_path,
        }
        try:
            support = video.motion_alignment_support(first_form)
            if not support.supported:
                fields = outcome_fields(OUTCOME_UNSUPPORTED, support.reason)
            else:
                record = form_data.get("prepared_motion_source")
                if is_aligned_record(record):
                    intent = applied_intent(record)  # type: ignore[arg-type]
                else:
                    window = _window_requests(
                        plan, base_request, start=start, convert=convert, clips=clips
                    )[first.index]
                    found = detect_fit(video, first_form, window, cancel)
                    intent = found.intent
                    if on_fit is not None:
                        on_fit(found)

                def aligned(_spec: Any, form: Any, request: Any, _root: Any, token: Any) -> Any:
                    outcome = video.prepare_aligned_motion_source(
                        {**form, "source_image_path": source_image_path},
                        {**request, "intent": intent},
                        token,
                    )
                    if getattr(outcome, "status", "") == STATUS_CANCELLED:
                        raise LineUpCancelled()
                    return outcome

                return prepare_driver_windows(plan, prepare=aligned, **kwargs), {}
        except LineUpCancelled as error:
            raise WholeDriverClipError("Cancelled. Nothing was queued.") from error
        except LineUpFailed as error:
            fields = outcome_fields(OUTCOME_FAILED, str(error))
        except WholeDriverClipError:
            fields = outcome_fields(OUTCOME_FAILED, "A part could not be lined up.")
        except Exception:  # N1: whatever goes wrong, the clip still queues unaligned
            logger.exception("Lining the whole driving video up failed")
            fields = outcome_fields(OUTCOME_FAILED, "Lining it up failed on the PC (see the log).")
    return prepare_driver_windows(plan, prepare=plain, **kwargs), fields


def segment_seeds(base_seed: Any, count: int) -> dict[int, int | None]:
    """The seed of each segment: the job's seed for segment 0 and the next whole numbers after it for the others (so a
    re-run of the job's seed repeats every segment); a job with no concrete seed leaves them to admission."""

    try:
        seed = int(str(base_seed).strip())
    except (TypeError, ValueError):
        return dict.fromkeys(range(count))
    if not 0 <= seed <= MAX_SEED_WORKFLOW:
        return dict.fromkeys(range(count))
    return {index: (seed + index) % (MAX_SEED_WORKFLOW + 1) for index in range(count)}


def whole_driver_sequence_intent(
    plan: WholeDriverPlan,
    *,
    driver_path: str,
    prepared: Mapping[int, Mapping[str, Any] | None],
    prompt: str,
    operator_controls: Mapping[str, Any] | None = None,
    seeds: Mapping[int, Any] | None = None,
    clip_name: str = "whole_driver",
    assemble: bool = True,
    clips: Mapping[int, SegmentClip] | None = None,
) -> dict[str, Any]:
    """The sequence intent of ``plan``: one segment each, every one with its own driver block and the job's controls.

    ``clips`` (MOTION-SCENE) gives each segment its own driver clip and words; blank words are the job's ``prompt``.

    ``join_blend_frames`` from the plan is set on each later segment (the VUX-9c seam blend)."""

    if plan.single_clip:
        raise WholeDriverClipError(
            "This driver fits in one clip: queue it as a normal clip. Nothing was queued."
        )
    if plan.join_blend_frames and not assemble:
        raise WholeDriverClipError(
            "The join blend happens when the movie is assembled, so the clip must be assembled. "
            "Nothing was queued."
        )
    segments: list[dict[str, Any]] = []
    for segment in plan.segments:
        clip = None if clips is None else clips[segment.index]
        item: dict[str, Any] = {
            "workflow_id": segment.workflow_id,
            "workflow_version": segment.workflow_version,
            "frame_count": segment.frame_count,
            "overlap_frames": segment.overlap_frames,
            "prompt": prompt if clip is None else clip.words.strip() or prompt,
            "driver": {
                "pose_video_path": driver_path if clip is None else clip.path,
                "prepared_motion_source": None
                if prepared.get(segment.index) is None
                else dict(prepared[segment.index] or {}),
                "window_start": segment.window_start,
                "window_end": segment.window_end,
                "operator_controls": dict(operator_controls or {}),
            },
        }
        if seeds and seeds.get(segment.index) not in (None, ""):
            item["seed"] = seeds[segment.index]
        if segment.blend_frames:
            item["seam_blend_frames"] = segment.blend_frames
        segments.append(item)
    return {"segments": segments, "assembly": {"enabled": assemble, "clip_name": clip_name}}


def plan_origin_record(plan: WholeDriverPlan) -> dict[str, Any]:
    """What the frozen plan says about where it came from (provenance, part of the plan digest)."""

    return {
        "kind": PLAN_ORIGIN_KIND,
        "segments": len(plan.segments),
        "total_frames": plan.total_frames,
        "driver_frames": plan.driver_frames,
        "join_blend_frames": plan.join_blend_frames,
        "pose_cache": plan.cache,
    }


def _adds_experimental_continuation(plan: WholeDriverPlan, registry: Any) -> bool:
    """True when the later parts this clip adds itself run an experimental workflow and the first one does not.

    The user chose the first workflow; its continuation is not theirs to pick, so this carries the job's opt-in for it.
    An experimental first workflow the user did not opt into stays refused."""

    first = plan.segments[0]
    later = continuation_workflow(first.workflow_id, first.workflow_version)
    if later is None or registry.get(first.workflow_id, first.workflow_version).is_experimental:
        return False
    added = {(part.workflow_id, part.workflow_version) for part in plan.segments[1:]}
    return added == {later} and bool(registry.get(*later).is_experimental)


def build_whole_driver_njr(
    *,
    njr_builder: VideoWorkflowNjrBuilder,
    registry: Any,
    plan: WholeDriverPlan,
    source_image_path: str,
    form_data: Mapping[str, Any],
    driver_path: str,
    prepared: Mapping[int, Mapping[str, Any] | None],
    clip_name: str = "whole_driver",
    assemble: bool = True,
    lineage: Mapping[str, Any] | None = None,
    check_frozen: Callable[[Any], None] | None = None,
    clips: Mapping[int, SegmentClip] | None = None,
    origin: Mapping[str, Any] | None = None,
) -> VideoWorkflowBuild:
    """The ONE NJR of the whole-driver clip ``plan``; nothing is queued.

    ``form_data`` is the Make Video form with the job's prompt, negative prompt, opt-in, seed and the operator controls
    (``reference_image_strength``, ``pose_strength``, ``pose_start_percent``, ``pose_end_percent``, the motion prompt),
    which every segment takes as they are.  Its driving-video keys are taken from it into each segment's block, so the
    form that reaches the sequence builder carries none.  ``clips`` gives each segment its own driver clip and words, and
    ``origin`` is then what the frozen plan says about where it came from."""

    form = dict(form_data)
    form.setdefault("interpolation", {"enabled": True})  # SMOOTH-DEFAULT, as for a two-shot clip
    controls = form.pop("operator_controls", None)
    for key in (
        "pose_video_path",
        "prepared_motion_source",
        "motion_source_preparation",
        "motion_library_asset",
    ):
        form.pop(key, None)
    first = plan.segments[0]
    form.update(workflow_id=first.workflow_id, workflow_version=first.workflow_version)
    if _adds_experimental_continuation(plan, registry):
        form[EXPERIMENTAL_OPT_IN_FIELD] = True
    intent = whole_driver_sequence_intent(
        plan,
        driver_path=driver_path,
        prepared=prepared,
        prompt=str(form.get("prompt") or ""),
        operator_controls=controls if isinstance(controls, Mapping) else None,
        seeds=segment_seeds(form.get("seed"), len(plan.segments)),
        clip_name=clip_name,
        assemble=assemble,
        clips=clips,
    )
    return build_sequence_njr(
        njr_builder=njr_builder,
        registry=registry,
        source_image_path=source_image_path,
        form_data=form,
        sequence_intent=intent,
        plan_origin=plan_origin_record(plan) if origin is None else origin,
        lineage=lineage,
        check_frozen=check_frozen,
    )


__all__ = [
    "PLAN_ORIGIN_KIND",
    "Preparer",
    "WholeDriverClipError",
    "build_whole_driver_njr",
    "driver_window_requests",
    "plan_for_driver",
    "plan_origin_record",
    "prepare_driver_windows",
    "prepare_driver_windows_lined_up",
    "segment_seeds",
    "whole_driver_sequence_intent",
    "workflows_for",
]
