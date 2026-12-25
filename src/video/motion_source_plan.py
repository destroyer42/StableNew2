"""Which driving-video frames a workflow consumes, as a pure plan (PR-VID-MOTION-210).

A registered driving-video workflow reads its clip in decode order from the start, keeps the first
``length`` frames, resizes each one and holds the last frame when the clip is shorter (verified
against the pinned ComfyUI node in ``driving_frame_consumption``).  The plan
here decides, with exact integer arithmetic and no I/O, which *source* frame becomes each of those
``length`` consumed frames:

* ``none`` (the default): consumed frame ``j`` is source frame ``start + j``.  Nothing is resampled,
  so a clip at another rate plays at ``output_fps / source_fps`` of its original speed.
* ``workflow_rate``: an explicit conversion to the workflow's declared output rate.  Output frame
  ``j`` sits at ``j / output_fps`` seconds after the window start and takes the *nearest* source
  frame in time (a tie takes the later frame).  Faster clips omit frames, slower ones repeat them.

An optional exclusive ``end_frame`` bounds the window; when the window (or the clip) runs out, the
last available frame is held for the remaining output frames.  The plan also explains, in operator
words, which frames are omitted, repeated, held or never used.

**Driver length modes** (VUX-6) say what a driver shorter than the clip does.  ``fit_driver`` (the
default: the caller cuts the clip to the driver) and ``hold`` hold the last frame; ``loop`` plays the
movement again from its start; ``ping_pong`` plays it forward and back without doubling either end;
``slow`` stretches it over the clip by repeating frames, never below half speed; ``lead_in`` holds the
first frame until ``driver_lead_in_s``, then plays.  The "movement" is the driver at the timing the
conversion setting gives it.  A driver that already covers the clip gives the default frames in every
mode but ``lead_in``.  It imports nothing from the GUI,
queue, controller or NJR layers and never reads a file.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from src.video.driving_frame_consumption import driving_frame_consumption
from src.video.driving_video_inspection import DrivingVideoFacts
from src.video.workflow_catalog_animate2_frames import video_variant
from src.video.workflow_frame_count import frame_count_policy, parse_frame_count

SCHEMA = "stablenew.motion-source-preparation.v1"

FPS_CONVERSION_NONE = "none"
FPS_CONVERSION_WORKFLOW_RATE = "workflow_rate"
FPS_CONVERSIONS = (FPS_CONVERSION_NONE, FPS_CONVERSION_WORKFLOW_RATE)

LENGTH_FIT_DRIVER = "fit_driver"
LENGTH_HOLD = "hold"
LENGTH_LOOP = "loop"
LENGTH_PING_PONG = "ping_pong"
LENGTH_SLOW = "slow"
LENGTH_LEAD_IN = "lead_in"
LENGTH_MODES = (
    LENGTH_FIT_DRIVER,
    LENGTH_HOLD,
    LENGTH_LOOP,
    LENGTH_PING_PONG,
    LENGTH_SLOW,
    LENGTH_LEAD_IN,
)
LENGTH_MODE_LABELS = {
    LENGTH_FIT_DRIVER: "Make the clip as long as the driver",
    LENGTH_HOLD: "Hold the last pose",
    LENGTH_LOOP: "Loop the driver",
    LENGTH_PING_PONG: "Play it back and forth",
    LENGTH_SLOW: "Slow the driver to fit",
    LENGTH_LEAD_IN: "Hold still, then start the driver",
}
#: "Slow the driver to fit" never plays slower than this share of real speed; the rest is held.
SLOW_MIN_SPEED = Fraction(1, 2)
#: The intent keys: a form, a preparation request and a re-run all use these two names.
DRIVER_LENGTH_MODE_FIELD = "driver_length_mode"
DRIVER_LEAD_IN_FIELD = "driver_lead_in_s"

#: Upper bounds that keep a plan, and the FFmpeg expressions built from it, small.
MAX_OUTPUT_FRAMES = 512
MAX_SOURCE_SPAN_FRAMES = 20_000


class MotionSourceUnavailable(ValueError):
    """The selected workflow cannot honestly offer motion-source preparation (reason in the message)."""


@dataclass(frozen=True, slots=True)
class MotionSourceContract:
    """What the selected, registered workflow consumes: identity, length, rate and verified rule."""

    workflow_id: str
    workflow_version: str
    output_frames: int
    output_fps: int
    runtime_revision: str
    consumption_rule: str

    def to_record(self) -> dict[str, Any]:
        return {
            "workflow_id": self.workflow_id,
            "workflow_version": self.workflow_version,
            "output_frames": self.output_frames,
            "output_fps": self.output_fps,
            "runtime_revision": self.runtime_revision,
            "consumption_rule": self.consumption_rule,
        }

    def first_difference(self, recorded: Mapping[str, Any]) -> tuple[str, Any] | None:
        """The first ``(key, value here)`` a record's contract was not made for, or ``None``.

        A version and its copy that saves frames count as one: a finishing choice moves a job between them and the
        frames they read from the movement are the same. The runtime and rule wording are not compared."""

        for key, expected in self.to_record().items():
            found = recorded.get(key)
            if key in {"runtime_revision", "consumption_rule"} or found == expected:
                continue
            if key == "workflow_version" and video_variant(
                (self.workflow_id, found)
            ) == video_variant((self.workflow_id, expected)):
                continue
            return key, expected
        return None


def parse_driver_length(mode: Any, lead_in_s: Any) -> tuple[str, float | None]:
    """The length mode and lead-in time a form or request names; empty means the default.

    The lead-in time belongs to ``lead_in`` only (a form may keep it while another mode is chosen).
    It is clip time, unlike the preparation window's start, which is a position inside the driver."""

    name = str(mode or "").strip() or LENGTH_FIT_DRIVER
    if name not in LENGTH_MODES:
        raise ValueError(f"Unknown driver length mode: {name!r}.")
    if name != LENGTH_LEAD_IN:
        return name, None
    try:
        seconds = None if isinstance(lead_in_s, bool) else float(lead_in_s)
    except (TypeError, ValueError):
        seconds = None
    if seconds is None or not math.isfinite(seconds) or seconds <= 0:
        raise ValueError(
            f"'{LENGTH_MODE_LABELS[LENGTH_LEAD_IN]}' needs a lead-in of more than 0 seconds."
        )
    return name, seconds


