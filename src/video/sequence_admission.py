"""Admission of a multi-segment video job: intent in, frozen ``SequencePlan`` out (PR-VID-SEQ-330-CORE).

Everything that can be wrong with a sequence is refused here, before a single NJR exists, with a message written for
the operator: a frame count the backend cannot generate, an anchor that is missing, is not an image or has the wrong
shape, an override the plan does not know, a workflow the sequence layer cannot drive, too many segments or frames.
What survives is concrete: each segment's seed, frame count, workflow identity, prompts and anchor hash.

Supported today (anything else is refused, never approximated):

* ``video_workflow``: approved, prompt-directed image-to-video Comfy workflows that take only a source image, a
  prompt, a seed and a frame count, declare no operator controls, and share one frame rate and one target size across
  the sequence (today the Wan2.2 TI2V-5B versions).
* VUX-9b, driven segments: a segment with a ``driver`` block may run a workflow that follows a driving video (today
  Animate-2) with that workflow's operator controls.  Its driver is frozen per segment by the caller's
  ``freeze_driver`` (the NJR builder's ``freeze_shared_inputs``) and re-verified before it runs
  (``verify_segment_drivers``).  A segment without a driver block is admitted exactly as before.
* VUX-9c, the frame-rate join: a segment whose workflow plays at another rate than the plan's (the intent's ``fps``,
  the clip's output rate; else the first workflow's) is admitted only when the intent declares
  ``assembly.fps_conversion`` and its last frame falls on the plan's frame grid.  A carried segment may also dissolve
  its first kept frames from the hand-off frame (``seam_blend_frames``, 0 by default).
* ``svd_native``: native SVD XT, same model for every segment, per-segment seed and frame count.

The module reads the files the plan names (hashing authored anchors, and verifying a storyboard take's lead-in against
its cut manifest) and nothing else; it starts no runtime.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Final

from PIL import Image

from src.video.ltx25_loras import accepts_ltx_loras, resolve_ltx_loras
from src.video.sequence_plan import (
    ANCHOR_CARRY,
    ANCHOR_IMAGE_SUFFIXES,
    ANCHOR_PROVIDED,
    ANCHOR_SOURCE,
    BACKEND_FOR_STAGE,
    MAX_SEED_SVD,
    MAX_SEED_WORKFLOW,
    SEQUENCE_POLICY_VERSION,
    SEQUENCE_POLICY_VERSION_V2,
    STAGE_SVD_NATIVE,
    STAGE_VIDEO_WORKFLOW,
    SegmentDriver,
    SegmentSpec,
    SequenceAssembly,
    SequenceColorMatch,
    SequencePlan,
    SequencePlanError,
    StoryboardPlanLink,
    default_overlap,
    sanitize_clip_name,
    strict_switch,
)
from src.video.storyboard_cut import verify_lead_in
from src.video.wan_helper_loras import accepts_helper_loras, resolve_helper_loras

INTENT_KEYS: Final = frozenset({"sequence_id", "assembly", "color_match", "segments", "fps"})
SEGMENT_INTENT_KEYS: Final = frozenset(
    {
        "seed",
        "frame_count",
        "workflow_id",
        "workflow_version",
        "prompt",
        "negative_prompt",
        "anchor",
        "overlap_frames",
        "driver",
        "seam_blend_frames",
        "camera_join",
    }
)
#: VUX-9b: a driven segment's intent.  The window places it on the two-shot plan's driven timeline (end exclusive).
DRIVER_INTENT_KEYS: Final = frozenset(
    {"pose_video_path", "prepared_motion_source", "window_start", "window_end", "operator_controls"}
)
ANCHOR_INTENT_KEYS: Final = frozenset({"policy", "path"})
#: Declared inputs a sequence-capable workflow may require; anything beyond them (a driving video, an end anchor)
#: is something the sequence layer has no way to supply. ``ref_pad_image`` (the SVI reference pad, VID-A14B-SVI-375) is
#: segment 0's prepared source, bound from the frozen ``source_preparation`` block every segment's stage config keeps.
SUPPORTED_REQUIRED_INPUTS: Final = frozenset(
    {
        "source_image",
        "prompt",
        "seed",
        "target_width",
        "target_height",
        "frame_count",
        "ref_pad_image",
        # ANIM-LONG: the original picture a continuation segment re-anchors on, segment 0's prepared source.
        "identity_image",
    }
)
IDENTITY_IMAGE_INPUT: Final = "identity_image"
#: VUX-9b: what a segment with a driver block may also require (its operator controls are added per workflow).
DRIVEN_REQUIRED_INPUTS: Final = frozenset({"pose_video"})
#: A storyboard take with a lead-in: segment 0's first generated frame re-renders the handoff frame, so it is dropped.
LEAD_IN_OVERLAP: Final = 1

FileHasher = Callable[[str | Path], str]
#: ``(spec, driver intent, frame_count=, prompt=) -> SegmentDriver``: freezes one segment's driver (VUX-9b).
DriverFreezer = Callable[..., SegmentDriver]


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _strict(kind: str, data: Mapping[str, Any], allowed: frozenset[str]) -> None:
    extra = sorted(set(data) - allowed)
    if extra:
        raise SequencePlanError(
            f"unknown {kind} field(s) {', '.join(repr(key) for key in extra)}; "
            f"only {', '.join(sorted(allowed))} may be set"
        )


def _concrete_seed(value: Any, *, label: str, max_seed: int) -> int:
    text = str(value if value is not None else "").strip()
    if not text or text.lower() == "random":
        return secrets.randbelow(max_seed + 1)  # frozen here; never drawn at run time
    try:
        seed = int(text)
    except (TypeError, ValueError) as exc:
        raise SequencePlanError(f"{label}: seed must be a whole number or 'random'") from exc
    if not 0 <= seed <= max_seed:
        raise SequencePlanError(f"{label}: seed must be between 0 and {max_seed}")
    return seed


def _whole(value: Any, *, label: str, field: str) -> int:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise SequencePlanError(f"{label}: {field} must be a whole number") from exc
    return number


def declared_target_sizes(spec: Any) -> frozenset[tuple[int, int]] | None:
    """Every size ``spec``'s declared source preparation can frame a source to (``None`` without a policy)."""

    policy = (getattr(spec, "backend_defaults", None) or {}).get("source_preparation")
    if not isinstance(policy, Mapping):
        return None
    sizes: set[tuple[int, int]] = set()
    for item in (
        policy.get("portrait_target"),
        policy.get("landscape_target"),
        *(policy.get("aspect_targets") or ()),
    ):
        if isinstance(item, Mapping) and item.get("width") and item.get("height"):
            sizes.add((int(item["width"]), int(item["height"])))
    return frozenset(sizes)


