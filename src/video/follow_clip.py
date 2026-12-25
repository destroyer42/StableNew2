"""Follow a movement (PHONE-MOTION PM-3): the Tk-free composer that turns "this picture follows that movement" into the
form the Video Workflow tab would submit, through the same pure functions the tab's driver host and Align Motion use.

There is no second runner. ``follow_form`` only fills a form; the phone path builds it with ``build_phone_clip`` and the
existing ``VideoWorkflowNjrBuilder``, which re-verifies the prepared or aligned record and the library hash, and the job
is admitted through the usual queue (``Intent -> Compiler -> NJR -> JobService -> Queue -> PipelineRunner.run_njr``).

Two parts, so a request asked again every few seconds does not repeat the heavy one:

* ``prepare_follow`` (CPU: hashes, FFmpeg, DWPose; run it off the sync path) verifies the movement with
  ``plan_driving_handoff``, plans the length (``plan_driver_clip``), runs Prepare Motion Source and, for ``fit``, the
  detector and the aligned preparation. It never mirrors. A fit that cannot be done is not a refusal: the movement is
  prepared as it is and ``outcome`` says why (ALIGN-DEFAULT, N1); ``none`` is the explicit off switch.
* ``follow_form`` is cheap: the engine's suggestions, the preset's controls, the prompt (the desktop's default when empty,
  shown) and the opt-in the experimental warning stands for.

Refusals are ``FollowRefused`` with a closed ``code``; the reason text of a detector is kept for the summary only after it
is scrubbed by the caller. Nothing here touches Tk, a queue or a runtime.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Final

from PIL import Image

from src.pipeline.policy_warnings import SURFACE_PHONE
from src.state.output_routing import OUTPUT_ROUTE_REPROCESS
from src.video.driver_intent import (
    DEFAULT_DRIVER_PROMPT,
    DriverPlan,
    driver_seconds,
    plan_driver_clip,
    working_cover,
)
from src.video.motion_alignment import AlignmentIntent
from src.video.motion_alignment_lineup import (
    DetectedFit,
    LineUpCancelled,
    line_up,
)
from src.video.motion_alignment_support import (
    OUTCOME_ALIGNED,
    OUTCOME_FIELD,
    OUTCOME_OFF,
    OUTCOME_UNSUPPORTED,
    outcome_fields,
)
from src.video.motion_intent import (
    MOTION_INTENT_FIELD,
    LengthPolicy,
    choice_for_frames,
    length_policy,
    motion_intent_record,
)
from src.video.motion_library.handoff import plan_driving_handoff
from src.video.motion_library.ready_made import ReadyMadeRefused, definition_digest
from src.video.motion_library.store import LibraryError
from src.video.motion_library.verification import FILE_CHANGED, FILE_MISSING, quick_check
from src.video.motion_presets import (
    CONTROL_FIELD_PREFIX,
    INTENT_FOLLOW_DRIVER,
    NO_PRESET_ID,
    intent_suggestions,
    preset_by_id,
    preset_duration_seconds,
    preset_is_modified,
)
from src.video.motion_source_preparation import STATUS_CANCELLED
from src.video.rife_runtime import find_rife_executable
from src.video.video_workflow_intent import WARNING_SURFACE_FIELD
from src.video.video_workflow_njr_builder import (
    MOTION_LIBRARY_ASSET_FIELD,
    PREPARED_MOTION_SOURCE_FIELD,
)
from src.video.whole_driver_plan import WholeDriverPlan, driver_frames_at_rate
from src.video.workflow_catalog_wan_animate2 import cache_variant, continuation_workflow
from src.video.workflow_tasks import (
    FIELD_ENGINE,
    FIELD_LENGTH,
    FIELD_MOTION,
    TASK_FOLLOW_CLIP,
    choose_workflow,
    reconcile,
    suggest_settings,
)

log = logging.getLogger(__name__)

_CANNOT_LINE_UP: Final = "This engine cannot line the movement up."
ALIGN_FIT: Final = "fit"
ALIGN_NONE: Final = "none"
ALIGNS: Final = (ALIGN_FIT, ALIGN_NONE)
#: Why a follow cannot be prepared (``result.follow_motion.code``): closed, never tool text.
CODES: Final = frozenset(
    {
        "engine_unavailable",
        "movement_missing",
        "movement_changed",
        "prepare_failed",
        "cancelled",
    }
)


class FollowRefused(Exception):
    """A follow that cannot be prepared. ``code`` is one of ``CODES``; ``why`` is a short reason for the summary."""

    def __init__(self, code: str, why: str = "") -> None:
        super().__init__(code)
        self.code = code if code in CODES else "prepare_failed"
        self.why = why


@dataclass(frozen=True, slots=True)
class FollowEngine:
    """The engine a follow runs on: the Follow a driving video picker's default."""

    record: Mapping[str, Any]
    spec: Any
    policy: LengthPolicy
    #: Why the picker chose it (the motion intent record's basis for the engine).
    reason: str = ""

    @property
    def workflow_id(self) -> str:
        return str(self.record["workflow_id"])

    @property
    def workflow_version(self) -> str:
        return str(self.record["workflow_version"])

    @property
    def label(self) -> str:
        return str(self.record.get("display_name") or self.workflow_id)

    @property
    def aligns(self) -> bool:
        from src.video.motion_alignment_support import alignment_support

        return bool(alignment_support(self.spec).supported)