def length_mode_refusal(spec: Any, mode: str) -> str:
    """Why ``spec`` cannot run a driver length mode, or ``""`` when it can.

    The default is today's behaviour and is never refused here.  The others are only offered where the
    graph verifiably takes one driving frame per generated frame and holds the last one (not a control
    video that must be exactly the prepared frames)."""

    if mode == LENGTH_FIT_DRIVER:
        return ""
    label = LENGTH_MODE_LABELS.get(mode, mode)
    name = getattr(spec, "display_name", None) or getattr(spec, "workflow_id", "workflow")
    if "pose_video" not in tuple(getattr(spec, "declared_input_names", ()) or ()):
        return f"'{name}' takes no driving video, so '{label}' does not apply."
    consumption = driving_frame_consumption(spec)
    if not consumption.verified:
        return f"'{label}' needs verified driving-frame timing. {consumption.reason}"
    if consumption.requires_prepared_source:
        return (
            f"'{name}' does not offer '{label}': it takes its control video exactly as prepared. "
            f"Use '{LENGTH_MODE_LABELS[LENGTH_FIT_DRIVER]}'."
        )
    return ""


def motion_source_contract(spec: Any, frame_count_value: Any) -> MotionSourceContract:
    """The consumption contract of ``spec`` for the operator's chosen length.

    Fails closed: a workflow without a driving video, whose frame timing was not verified against
    its pinned runtime, or without a declared length policy is not offered preparation.  An illegal
    length raises the workflow's own ``ValueError`` (never rounded)."""

    name = getattr(spec, "display_name", None) or getattr(spec, "workflow_id", "workflow")
    if "pose_video" not in tuple(getattr(spec, "declared_input_names", ()) or ()):
        raise MotionSourceUnavailable(
            f"'{name}' takes no driving video, so there is nothing to prepare."
        )
    consumption = driving_frame_consumption(spec)
    if not consumption.verified:
        raise MotionSourceUnavailable(
            f"{consumption.reason} Preparation is only offered where the frames a workflow consumes "
            "were verified against its pinned runtime."
        )
    policy = frame_count_policy(spec)
    if policy is None:
        raise MotionSourceUnavailable(f"'{name}' declares no frame-count policy.")
    count = parse_frame_count(spec, frame_count_value)
    if count > MAX_OUTPUT_FRAMES:
        raise MotionSourceUnavailable(f"A length of {count} frames exceeds the preparation limit.")
    return MotionSourceContract(
        workflow_id=str(spec.workflow_id),
        workflow_version=str(spec.workflow_version),
        output_frames=count,
        output_fps=policy["fps"],
        runtime_revision=consumption.runtime_revision,
        consumption_rule=consumption.rule,
    )


