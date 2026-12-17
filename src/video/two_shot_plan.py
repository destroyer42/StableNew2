"""The pure planner for two-shot driven clips (VIDEO-UX section 7.1, VUX-9a).

It turns a request into the shots of one sequence job: a prompt-only shot before or after a driven shot, and driven
clips longer than one driven shot, which are split into windows.  For each shot it gives the engine, the legal frame
count at the engine's own rate, the frames that reach the clip and the driver window; for each join it says which frame
is carried and whether the next shot is pinned to it; and it states the frame-rate join VUX-9c must perform.  An
impossible request is refused with a reason and a code, never approximated.

Pure data and arithmetic.  It reads no file or clock and imports nothing from the GUI, queue, controller or NJR
layers.  Admission, execution and the sequence schema are VUX-9b; nothing here queues anything.

What the app offers (VUX-9f, :data:`OFFERED_PAIRINGS`)
    The planner can plan either order; the card offers only what the owner's Stage A rating passed (2026-11-29, four
    clips): a driven shot, then a prompt-only shot from its exact last frame (both kept, no visible join).  A prompt
    shot first is **not** offered: Animate-2 takes the carried frame only as a reference, and Stage A showed a slight
    join and a jump.  A later package can add that order (``continue_motion``, VUX-9d, or the VUX-9c seam blend) after
    it passes its own GPU check.  A driver split over several driven shots has not been run, so it is not offered either.
    The driven shot is at most 81 frames: Animate-2 1.4.0 (121 frames, the picker's version since 2026-12-06) is offered
    with the same cap (``OfferedPairing.driven_max_frames``), because no longer driven shot has been run in a clip.

Time and frames
    "Output frames" are at the driven engine's rate.  Every shot after the first starts from the frame carried from
    the shot before it, so its first frame is dropped (``DEFAULT_OVERLAP_CARRY``), after any rate conversion.
    The "driven timeline" is what the driven shots show in all: the driver with its length mode applied.  For
    ``fit_driver`` its frame numbers are the driver's own.  Window *k* starts on the last frame of window *k-1*
    (80*k for full 81-frame windows), so the first kept frame of each driven shot is the next unused driver frame.
    Before the first driven shot of a prompt-first clip, the dropped frame stands on driver frame 0.

Two "start" values that are not this module's ``driver_starts_at_s``
    ``driver.start_s`` is a position inside the driver video; the caller has applied it to ``driver_frames``.
    ``driver_lead_in_s`` holds the driver still at the head of the driven part (VUX-6 ``lead_in``).
    ``driver_starts_at_s`` is the time in the clip at which the driven shots take over from the prompt shot.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, replace
from fractions import Fraction
from typing import Any, Final

from src.video.driving_frame_consumption import driving_frame_consumption
from src.video.frames_out import frames_output_fps
from src.video.motion_intent import NOTE_HELD_LAST_FRAME, LengthPolicy, length_policy
from src.video.motion_source_plan import (
    LENGTH_FIT_DRIVER,
    LENGTH_LEAD_IN,
    LENGTH_SLOW,
    SLOW_MIN_SPEED,
    parse_driver_length,
)
from src.video.sequence_admission import SUPPORTED_REQUIRED_INPUTS
from src.video.sequence_plan import (
    DEFAULT_OVERLAP_CARRY,
    FPS_CONVERSION_FACTOR,
    FPS_CONVERSION_RIFE_X4_NEAREST,
    MAX_SEQUENCE_SEGMENTS,
    MAX_SEQUENCE_TOTAL_FRAMES,
)
from src.video.workflow_frame_count import frame_count_advisory, frame_count_policy

ORDER_PROMPT_THEN_DRIVEN: Final = "prompt_then_driven"
ORDER_DRIVEN_THEN_PROMPT: Final = "driven_then_prompt"
#: A driven clip longer than one driven shot (it may also fit in one).
ORDER_DRIVEN_ONLY: Final = "driven_only"
ORDERS: Final = (ORDER_PROMPT_THEN_DRIVEN, ORDER_DRIVEN_THEN_PROMPT, ORDER_DRIVEN_ONLY)

SHOT_PROMPT: Final = "prompt"
SHOT_DRIVEN: Final = "driven"

#: The next shot's graph takes the carried frame as its first frame.
SEAM_PINNED: Final = "pinned"
#: The next shot takes the carried frame only as an appearance reference: a visible jump is possible.
SEAM_REFERENCE_ONLY: Final = "reference_only"
#: The carried frame is the engine's own saved PNG, or is decoded from its video file (lossy).
CARRY_NATIVE_FRAMES: Final = "native_frames"
CARRY_DECODED_VIDEO: Final = "decoded_video"

JOIN_DIRECT: Final = "direct"
#: RIFE x4, then the frame nearest in time to each output frame: the sequence plan's declared conversion (VUX-9c).
JOIN_RIFE_X4_NEAREST: Final = FPS_CONVERSION_RIFE_X4_NEAREST
_RIFE_FACTOR: Final = FPS_CONVERSION_FACTOR

#: These make the driven part as long as the movement (a lead-in adds its still start); the others fill what is asked.
_BOUNDED_MODES: Final = (LENGTH_FIT_DRIVER, LENGTH_LEAD_IN)


class TwoShotRefused(ValueError):
    """The request cannot be planned.  ``code`` is stable; the message is written for the operator.

    Codes: ``request``, ``engine``, ``sizes``, ``frame_rate``, ``driver``, ``prompt_length``, ``too_short``,
    ``driven_too_long``, ``too_long``.
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class ShotEngine:
    """What the planner needs to know about one engine, with the size its source preparation would freeze."""

    workflow_id: str
    workflow_version: str
    label: str
    policy: LengthPolicy
    width: int
    height: int
    takes_driver: bool
    pins_first_frame: bool
    frames_out: bool
    experimental: bool