def _driven_errors(spec: Any, name: str) -> list[str]:
    """Why ``spec`` cannot follow a per-segment driving video (VUX-9b), or nothing."""

    from src.video.driving_frame_consumption import driving_frame_consumption
    from src.video.workflow_input_integrity import requires_exact_motion

    if "pose_video" not in set(getattr(spec, "declared_input_names", ())):
        return [f"{name} takes no driving video, so this segment cannot follow one"]
    consumption = driving_frame_consumption(spec)
    if not consumption.verified:
        return [f"{name}: {consumption.reason}"]
    if consumption.requires_prepared_source or requires_exact_motion(spec):
        return [
            f"{name} takes its driving video exactly as prepared, so a sequence cannot cut it into segments"
        ]
    return []


def takes_identity_image(spec: Any) -> bool:
    """ANIM-LONG: ``spec`` re-anchors on the sequence's original picture (a whole-driver continuation segment)."""

    return any(
        getattr(binding, "binding_name", None) == IDENTITY_IMAGE_INPUT
        for binding in getattr(spec, "input_bindings", ())
    )


def _continuation_errors(
    spec: Any, name: str, position: int, anchor_policy: str, *, has_lead_in: bool = False
) -> list[str]:
    """A workflow that takes the carried frame as ``continue_motion`` starts no sequence and needs a carried anchor.

    STORY-MIX: a storyboard take with a lead-in is the one exception.  Its segment 0 starts from the hand-off frame,
    which ``verify_lead_in`` pins by SHA-256 to the parent's cut manifest: as exact a carried frame as any."""

    if not takes_identity_image(spec):
        return []
    errors: list[str] = []
    if position == 0 and has_lead_in:
        return errors
    if position == 0:
        errors.append(
            f"{name} continues from the frame before it, so it cannot be the first segment of a sequence"
        )
    elif anchor_policy != ANCHOR_CARRY:
        errors.append(
            f"{name} pins the exact last frame of the segment before it, so its anchor must be the carried frame"
        )
    return errors