@dataclass(frozen=True, slots=True)
class MotionSourceSettings:
    """What the operator chose.  ``end_frame`` is exclusive; None means "to the end of the clip"."""

    start_frame: int = 0
    end_frame: int | None = None
    fps_conversion: str = FPS_CONVERSION_NONE
    length_mode: str = LENGTH_FIT_DRIVER
    #: ``lead_in`` only: when, in the clip, the driver starts to move.
    driver_lead_in_s: float | None = None

    def validate(self) -> None:
        if isinstance(self.start_frame, bool) or not isinstance(self.start_frame, int):
            raise ValueError("The start frame must be a whole number.")
        if self.start_frame < 0:
            raise ValueError("The start frame cannot be negative.")
        if self.end_frame is not None:
            if isinstance(self.end_frame, bool) or not isinstance(self.end_frame, int):
                raise ValueError("The end frame must be a whole number.")
            if self.end_frame <= self.start_frame:
                raise ValueError("The window must end after it starts.")
        if self.fps_conversion not in FPS_CONVERSIONS:
            raise ValueError(f"Unknown frame-rate conversion: {self.fps_conversion!r}.")
        _mode, start = parse_driver_length(self.length_mode, self.driver_lead_in_s)
        if self.driver_lead_in_s is not None and start is None:
            raise ValueError("Only a lead-in has a lead-in time.")

    def to_record(self) -> dict[str, Any]:
        record: dict[str, Any] = {
            "start_frame": self.start_frame,
            "end_frame": self.end_frame,
            "fps_conversion": self.fps_conversion,
        }
        # Additive: a default preparation's record is what it always was.
        if self.length_mode != LENGTH_FIT_DRIVER:
            record["length_mode"] = self.length_mode
        if self.driver_lead_in_s is not None:
            record["driver_lead_in_s"] = self.driver_lead_in_s
        return record


def source_rate(facts: DrivingVideoFacts) -> Fraction | None:
    """The clip's exact reported frame rate, or None when it reports none."""

    if facts.reported_fps is None:
        return None
    try:
        exact = Fraction(facts.fps_rational) if facts.fps_rational else None
    except (ValueError, ZeroDivisionError):
        exact = None
    if exact is not None and exact > 0:
        return exact
    return Fraction(facts.reported_fps).limit_denominator(1_001_000)


def frame_from_seconds(seconds: float, rate: Fraction) -> int:
    """The source frame nearest ``seconds`` on a constant-rate timeline (exact; a tie rounds up)."""

    exact = Fraction(str(seconds)) * rate
    return max(0, math.floor(exact + Fraction(1, 2)))


def _offsets(
    settings: MotionSourceSettings, contract: MotionSourceContract, rate: Fraction | None
) -> list[int]:
    """Source-frame offset (from the window start) that becomes each consumed frame, unclamped."""

    count = contract.output_frames
    if settings.fps_conversion == FPS_CONVERSION_NONE:
        return list(range(count))
    if rate is None:
        raise ValueError("Frame-rate conversion needs a clip that reports its frame rate.")
    numerator, denominator, fps = rate.numerator, rate.denominator, contract.output_fps
    # floor(j * source_fps / output_fps + 1/2): nearest source frame in time, tie to the later one.
    return [
        (2 * j * numerator + fps * denominator) // (2 * fps * denominator) for j in range(count)
    ]


