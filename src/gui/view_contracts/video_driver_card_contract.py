"""Toolkit-neutral view of the Driving video card (VIDEO-UX VUX-7, design section 4.5).

What a driver shorter than the clip does, and the timeline of it.  The timeline is never drawn from a guess about the
words: it is the VUX-6 frame plan itself, either the one frozen in the current prepared record or, before there is one,
the plan :func:`predict_frame_plan` builds with the same pure functions the preparation uses
(``motion_source_plan.build_frame_plan``).  Nothing here reads Tk, a file or a workflow id, queues or builds a job.

The visible words avoid "frame": the follow-a-driver task talks in seconds (V1-3).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from fractions import Fraction
from typing import Any, Final

from src.video.motion_intent import LengthPolicy, frames_for_duration
from src.video.motion_source_plan import (
    FPS_CONVERSION_NONE,
    FPS_CONVERSION_WORKFLOW_RATE,
    LENGTH_FIT_DRIVER,
    LENGTH_HOLD,
    LENGTH_LEAD_IN,
    LENGTH_LOOP,
    LENGTH_MODE_LABELS,
    LENGTH_MODES,
    LENGTH_PING_PONG,
    LENGTH_SLOW,
    SLOW_MIN_SPEED,
    FramePlan,
    MotionSourceContract,
    MotionSourceSettings,
    build_frame_plan,
    frame_from_seconds,
    last_source_frame_needed,
    source_rate,
)
from src.video.two_shot_plan import SHOT_PROMPT, OfferedPairing, TwoShotPlan
from src.video.whole_driver_plan import WholeDriverPlan

SEGMENT_STILL: Final = "still"
SEGMENT_DRIVER: Final = "driver"
SEGMENT_AGAIN: Final = "again"
SEGMENT_HELD: Final = "held"
SEGMENT_PROMPT: Final = "prompt"
SEGMENT_LABELS: Final = {
    SEGMENT_STILL: "still",
    SEGMENT_DRIVER: "driver",
    SEGMENT_AGAIN: "driver again",
    SEGMENT_HELD: "held pose",
    SEGMENT_PROMPT: "prompt shot",
}
#: What the lead-in box starts with.
DEFAULT_LEAD_IN_S: Final = 0.8
NOT_OFFERED_TEXT: Final = (
    "This engine takes the driver exactly as prepared, so the clip is as long as the driver."
)


@dataclass(frozen=True)
class Segment:
    """A run of the clip that does one thing; ``frames`` are output frames."""

    kind: str
    frames: int


@dataclass(frozen=True)
class DriverTimeline:
    segments: tuple[Segment, ...]
    fps: int

    @property
    def frames(self) -> int:
        return sum(segment.frames for segment in self.segments)

    @property
    def seconds(self) -> float:
        return self.frames / self.fps if self.fps else 0.0


#: Said under the two-shot option while it is on.
TWO_SHOT_SIZE_NOTE: Final = "Two-shot clips are 480x832 or 832x480."


@dataclass(frozen=True)
class TwoShotView:
    """The "prompt-only shot after" option (VUX-9f).  Without a ``pairing`` the card shows nothing of it."""

    pairing: OfferedPairing | None = None
    enabled: bool = False
    plan: TwoShotPlan | None = None
    #: Why Queue cannot run the option as set (the planner's words).
    refusal: str = ""
    timeline: DriverTimeline | None = None
    line: str = ""
    #: Seconds of the prompt shot as its engine makes it.
    prompt_seconds: float = 0.0

    @property
    def offered(self) -> bool:
        return self.pairing is not None

    @property
    def active(self) -> bool:
        """The option is on, so Queue submits the two-shot clip (or says why it cannot)."""

        return self.pairing is not None and self.enabled


def two_shot_view(
    pairing: OfferedPairing | None,
    *,
    enabled: bool,
    plan: TwoShotPlan | None = None,
    refusal: str = "",
) -> TwoShotView:
    """What the option shows for the 9a ``plan`` of the form's driven shot."""

    if pairing is None or not enabled or plan is None:
        return TwoShotView(pairing=pairing, enabled=enabled, refusal=refusal)
    segments = tuple(
        Segment(SEGMENT_PROMPT if shot.kind == SHOT_PROMPT else SEGMENT_DRIVER, shot.output_frames)
        for shot in plan.shots
    )
    prompt = next(shot for shot in plan.shots if shot.kind == SHOT_PROMPT)
    driven_s = sum(s.frames for s in segments if s.kind == SEGMENT_DRIVER) / plan.output_fps
    prompt_s = prompt.frame_count / prompt.native_fps
    return TwoShotView(
        pairing=pairing,
        enabled=True,
        plan=plan,
        timeline=DriverTimeline(segments, plan.output_fps),
        line=(
            f"Driven {driven_s:.1f} s, then prompt {prompt_s:.1f} s: {plan.total_seconds:.1f} s in all. "
            "The prompt shot starts from the driven shot's last frame."
        ),
        prompt_seconds=prompt_s,
    )