def workflow_segment_errors(
    spec: Any,
    base_spec: Any,
    frame_count: int,
    plan_fps: int,
    *,
    experimental_opt_in: bool = False,
    driven: bool = False,
    target_size: tuple[int, int] | None = None,
    fps_conversion: str = "",
) -> list[str]:
    """Why ``spec`` cannot be a segment of a sequence started with ``base_spec`` (empty when it can).

    ``fps_conversion`` (VUX-9c) is the plan's declared frame-rate join: with it a segment may play at another rate, and
    ``SequencePlan.validate`` checks that the join keeps its hand-off frame exact.

    ``driven`` (VUX-9b) is a segment with a driver block: it may require a driving video and declare operator controls,
    which the segment carries.  ``target_size`` is the plan's frozen size: the segment's workflow must be able to make
    it.  Without it the two workflows must offer the same sizes."""

    from src.video.workflow_frame_count import frame_count_policy, parse_frame_count

    name = f"{spec.workflow_id} {spec.workflow_version}"
    errors: list[str] = []
    if getattr(spec, "backend_id", None) != "comfy":
        errors.append(f"{name} is not a Comfy workflow")
    experimental = bool(getattr(spec, "is_experimental", False))
    if experimental and not experimental_opt_in:
        errors.append(
            f"{name} is experimental and this job has not opted in; the opt-in is recorded per job"
        )
    elif not experimental and getattr(spec, "governance_state", None) != "approved":
        errors.append(
            f"{name} is not approved for production; a sequence runs only approved workflows"
        )
    required = set(getattr(spec, "required_input_names", ()))
    defaults = getattr(spec, "backend_defaults", None) or {}
    supported = set(SUPPORTED_REQUIRED_INPUTS)
    if driven:
        errors.extend(_driven_errors(spec, name))
        supported |= DRIVEN_REQUIRED_INPUTS | {
            str(control.get("name"))
            for control in defaults.get("operator_controls") or ()
            if isinstance(control, Mapping)
        }
    unsupported = sorted(required - supported)
    if unsupported:
        errors.append(
            f"{name} requires {', '.join(unsupported)}, which a sequence cannot supply "
            "(sequences drive prompt-directed image-to-video workflows only)"
        )
    if defaults.get("operator_controls") and not driven:
        errors.append(
            f"{name} declares operator controls, which a sequence does not carry per segment"
        )
    policy = frame_count_policy(spec)
    if policy is None:
        errors.append(
            f"{name} has no declared frame-count policy, so a segment length cannot be validated"
        )
    else:
        try:
            parse_frame_count(spec, frame_count)
        except ValueError as exc:
            errors.append(str(exc))
        if int(policy["fps"]) != plan_fps and not fps_conversion:
            errors.append(
                f"{name} plays at {policy['fps']} fps but this sequence plays at {plan_fps}; "
                "every segment must share one frame rate unless the plan declares a frame-rate conversion"
            )
    # VUX-9b: only segment 0's source is prepared; every later segment starts from a frame of the plan's frozen size.
    sizes = declared_target_sizes(spec)
    if target_size is not None and sizes is not None:
        same_size = tuple(target_size) in sizes
    else:
        same_size = sizes == declared_target_sizes(base_spec)
    if not same_size:
        errors.append(
            f"{name} prepares its source differently from the sequence's first workflow "
            "(it cannot make the same frame size)"
        )
    return errors


def segment_prompt_problem(spec: Any, raw_prompt: Any, base_prompt: str, *, position: int) -> str:
    """Why segment ``position`` (0-based) has no usable motion prompt, or an empty string.

    An unset prompt (``None``) inherits ``base_prompt`` (the form's Motion prompt); an explicitly empty one is
    refused, never replaced. The text names the shot (1-based, as the operator numbers them) and the empty field."""

    if "prompt" not in set(getattr(spec, "required_input_names", ())):
        return ""
    if str(raw_prompt if raw_prompt is not None else base_prompt).strip():
        return ""
    name = f"{spec.workflow_id} {spec.workflow_version} needs a prompt describing the motion"
    if raw_prompt is None:
        return (
            f"Shot {position + 1}: {name}; this shot has no motion prompt and the form's Motion prompt "
            "is empty, so there is nothing for it to inherit"
        )
    return f"Shot {position + 1}: {name}; an explicitly empty prompt is refused, not replaced by another"


def _resolve_workflow(registry: Any, workflow_id: str, version: str, *, label: str) -> Any:
    """The offerable spec (approved or experimental, never disabled); governance is judged by the caller."""

    try:
        return registry.get(workflow_id, version)
    except KeyError as exc:  # WorkflowLookupError is a KeyError with a readable message
        raise SequencePlanError(f"{label}: {exc}") from exc


def read_still_size(path: str | Path, *, label: str) -> tuple[int, int]:
    """The ``(width, height)`` of a decodable still image; a missing, corrupt or non-image file is refused."""

    target = Path(path)
    if not target.is_file():
        raise SequencePlanError(f"{label}: the image does not exist or was moved: {target}")
    try:
        with Image.open(target) as image:
            image.load()
            width, height = image.size
        return int(width), int(height)
    except Exception as exc:  # noqa: BLE001 - an unreadable file is a refusal with a reason, not a crash
        raise SequencePlanError(f"{label}: {target.name} is not a readable image: {exc}") from exc


