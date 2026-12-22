"""Build the one NJR of a Comfy sequence job: freeze segment 0's inputs and the typed plan, then the job (PR-VID-STORY-380).

The shared core of ``VideoSequenceControllerMixin.build_sequence_job`` (moved here unchanged) so the Storyboard
submission service admits its takes through exactly the same path. Every refusal happens before the NJR exists; nothing
is queued here. A storyboard take passes its ``StoryboardPlanLink`` (the plan becomes policy v2) and, when it continues
from a handoff frame, ``exact_source=True`` so segment 0 starts from that exact PNG rather than a prepared copy.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from src.video.ltx25_loras import LTX_LORAS_KEY
from src.video.sequence_admission import DRIVER_INTENT_KEYS, freeze_sequence_plan
from src.video.sequence_plan import (
    STAGE_VIDEO_WORKFLOW,
    SegmentDriver,
    SequencePlan,
    SequencePlanError,
    StoryboardPlanLink,
)
from src.video.storyboard_cut import CutManifestError
from src.video.storyboard_readiness import unsupported_controls
from src.video.video_workflow_intent import EXPERIMENTAL_OPT_IN_FIELD
from src.video.video_workflow_njr_builder import (
    MOTION_LIBRARY_ASSET_FIELD,
    MOTION_SOURCE_BLOCKED_FIELD,
    PREPARED_MOTION_SOURCE_FIELD,
    FrozenVideoInputs,
    VideoWorkflowBuild,
    VideoWorkflowNjrBuilder,
)
from src.video.wan_helper_loras import HELPER_LORAS_KEY
from src.video.workflow_controls import OPERATOR_CONTROLS_KEY, resolve_operator_controls
from src.video.workflow_frame_count import frame_count_policy

#: The form keys a segment's driver intent fills (VUX-9b); a sequence form itself never carries them.
_DRIVER_FORM_KEYS = {
    "pose_video_path": "pose_video_path",
    "prepared_motion_source": PREPARED_MOTION_SOURCE_FIELD,
    "operator_controls": OPERATOR_CONTROLS_KEY,
}


def _driver_form(form: Mapping[str, Any], driver: Mapping[str, Any]) -> dict[str, Any]:
    """``form`` with one segment's driver in the keys a single driven clip uses."""

    merged = {
        key: value
        for key, value in form.items()
        if key not in (MOTION_LIBRARY_ASSET_FIELD, MOTION_SOURCE_BLOCKED_FIELD)
    }
    for intent_key, form_key in _DRIVER_FORM_KEYS.items():
        merged[form_key] = driver.get(intent_key)
    return merged


def _driver_freezer(
    njr_builder: VideoWorkflowNjrBuilder, form: Mapping[str, Any]
) -> Callable[..., SegmentDriver]:
    """Freezes one driven segment's driver with the builder's own ``freeze_shared_inputs`` (VUX-9b)."""

    def freeze(
        spec: Any, raw: Mapping[str, Any], *, frame_count: int, prompt: str
    ) -> SegmentDriver:
        segment_form = {
            **_driver_form(form, raw),
            "workflow_id": spec.workflow_id,
            "workflow_version": spec.workflow_version,
            "frame_count": frame_count,
            "prompt": prompt,
        }
        valid, reason = njr_builder.validate_form_data(segment_form, prompt_per_segment=True)
        if not valid:
            raise ValueError(reason or "the segment's driving video cannot be used")
        shared = njr_builder.freeze_shared_inputs(segment_form)
        if shared.driving_video is None:
            raise ValueError("the segment names no driving video")
        start, end = raw.get("window_start", 0), raw.get("window_end", frame_count)
        return SegmentDriver(
            pose_path=shared.driving_video["path"],
            pose_sha256=shared.driving_video["sha256"],
            window_start=start if isinstance(start, int) else -1,
            window_end=end if isinstance(end, int) else -1,
            prepared_motion_source=shared.motion_source_preparation,
            controls=resolve_operator_controls(spec, segment_form),
        )

    return freeze