#: Said under the whole-driver option while it is on.
WHOLE_DRIVER_NOTE: Final = (
    "Each part is made from the picture again, so the face and clothes stay yours. "
    'One line-up serves every part, unless "Queue without lining up" is on.'
)
POSE_CACHE_NOTE: Final = (
    "Pose cache: works out the movement part of each step once and reuses it, so a clip can be faster. "
    "Needs about 32 GB of free RAM; on by default on a 64 GB PC."
)


@dataclass(frozen=True)
class WholeDriverView:
    """The "follow the whole driving video" option (ANIM-LONG) and the pose-cache choice beside it.

    ``offered`` is whether the engine has a longer-clip form (the whole-driver option shows); ``cache_offered`` whether
    it has a pose-cache version (the cache box shows, on a single clip too)."""

    offered: bool = False
    cache_offered: bool = False
    enabled: bool = False
    cache: bool = False
    blend_frames: int = 0
    plan: WholeDriverPlan | None = None
    refusal: str = ""
    timeline: DriverTimeline | None = None
    line: str = ""
    advisory: str = ""

    @property
    def active(self) -> bool:
        """Queue submits a whole-driver sequence (the driver is longer than one clip, and the plan stands)."""

        return self.offered and self.enabled and self.plan is not None and not self.plan.single_clip


def whole_driver_view(
    *,
    offered: bool,
    cache_offered: bool,
    enabled: bool,
    cache: bool,
    blend_frames: int,
    plan: WholeDriverPlan | None = None,
    refusal: str = "",
) -> WholeDriverView:
    """What the option shows for the planner's ``plan`` of the driver (``None`` before it can be planned)."""

    base = WholeDriverView(
        offered=offered,
        cache_offered=cache_offered,
        enabled=enabled,
        cache=cache and cache_offered,
        blend_frames=blend_frames,
        refusal=refusal,
    )
    if not (offered and enabled) or plan is None:
        return base
    if plan.single_clip:
        return replace(
            base,
            plan=plan,
            line=f"The driving video fits in one clip ({plan.total_seconds:.1f} s): it is made as a normal clip.",
        )
    segments = tuple(Segment(SEGMENT_DRIVER, s.output_frames) for s in plan.segments)
    parts = len(plan.segments)
    line = (
        f"{plan.total_seconds:.1f} s in {parts} parts of about {plan.segments[0].frame_count / plan.fps:.1f} s, "
        f"each joined to the one before"
        + (f" with a {plan.join_blend_frames}-frame blend" if plan.join_blend_frames else "")
        + "."
    )
    notes = " ".join(plan.notes)
    return replace(
        base,
        plan=plan,
        timeline=DriverTimeline(segments, plan.fps),
        line=" ".join(p for p in (line, notes) if p),
        advisory=plan.advisory,
    )


#: What :func:`two_shot_length_decision` asks the card to do about the driven shot's length.
CLAMP_NONE: Final = "none"
CLAMP_TO_CAP: Final = "clamp"
CLAMP_RESTORE: Final = "restore"


@dataclass(frozen=True)
class TwoShotLengthDecision:
    """``action`` is one of ``none``, ``clamp`` (ask for ``seconds``) or ``restore`` (the whole movement again)."""

    action: str = CLAMP_NONE
    seconds: float | None = None