def _check_provided_anchor(
    path_text: str,
    *,
    label: str,
    hash_file: FileHasher,
    target: tuple[int, int] | None,
) -> tuple[str, str]:
    path = Path(path_text).expanduser()
    if path.suffix.lower() not in ANCHOR_IMAGE_SUFFIXES:
        raise SequencePlanError(
            f"{label}: anchor {path.name} is not an image ({', '.join(sorted(ANCHOR_IMAGE_SUFFIXES))}); "
            "a video file is never used as an anchor"
        )
    if not path.is_file():
        raise SequencePlanError(f"{label}: the anchor image does not exist or was moved: {path}")
    path = path.resolve()
    width, height = read_still_size(path, label=f"{label} anchor")
    if target is not None and (width, height) != target:
        raise SequencePlanError(
            f"{label}: the anchor is {width}x{height} but this sequence is exactly {target[0]}x{target[1]}; "
            "resize or crop it first, a start frame is never stretched or cropped for you"
        )
    return str(path), hash_file(path)


def _segment_source(
    source: Mapping[str, Any] | None, *, hash_file: FileHasher
) -> dict[str, str] | None:
    """Segment 0's frozen input: the exact image it starts from, hashed (re-checked before it dispatches)."""

    if source is None:
        return None
    path = Path(str(source.get("path") or "")).expanduser()
    read_still_size(path, label="segment 0 source")
    return {"path": str(path), "sha256": str(source.get("sha256") or hash_file(path))}


def _admit_storyboard_take(
    intent: Mapping[str, Any],
    assembly: SequenceAssembly,
    link: StoryboardPlanLink,
    *,
    target_size: tuple[int, int] | None,
    fps: int,
    hash_file: FileHasher,
) -> None:
    """The take-only refusals, before the plan exists: assembled, never colour matched, and an intact lead-in.

    A ``CutManifestError`` from :func:`verify_lead_in` is a ``SequencePlanError`` and propagates as it is."""

    if not assembly.enabled or SequenceColorMatch.from_value(intent.get("color_match")).enabled:
        raise SequencePlanError("a storyboard take is always assembled without colour matching")
    if link.lead_in is None:
        return
    if target_size is None:
        raise SequencePlanError(
            "a storyboard take with a lead-in needs the workflow's frozen target size"
        )
    verify_lead_in(link.lead_in, target_size=target_size, fps=fps, hash_file=hash_file)