@dataclass(frozen=True, slots=True)
class TwoShotRequest:
    order: str
    driven_engine: ShotEngine
    #: The driver's movement in frames at the driven engine's rate, after the operator's window and rate conversion and
    #: before any length mode.
    driver_frames: int
    prompt_engine: ShotEngine | None = None
    driver_length_mode: str = LENGTH_FIT_DRIVER
    driver_lead_in_s: float | None = None
    #: The whole clip; ``None`` lets the parts decide.
    total_seconds: float | None = None
    #: Prompt-first only: when, in the clip, the driven shots take over.
    driver_starts_at_s: float | None = None
    #: ``False`` refuses a driven part longer than one shot instead of splitting it.
    split_driven: bool = True


@dataclass(frozen=True, slots=True)
class PlannedShot:
    index: int
    kind: str
    workflow_id: str
    workflow_version: str
    native_fps: int
    #: Frames the engine generates, at ``native_fps``.
    frame_count: int
    #: Leading frames dropped, counted after any rate conversion.
    overlap_frames: int
    #: Where this shot's first kept frame lands in the clip, and how many it keeps (output frames).
    output_start: int
    output_frames: int
    #: Driven shots: the window of the driven timeline, end exclusive.
    driver_start: int | None = None
    driver_end: int | None = None


@dataclass(frozen=True, slots=True)
class Seam:
    #: The shot before the join.
    after_shot: int
    #: The frame of that shot, at its own rate, that the next shot starts from (its last).
    carry_frame_index: int
    #: The output frame at which the next shot's first kept frame plays.
    output_frame: int
    kind: str
    carry_basis: str


@dataclass(frozen=True, slots=True)
class JoinStep:
    """What the join does to one shot's frames before they are cut together (VUX-9c)."""

    shot: int
    method: str
    native_fps: int
    output_fps: int
    native_frames: int
    converted_frames: int
    #: Dropped from the converted frames (the carried frame).
    dropped_frames: int