def two_shot_length_decision(
    *,
    enabled: bool,
    cap_frames: int | None,
    fps: int,
    driven_frames: int | None,
    operator_chose_length: bool,
    clamped_by_option: bool,
) -> TwoShotLengthDecision:
    """ANIM-LONG: the driven shot of a two-shot clip defaults to at most ``cap_frames``, without the operator asking.

    The card's default length is the whole movement, up to the engine's longest clip (121 frames on Animate-2 1.4.0),
    but a two-shot clip's driven shot is capped (``OfferedPairing.driven_max_frames``, 81) because no longer one has GPU
    evidence.  Refusing the default made the option look broken, so while it is on and the operator has chosen no length
    the driven shot is asked for ``cap_frames`` (``clamp``); turning it off, or choosing an engine without the cap, gives
    back the whole movement (``restore``) -- but only the length the option itself set.  A length the operator chose
    (a typed duration or a preset) is never changed here: above the cap the planner still refuses it, with its reason."""

    if operator_chose_length:
        return TwoShotLengthDecision()
    capped = enabled and cap_frames is not None and fps > 0
    if not capped:
        return (
            TwoShotLengthDecision(CLAMP_RESTORE) if clamped_by_option else TwoShotLengthDecision()
        )
    if clamped_by_option or driven_frames is None or driven_frames <= int(cap_frames or 0):
        return TwoShotLengthDecision()
    return TwoShotLengthDecision(CLAMP_TO_CAP, int(cap_frames or 0) / fps)


@dataclass(frozen=True)
class LengthChoice:
    mode: str
    label: str


@dataclass(frozen=True)
class DriverLengthView:
    """What the card shows under the driver.  ``show_choices`` is False when there is nothing to decide."""

    show_choices: bool = False
    headline: str = ""
    choices: tuple[LengthChoice, ...] = ()
    selected: str = LENGTH_FIT_DRIVER
    timeline: DriverTimeline | None = None
    note: str = ""
    #: The engine's longest driven clip, always shown; ``limit_message`` only when more was asked for.
    limit_line: str = ""
    limit_message: str = ""


def engine_offers_length_modes(record: Mapping[str, Any]) -> bool:
    """Whether the engine record can run a length mode other than the default (VUX-6's admission rule)."""

    readiness = record.get("motion_readiness") or {}
    consumption = readiness.get("driving_frame_consumption") or {}
    return bool(
        readiness.get("accepts_driving_video")
        and consumption.get("verified")
        and not consumption.get("requires_prepared_source")
    )


def limit_line(policy: LengthPolicy | None) -> str:
    if policy is None:
        return ""
    return f"A driven clip can be at most {policy.seconds(policy.maximum):.1f} s."


def limit_message(requested_seconds: float | None, policy: LengthPolicy | None) -> str:
    """Said when a longer clip was asked for than the engine can drive (empty otherwise)."""

    if policy is None or requested_seconds is None:
        return ""
    longest = policy.seconds(policy.maximum)
    if requested_seconds <= max(longest, policy.maximum / policy.fps) + 1e-9:
        return ""
    return (
        f"A driven clip can be at most {longest:.1f} s. For longer, use Continue a clip (prompt-only) after it, "
        "or Multi-shot."
    )


def window_seconds(
    facts: Any,
    *,
    movement_seconds: float | None,
    start_s: float,
    end_s: float | None,
) -> float | None:
    """The driver's usable movement from ``start_s`` (to ``end_s``, when the operator set one)."""

    if movement_seconds is None or facts is None:
        return None
    last = movement_seconds if end_s is None else min(movement_seconds, end_s)
    return max(0.0, last - start_s)


def predict_frame_plan(
    facts: Any,
    *,
    frames: int,
    fps: int,
    start_s: float = 0.0,
    end_s: float | None = None,
    convert: bool = True,
    length_mode: str = LENGTH_FIT_DRIVER,
    driver_lead_in_s: float | None = None,
) -> FramePlan | None:
    """The plan the preparation will build for these inputs, or ``None`` when the clip does not say enough.

    Raises ``ValueError`` (the preparation's own words) for a window or lead-in it would refuse."""

    rate: Fraction | None = None if facts is None else source_rate(facts)
    count = None if facts is None else facts.frame_count
    if rate is None or not count or frames < 1 or fps < 1:
        return None
    settings = MotionSourceSettings(
        start_frame=frame_from_seconds(start_s, rate),
        end_frame=None if end_s is None else frame_from_seconds(end_s, rate),
        fps_conversion=FPS_CONVERSION_WORKFLOW_RATE if convert else FPS_CONVERSION_NONE,
        length_mode=length_mode,
        driver_lead_in_s=driver_lead_in_s,
    )
    contract = MotionSourceContract("", "", frames, fps, "", "")
    last = last_source_frame_needed(settings, contract, rate)
    available = min(last, count - 1) - settings.start_frame + 1
    if available < 1:
        return None
    return build_frame_plan(settings, contract, rate=rate, available_frames=available)