def freeze_sequence_plan(
    intent: Mapping[str, Any],
    *,
    stage: str,
    fps: int,
    base_prompt: str = "",
    base_negative_prompt: str = "",
    base_workflow: tuple[str, str] | None = None,
    registry: Any = None,
    target_size: tuple[int, int] | None = None,
    segment_zero_seed: int | None = None,
    svd_max_frames: int | None = None,
    model_id: str | None = None,
    experimental_opt_in: bool = False,
    source: Mapping[str, Any] | None = None,
    continuity: Mapping[str, Any] | None = None,
    plan_origin: Mapping[str, Any] | None = None,
    hash_file: FileHasher = sha256_file,
    storyboard: StoryboardPlanLink | None = None,
    freeze_driver: DriverFreezer | None = None,
    helper_slots: Any = None,
    ltx_lora_slots: Any = None,
    identity: Mapping[str, Any] | None = None,
) -> SequencePlan:
    """Validate ``intent`` and return the plan the NJR freezes. Raises ``SequencePlanError`` for anything wrong.

    ``freeze_driver`` (VUX-9b) freezes a segment's ``driver`` intent; without it a segment with a driver is refused.

    ``base_*`` are the job's own frozen values: a segment that does not set a prompt or workflow uses them.
    ``segment_zero_seed`` is the seed already frozen for the job's first segment, so the plan and the single-clip
    inputs agree.

    ``storyboard`` makes the plan a storyboard take (policy v2, PR-VID-STORY-380): Comfy video workflows only (a link
    on ``svd_native`` is refused first), always assembled, never colour matched. With a lead-in, segment 0 overlaps
    the handoff frame by ``LEAD_IN_OVERLAP`` and the lead-in is verified against its cut manifest (``verify_lead_in``)
    before the plan is built; ``source`` must be the handoff frame.

    ``helper_slots`` (LIM-SEQ) are the operator's helper LoRA slots, as the Video Workflow form states them.  They are
    validated against the pins once and the same frozen block goes into every segment; a segment on an engine that
    takes no helpers refuses the whole plan, naming it (nothing is dropped).  In a storyboard take a shot that follows
    a driving clip has none (STORY-MIX; the Preview says so).

    ``identity`` (STORY-MIX, ``IDENTITY_KEYS``) is the storyboard's original picture, prepared at the plan's size.  A
    take with a segment that re-reads the original is refused without it: segment 0's source is the hand-off frame.
    """

    if not isinstance(intent, Mapping):
        raise SequencePlanError("the sequence intent must be a mapping")
    _strict("sequence", intent, INTENT_KEYS)
    if stage not in (STAGE_VIDEO_WORKFLOW, STAGE_SVD_NATIVE):
        raise SequencePlanError(f"sequences run on video_workflow or svd_native, not {stage!r}")
    if storyboard is not None and stage == STAGE_SVD_NATIVE:
        raise SequencePlanError(
            "storyboard takes run on Comfy video workflows only; native SVD has no prompt to vary"
        )
    segment_intents = intent.get("segments")
    if not isinstance(segment_intents, (list, tuple)) or not segment_intents:
        raise SequencePlanError("a sequence needs a list of segments")
    if intent.get("fps") is not None:
        # VUX-9c: the clip's output rate, when it is not the first workflow's.
        fps = _whole(intent["fps"], label="the sequence", field="fps")
    assembly_raw = intent.get("assembly") or {}
    if not isinstance(assembly_raw, Mapping):
        raise SequencePlanError("the sequence assembly must be a mapping")
    assembly = SequenceAssembly.from_dict(assembly_raw) if assembly_raw else SequenceAssembly()
    max_seed = MAX_SEED_SVD if stage == STAGE_SVD_NATIVE else MAX_SEED_WORKFLOW
    base_spec = None
    if stage == STAGE_VIDEO_WORKFLOW:
        if registry is None or base_workflow is None:
            raise SequencePlanError(
                "a workflow sequence needs the workflow registry and its first workflow"
            )
        base_spec = _resolve_workflow(registry, *base_workflow, label="the sequence's workflow")
    has_lead_in = storyboard is not None and storyboard.lead_in is not None

    segments: list[SegmentSpec] = []
    errors: list[str] = []
    helper_block: tuple[Mapping[str, Any], ...] | None = None
    helpless: list[str] = []
    lora_block: tuple[Mapping[str, Any], ...] | None = None
    loraless: list[str] = []
    #: (label, spec) of every workflow segment, for the rules that hold once a plan has a driven segment.
    workflow_specs: list[tuple[str, Any]] = []
    for position, raw in enumerate(segment_intents):
        label = f"segment {position}"
        if not isinstance(raw, Mapping):
            raise SequencePlanError(f"{label} must be a mapping")
        _strict(label, raw, SEGMENT_INTENT_KEYS)
        anchor = raw.get("anchor") or {}
        if not isinstance(anchor, Mapping):
            raise SequencePlanError(f"{label}: anchor must be a mapping")
        _strict(f"{label} anchor", anchor, ANCHOR_INTENT_KEYS)
        policy = str(anchor.get("policy") or (ANCHOR_SOURCE if position == 0 else ANCHOR_CARRY))
        frame_count = _whole(raw.get("frame_count"), label=label, field="frame_count")
        seed = (
            segment_zero_seed
            if position == 0
            and segment_zero_seed is not None
            and str(raw.get("seed") if raw.get("seed") is not None else "").strip().lower()
            in ("", "random")
            else _concrete_seed(raw.get("seed"), label=label, max_seed=max_seed)
        )
        workflow_id = workflow_version = None
        prompt = negative = ""
        driver: SegmentDriver | None = None
        segment_fps: int | None = None
        if stage == STAGE_VIDEO_WORKFLOW:
            assert base_spec is not None and base_workflow is not None
            workflow_id = str(raw.get("workflow_id") or base_workflow[0]).strip()
            workflow_version = str(raw.get("workflow_version") or "").strip()
            if not workflow_version:
                if workflow_id != base_workflow[0]:
                    raise SequencePlanError(
                        f"{label}: name the exact version of workflow {workflow_id!r}"
                    )
                workflow_version = base_workflow[1]
            spec = _resolve_workflow(registry, workflow_id, workflow_version, label=label)
            workflow_specs.append((label, spec))
            prompt = str(
                raw.get("prompt") if raw.get("prompt") is not None else base_prompt
            ).strip()
            negative = str(
                raw.get("negative_prompt")
                if raw.get("negative_prompt") is not None
                else base_negative_prompt
            ).strip()
            prompt_problem = segment_prompt_problem(
                spec, raw.get("prompt"), base_prompt, position=position
            )
            if prompt_problem:
                errors.append(prompt_problem)
            driver = _segment_driver(
                raw.get("driver"),
                spec,
                label=label,
                position=position,
                frame_count=frame_count,
                prompt=prompt,
                freeze_driver=freeze_driver,
            )
            errors.extend(
                f"{label}: {text}"
                for text in workflow_segment_errors(
                    spec,
                    base_spec,
                    frame_count,
                    fps,
                    experimental_opt_in=experimental_opt_in,
                    driven=driver is not None,
                    target_size=target_size,
                    fps_conversion=assembly.fps_conversion,
                )
            )
            errors.extend(
                f"{label}: {text}"
                for text in _continuation_errors(
                    spec,
                    f"{spec.workflow_id} {spec.workflow_version}",
                    position,
                    policy,
                    has_lead_in=has_lead_in,
                )
            )
            segment_fps = _workflow_fps(spec, fps)
            if helper_slots and not (storyboard is not None and driver is not None):
                if accepts_helper_loras(spec):
                    if helper_block is None:
                        # Spec-independent once accepted; a bad choice raises with the reason, as for a single clip.
                        try:
                            resolved = resolve_helper_loras(spec, helper_slots) or []
                        except ValueError as wrong:
                            raise SequencePlanError(str(wrong)) from wrong
                        helper_block = tuple(resolved)
                else:
                    helpless.append(
                        f"{label} ({getattr(spec, 'display_name', None) or workflow_id} {workflow_version})"
                    )
            if ltx_lora_slots and not (storyboard is not None and driver is not None):
                if not accepts_ltx_loras(spec):
                    loraless.append(
                        f"{label} ({getattr(spec, 'display_name', None) or workflow_id} {workflow_version})"
                    )
                elif lora_block is None:
                    try:
                        lora_block = tuple(resolve_ltx_loras(spec, ltx_lora_slots) or ())
                    except ValueError as wrong:
                        raise SequencePlanError(str(wrong)) from wrong
        else:
            if raw.get("driver") is not None:
                raise SequencePlanError(f"{label}: native SVD follows no driving video")
            for forbidden in ("workflow_id", "workflow_version", "prompt", "negative_prompt"):
                if str(raw.get(forbidden) or "").strip():
                    raise SequencePlanError(f"{label}: native SVD takes no {forbidden}")
            if svd_max_frames is not None and frame_count > svd_max_frames:
                errors.append(
                    f"{label}: native SVD generates at most {svd_max_frames} frames per segment "
                    f"(requested {frame_count})"
                )
        anchor_path = anchor_sha = None
        if policy == ANCHOR_PROVIDED:
            path_text = str(anchor.get("path") or "").strip()
            if not path_text:
                raise SequencePlanError(f"{label}: a provided anchor needs an image path")
            anchor_path, anchor_sha = _check_provided_anchor(
                path_text,
                label=label,
                hash_file=hash_file,
                target=target_size if stage == STAGE_VIDEO_WORKFLOW else None,
            )
        elif anchor.get("path"):
            raise SequencePlanError(f"{label}: anchor policy {policy!r} takes no image path")
        if raw.get("overlap_frames") is not None:
            # An explicit segment-0 value other than LEAD_IN_OVERLAP is refused by ``plan.validate()`` for a take.
            overlap = _whole(raw["overlap_frames"], label=label, field="overlap_frames")
        elif position == 0 and has_lead_in:
            overlap = LEAD_IN_OVERLAP
        else:
            overlap = default_overlap(policy, position)
        blend = (
            0
            if raw.get("seam_blend_frames") in (None, "")
            else _whole(raw["seam_blend_frames"], label=label, field="seam_blend_frames")
        )
        segments.append(
            SegmentSpec(
                index=position,
                seed=seed,
                frame_count=frame_count,
                anchor_policy=policy,
                workflow_id=workflow_id,
                workflow_version=workflow_version,
                prompt=prompt,
                negative_prompt=negative,
                anchor_path=anchor_path,
                anchor_sha256=anchor_sha,
                overlap_frames=overlap,
                driver=driver,
                fps=segment_fps,
                seam_blend_frames=blend,
                helper_loras=helper_block
                if helper_slots and not helpless and (storyboard is None or driver is None)
                else None,
                ltx_loras=lora_block
                if ltx_lora_slots and not loraless and (storyboard is None or driver is None)
                else None,
                camera_join=strict_switch(raw.get("camera_join", False), name="camera_join"),
            )
        )
    if helpless:
        errors.append(
            "Helper LoRAs are chained into every segment, and these run on an engine that takes none: "
            f"{'; '.join(helpless)}. Remove the helpers or pick a Wan2.2 A14B engine that takes them for those "
            "segments. Nothing was queued."
        )
    if loraless:
        errors.append(
            "The LTX LoRA is used in every segment, and these run on an engine version that takes none: "
            f"{'; '.join(loraless)}. Remove the LoRA or pick an LTX-2.5 engine that takes one for those segments. "
            "Nothing was queued."
        )
    if ltx_lora_slots and stage != STAGE_VIDEO_WORKFLOW:
        errors.append("An LTX LoRA applies to Comfy video workflows; native SVD takes none.")
    if helper_slots and stage != STAGE_VIDEO_WORKFLOW:
        errors.append("Helper LoRAs apply to Comfy video workflows; native SVD takes none.")
    if any(segment.driver is not None for segment in segments):
        errors.extend(_retired_shot_errors(workflow_specs))
    policy_version = SEQUENCE_POLICY_VERSION
    if storyboard is not None:
        _admit_storyboard_take(
            intent, assembly, storyboard, target_size=target_size, fps=fps, hash_file=hash_file
        )
        policy_version = SEQUENCE_POLICY_VERSION_V2
        if identity is None and any(takes_identity_image(spec) for _label, spec in workflow_specs):
            errors.append(
                "a take that follows a driving clip reads the storyboard's original picture, and none was found"
            )
    plan = SequencePlan(
        sequence_id=str(intent.get("sequence_id") or uuid.uuid4().hex).strip(),
        stage=stage,
        backend=BACKEND_FOR_STAGE[stage],
        model_id=model_id,
        experimental_opt_in=bool(experimental_opt_in),
        source=_segment_source(source, hash_file=hash_file),
        continuity=None if continuity is None else dict(continuity),
        plan_origin=None if plan_origin is None else dict(plan_origin),
        fps=int(fps),
        segments=tuple(segments),
        assembly=assembly,
        color_match=SequenceColorMatch.from_value(intent.get("color_match")),
        target_width=None if target_size is None else int(target_size[0]),
        target_height=None if target_size is None else int(target_size[1]),
        policy_version=policy_version,
        storyboard=storyboard,
        identity=_checked_identity(identity, target_size=target_size, hash_file=hash_file),
    )
    errors.extend(plan.validate())
    if errors:
        raise SequencePlanError("; ".join(dict.fromkeys(errors)))
    return plan