@dataclass(frozen=True, slots=True)
class TwoShotPlan:
    order: str
    width: int
    height: int
    output_fps: int
    shots: tuple[PlannedShot, ...]
    seams: tuple[Seam, ...]
    join: tuple[JoinStep, ...]
    total_frames: int
    #: Frames of the driven timeline; the driver is prepared to this length and then windowed.
    driven_frames: int
    driver_length_mode: str
    driver_lead_in_s: float | None
    #: Prompt-first only: the time of the join, which may differ from the time asked.
    driver_starts_at_s: float | None
    experimental: bool
    timeline: tuple[str, ...]
    warnings: tuple[str, ...]

    @property
    def total_seconds(self) -> float:
        return self.total_frames / self.output_fps

    @property
    def requires_frame_rate_join(self) -> bool:
        return any(step.method != JOIN_DIRECT for step in self.join)


# ---------------------------------------------------------------- engines


def shot_engine(spec: Any, size: tuple[int, int]) -> ShotEngine:
    """The :class:`ShotEngine` of a catalog workflow generating ``size`` pixels, read from the spec alone.

    Refuses (``engine``) a workflow no sequence could pair: no selectable ``4n+1`` length, an input a sequence cannot
    supply, or a driving video whose frame timing is not verified or must be exactly prepared."""

    name = str(getattr(spec, "display_name", None) or spec.workflow_id)
    policy = length_policy(frame_count_policy(spec))
    if policy is None:
        raise TwoShotRefused("engine", f"{name} has no selectable length, so it cannot be a shot.")
    if policy.offset != 1 or (policy.minimum - 1) % policy.step:
        raise TwoShotRefused(
            "engine", f"{name} does not generate lengths of the form {policy.step}n+1."
        )
    defaults: Mapping[str, Any] = getattr(spec, "backend_defaults", None) or {}
    controls = {str(item.get("name")) for item in defaults.get("operator_controls") or ()}
    extra = sorted(
        set(spec.required_input_names) - SUPPORTED_REQUIRED_INPUTS - {"pose_video"} - controls
    )
    if extra:
        raise TwoShotRefused(
            "engine", f"{name} requires {', '.join(extra)}, which a two-shot clip cannot supply."
        )
    takes_driver = "pose_video" in spec.declared_input_names
    if takes_driver:
        consumption = driving_frame_consumption(spec)
        if not consumption.verified:
            raise TwoShotRefused("engine", f"{name}: {consumption.reason}")
        if consumption.requires_prepared_source:
            raise TwoShotRefused(
                "engine",
                f"{name} takes its control video exactly as prepared, so it cannot be split.",
            )
    template = defaults.get("prompt_template") or {}
    # Only a graph that feeds ``start_image`` is taken to pin its first frame; anything else is reported as a
    # reference, which warns of a jump rather than promising there is none.
    pins = any(
        isinstance(node, Mapping) and "start_image" in (node.get("inputs") or {})
        for node in template.values()
    )
    return ShotEngine(
        workflow_id=str(spec.workflow_id),
        workflow_version=str(spec.workflow_version),
        label=name,
        policy=policy,
        width=int(size[0]),
        height=int(size[1]),
        takes_driver=takes_driver,
        pins_first_frame=pins,
        frames_out=frames_output_fps(spec) is not None,
        experimental=bool(spec.is_experimental),
    )


# ---------------------------------------------------------------- what is offered (VUX-9f)


@dataclass(frozen=True, slots=True)
class OfferedPairing:
    """A driven engine and the prompt engine that may follow it, each at the version Stage A ran."""

    order: str
    driven_id: str
    driven_version: str
    driven_label: str
    prompt_engine_id: str
    prompt_version: str
    prompt_label: str
    #: The longest driven shot the card plans, when shorter than the engine's own maximum.  Animate-2 1.4.0 can make 121
    #: frames, but no two-shot clip with a driven shot over 81 frames has GPU evidence, so the pairing caps it at the
    #: 81 frames Stage A ran; a longer driven shot is refused (``driven_too_long``) with that reason.
    driven_max_frames: int | None = None