def follow_engine(video: Any, registry: Any | None = None) -> FollowEngine | None:
    """The default Follow engine, or ``None`` when the application has none (or no length policy for it)."""

    from src.controller.ports.default_runtime_ports import DefaultWorkflowRegistryPort

    try:
        records = video.list_workflow_specs()
        chosen = choose_workflow(TASK_FOLLOW_CLIP, records)
        if chosen is None or chosen.block_reason:
            return None
        record = next(item for item in records if item["workflow_id"] == chosen.workflow_id)
        spec = (registry or DefaultWorkflowRegistryPort()).get(
            record["workflow_id"], record.get("workflow_version") or None
        )
    except (KeyError, StopIteration, ValueError, OSError, RuntimeError) as error:
        log.debug("The follow engine could not be resolved (%s)", type(error).__name__)
        return None
    policy = length_policy(record.get("frame_count"))
    return None if policy is None else FollowEngine(record, spec, policy, chosen.reason)


@dataclass(frozen=True, slots=True)
class FollowPrepared:
    """The result of the heavy part: everything a job needs from the movement, nothing about prompt or seed."""

    movement_path: str
    binding: Mapping[str, Any]
    #: The prepared or aligned record (``None`` where the engine offers no preparation).
    record: Mapping[str, Any] | None
    frames: int
    plan: DriverPlan
    #: Seconds of motion the whole movement holds, when the file says.
    movement_seconds: float | None
    align: str
    #: Words about the lining up for the summary, and the detector's warnings (scrubbed by the caller).
    fit_line: str = ""
    fit_warnings: tuple[str, ...] = ()
    #: ``True`` when the fit used faces, which is less exact than body points.
    faces: bool = False
    #: ``True`` when mirrored would be closer (never applied: the owner does that on the PC).
    mirror_closer: bool = False
    #: ANIM-LONG: the whole-driver plan and each part's prepared (or aligned) record, by part index; ``None`` for a
    #: clip of one part.
    whole: WholeDriverPlan | None = None
    segment_records: Mapping[int, Mapping[str, Any]] | None = None
    #: The engine the movement was prepared for when it is not the one asked about (the pose-cache version).
    engine: FollowEngine | None = None
    #: ALIGN-DEFAULT: what happened about lining up (``motion_alignment_support.OUTCOMES``), and why it did not.
    outcome: str = ""
    outcome_reason: str = ""
    #: The part of the movement used, for lining it up again with another start picture (``scene_clip``); for a
    #: whole-driver clip ``driver_frames``, ``convert`` and ``cover`` say it.
    window: Mapping[str, Any] = field(default_factory=dict)

    @property
    def used_seconds(self) -> float:
        if self.whole is not None:
            return float(self.whole.total_seconds)
        return float(self.plan.choice.seconds)


def whole_driver_offered(engine: FollowEngine) -> bool:
    """The engine has a continuation segment, so "follow the whole movement" can be offered (ANIM-LONG)."""

    return continuation_workflow(engine.workflow_id, engine.workflow_version) is not None


def pose_cache_offered(engine: FollowEngine) -> bool:
    """The engine has a pose-cache version (ANIM-LONG)."""

    return cache_variant(engine.workflow_id, engine.workflow_version) is not None