def _checked_identity(
    identity: Mapping[str, Any] | None,
    *,
    target_size: tuple[int, int] | None,
    hash_file: FileHasher,
) -> dict[str, Any] | None:
    """The original picture as the plan freezes it: on disk, unchanged, and exactly the plan's size."""

    if identity is None:
        return None
    path = Path(str(identity.get("path") or ""))
    size = read_still_size(path, label="the storyboard's original picture")
    if target_size is not None and size != tuple(target_size):
        raise SequencePlanError(
            f"the storyboard's original picture was prepared at {size[0]}x{size[1]}, but this take is "
            f"{target_size[0]}x{target_size[1]}"
        )
    if hash_file(path) != identity.get("sha256"):
        raise SequencePlanError(f"the storyboard's original picture changed: {path}")
    return dict(identity)


def _workflow_fps(spec: Any, plan_fps: int) -> int | None:
    """VUX-9c: the segment's own rate when its workflow plays at another than the plan's, else ``None``."""

    from src.video.workflow_frame_count import frame_count_policy

    policy = frame_count_policy(spec)
    if policy is None or int(policy["fps"]) == plan_fps:
        return None
    return int(policy["fps"])


def _retired_shot_errors(workflow_specs: list[tuple[str, Any]]) -> list[str]:
    """VUX-9b: a plan with a driven segment runs no workflow the picker has retired (Animate-2 prompt mode)."""

    from src.video.workflow_picker import TIER_RETIRED, picker_tier

    errors = []
    for label, spec in workflow_specs:
        tier = picker_tier({"workflow_id": spec.workflow_id})
        if tier.tier == TIER_RETIRED:
            errors.append(
                f"{label}: {spec.workflow_id} {spec.workflow_version} cannot be a shot. {tier.reason}"
            )
    return errors