def _lead_frames(settings: MotionSourceSettings, contract: MotionSourceContract) -> int:
    """How many output frames a lead-in holds still (0 for every other mode)."""

    if settings.length_mode != LENGTH_LEAD_IN:
        return 0
    start = Fraction(str(settings.driver_lead_in_s))
    lead = math.floor(start * contract.output_fps + Fraction(1, 2))
    if lead < 1:
        raise ValueError(
            f"A lead-in shorter than one frame ({1 / contract.output_fps:.2f} s) holds nothing."
        )
    if lead >= contract.output_frames:
        raise ValueError(
            f"The driver would never start: it begins at {settings.driver_lead_in_s:g} s and the clip "
            f"is {contract.output_frames / contract.output_fps:.1f} s long. Choose an earlier start "
            "or a longer clip."
        )
    return lead


def last_source_frame_needed(
    settings: MotionSourceSettings, contract: MotionSourceContract, rate: Fraction | None
) -> int:
    """The highest source frame index the window could need (before the clip's real length is known).

    No length mode reads further than the default does: each one reorders or repeats those frames."""

    settings.validate()
    _lead_frames(settings, contract)  # refuse an impossible lead-in before anything is decoded
    last = settings.start_frame + _offsets(settings, contract, rate)[-1]
    if settings.end_frame is not None:
        last = min(last, settings.end_frame - 1)
    if last - settings.start_frame + 1 > MAX_SOURCE_SPAN_FRAMES:
        raise ValueError(
            f"This window spans more than {MAX_SOURCE_SPAN_FRAMES} source frames; choose a shorter one."
        )
    return last


@dataclass(frozen=True, slots=True)
class FramePlan:
    """One source frame per consumed frame, plus what that selection does to the clip."""

    settings: MotionSourceSettings
    output_fps: int
    source_rate: Fraction | None
    window_frames: (
        int  # source frames available from ``start_frame`` (the operator window and the clip)
    )
    source_indices: tuple[int, ...]
    held_frames: int  # trailing consumed frames that repeat the last available frame
    lead_in_frames: int = 0  # leading consumed frames that hold the first frame
    movement_frames: int | None = None  # a loop's or ping-pong's one pass, in output frames
    speed: Fraction | None = None  # ``slow`` only, when it had to stretch the driver

    @property
    def start_frame(self) -> int:
        return self.settings.start_frame

    @property
    def output_frames(self) -> int:
        return len(self.source_indices)

    @property
    def window_end(self) -> int:
        """Exclusive end of the frames actually available to the plan."""

        return self.start_frame + self.window_frames

    @property
    def fresh_indices(self) -> tuple[int, ...]:
        """The source frames of the consumed frames that are not a hold."""

        return self.source_indices[: self.output_frames - self.held_frames]

    @property
    def used_sources(self) -> tuple[int, ...]:
        return tuple(sorted(set(self.source_indices)))

    @property
    def repeated(self) -> dict[int, int]:
        """Source frame -> extra copies, for frames used more than once outside the hold."""

        counts: dict[int, int] = {}
        for index in self.fresh_indices:
            counts[index] = counts.get(index, 0) + 1
        return {index: count - 1 for index, count in counts.items() if count > 1}

    @property
    def omitted(self) -> tuple[int, ...]:
        """Source frames inside the consumed span that no consumed frame takes."""

        fresh = set(self.fresh_indices)
        if not fresh:
            return ()
        return tuple(i for i in range(min(fresh), max(fresh) + 1) if i not in fresh)

    @property
    def unused_after(self) -> int:
        """Window frames after the last frame the plan takes."""

        return max(0, self.window_end - 1 - max(self.source_indices))

    @property
    def output_rate(self) -> Fraction:
        """The rate the prepared file carries: the clip's own for ``none``, else the workflow's."""

        if self.settings.fps_conversion == FPS_CONVERSION_NONE and self.source_rate is not None:
            return self.source_rate
        return Fraction(self.output_fps)

    @property
    def speed_vs_original(self) -> float | None:
        """Playback speed of the clip's motion in the output (1.0 when converted or same rate)."""

        if self.speed is not None:
            return float(self.speed)
        if self.settings.fps_conversion != FPS_CONVERSION_NONE or self.source_rate is None:
            return 1.0
        return float(Fraction(self.output_fps) / self.source_rate)

    def to_record(self) -> dict[str, Any]:
        record: dict[str, Any] = {
            "source_indices": list(self.source_indices),
            "window_frames": self.window_frames,
            "held_frames": self.held_frames,
            "output_fps": self.output_fps,
            "output_rate": f"{self.output_rate.numerator}/{self.output_rate.denominator}",
        }
        if self.lead_in_frames:
            record["lead_in_frames"] = self.lead_in_frames
        if self.movement_frames is not None:
            record["movement_frames"] = self.movement_frames
        if self.speed is not None:
            record["speed"] = round(float(self.speed), 4)
        return record


