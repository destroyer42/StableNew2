"""Build one two-shot driven clip job from a VUX-9a plan (VIDEO-UX section 7.1, VUX-9b).

Tk-free.  The GUI (VUX-9f) and the phone call it with a ``TwoShotPlan`` from ``src/video/two_shot_plan.py``.  It:

1. derives, for each driven shot, the preparation request that cuts that shot's driver window
   (:func:`driver_window_requests`), and prepares each window with the existing driver preparation
   (:func:`prepare_driver_windows`, one call per driven shot);
2. turns the plan into a sequence intent in which every driven shot carries its own driver block
   (:func:`two_shot_sequence_intent`);
3. builds the ONE NJR through ``build_sequence_njr`` (:func:`build_two_shot_njr`), which freezes each segment's
   driver and the typed plan.  Nothing is queued here; the caller submits the NJR on the canonical path.

VUX-9c: a plan that joins shots made at different rates (a 16 fps A14B prompt shot with 24 fps Animate-2) states the
clip's rate and declares the frame-rate join in its intent; the movie is then always assembled.  ``seam_blend_frames``
dissolves the first kept frames of each shot whose seam is not pinned (prompt, then driven) from the hand-off frame.

Bounds of this package (each refused with a reason, never approximated):

* a split driven part (more than one driven shot) is cut from the driver's own frames, so it needs the
  ``fit_driver`` length mode, no frame-rate conversion and a window given in frames.  A single driven shot takes any
  length mode, exactly as a single driven clip does;
* no shot runs a workflow the picker has retired (Animate-2 prompt mode failed 31 of 31 runs).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from src.video.motion_source_plan import FPS_CONVERSION_NONE, LENGTH_FIT_DRIVER
from src.video.motion_source_preparation import prepare_for_form
from src.video.sequence_job_build import build_sequence_njr
from src.video.sequence_plan import FPS_CONVERSION_RIFE_X4_NEAREST
from src.video.two_shot_plan import SEAM_REFERENCE_ONLY, SHOT_DRIVEN, SHOT_PROMPT, TwoShotPlan
from src.video.video_workflow_njr_builder import VideoWorkflowBuild, VideoWorkflowNjrBuilder
from src.video.workflow_picker import TIER_RETIRED, picker_tier

#: The preparation request keys of the driver length mode (``motion_source_preparation.prepare_for_form``).
_LENGTH_MODE_KEY = "driver_length_mode"
_LEAD_IN_KEY = "driver_lead_in_s"


class TwoShotClipError(ValueError):
    """The two-shot clip cannot be built; the message is written for the operator.  Nothing was queued."""


def _driven_shots(plan: TwoShotPlan) -> list[Any]:
    return [shot for shot in plan.shots if shot.kind == SHOT_DRIVEN]


def check_plan(plan: TwoShotPlan) -> None:
    """Refuse a plan this package cannot run (see the module docstring)."""

    for shot in plan.shots:
        tier = picker_tier({"workflow_id": shot.workflow_id})
        if tier.tier == TIER_RETIRED:
            raise TwoShotClipError(f"{shot.workflow_id} cannot be a shot. {tier.reason}")


def driver_window_requests(
    plan: TwoShotPlan, base_request: Mapping[str, Any]
) -> dict[int, dict[str, Any]]:
    """For each driven shot (by shot index), the preparation request that cuts its window from the driver.

    ``base_request`` is the operator's request for the whole driver (``start``, ``end``, ``unit``,
    ``fps_conversion``, ``cover``, the length mode).  One driven shot takes it as it is; a split driven part cuts
    window *k* of the driven timeline, which is the driver's own frames from ``start``."""

    shots = _driven_shots(plan)
    if not shots:
        raise TwoShotClipError("This plan has no driven shot.")
    if len(shots) == 1:
        return {shots[0].index: dict(base_request)}
    mode = str(base_request.get(_LENGTH_MODE_KEY) or LENGTH_FIT_DRIVER)
    conversion = str(base_request.get("fps_conversion") or FPS_CONVERSION_NONE)
    unit = str(base_request.get("unit") or "seconds")
    start = base_request.get("start") or 0
    if mode != LENGTH_FIT_DRIVER or conversion != FPS_CONVERSION_NONE:
        raise TwoShotClipError(
            "A driver longer than one driven shot is split into windows of its own frames, so it needs "
            "'Fit to the driver' and no frame-rate conversion. Nothing was queued."
        )
    if start and unit != "frames":
        raise TwoShotClipError(
            "Give the start of a split driver in frames, so each window starts on an exact frame. "
            "Nothing was queued."
        )
    first = int(start)
    requests: dict[int, dict[str, Any]] = {}
    for shot in shots:
        request = {
            key: value
            for key, value in base_request.items()
            if key not in ("start", "end", "unit", _LENGTH_MODE_KEY, _LEAD_IN_KEY)
        }
        request.update(
            start=first + int(shot.driver_start),
            end=first + int(shot.driver_end),
            unit="frames",
            fps_conversion=FPS_CONVERSION_NONE,
        )
        requests[shot.index] = request
    return requests