#: See the module docstring for what is left out and why.  Animate-2 1.4.0 (121 frames; the picker's version since the
#: owner's rating of 2026-12-06) runs the same graph as 1.3.0, so its driven shot is offered at the same 81 frames.
OFFERED_PAIRINGS: Final = (
    OfferedPairing(
        ORDER_DRIVEN_THEN_PROMPT,
        "wan_animate2_drive_i2v_v1",
        "1.3.0",
        "Animate-2",
        "wan22_ti2v_5b_i2v_v1",
        "1.3.0",
        "TI2V-5B",
    ),
    OfferedPairing(
        ORDER_DRIVEN_THEN_PROMPT,
        "wan_animate2_drive_i2v_v1",
        "1.4.0",
        "Animate-2",
        "wan22_ti2v_5b_i2v_v1",
        "1.3.0",
        "TI2V-5B",
        driven_max_frames=81,
    ),
    # COMFY-0482-PICKER: the picker's drive is the ComfyUI 0.48.2 copy of 1.4.0 (1.6.0), paired as before with
    # TI2V 1.3.0 (the 81-frame prompt shot Stage A ran; the TI2V copy 1.7.0 would widen its lengths).
    OfferedPairing(
        ORDER_DRIVEN_THEN_PROMPT,
        "wan_animate2_drive_i2v_v1",
        "1.6.0",
        "Animate-2",
        "wan22_ti2v_5b_i2v_v1",
        "1.3.0",
        "TI2V-5B",
        driven_max_frames=81,
    ),
)


def offered_pairings(driven_id: str, driven_version: str) -> tuple[OfferedPairing, ...]:
    """The pairings whose driven shot is this engine at this version (empty: nothing is offered)."""

    return tuple(
        pairing
        for pairing in OFFERED_PAIRINGS
        if (pairing.driven_id, pairing.driven_version) == (driven_id, driven_version)
    )


# ---------------------------------------------------------------- arithmetic


def _half_up(value: Fraction) -> int:
    return math.floor(value + Fraction(1, 2))


def _floor_length(frames: Fraction | int, policy: LengthPolicy) -> int:
    """The longest ``step*n+1`` length at most ``frames``, ignoring the engine's maximum (a driven part may be split),
    but never under its minimum."""

    return max(policy.minimum, (math.floor(frames) - 1) // policy.step * policy.step + 1)


def _nearest_length(frames: Fraction | int, policy: LengthPolicy) -> int:
    lower = _floor_length(frames, policy)
    upper = lower + policy.step
    return upper if upper - frames < frames - lower else lower


def _seconds(frames: int, fps: int) -> str:
    return f"{frames / fps:.1f} s"


def _positive_seconds(value: Any, *, what: str, allow_zero: bool = False) -> Fraction:
    number = None
    if isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value):
        number = Fraction(str(value))
    if number is None or number < 0 or (number == 0 and not allow_zero):
        raise TwoShotRefused("request", f"The {what} must be a positive number of seconds.")
    return number


def _converted(native_frames: int, native_fps: int, output_fps: int) -> int:
    """Frames at ``output_fps`` spanning the same time, both ends kept (exact; checked at validation)."""

    return (native_frames - 1) * output_fps // native_fps + 1


def _prompt_length(wanted_frames: Fraction, engine: ShotEngine, output_fps: int) -> int:
    """The prompt engine's legal length nearest to ``wanted_frames`` output frames (ties shorter)."""

    policy = engine.policy
    target = (wanted_frames - 1) * policy.fps / output_fps + 1
    half_step = Fraction(policy.step, 2)
    if not policy.minimum - half_step <= target <= policy.maximum + half_step:
        raise TwoShotRefused(
            "prompt_length",
            f"The prompt shot would need {float(max(Fraction(0), target - 1) / policy.fps):.1f} s, but "
            f"{engine.label} makes {_seconds(policy.minimum, policy.fps)} to "
            f"{_seconds(policy.maximum, policy.fps)} in one shot. Change the total length or when the "
            "driver starts.",
        )
    return min(policy.legal(), key=lambda count: (abs(count - target), count))