def _movement_frames(
    settings: MotionSourceSettings,
    contract: MotionSourceContract,
    rate: Fraction | None,
    available: int,
) -> int:
    """How many output frames one pass of a driver that runs out lasts."""

    if settings.fps_conversion == FPS_CONVERSION_NONE or rate is None:
        return available
    # Its duration at the output rate (nearest; a tie rounds up).
    return max(1, math.floor(Fraction(available * contract.output_fps) / rate + Fraction(1, 2)))


def _slow_offsets(
    contract: MotionSourceContract, rate: Fraction | None, available: int
) -> tuple[list[int], Fraction]:
    """The window stretched over the whole clip (nearest frame), and the speed it plays at."""

    count = contract.output_frames
    step = Fraction(available, count)  # source frames per output frame
    real = Fraction(1) if rate is None else rate / contract.output_fps  # the same at real speed
    speed = step / real
    if speed >= SLOW_MIN_SPEED:
        offsets = [min(math.floor(j * step + Fraction(1, 2)), available - 1) for j in range(count)]
        return offsets, speed
    step = SLOW_MIN_SPEED * real
    return [math.floor(j * step + Fraction(1, 2)) for j in range(count)], SLOW_MIN_SPEED


def build_frame_plan(
    settings: MotionSourceSettings,
    contract: MotionSourceContract,
    *,
    rate: Fraction | None,
    available_frames: int,
) -> FramePlan:
    """The plan for a clip that really has ``available_frames`` frames from ``start_frame`` on."""

    settings.validate()
    available = int(available_frames)
    if settings.end_frame is not None:
        available = min(available, settings.end_frame - settings.start_frame)
    if available < 1:
        raise ValueError("The clip has no frames inside the selected window.")
    mode, count = settings.length_mode, contract.output_frames
    lead = _lead_frames(settings, contract)
    offsets = _offsets(settings, contract, rate)
    runs_out = offsets[-1] >= available
    movement: int | None = None
    speed: Fraction | None = None
    if lead:
        offsets = [0] * lead + offsets[: count - lead]
    elif mode in (LENGTH_LOOP, LENGTH_PING_PONG) and runs_out:
        movement = min(_movement_frames(settings, contract, rate, available), count)
        one_pass = [min(offset, available - 1) for offset in offsets[:movement]]
        if mode == LENGTH_PING_PONG:
            one_pass += one_pass[-2:0:-1]  # back again, without doubling either end
        offsets = [one_pass[j % len(one_pass)] for j in range(count)]
    elif mode == LENGTH_SLOW and runs_out:
        offsets, speed = _slow_offsets(contract, rate, available)
    held = sum(1 for offset in offsets if offset >= available)
    indices = tuple(settings.start_frame + min(offset, available - 1) for offset in offsets)
    return FramePlan(
        settings=settings,
        output_fps=contract.output_fps,
        source_rate=rate,
        window_frames=available,
        source_indices=indices,
        held_frames=held,
        lead_in_frames=lead,
        movement_frames=movement,
        speed=speed,
    )