#: ``(spec, form, request, output_root, cancel) -> PreparationOutcome`` (``prepare_for_form``'s shape).
Preparer = Callable[..., Any]


def prepare_driver_windows(
    plan: TwoShotPlan,
    *,
    registry: Any,
    form_data: Mapping[str, Any],
    base_request: Mapping[str, Any],
    output_root: str,
    prepare: Preparer = prepare_for_form,
    cancel: Any = None,
) -> dict[int, Mapping[str, Any]]:
    """Prepare each driven shot's window with the existing driver preparation; one call per driven shot.

    ``form_data`` names the driver (``pose_video_path``).  Returns the preparation record of each driven shot."""

    records: dict[int, Mapping[str, Any]] = {}
    requests = driver_window_requests(plan, base_request)
    for shot in _driven_shots(plan):
        spec = registry.get(shot.workflow_id, shot.workflow_version)
        shot_form = {
            **dict(form_data),
            "workflow_id": shot.workflow_id,
            "workflow_version": shot.workflow_version,
            "frame_count": shot.frame_count,
        }
        outcome = prepare(spec, shot_form, requests[shot.index], output_root, cancel)
        if not getattr(outcome, "prepared", False) or outcome.record is None:
            message = str(getattr(outcome, "message", "") or "the driver could not be prepared")
            raise TwoShotClipError(f"Shot {shot.index + 1}: {message} Nothing was queued.")
        records[shot.index] = outcome.record
    return records