def timeline_segments(
    total: int, *, length_mode: str, lead_in: int = 0, movement: int | None = None, held: int = 0
) -> tuple[Segment, ...]:
    """Group a plan's output frames into what the legend names, in order.

    The counts are the plan's own (``lead_in_frames``, ``movement_frames``, ``held_frames``).  A loop's and a
    ping-pong's later passes are cut at each join, so every pass is its own block."""

    cuts: set[int] = {total}
    again_from = total
    if lead_in:
        cuts.add(lead_in)
    if movement and length_mode in (LENGTH_LOOP, LENGTH_PING_PONG):
        again_from = movement
        if length_mode == LENGTH_LOOP:
            cuts.update(range(movement, total, movement))
        else:
            back = max(0, movement - 2)  # the return pass drops both ends
            position = 0
            while position < total:
                cuts.add(min(position + movement, total))
                cuts.add(min(position + movement + back, total))
                position += max(1, movement + back)
    held_from = total - held
    if held:
        cuts.add(held_from)
    segments: list[Segment] = []
    start = 0
    for end in sorted(cut for cut in cuts if 0 < cut <= total):
        if start < lead_in:
            kind = SEGMENT_STILL
        elif start >= held_from:
            kind = SEGMENT_HELD
        elif start >= again_from:
            kind = SEGMENT_AGAIN
        else:
            kind = SEGMENT_DRIVER
        segments.append(Segment(kind, end - start))
        start = end
    return tuple(segments)


def timeline_from_record(plan: Mapping[str, Any], *, length_mode: str) -> DriverTimeline | None:
    """The timeline of the frame plan a prepared record froze (``record["plan"]``)."""

    indices = plan.get("source_indices") or ()
    try:
        fps = int(plan.get("output_fps") or 0)
    except (TypeError, ValueError):
        return None
    if not indices or fps < 1:
        return None
    return DriverTimeline(
        timeline_segments(
            len(indices),
            length_mode=length_mode,
            lead_in=int(plan.get("lead_in_frames") or 0),
            movement=plan.get("movement_frames"),
            held=int(plan.get("held_frames") or 0),
        ),
        fps,
    )


def timeline_from_plan(plan: FramePlan) -> DriverTimeline:
    return DriverTimeline(
        timeline_segments(
            plan.output_frames,
            length_mode=plan.settings.length_mode,
            lead_in=plan.lead_in_frames,
            movement=plan.movement_frames,
            held=plan.held_frames,
        ),
        plan.output_fps,
    )


def _wanted_frames(requested_seconds: float | None, policy: LengthPolicy) -> int:
    """The length asked for: the engine's longest when the whole movement was asked."""

    if requested_seconds is None:
        return policy.maximum
    return frames_for_duration(requested_seconds, policy).frames


@dataclass(frozen=True)
class DriverLengthInputs:
    """What the card knows now (read on the Tk thread)."""

    facts: Any = None
    #: Seconds of usable movement inside the window; ``None`` when the clip does not say.
    window_s: float | None = None
    policy: LengthPolicy | None = None
    requested_seconds: float | None = None
    #: The length of the clip as the form holds it now.
    frames: int | None = None
    start_s: float = 0.0
    end_s: float | None = None
    convert: bool = True
    length_mode: str = LENGTH_FIT_DRIVER
    driver_lead_in_s: float | None = None
    offered: bool = True
    #: ``record["plan"]`` of a current preparation: what is actually frozen.
    prepared_plan: Mapping[str, Any] | None = None