# --- FFmpeg realisation ---------------------------------------------------------------------------


def _runs(indices: Sequence[int]) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    for index in indices:
        if runs and index == runs[-1][1] + 1:
            runs[-1] = (runs[-1][0], index)
        else:
            runs.append((index, index))
    return runs


def goes_back(plan: FramePlan) -> bool:
    """Whether the plan returns to an earlier source frame (a loop or a ping-pong)."""

    return any(b < a for a, b in zip(plan.source_indices, plan.source_indices[1:], strict=False))


#: FFmpeg's expression parser refuses a flat ``a+b+c+...`` of 100 or more terms (it reports ``Cannot allocate memory``;
#: measured on the pinned FFmpeg: 99 terms parse, 100 do not).  A sum with more terms than this is parenthesised as a
#: balanced tree, which has the same value and a nesting depth that grows with the logarithm of the term count, so a
#: 121-frame LIM-LONG clip prepares like an 81-frame one.  A shorter sum keeps its exact text.
_FLAT_SUM_LIMIT = 99


def _sum_expression(terms: list[str]) -> str:
    """``terms`` joined with ``+``: flat up to ``_FLAT_SUM_LIMIT`` terms (the text every shorter plan has always had),
    otherwise the same sum as a balanced tree of parentheses."""

    if len(terms) <= _FLAT_SUM_LIMIT:
        return "+".join(terms)

    def grouped(part: list[str]) -> str:
        if len(part) == 1:
            return part[0]
        middle = len(part) // 2
        return f"({grouped(part[:middle])}+{grouped(part[middle:])})"

    return grouped(terms)


def _reordering_chain(plan: FramePlan, per_frame_filter: str) -> str:
    """A sequence that goes back: ``select`` cannot replay a frame, so ``shuffleframes`` lays the
    selected frames out in plan order (the same pixels, still one pass).  ``per_frame_filter`` runs
    first, so the buffered frames are the small ones."""

    unique = plan.used_sources
    position = {index: slot for slot, index in enumerate(unique)}
    rate = plan.output_rate
    selection = _sum_expression([f"between(n,{low},{high})" for low, high in _runs(unique)])
    order = " ".join(str(position[index]) for index in plan.source_indices)
    steps = [f"select='{selection}'"]
    if per_frame_filter:
        steps.append(per_frame_filter)
    if plan.output_frames > len(unique):  # shuffleframes reorders one block of the output's length
        steps.append(f"tpad=stop={plan.output_frames - len(unique)}:stop_mode=clone")
    return ",".join(
        [
            *steps,
            f"shuffleframes='{order}'",
            "tpad=stop=1:stop_mode=clone",
            f"settb=1/{rate.numerator}",
            f"setpts='N*{rate.denominator}'",
            f"fps=fps={rate.numerator}/{rate.denominator}",
        ]
    )