def _segment_driver(
    raw: Any,
    spec: Any,
    *,
    label: str,
    position: int,
    frame_count: int,
    prompt: str,
    freeze_driver: DriverFreezer | None,
) -> SegmentDriver | None:
    """The frozen driver of one segment's ``driver`` intent (``None`` without one); refused with the reason."""

    from src.video.motion_alignment_preparation import is_aligned_record

    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise SequencePlanError(f"{label}: driver must be a mapping")
    _strict(f"{label} driver", raw, DRIVER_INTENT_KEYS)
    if freeze_driver is None:
        raise SequencePlanError(
            f"{label}: this surface cannot supply a driving video per segment; nothing was queued"
        )
    if (
        position
        and is_aligned_record(raw.get("prepared_motion_source"))
        and not takes_identity_image(spec)
    ):
        # ANIM-LONG: a segment that re-anchors on the job's own picture (``identity_image``) may follow an aligned
        # window of the driver, because the alignment was made for that very picture.
        raise SequencePlanError(
            f"{label}: an aligned driver is made for the job's own source image, so only the first segment can "
            "follow one"
        )
    try:
        return freeze_driver(spec, raw, frame_count=frame_count, prompt=prompt)
    except (ValueError, OSError) as exc:
        if isinstance(exc, SequencePlanError):
            raise
        raise SequencePlanError(f"{label}: {exc}") from exc