def _predict(inputs: DriverLengthInputs, frames: int, mode: str) -> FramePlan | None:
    assert inputs.policy is not None
    try:
        return predict_frame_plan(
            inputs.facts,
            frames=frames,
            fps=inputs.policy.fps,
            start_s=inputs.start_s,
            end_s=inputs.end_s,
            convert=inputs.convert,
            length_mode=mode,
            driver_lead_in_s=inputs.driver_lead_in_s if mode == LENGTH_LEAD_IN else None,
        )
    except ValueError:
        return None  # the preparation refuses it, in its own words


def _runs_out(inputs: DriverLengthInputs, wanted: int) -> bool:
    assert inputs.policy is not None
    plan = _predict(inputs, wanted, LENGTH_HOLD)
    if plan is not None:
        return plan.held_frames > 0
    if inputs.window_s is None:
        return False
    return inputs.window_s * inputs.policy.fps < wanted - 0.5


def _label(mode: str, inputs: DriverLengthInputs, wanted: int) -> str:
    label = LENGTH_MODE_LABELS[mode]
    policy, window = inputs.policy, inputs.window_s
    if policy is None or window is None:
        return label
    if mode == LENGTH_FIT_DRIVER:
        fitted = frames_for_duration(wanted / policy.fps, policy, window=window)
        return f"{label} ({fitted.seconds:.1f} s)"
    if mode == LENGTH_SLOW:
        plan = _predict(inputs, wanted, LENGTH_SLOW)
        if plan is None or plan.speed is None:
            return label
        if plan.speed == SLOW_MIN_SPEED and plan.held_frames:
            return f"{label} (50% speed, then holds)"
        return f"{label} (about {float(plan.speed):.0%} speed)"
    return label


def driver_length_view(inputs: DriverLengthInputs) -> DriverLengthView:
    """The headline, the choices, which one is chosen and the timeline of the chosen plan."""

    policy = inputs.policy
    if policy is None:
        return DriverLengthView()
    mode = inputs.length_mode if inputs.length_mode in LENGTH_MODES else LENGTH_FIT_DRIVER
    wanted = _wanted_frames(inputs.requested_seconds, policy)
    longest, too_long = limit_line(policy), limit_message(inputs.requested_seconds, policy)
    short = _runs_out(inputs, wanted)
    timeline = None
    if inputs.prepared_plan is not None:
        timeline = timeline_from_record(inputs.prepared_plan, length_mode=mode)
    if timeline is None and inputs.frames:
        plan = _predict(inputs, inputs.frames, mode)
        timeline = None if plan is None else timeline_from_plan(plan)
    if not inputs.offered:
        return DriverLengthView(
            timeline=timeline,
            note=NOT_OFFERED_TEXT if short else "",
            limit_line=longest,
            limit_message=too_long,
        )
    show = short or mode != LENGTH_FIT_DRIVER
    headline = ""
    if show and inputs.window_s is not None:
        headline = f"The clip is {policy.seconds(wanted):.1f} s; the driver has {inputs.window_s:.1f} s of movement."
    return DriverLengthView(
        show_choices=show,
        headline=headline,
        choices=tuple(LengthChoice(name, _label(name, inputs, wanted)) for name in LENGTH_MODES)
        if show
        else (),
        selected=mode,
        timeline=timeline if show else None,
        limit_line=longest,
        limit_message=too_long,
    )


__all__ = [
    "DEFAULT_LEAD_IN_S",
    "NOT_OFFERED_TEXT",
    "SEGMENT_AGAIN",
    "SEGMENT_DRIVER",
    "CLAMP_NONE",
    "CLAMP_RESTORE",
    "CLAMP_TO_CAP",
    "SEGMENT_HELD",
    "SEGMENT_LABELS",
    "SEGMENT_PROMPT",
    "SEGMENT_STILL",
    "TWO_SHOT_SIZE_NOTE",
    "DriverLengthInputs",
    "DriverLengthView",
    "DriverTimeline",
    "LengthChoice",
    "Segment",
    "POSE_CACHE_NOTE",
    "WHOLE_DRIVER_NOTE",
    "TwoShotLengthDecision",
    "TwoShotView",
    "WholeDriverView",
    "driver_length_view",
    "engine_offers_length_modes",
    "limit_line",
    "limit_message",
    "predict_frame_plan",
    "timeline_from_plan",
    "timeline_from_record",
    "timeline_segments",
    "two_shot_length_decision",
    "two_shot_view",
    "whole_driver_view",
    "window_seconds",
]