def ffmpeg_filter_chain(
    plan: FramePlan, *, compact_timestamps: bool = False, per_frame_filter: str = ""
) -> str:
    """The ``-vf`` chain that makes exactly ``plan.source_indices`` the output, in order.

    The unique source frames are kept by ``select``; each is stamped with the output slot where it
    first appears (exact integer ticks) and ``fps`` repeats a frame until the next one's slot.  One
    extra clone of the last frame is stamped at slot ``output_frames`` so the frame before it is
    never FFmpeg's end-of-stream frame (whose handling differs between filters and builds); the
    caller keeps exactly ``output_frames`` frames with ``-frames:v``.  No resampling decision is
    left to FFmpeg.

    ``compact_timestamps`` (PR-VID-MOTION-400) writes ``N * tick`` instead of one ``gte`` term per frame when every
    kept frame takes the next output slot (a native-cadence window): the same timestamps, but an expression that does
    not grow with the window, so a long action is not stopped by FFmpeg's expression-depth limit (about 100 terms).
    The default keeps the PR-VID-MOTION-210 text byte-for-byte.  ``per_frame_filter`` (a resize) is
    appended, or applied before the frames are reordered when the plan goes back (VUX-6)."""

    if goes_back(plan):
        return _reordering_chain(plan, per_frame_filter)
    unique = plan.used_sources
    slots = [plan.source_indices.index(index) for index in unique] + [plan.output_frames]
    rate = plan.output_rate
    selection = _sum_expression([f"between(n,{low},{high})" for low, high in _runs(unique)])
    uniform = all(slots[i] - slots[i - 1] == 1 for i in range(1, len(slots)))
    stamp = (
        f"N*{rate.denominator}"
        if compact_timestamps and uniform
        else _sum_expression(
            [
                f"gte(N,{i})*{(slots[i] - slots[i - 1]) * rate.denominator}"
                for i in range(1, len(slots))
            ]
        )
    )
    return ",".join(
        [
            f"select='{selection}'",
            "tpad=stop=1:stop_mode=clone",
            f"settb=1/{rate.numerator}",
            f"setpts='{stamp}'",
            f"fps=fps={rate.numerator}/{rate.denominator}",
            *([per_frame_filter] if per_frame_filter else []),
        ]
    )


# --- explanation ----------------------------------------------------------------------------------


def format_ranges(indices: Iterable[int], *, limit: int = 8) -> str:
    """ "3-7, 9, 12-14 (and 4 more ranges)" for sorted frame numbers."""

    parts = [str(low) if low == high else f"{low}-{high}" for low, high in _runs(sorted(indices))]
    if len(parts) > limit:
        return ", ".join(parts[:limit]) + f" (and {len(parts) - limit} more ranges)"
    return ", ".join(parts)


def _clock(frame: int, rate: Fraction | None) -> str:
    return "" if rate is None else f"{float(frame / rate):.2f} s"


def _length_lines(plan: FramePlan) -> list[str]:
    """What the chosen driver length mode does to this plan (nothing for the default)."""

    mode, fps = plan.settings.length_mode, plan.output_fps
    if mode == LENGTH_HOLD:
        return ["Hold: the clip is not cut to the driver; the last pose is held when it ends."]
    if mode == LENGTH_LEAD_IN:
        return [
            f"Lead-in: the first frame is held for {plan.lead_in_frames} output frame(s) "
            f"({plan.lead_in_frames / fps:.2f} s), then the driver plays."
        ]
    if mode in (LENGTH_LOOP, LENGTH_PING_PONG):
        title = "Loop" if mode == LENGTH_LOOP else "Back and forth"
        if plan.movement_frames is None:
            return [f"{title}: the driver already covers the clip, so nothing is played again."]
        how = "plays again from its start" if mode == LENGTH_LOOP else "plays forward, then back"
        return [
            f"{title}: one pass is {plan.movement_frames} output frame(s) "
            f"({plan.movement_frames / fps:.2f} s); it {how} until the clip ends."
        ]
    if mode == LENGTH_SLOW:
        if plan.speed is None:
            return ["Slowed: no. The driver already covers the clip."]
        lines = [
            f"Slowed: the driver plays at {float(plan.speed):.0%} speed by repeating frames "
            "(nothing is blended or generated)."
        ]
        if plan.speed == SLOW_MIN_SPEED and plan.held_frames:
            lines.append(
                "Warning: filling the clip would need less than 50% speed, so the driver plays at "
                "50% and its last pose is held for the rest. A shorter clip avoids this."
            )
        return lines
    return []