def build_sequence_njr(
    *,
    njr_builder: VideoWorkflowNjrBuilder,
    registry: Any,
    source_image_path: str,
    form_data: Mapping[str, Any],
    sequence_intent: Mapping[str, Any],
    continuity: Mapping[str, Any] | None = None,
    plan_origin: Mapping[str, Any] | None = None,
    storyboard: StoryboardPlanLink | None = None,
    exact_source: bool = False,
    check_frozen: Callable[[FrozenVideoInputs], None] | None = None,
    check_plan: Callable[[SequencePlan], None] | None = None,
    lead_in_smoothed: Mapping[str, Any] | None = None,
    lineage: Mapping[str, Any] | None = None,
    original: Mapping[str, str] | None = None,
) -> VideoWorkflowBuild:
    """Freeze the first segment's inputs and the typed plan, and build the one NJR; nothing is queued.

    ``original`` (STORY-MIX) is ``{"path", "sha256"}`` of the storyboard's original picture: it is cut to the plan's
    size here and frozen into the plan as the picture every segment that re-reads the original is given.

    ``check_frozen`` runs right after segment 0's inputs are frozen and ``check_plan`` right after the plan is frozen,
    both before the NJR is built; a caller with its own agreement checks (the linear Storyboard editor) raises there.
    """

    form = dict(form_data)
    # The form itself never carries a driver; a driven segment's is in its own intent (VUX-9b).
    controls = unsupported_controls(form)
    if controls:
        raise SequencePlanError(" ".join(controls))
    # LIM-SEQ: the helper block is frozen into every segment by the plan, which names any segment whose engine takes
    # none; the form's own check (one segment's engine alone) would give a less useful answer, so it runs on the plan.
    helper_slots = form.pop(HELPER_LORAS_KEY, None)
    ltx_lora_slots = form.pop(LTX_LORAS_KEY, None)  # likewise
    driver_form = dict(form)
    # VID-FRAME: smoothing applies to the assembled cut only, so it is frozen apart from a segment's own setting.
    form["cut_interpolation"] = form.pop("interpolation", None)
    segments = sequence_intent.get("segments")
    first = segments[0] if isinstance(segments, (list, tuple)) and segments else {}
    if isinstance(first, Mapping):
        if first.get("seed") not in (None, ""):
            form["seed"] = first["seed"]
        if first.get("frame_count") not in (None, ""):
            form["frame_count"] = first["frame_count"]
        first_driver = first.get("driver")
        if isinstance(first_driver, Mapping) and not set(first_driver) - DRIVER_INTENT_KEYS:
            # A driven first segment: the job's own stage config carries its driver, as a single driven clip does.
            form = _driver_form(form, first_driver)
    frozen = njr_builder.freeze_inputs(
        source_image_path, form, prompt_per_segment=True, exact_source=exact_source
    )
    lead_in = None if storyboard is None else storyboard.lead_in
    if exact_source and lead_in is not None and frozen.source_sha256 != lead_in.handoff_sha256:
        raise CutManifestError(
            f"the handoff frame changed since it was recorded: {frozen.source_image_path}"
        )
    if check_frozen is not None:
        check_frozen(frozen)
    spec = njr_builder.spec_for(form)
    policy = frame_count_policy(spec)
    if policy is None:
        raise SequencePlanError(
            f"workflow {spec.workflow_id} has no declared frame-count policy; it cannot run as a sequence"
        )
    dimensions = (frozen.source_preparation or {}).get("target_dimensions") or {}
    target = (
        (int(dimensions["width"]), int(dimensions["height"]))
        if dimensions.get("width") and dimensions.get("height")
        else None
    )
    identity = None
    if original is not None:
        if target is None:
            raise SequencePlanError(
                f"workflow {spec.workflow_id} declares no picture size, so the original picture cannot be matched to it"
            )
        identity = njr_builder.prepare_original_picture(original, target)
    plan = freeze_sequence_plan(
        sequence_intent,
        stage=STAGE_VIDEO_WORKFLOW,
        fps=int(policy["fps"]),
        base_prompt=str(form.get("prompt") or "").strip(),
        # The value the job really carries (a blank form negative becomes the workflow's default), so the plan
        # freezes what will be dispatched.
        base_negative_prompt=njr_builder.resolved_negative_prompt(spec, form),
        base_workflow=(spec.workflow_id, spec.workflow_version),
        registry=registry,
        target_size=target,
        segment_zero_seed=frozen.seed,
        experimental_opt_in=form.get(EXPERIMENTAL_OPT_IN_FIELD) is True,
        source={"path": frozen.prepared_source_path, "sha256": frozen.prepared_source_sha256},
        continuity=continuity,
        plan_origin=plan_origin,
        storyboard=storyboard,
        freeze_driver=_driver_freezer(njr_builder, driver_form),
        helper_slots=helper_slots,
        ltx_lora_slots=ltx_lora_slots,
        identity=identity,
    )
    if check_plan is not None:
        check_plan(plan)
    # STORY-MIX: a chain that starts with a driven shot has no helpers at the job's level; its later shots state theirs.
    if helper_slots and plan.segments[0].helper_loras is not None:
        form[HELPER_LORAS_KEY] = helper_slots
    if ltx_lora_slots and plan.segments[0].ltx_loras is not None:
        form[LTX_LORAS_KEY] = ltx_lora_slots
    return njr_builder.build_job(
        form,
        frozen,
        lineage=lineage,
        sequence_plan=plan.to_dict(),
        lead_in_smoothed=lead_in_smoothed,
    )


__all__ = ["build_sequence_njr"]