def verify_segment_drivers(
    plan: SequencePlan, *, hash_file: FileHasher = sha256_file, from_segment: int = 0
) -> None:
    """Refuse when a driven segment's clip, or the driver it was prepared from, is missing or changed (VUX-9b).

    ``from_segment`` skips segments that are already finished, as ``verify_provided_anchors`` does."""

    problems: list[str] = []
    for segment in plan.segments[from_segment:]:
        driver = segment.driver
        if driver is None:
            continue
        checks = [("driving video", driver.pose_path, driver.pose_sha256)]
        original = (driver.prepared_motion_source or {}).get("original")
        if isinstance(original, Mapping):
            checks.append(
                (
                    "original driving video",
                    str(original.get("path") or ""),
                    str(original.get("sha256") or ""),
                )
            )
        for what, text, expected in checks:
            path = Path(text)
            if not path.is_file():
                problems.append(f"segment {segment.index} {what} is missing: {path}")
            elif hash_file(path) != expected:
                problems.append(
                    f"segment {segment.index} {what} changed since it was queued: {path}"
                )
    if problems:
        raise SequencePlanError("; ".join(problems))


def verify_plan_source(
    plan: SequencePlan, source_path: str | Path, *, hash_file: FileHasher = sha256_file
) -> None:
    """Refuse when segment 0's input is not the exact image that was frozen with the plan."""

    if plan.source is None:
        return
    path = Path(source_path)
    if not path.is_file():
        raise SequencePlanError(f"the sequence's source image is missing: {path}")
    if hash_file(path) != plan.source["sha256"]:
        raise SequencePlanError(f"the sequence's source image changed since it was queued: {path}")


def verify_plan_identity(plan: SequencePlan, *, hash_file: FileHasher = sha256_file) -> None:
    """Refuse when the original picture a driven take reads is missing or changed (STORY-MIX)."""

    if plan.identity is None:
        return
    path = Path(str(plan.identity["path"]))
    if not path.is_file():
        raise SequencePlanError(f"the storyboard's original picture is missing: {path}")
    if hash_file(path) != plan.identity["sha256"]:
        raise SequencePlanError(
            f"the storyboard's original picture changed since it was queued: {path}"
        )


def verify_provided_anchors(
    plan: SequencePlan, *, hash_file: FileHasher = sha256_file, from_segment: int = 0
) -> None:
    """Refuse when an authored anchor is missing or no longer the image that was queued.

    ``from_segment`` skips segments that are already finished (a resume only needs the suffix's anchors)."""

    problems: list[str] = []
    for segment in plan.segments[from_segment:]:
        if segment.anchor_policy != ANCHOR_PROVIDED or not segment.anchor_path:
            continue
        path = Path(segment.anchor_path)
        if not path.is_file():
            problems.append(f"segment {segment.index} anchor is missing: {path}")
        elif hash_file(path) != segment.anchor_sha256:
            problems.append(f"segment {segment.index} anchor changed since it was queued: {path}")
    if problems:
        raise SequencePlanError("; ".join(problems))


__all__ = [
    "DRIVEN_REQUIRED_INPUTS",
    "DRIVER_INTENT_KEYS",
    "IDENTITY_IMAGE_INPUT",
    "LEAD_IN_OVERLAP",
    "SUPPORTED_REQUIRED_INPUTS",
    "freeze_sequence_plan",
    "read_still_size",
    "sanitize_clip_name",
    "sha256_file",
    "takes_identity_image",
    "verify_plan_identity",
    "verify_plan_source",
    "verify_provided_anchors",
    "verify_segment_drivers",
    "workflow_segment_errors",
]