def explain_plan(plan: FramePlan, contract: MotionSourceContract) -> tuple[str, ...]:
    """Operator-facing sentences for what the plan does.  Frame numbers start at 0."""

    rate = plan.source_rate
    first, last = plan.start_frame, max(plan.source_indices)
    span = f"source frames {first}-{last}" if last > first else f"source frame {first}"
    timing = (
        f" ({_clock(first, rate)} to {_clock(last + 1, rate)} at {float(rate):g} fps)"
        if rate is not None
        else ""
    )
    lines = [
        f"Window: {span}{timing}. Frame numbers start at 0"
        + (f"; {plan.start_frame} earlier frame(s) are skipped." if plan.start_frame else "."),
        f"Result: exactly {contract.output_frames} frames, a legal length for "
        f"{contract.workflow_id} {contract.workflow_version}, at {contract.output_fps} fps "
        f"({contract.output_frames / contract.output_fps:.2f} s).",
    ]
    mode = plan.settings.length_mode
    if plan.settings.fps_conversion == FPS_CONVERSION_NONE and mode != LENGTH_FIT_DRIVER:
        lines.append("Frame rate: not converted; the clip is taken frame for frame.")
    elif plan.settings.fps_conversion == FPS_CONVERSION_NONE:
        speed = plan.speed_vs_original
        lines.append(
            "Frame rate: not converted. Every consumed frame is the next source frame, so nothing is "
            "omitted or repeated"
            + (
                f"; the clip's {float(rate):g} fps motion plays at {speed:.2f}x its original speed "
                f"in the {contract.output_fps} fps output."
                if rate is not None and speed is not None and abs(speed - 1.0) > 1e-9
                else "."
            )
        )
    else:
        lines.append(
            f"Frame rate: converted from {float(rate or 0):g} fps to {contract.output_fps} fps by "
            "taking the nearest source frame to each output time (a tie takes the later frame)."
        )
    lines.extend(_length_lines(plan))
    if plan.omitted:
        lines.append(
            f"Omitted: {len(plan.omitted)} source frame(s) inside the window are not used "
            f"({format_ranges(plan.omitted)})."
        )
    elif plan.settings.fps_conversion != FPS_CONVERSION_NONE:
        lines.append("Omitted: none.")
    repeated = plan.repeated
    if repeated:
        lines.append(
            f"Repeated: {sum(repeated.values())} extra copy(ies) of {len(repeated)} source frame(s) "
            f"({format_ranges(repeated)})."
        )
    elif plan.settings.fps_conversion != FPS_CONVERSION_NONE:
        lines.append("Repeated: none.")
    if plan.held_frames:
        held_from = plan.output_frames - plan.held_frames
        reason = (
            "the window ends"
            if plan.settings.end_frame is not None
            and plan.start_frame + plan.window_frames >= plan.settings.end_frame
            else "the clip ends"
        )
        lines.append(
            f"Held: {reason} at source frame {plan.window_end - 1}, so that frame is held for the "
            f"last {plan.held_frames} output frame(s) (output frames {held_from}-"
            f"{plan.output_frames - 1}, counting from 0). The workflow itself would also hold it."
        )
    if plan.unused_after:
        lines.append(
            f"Unused: {plan.unused_after} frame(s) after source frame {max(plan.source_indices)} "
            "are not needed."
        )
    return tuple(lines)


__all__ = [
    "DRIVER_LENGTH_MODE_FIELD",
    "DRIVER_LEAD_IN_FIELD",
    "LENGTH_FIT_DRIVER",
    "LENGTH_HOLD",
    "LENGTH_LEAD_IN",
    "LENGTH_LOOP",
    "LENGTH_MODES",
    "LENGTH_MODE_LABELS",
    "LENGTH_PING_PONG",
    "LENGTH_SLOW",
    "SLOW_MIN_SPEED",
    "goes_back",
    "length_mode_refusal",
    "parse_driver_length",
    "FPS_CONVERSIONS",
    "FPS_CONVERSION_NONE",
    "FPS_CONVERSION_WORKFLOW_RATE",
    "MAX_OUTPUT_FRAMES",
    "MAX_SOURCE_SPAN_FRAMES",
    "SCHEMA",
    "FramePlan",
    "MotionSourceContract",
    "MotionSourceSettings",
    "MotionSourceUnavailable",
    "build_frame_plan",
    "explain_plan",
    "ffmpeg_filter_chain",
    "format_ranges",
    "frame_from_seconds",
    "last_source_frame_needed",
    "motion_source_contract",
    "source_rate",
]