def cached_engine(
    video: Any, engine: FollowEngine, registry: Any | None = None
) -> FollowEngine | None:
    """``engine`` as its pose-cache version, or ``None`` when it has none."""

    from src.controller.ports.default_runtime_ports import DefaultWorkflowRegistryPort

    variant = cache_variant(engine.workflow_id, engine.workflow_version)
    if variant is None:
        return None
    try:
        record = video.workflow_record(*variant)
        spec = (registry or DefaultWorkflowRegistryPort()).get(*variant)
    except (KeyError, ValueError, OSError, RuntimeError) as error:
        log.debug("The pose-cache engine could not be resolved (%s)", type(error).__name__)
        return None
    return FollowEngine(record, spec, engine.policy, engine.reason)


def source_orientation(path: Path) -> str:
    """``portrait``, ``landscape`` or ``square`` as displayed, or ``""`` when the picture cannot be read."""

    try:
        with Image.open(path) as image:
            width, height = image.size
            if image.getexif().get(0x0112) in (5, 6, 7, 8):
                width, height = height, width
    except (OSError, ValueError, SyntaxError):
        return ""
    if width == height:
        return "square"
    return "landscape" if width > height else "portrait"


def _stop(cancel: threading.Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise FollowRefused("cancelled")


def fit_words(intent: AlignmentIntent, width: int, height: int, faces: bool) -> str:
    """ "Lined up: size 118%, moved 6% right", from the numbers the detector chose (percent of the picture)."""

    parts = [f"size {intent.scale * 100:.0f}%"]
    for amount, size, low, high in (
        (intent.translate_x, width, "left", "right"),
        (intent.translate_y, height, "up", "down"),
    ):
        percent = amount / size * 100 if size else 0.0
        if abs(percent) >= 0.5:
            parts.append(f"moved {abs(percent):.0f}% {high if percent > 0 else low}")
    return (
        ("Lined up from faces (less exact): " if faces else "Lined up: ") + ", ".join(parts) + "."
    )


def _movement(video: Any, engine: FollowEngine, asset_id: str, sha: str, cancel: Any) -> Any:
    """The verified handoff of the library clip to the engine (re-hashes the whole clip)."""

    try:
        store = video.motion_library()
        asset = store.get(asset_id)
        if asset is None:
            raise FollowRefused("movement_missing")
        if sha and asset.sha256 != sha:
            raise FollowRefused("movement_changed")
        check = quick_check(asset, store.asset_path(asset))
    except (LibraryError, OSError) as error:
        raise FollowRefused("movement_missing") from error
    if check.state == FILE_MISSING:
        raise FollowRefused("movement_missing")
    if check.state == FILE_CHANGED:
        raise FollowRefused("movement_changed")
    _stop(cancel)
    plan = plan_driving_handoff(store, asset_id, engine.record, cancel=cancel)
    _stop(cancel)
    if not plan.ok:
        raise FollowRefused("movement_changed")
    return plan


def ready_made_movement(
    video: Any,
    engine: FollowEngine,
    asset_id: str,
    definition: str,
    start_picture: Path,
    seconds: float | None,
    cancel: threading.Event | None = None,
) -> str:
    """REFPACK-MOTION-LIB: the library clip of a ready-made movement for this start picture and length (CPU).

    ``definition`` is the digest the phone was shown.  Raises ``FollowRefused``."""

    try:
        if definition and definition != definition_digest(asset_id):
            raise FollowRefused("movement_changed")
        found = video.ready_made_clip(
            asset_id, engine.record, source_orientation(start_picture), seconds, cancel
        )
    except ReadyMadeRefused as refused:
        _stop(cancel)
        raise FollowRefused("prepare_failed", str(refused)) from refused
    except (LibraryError, OSError) as error:
        raise FollowRefused("movement_missing") from error
    return str(found)


def prepare_follow(
    video: Any,
    engine: FollowEngine,
    *,
    asset_id: str,
    asset_sha256: str,
    start_picture: Path,
    seconds: float | None,
    align: str,
    cancel: threading.Event | None = None,
) -> FollowPrepared:
    """Prepare the movement for ``start_picture`` (CPU; call it off the sync thread). Raises ``FollowRefused``."""

    if align not in ALIGNS:
        raise FollowRefused("prepare_failed")
    handoff = _movement(video, engine, asset_id, asset_sha256, cancel)
    inspection = video.inspect_driving_video(handoff.path, cancel)
    facts = getattr(inspection, "facts", None)
    if facts is None:
        raise FollowRefused("prepare_failed")
    movement = driver_seconds(facts)
    try:
        plan = plan_driver_clip(seconds, engine.policy, movement)
    except ValueError as error:
        raise FollowRefused("prepare_failed") from error
    readiness = engine.record.get("motion_readiness") or {}
    verified = bool((readiness.get("driving_frame_consumption") or {}).get("verified"))
    cover = working_cover(readiness.get("source_preparation"), source_orientation(start_picture))
    convert = bool(facts.reported_fps) and not facts.fps_is_variable_suspected
    form: dict[str, Any] = {
        "workflow_id": engine.workflow_id,
        "workflow_version": engine.workflow_version,
        "frame_count": plan.frames,
        "pose_video_path": handoff.path,
    }
    window = {
        "start": 0.0,
        "end": None,
        "unit": "seconds",
        "fps_conversion": "workflow_rate" if convert else "none",
    }
    binding = dict(handoff.binding)
    base: dict[str, Any] = {
        "movement_path": handoff.path,
        "binding": binding,
        "frames": plan.frames,
        "plan": plan,
        "movement_seconds": movement,
        "align": align,
        "window": window,
    }
    if align == ALIGN_NONE:
        base["outcome"] = OUTCOME_OFF
    elif not verified:
        base.update(outcome=OUTCOME_UNSUPPORTED, outcome_reason=_CANNOT_LINE_UP)
    else:
        aligned_form = {**form, "source_image_path": str(start_picture)}
        try:
            found = line_up(video, aligned_form, window, cancel=cancel)
        except LineUpCancelled as error:
            raise FollowRefused("cancelled") from error
        if found.record is not None and found.detected is not None:
            notes = _fit_notes(found.detected)
            return FollowPrepared(record=found.record, outcome=OUTCOME_ALIGNED, **notes, **base)
        base.update(outcome=found.outcome, outcome_reason=found.reason)
    if not verified:
        return FollowPrepared(record=None, **base)
    request = {**window, **({"cover": list(cover)} if cover else {})}
    return FollowPrepared(
        record=_prepared(video.prepare_motion_source(form, request, cancel)), **base
    )


def prepare_follow_whole(
    video: Any,
    engine: FollowEngine,
    *,
    asset_id: str,
    asset_sha256: str,
    start_picture: Path,
    align: str,
    join_blend_frames: int = 0,
    use_cache: bool = False,
    cancel: threading.Event | None = None,
) -> FollowPrepared:
    """ANIM-LONG: prepare the whole movement (up to about 20 s) as parts of at most 121 frames.

    ``engine`` is the picker's own.  A movement that fits one clip is prepared as the ordinary clip (on the pose-cache
    version when asked); a longer one is planned by ``plan_whole_driver``, its detector fit is made once on the whole
    movement's first frames, and each part's window is prepared (or aligned, with that one fit) for that part's own
    workflow.  Parts that cannot all be lined up are all prepared as they are.  Raises ``FollowRefused``."""

    from src.controller.ports.default_runtime_ports import DefaultWorkflowRegistryPort
    from src.controller.whole_driver_clip import (
        WholeDriverClipError,
        prepare_driver_windows,
        prepare_driver_windows_lined_up,
    )

    if align not in ALIGNS:
        raise FollowRefused("prepare_failed")
    if not whole_driver_offered(engine) or (use_cache and not pose_cache_offered(engine)):
        raise FollowRefused("prepare_failed", "This engine cannot follow a longer movement.")
    handoff = _movement(video, engine, asset_id, asset_sha256, cancel)
    inspection = video.inspect_driving_video(handoff.path, cancel)
    facts = getattr(inspection, "facts", None)
    if facts is None:
        raise FollowRefused("prepare_failed")
    convert = bool(facts.reported_fps) and not facts.fps_is_variable_suspected
    frames_at = driver_frames_at_rate(
        getattr(facts, "reported_frame_count", None),
        getattr(facts, "reported_fps", None),
        fps=engine.policy.fps,
        convert=convert,
    )
    if frames_at is None:
        raise FollowRefused("prepare_failed", "The movement does not say how long it is.")
    try:
        plan = video.whole_driver_plan(
            frames_at,
            join_blend_frames=join_blend_frames,
            use_cache=use_cache,
            engine=(engine.workflow_id, engine.workflow_version),
        )
    except ValueError as error:
        raise FollowRefused("prepare_failed", str(error)) from error
    first = engine
    if use_cache:
        first = cached_engine(video, engine) or engine
        if first is engine:
            raise FollowRefused("prepare_failed", "The pose cache is not available.")
    if plan.single_clip:
        single = prepare_follow(
            video,
            first,
            asset_id=asset_id,
            asset_sha256=asset_sha256,
            start_picture=start_picture,
            seconds=None,
            align=align,
            cancel=cancel,
        )
        return replace(single, engine=first if use_cache else None)
    readiness = engine.record.get("motion_readiness") or {}
    if not bool((readiness.get("driving_frame_consumption") or {}).get("verified")):
        raise FollowRefused("prepare_failed", "This engine cannot cut the movement into parts.")
    cover = working_cover(readiness.get("source_preparation"), source_orientation(start_picture))
    parts: dict[str, Any] = {
        "registry": DefaultWorkflowRegistryPort(),
        "form_data": {"pose_video_path": handoff.path},
        "base_request": {"cover": list(cover)} if cover else {},
        "output_root": "",
        "start": 0.0,
        "convert": convert,
        "cancel": cancel,
    }
    detected: list[DetectedFit] = []

    def plain(_spec: Any, segment_form: Any, request: Any, _root: Any, token: Any) -> Any:
        outcome = video.prepare_motion_source(segment_form, request, token)
        if getattr(outcome, "status", "") == STATUS_CANCELLED:
            raise FollowRefused("cancelled")
        return outcome

    try:
        if align == ALIGN_FIT:
            records, fallback = prepare_driver_windows_lined_up(
                plan,
                video=video,
                source_image_path=str(start_picture),
                on_fit=detected.append,
                **parts,
            )
            happened = fallback.get(OUTCOME_FIELD) or {"outcome": OUTCOME_ALIGNED}
        else:
            records = prepare_driver_windows(plan, prepare=plain, **parts)
            happened = {"outcome": OUTCOME_OFF}
    except WholeDriverClipError as error:
        _stop(cancel)
        raise FollowRefused("prepare_failed", str(error)) from error
    notes = _fit_notes(detected[0]) if happened["outcome"] == OUTCOME_ALIGNED else {}
    movement = driver_seconds(facts)
    return FollowPrepared(
        movement_path=handoff.path,
        binding=dict(handoff.binding),
        record=records[0],
        frames=plan.total_frames,
        plan=plan_driver_clip(None, engine.policy, movement),
        movement_seconds=movement,
        align=align,
        whole=plan,
        segment_records=records,
        engine=first if use_cache else None,
        window={
            "engine": [engine.workflow_id, engine.workflow_version],
            "driver_frames": frames_at,
            "start": 0.0,
            "convert": convert,
            "cover": list(cover) if cover else None,
            "join_blend_frames": join_blend_frames,
            "use_cache": use_cache,
        },
        outcome=happened["outcome"],
        outcome_reason=happened.get("reason", ""),
        **notes,
    )


def _prepared(outcome: Any) -> Mapping[str, Any]:
    if getattr(outcome, "status", "") == STATUS_CANCELLED:
        raise FollowRefused("cancelled")
    record = getattr(outcome, "record", None)
    if not getattr(outcome, "prepared", False) or not record:
        raise FollowRefused("prepare_failed")
    return record  # type: ignore[no-any-return]


def _fit_notes(found: DetectedFit) -> dict[str, Any]:
    """The summary's words about a fit that was applied."""

    intent, target, fit = found.intent, found.target, found.fit
    faces = intent.origin == "detected_faces_yunet"
    return {
        "fit_line": fit_words(intent, target.width, target.height, faces),
        "fit_warnings": tuple(fit.warnings),
        "faces": faces,
        "mirror_closer": bool(fit.alternative is not None and fit.alternative.mirror),
    }


def _control_text(value: Any) -> str:
    return f"{value:g}" if isinstance(value, float) else str(value if value is not None else "")


def follow_form(
    engine: FollowEngine,
    prepared: FollowPrepared,
    *,
    prompt: str,
    preset_id: str,
    seed: int,
    smooth: bool,
    requested_seconds: float | None,
    pinned: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """The form the tab would submit for a Follow a driving video job. ``pinned`` names the fields the owner chose
    (``seed``, ``smooth``), which the motion intent record then says are the owner's own."""

    record = engine.record
    suggestions = suggest_settings(
        TASK_FOLLOW_CLIP, record, rife_available=find_rife_executable() is not None
    )
    overlay, _notes = intent_suggestions(TASK_FOLLOW_CLIP, preset_id, record)
    suggestions.update(overlay)
    suggestions.pop(FIELD_LENGTH, None)  # the length follows the movement (plan_driver_clip)
    controls = {
        name.removeprefix(CONTROL_FIELD_PREFIX): _control_text(item.value)
        for name, item in suggestions.items()
        if name.startswith(CONTROL_FIELD_PREFIX)
    }
    #: A whole-driver clip's form names its first part (the sequence sets every part's own length).
    frames = prepared.whole.segments[0].frame_count if prepared.whole else prepared.frames
    filled, _clamped = reconcile({FIELD_LENGTH: frames}, {FIELD_LENGTH}, suggestions, record)
    basis = {field: item.reason for field, item in suggestions.items()}
    basis[FIELD_ENGINE] = engine.reason
    basis = {field: "Your choice." if field in pinned else why for field, why in basis.items()}
    preset = preset_by_id(preset_id)
    modified = preset is not None and (
        requested_seconds != preset_duration_seconds(preset)
        or preset_is_modified(
            preset,
            INTENT_FOLLOW_DRIVER,
            record,
            {CONTROL_FIELD_PREFIX + name: value for name, value in controls.items()},
        )
    )
    words = " ".join(prompt.split())
    if not words:
        words = DEFAULT_DRIVER_PROMPT  # shown on the summary: nothing is added unseen
        basis["prompt"] = "The prompt box was empty: the default was sent."
    form: dict[str, Any] = {
        "workflow_id": engine.workflow_id,
        "workflow_version": engine.workflow_version,
        "end_anchor_path": "",
        "mid_anchor_paths": [],
        "prompt": words,
        "negative_prompt": "",
        "camera_intent": {"preset": "none", "strength": 0.35},
        "controlnet": {
            "model": "depth",
            "weight": 1.0,
            "guidance_start": 0.0,
            "guidance_end": 1.0,
        },
        "depth_input": {"mode": "none", "path": ""},
        "output_route": OUTPUT_ROUTE_REPROCESS,
        "frame_count": frames,
        "seed": str(seed),
        "pose_video_path": prepared.movement_path,
        MOTION_LIBRARY_ASSET_FIELD: dict(prepared.binding),
        MOTION_INTENT_FIELD: motion_intent_record(
            intent=TASK_FOLLOW_CLIP,
            preset=preset,
            preset_modified=modified,
            motion_phrase="",
            duration=choice_for_frames(frames, engine.policy, requested_seconds),
            basis=basis,
        ),
        # N1: a Queue on a summary that shows the experimental warning is this job's opt-in.
        "experimental_opt_in": bool(record.get("experimental")),
        WARNING_SURFACE_FIELD: SURFACE_PHONE,
    }
    if prepared.record is not None:
        form[PREPARED_MOTION_SOURCE_FIELD] = prepared.record
    if prepared.outcome and prepared.outcome != OUTCOME_ALIGNED:  # an aligned record says so itself
        form.update(outcome_fields(prepared.outcome, prepared.outcome_reason))
    if controls:
        form["operator_controls"] = controls
    visible = record.get("form_visibility") or {}
    if visible.get("motion_profile") and FIELD_MOTION in filled:
        form["motion_profile"] = filled[FIELD_MOTION]
    if smooth:
        form["interpolation"] = {"enabled": True}
    return form


__all__ = [
    "ALIGNS",
    "ALIGN_FIT",
    "ALIGN_NONE",
    "CODES",
    "NO_PRESET_ID",
    "FollowEngine",
    "FollowPrepared",
    "FollowRefused",
    "fit_words",
    "follow_engine",
    "follow_form",
    "cached_engine",
    "pose_cache_offered",
    "prepare_follow",
    "prepare_follow_whole",
    "source_orientation",
    "whole_driver_offered",
]