def _windows(driven_frames: int, policy: LengthPolicy, *, split: bool) -> list[int]:
    """The frame count of each driven shot.  Full windows first; a tail shorter than the engine's shortest borrows
    from the window before it."""

    longest = max(policy.legal())
    if driven_frames <= longest:
        return [driven_frames]
    if not split:
        raise TwoShotRefused(
            "driven_too_long",
            f"A driven shot is at most {longest} frames ({_seconds(longest, policy.fps)}); this one needs "
            f"{driven_frames} frames ({_seconds(driven_frames, policy.fps)}).",
        )
    total = (driven_frames - 1) // policy.step
    per_shot = (longest - 1) // policy.step
    shots = -(-total // per_shot)
    if shots > MAX_SEQUENCE_SEGMENTS:
        raise _too_many_shots(shots)
    units = [per_shot] * (shots - 1) + [total - per_shot * (shots - 1)]
    short = (policy.minimum - 1) // policy.step - units[-1]
    if short > 0:
        units[-2] -= short
        units[-1] += short
    return [unit * policy.step + 1 for unit in units]


def _too_many_shots(shots: int) -> TwoShotRefused:
    return TwoShotRefused(
        "too_long",
        f"This clip needs {shots} shots; one job runs at most {MAX_SEQUENCE_SEGMENTS}. Shorten it.",
    )


# ---------------------------------------------------------------- validation


def _check_engines(request: TwoShotRequest) -> None:
    driven, prompt = request.driven_engine, request.prompt_engine
    if not driven.takes_driver:
        raise TwoShotRefused(
            "engine", f"{driven.label} takes no driving video, so it cannot be the driven shot."
        )
    if request.order == ORDER_DRIVEN_ONLY:
        if prompt is not None:
            raise TwoShotRefused(
                "engine",
                "A driven-only clip has no prompt shot. Choose an order with one, or no prompt engine.",
            )
        return
    if prompt is None:
        raise TwoShotRefused("engine", "Choose the engine for the prompt shot.")
    if prompt.takes_driver:
        raise TwoShotRefused(
            "engine", f"{prompt.label} follows a driving video, so it cannot be the prompt shot."
        )
    if (prompt.width, prompt.height) != (driven.width, driven.height):
        raise TwoShotRefused(
            "sizes",
            f"{prompt.label} would make {prompt.width}x{prompt.height} and {driven.label} "
            f"{driven.width}x{driven.height}. Both shots of one clip must be the same size.",
        )
    native, output = prompt.policy.fps, driven.policy.fps
    if native != output and (
        not native < output <= native * _RIFE_FACTOR or prompt.policy.step * output % native
    ):
        raise TwoShotRefused(
            "frame_rate",
            f"{prompt.label} plays at {native} fps, which cannot be joined to {output} fps with the "
            "hand-off frame kept.",
        )


def _check_driver(request: TwoShotRequest) -> tuple[str, Fraction | None]:
    """The driver's length mode and its lead-in in seconds (``None`` unless the mode is ``lead_in``), as VUX-6 parses
    them."""

    frames = request.driver_frames
    if isinstance(frames, bool) or not isinstance(frames, int) or frames < 1:
        raise TwoShotRefused("driver", "The driving video has no frames to follow.")
    try:
        mode, lead = parse_driver_length(request.driver_length_mode, request.driver_lead_in_s)
    except ValueError as exc:
        raise TwoShotRefused("driver", str(exc)) from exc
    return mode, None if lead is None else Fraction(str(lead))


# ---------------------------------------------------------------- lengths


def _lengths(
    request: TwoShotRequest, total: int | None, starts: Fraction | None, lead_frames: int
) -> tuple[int, int | None]:
    """The driven timeline's frames and the prompt shot's native frame count (``None`` without one).

    ``total`` is in output frames."""

    policy, prompt = request.driven_engine.policy, request.prompt_engine
    mode, fps = request.driver_length_mode, policy.fps
    prompt_first = request.order == ORDER_PROMPT_THEN_DRIVEN
    # A shot that is not first keeps one frame fewer than it generates (the carried frame).
    prompt_drop = 0 if prompt_first else DEFAULT_OVERLAP_CARRY
    driven_drop = DEFAULT_OVERLAP_CARRY if prompt_first else 0

    cap: int | None = None
    if mode == LENGTH_FIT_DRIVER:
        cap = _floor_length(request.driver_frames, policy)
    elif mode == LENGTH_LEAD_IN:
        cap = _floor_length(request.driver_frames + lead_frames, policy)
    elif mode == LENGTH_SLOW:
        cap = _floor_length(request.driver_frames / SLOW_MIN_SPEED, policy)

    def capped(frames: int) -> int:
        return frames if cap is None else min(cap, frames)

    unasked = cap if mode in _BOUNDED_MODES and cap is not None else capped(max(policy.legal()))
    if prompt is None:
        if total is None:
            return unasked, None
        return capped(_nearest_length(total, policy)), None

    def prompt_keeps(native_frames: int) -> int:
        return _converted(native_frames, prompt.policy.fps, fps) - prompt_drop

    def no_room() -> TwoShotRefused:
        assert total is not None
        return TwoShotRefused(
            "too_short",
            f"A total of {_seconds(total, fps)} leaves no room for both shots: the driven shot is at "
            f"least {_seconds(policy.minimum, fps)} and the prompt shot "
            f"{_seconds(prompt.policy.minimum, prompt.policy.fps)}.",
        )

    if starts is not None:
        native = _prompt_length(starts * fps + 1, prompt, fps)
        if total is None:
            return unasked, native
        wanted = total - prompt_keeps(native) + driven_drop
        if wanted < policy.minimum - Fraction(policy.step, 2):
            raise no_room()
        return capped(_nearest_length(wanted, policy)), native

    if total is None:
        return unasked, prompt.policy.default

    room = total - prompt_keeps(prompt.policy.minimum) + driven_drop
    if room < policy.minimum:
        raise no_room()
    longest = _floor_length(room, policy)
    if mode in _BOUNDED_MODES:
        driven = capped(longest)  # the whole movement; the prompt shot takes what is left
    else:
        # The prompt shot keeps about its engine's default length and the driven part fills the rest.
        rest = total - prompt_keeps(prompt.policy.default) + driven_drop
        driven = capped(min(longest, _nearest_length(rest, policy)))
    wanted_prompt = total - (driven - driven_drop) + prompt_drop
    return driven, _prompt_length(Fraction(wanted_prompt), prompt, fps)


# ---------------------------------------------------------------- the plan


def plan_two_shot(request: TwoShotRequest) -> TwoShotPlan:
    """The deterministic plan of ``request``; :class:`TwoShotRefused` when it cannot be done."""

    if request.order not in ORDERS:
        raise TwoShotRefused("request", f"Unknown shot order: {request.order!r}.")
    _check_engines(request)
    mode, lead = _check_driver(request)
    request = replace(request, driver_length_mode=mode)
    driven_engine, prompt_engine = request.driven_engine, request.prompt_engine
    fps = driven_engine.policy.fps
    total_asked = (
        None
        if request.total_seconds is None
        else _positive_seconds(request.total_seconds, what="total length")
    )
    starts = None
    if request.driver_starts_at_s is not None:
        starts = _positive_seconds(
            request.driver_starts_at_s, what="time the driver starts at", allow_zero=True
        )
        if request.order != ORDER_PROMPT_THEN_DRIVEN:
            if starts:
                raise TwoShotRefused(
                    "request",
                    "The driver goes first in this order, so it cannot be given a start time.",
                )
            starts = None
    lead_frames = 0 if lead is None else _half_up(lead * fps)
    total = None if total_asked is None else _half_up(total_asked * fps)

    driven_frames, prompt_frames = _lengths(request, total, starts, lead_frames)
    if lead is not None and not 1 <= lead_frames < driven_frames:
        raise TwoShotRefused(
            "driver",
            f"The driver would never start: its lead-in is {float(lead):g} s and the driven part is "
            f"{_seconds(driven_frames, fps)} long.",
        )

    # (kind, engine, native frame count, driver window start)
    entries: list[tuple[str, ShotEngine, int, int | None]] = []
    window_start = 0
    for count in _windows(driven_frames, driven_engine.policy, split=request.split_driven):
        entries.append((SHOT_DRIVEN, driven_engine, count, window_start))
        window_start += count - DEFAULT_OVERLAP_CARRY
    if prompt_engine is not None and prompt_frames is not None:
        position = 0 if request.order == ORDER_PROMPT_THEN_DRIVEN else len(entries)
        entries.insert(position, (SHOT_PROMPT, prompt_engine, prompt_frames, None))
    if len(entries) > MAX_SEQUENCE_SEGMENTS:
        raise _too_many_shots(len(entries))
    generated = sum(count for _kind, _engine, count, _start in entries)
    if generated > MAX_SEQUENCE_TOTAL_FRAMES:
        raise TwoShotRefused(
            "too_long",
            f"This clip generates {generated} frames; one job generates at most "
            f"{MAX_SEQUENCE_TOTAL_FRAMES}. Shorten it.",
        )

    shots: list[PlannedShot] = []
    seams: list[Seam] = []
    join: list[JoinStep] = []
    timeline: list[str] = []
    played = 0
    for index, (kind, engine, count, start) in enumerate(entries):
        native = engine.policy.fps
        converted = count if native == fps else _converted(count, native, fps)
        overlap = DEFAULT_OVERLAP_CARRY if index else 0
        kept = converted - overlap
        end = None if start is None else start + count
        shots.append(
            PlannedShot(
                index,
                kind,
                engine.workflow_id,
                engine.workflow_version,
                native,
                count,
                overlap,
                played,
                kept,
                start,
                end,
            )
        )
        method = JOIN_DIRECT if native == fps else JOIN_RIFE_X4_NEAREST
        join.append(JoinStep(index, method, native, fps, count, converted, overlap))
        if index:
            before_kind, before, before_count, _ = entries[index - 1]
            seams.append(
                Seam(
                    after_shot=index - 1,
                    carry_frame_index=before_count - 1,
                    output_frame=played,
                    kind=SEAM_PINNED if engine.pins_first_frame else SEAM_REFERENCE_ONLY,
                    carry_basis=CARRY_NATIVE_FRAMES if before.frames_out else CARRY_DECODED_VIDEO,
                )
            )
        span = f"{played / fps:.1f}-{_seconds(played + kept, fps)}"
        detail = (
            f"{count} frames at {native} fps" if end is None else f"driver frames {start}-{end - 1}"
        )
        timeline.append(f"{span}: {kind} shot ({engine.label}), {detail}")
        played += kept

    return TwoShotPlan(
        order=request.order,
        width=driven_engine.width,
        height=driven_engine.height,
        output_fps=fps,
        shots=tuple(shots),
        seams=tuple(seams),
        join=tuple(join),
        total_frames=played,
        driven_frames=driven_frames,
        driver_length_mode=request.driver_length_mode,
        driver_lead_in_s=None if lead is None else float(lead),
        driver_starts_at_s=(
            (join[0].converted_frames - 1) / fps
            if request.order == ORDER_PROMPT_THEN_DRIVEN
            else None
        ),
        experimental=any(engine.experimental for _k, engine, _c, _s in entries),
        timeline=tuple(timeline),
        warnings=_warnings(
            request, entries, seams, join, driven_frames, played, total, starts, lead_frames
        ),
    )


def _warnings(
    request: TwoShotRequest,
    entries: list[tuple[str, ShotEngine, int, int | None]],
    seams: list[Seam],
    join: list[JoinStep],
    driven_frames: int,
    total_frames: int,
    total_asked: int | None,
    starts: Fraction | None,
    lead_frames: int,
) -> tuple[str, ...]:
    fps = request.driven_engine.policy.fps
    notes: list[str] = []
    if starts is not None:
        actual = Fraction(join[0].converted_frames - 1, fps)
        if abs(actual - starts) > Fraction(1, 2 * fps):
            notes.append(
                f"The driver starts at {float(actual):.2f} s (asked {float(starts):.2f} s): prompt "
                "shot lengths come in steps."
            )
    if total_asked is not None and abs(total_frames - total_asked) > 1:
        notes.append(
            f"The clip is {_seconds(total_frames, fps)} (asked {_seconds(total_asked, fps)}): shot "
            "lengths come in steps, and the driver may end first."
        )
    if (
        request.driver_length_mode == LENGTH_FIT_DRIVER
        and request.driver_frames < request.driven_engine.policy.minimum
    ):
        notes.append(NOTE_HELD_LAST_FRAME)
    unused = request.driver_frames - (driven_frames - lead_frames)
    if unused > 0:
        notes.append(f"The last {unused} driver frame(s) are not used.")
    for seam in seams:
        kind, engine, _count, _start = entries[seam.after_shot + 1]
        number = seam.after_shot + 1
        if seam.kind == SEAM_REFERENCE_ONLY:
            drift = (
                " Over several driven shots the person can drift."
                if kind == SHOT_DRIVEN and entries[seam.after_shot][0] == SHOT_DRIVEN
                else ""
            )
            notes.append(
                f"The join after shot {number} is not pinned: {engine.label} takes the carried frame "
                f"only as a reference, so a visible jump is possible.{drift}"
            )
        if seam.carry_basis == CARRY_DECODED_VIDEO:
            notes.append(f"The frame carried after shot {number} is decoded from video (lossy).")
    if any(step.method != JOIN_DIRECT for step in join):
        notes.append(
            "A shot is converted to the clip's frame rate with RIFE; without RIFE the nearest frames "
            "are used, which judders."
        )
    for kind, engine, count, _start in entries:
        if kind == SHOT_PROMPT:
            advisory = frame_count_advisory({"advisory_above": engine.policy.advisory_above}, count)
            if advisory:
                notes.append(advisory)
    return tuple(notes)


def plan_driven_then_prompt(
    driven: ShotEngine, prompt: ShotEngine, *, driven_frames: int, prompt_frames: int
) -> TwoShotPlan:
    """One driven shot of ``driven_frames`` (its driver already applied), then a prompt shot of ``prompt_frames``.

    The clip the card offers (VUX-9f).  The driven shot is never split: more than one is refused."""

    # The shot after the join drops its carried first frame.
    total = driven_frames + prompt_frames - DEFAULT_OVERLAP_CARRY
    return plan_two_shot(
        TwoShotRequest(
            order=ORDER_DRIVEN_THEN_PROMPT,
            driven_engine=driven,
            prompt_engine=prompt,
            driver_frames=driven_frames,
            total_seconds=total / driven.policy.fps,
            split_driven=False,
        )
    )


__all__ = [
    "CARRY_DECODED_VIDEO",
    "CARRY_NATIVE_FRAMES",
    "JOIN_DIRECT",
    "JOIN_RIFE_X4_NEAREST",
    "ORDERS",
    "ORDER_DRIVEN_ONLY",
    "ORDER_DRIVEN_THEN_PROMPT",
    "ORDER_PROMPT_THEN_DRIVEN",
    "SEAM_PINNED",
    "SEAM_REFERENCE_ONLY",
    "SHOT_DRIVEN",
    "SHOT_PROMPT",
    "OFFERED_PAIRINGS",
    "JoinStep",
    "OfferedPairing",
    "PlannedShot",
    "Seam",
    "ShotEngine",
    "TwoShotPlan",
    "TwoShotRefused",
    "TwoShotRequest",
    "offered_pairings",
    "plan_driven_then_prompt",
    "plan_two_shot",
    "shot_engine",
]