def two_shot_sequence_intent(
    plan: TwoShotPlan,
    *,
    driver_path: str,
    prepared: Mapping[int, Mapping[str, Any] | None],
    prompt: str,
    prompt_shot_prompt: str | None = None,
    operator_controls: Mapping[str, Any] | None = None,
    seeds: Mapping[int, Any] | None = None,
    clip_name: str = "two_shot",
    assemble: bool = True,
    seam_blend_frames: int = 0,
) -> dict[str, Any]:
    """The sequence intent of ``plan``: one segment per shot, each driven shot with its own driver block.

    ``prompt`` is the driven shots' words; ``prompt_shot_prompt`` the prompt shot's (``None`` uses ``prompt``).
    ``seam_blend_frames`` (VUX-9c) is set on each shot after a seam that is not pinned; 0 keeps hard cuts.  A plan that
    joins frame rates states the clip's rate and the declared conversion, and needs ``assemble``."""

    check_plan(plan)
    if plan.requires_frame_rate_join and not assemble:
        raise TwoShotClipError(
            "This clip joins shots made at different frame rates, which happens when the movie is assembled, "
            "so it must be assembled. Nothing was queued."
        )
    unpinned = {seam.after_shot + 1 for seam in plan.seams if seam.kind == SEAM_REFERENCE_ONLY}
    segments: list[dict[str, Any]] = []
    for shot in plan.shots:
        words = (
            prompt_shot_prompt
            if shot.kind == SHOT_PROMPT and prompt_shot_prompt is not None
            else prompt
        )
        segment: dict[str, Any] = {
            "workflow_id": shot.workflow_id,
            "workflow_version": shot.workflow_version,
            "frame_count": shot.frame_count,
            "overlap_frames": shot.overlap_frames,
            "prompt": words,
        }
        if seeds and seeds.get(shot.index) not in (None, ""):
            segment["seed"] = seeds[shot.index]
        if seam_blend_frames and shot.index in unpinned:
            segment["seam_blend_frames"] = int(seam_blend_frames)
        if shot.kind == SHOT_DRIVEN:
            segment["driver"] = {
                "pose_video_path": driver_path,
                "prepared_motion_source": None
                if prepared.get(shot.index) is None
                else dict(prepared[shot.index] or {}),
                "window_start": shot.driver_start,
                "window_end": shot.driver_end,
                "operator_controls": dict(operator_controls or {}),
            }
        segments.append(segment)
    intent: dict[str, Any] = {
        "segments": segments,
        "assembly": {"enabled": assemble, "clip_name": clip_name},
    }
    if plan.requires_frame_rate_join:
        # VUX-9c: the clip plays at the driven shots' rate, and the slower shots are raised to it at assembly.
        intent["fps"] = plan.output_fps
        intent["assembly"]["fps_conversion"] = FPS_CONVERSION_RIFE_X4_NEAREST
    return intent


def build_two_shot_njr(
    *,
    njr_builder: VideoWorkflowNjrBuilder,
    registry: Any,
    plan: TwoShotPlan,
    source_image_path: str,
    form_data: Mapping[str, Any],
    driver_path: str,
    prepared: Mapping[int, Mapping[str, Any] | None],
    prompt_shot_prompt: str | None = None,
    seeds: Mapping[int, Any] | None = None,
    clip_name: str = "two_shot",
    assemble: bool = True,
    plan_origin: Mapping[str, Any] | None = None,
    seam_blend_frames: int = 0,
) -> VideoWorkflowBuild:
    """The ONE NJR of the two-shot clip ``plan``; nothing is queued.

    ``form_data`` is the Make Video form with the job's prompt, negative prompt, opt-in and the driven shots'
    ``operator_controls``; its driving-video keys are taken from it into each driven shot's block, so the form that
    reaches the sequence builder carries none (the Storyboard editor's refusal still holds)."""

    form = dict(form_data)
    # SMOOTH-DEFAULT: the joined clip is smoothed unless the form says otherwise ({"enabled": False}).
    form.setdefault("interpolation", {"enabled": True})
    controls = form.pop("operator_controls", None)
    for key in (
        "pose_video_path",
        "prepared_motion_source",
        "motion_source_preparation",
        "motion_library_asset",
    ):
        form.pop(key, None)
    first = plan.shots[0]
    form.update(workflow_id=first.workflow_id, workflow_version=first.workflow_version)
    intent = two_shot_sequence_intent(
        plan,
        driver_path=driver_path,
        prepared=prepared,
        prompt=str(form.get("prompt") or ""),
        prompt_shot_prompt=prompt_shot_prompt,
        operator_controls=controls if isinstance(controls, Mapping) else None,
        seeds=seeds,
        clip_name=clip_name,
        assemble=assemble,
        seam_blend_frames=seam_blend_frames,
    )
    return build_sequence_njr(
        njr_builder=njr_builder,
        registry=registry,
        source_image_path=source_image_path,
        form_data=form,
        sequence_intent=intent,
        plan_origin=plan_origin,
    )


__all__ = [
    "Preparer",
    "TwoShotClipError",
    "build_two_shot_njr",
    "check_plan",
    "driver_window_requests",
    "prepare_driver_windows",
    "two_shot_sequence_intent",
]
