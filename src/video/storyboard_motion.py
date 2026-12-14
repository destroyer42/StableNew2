"""A motion-driven Storyboard take (STORY-MIX, ``docs/work_packages/STORY-MIX_prompt_and_motion_takes.md``).

A take is *prompt-driven* (the default: the root's engine follows the words) or *motion-driven*: the drive continuation
starts from the same hand-off frame, follows a driving clip and re-reads the Storyboard's original picture.
:class:`MotionTake` is that choice, as a row of a Continue asks for it and as the take records it. The kind is the block:
a take without one is prompt-driven.

This module knows no tree, service or queue. It names the driving clip, checks it, cuts its window with the existing
driver preparation and says which lengths fit a cut. Every refusal is a :class:`MotionTakeError` in operator words.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from src.video.driver_intent import working_cover
from src.video.motion_source_plan import FPS_CONVERSION_WORKFLOW_RATE
from src.video.motion_source_preparation import prepare_for_form, sha256_file
from src.video.sequence_plan import FPS_CONVERSION_FACTOR
from src.video.workflow_catalog_wan_animate2 import (
    WAN_ANIMATE2_CONTINUE_ID,
    WAN_ANIMATE2_CONTINUE_VERSION,
    WAN_ANIMATE2_DRIVE_ID,
    continuation_workflow,
)
from src.video.workflow_controls import OPERATOR_CONTROLS_KEY, resolve_operator_controls
from src.video.workflow_frame_count import frame_count_policy, legal_frame_counts
from src.video.workflow_registry import latest_spec_per_workflow

#: The length and rate the owner's tests used (CONT-5, CONT-6): five seconds.
DEFAULT_MOTION_FRAMES: Final = 121
#: The continuation engine's own rate; the recorded window's end is its length at this rate.
MOTION_FPS: Final = 24
#: The tested settings. ``pose_prompt`` is left out: blank, it follows the row's own words.
DEFAULT_MOTION_CONTROLS: Final[Mapping[str, float]] = {
    "pose_strength": 1.0,
    "pose_start_percent": 0.0,
    "pose_end_percent": 1.0,
    "reference_image_strength": 1.0,
}
#: What a prompt take runs when the Storyboard's root followed a driving clip, whose engine takes no words alone.
PROMPT_ENGINE_FOR_DRIVEN_ROOT: Final = ("wan22_i2v_a14b_4step_full_picture_v1", "1.1.0")

_KEYS: Final = frozenset(
    {"workflow_id", "workflow_version", "frame_count", "driver", "operator_controls"}
)
_DRIVER_KEYS: Final = frozenset({"path", "sha256", "asset", "start", "end"})
_SHA: Final = re.compile(r"[0-9a-f]{64}")
_MAX_TEXT: Final = 32_768


class MotionTakeError(ValueError):
    """A motion-driven take cannot be recorded or made; the message says why."""


def _text(value: Any, label: str, *, required: bool = True) -> str:
    if not isinstance(value, str) or len(value) > _MAX_TEXT or (required and not value.strip()):
        raise MotionTakeError(f"A motion-driven take needs {label}.")
    return value


def _plain(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Mapping) and all(isinstance(key, str) for key in value):
        return {key: _plain(item) for key, item in value.items()}
    raise MotionTakeError("A motion-driven take records plain values only.")


@dataclass(frozen=True, slots=True)
class MotionTake:
    """The driving clip, its window, the length and the controls of one motion-driven take."""

    driver_path: str
    driver_sha256: str
    #: The Motion Library identity (``{"asset_id", "sha256"[, "derived_from"]}``), or ``None`` for a plain file.
    asset: Mapping[str, Any] | None = field(default=None, hash=False)
    #: Seconds into the driving clip.
    start: float = 0.0
    frame_count: int = DEFAULT_MOTION_FRAMES
    operator_controls: Mapping[str, Any] = field(
        default_factory=lambda: dict(DEFAULT_MOTION_CONTROLS), hash=False
    )
    workflow_id: str = WAN_ANIMATE2_CONTINUE_ID
    workflow_version: str = WAN_ANIMATE2_CONTINUE_VERSION

    @classmethod
    def for_clip(cls, path: str | Path, **choices: Any) -> MotionTake:
        """The tested settings for the driving clip at ``path``, whose SHA-256 is read now."""

        clip = Path(path).expanduser()
        try:
            digest = sha256_file(clip)
        except OSError as exc:
            raise MotionTakeError(f"The driving clip is missing: {clip}") from exc
        return cls(driver_path=str(clip), driver_sha256=digest, **choices)

    @property
    def end(self) -> float:
        """Seconds into the driving clip where its window ends."""

        return round(self.start + self.frame_count / MOTION_FPS, 6)

    def to_dict(self) -> dict[str, Any]:
        return {
            "workflow_id": self.workflow_id,
            "workflow_version": self.workflow_version,
            "frame_count": self.frame_count,
            "driver": {
                "path": self.driver_path,
                "sha256": self.driver_sha256,
                "asset": _plain(self.asset),
                "start": self.start,
                "end": self.end,
            },
            "operator_controls": _plain(self.operator_controls),
        }

    @classmethod
    def from_dict(cls, data: Any) -> MotionTake:
        """The strict reader of the recorded block: unknown or missing fields are refused, never ignored."""

        if not isinstance(data, Mapping) or set(data) != _KEYS:
            raise MotionTakeError("Malformed motion-driven take: missing or unknown fields.")
        driver = data["driver"]
        if not isinstance(driver, Mapping) or set(driver) != _DRIVER_KEYS:
            raise MotionTakeError("Malformed driving clip: missing or unknown fields.")
        digest = _text(driver["sha256"], "its driving clip's SHA-256")
        if not _SHA.fullmatch(digest):
            raise MotionTakeError("A driving clip is recorded with its SHA-256.")
        asset = driver["asset"]
        if asset is not None and (
            not isinstance(asset, Mapping)
            or not str(asset.get("asset_id") or "")
            or asset.get("sha256") != digest
        ):
            raise MotionTakeError("The Motion Library identity is not the driving clip's.")
        frames, start = data["frame_count"], driver["start"]
        if type(frames) is not int or frames < 1:
            raise MotionTakeError("A motion-driven take's length is a whole number of frames.")
        if (
            isinstance(start, bool)
            or not isinstance(start, (int, float))
            or not math.isfinite(start)
            or start < 0
        ):
            raise MotionTakeError("A driving clip starts at 0 seconds or later.")
        controls = data["operator_controls"]
        if not isinstance(controls, Mapping):
            raise MotionTakeError("A motion-driven take's controls are a set of named values.")
        take = cls(
            driver_path=_text(driver["path"], "its driving clip"),
            driver_sha256=digest,
            asset=None if asset is None else _plain(asset),
            start=start,
            frame_count=frames,
            operator_controls=_plain(controls),
            workflow_id=_text(data["workflow_id"], "its workflow"),
            workflow_version=_text(data["workflow_version"], "its workflow version"),
        )
        if driver["end"] != take.end:
            raise MotionTakeError("The driving clip's window does not match the take's length.")
        return take


# ------------------------------------------------------------------------------------------ engine


def new_take_workflow(registry: Any) -> tuple[str, str]:
    """The workflow a new motion-driven take runs, on the phone and the PC alike.

    It is the continuation of the version the picker offers for a driven movement, so these rows move with that
    default and never on their own. A take already saved keeps the id and version it records.
    """

    # The controller's registry port lists what may be offered as ``list_specs_for_backend``; the registry
    # itself names that ``list_offerable_specs``.
    offerable = getattr(registry, "list_offerable_specs", None) or registry.list_specs_for_backend
    drive = [spec for spec in offerable("comfy") if spec.workflow_id == WAN_ANIMATE2_DRIVE_ID]
    offered = latest_spec_per_workflow(drive)
    later = None
    if offered:
        later = continuation_workflow(offered[0].workflow_id, offered[0].workflow_version)
    return later or (WAN_ANIMATE2_CONTINUE_ID, WAN_ANIMATE2_CONTINUE_VERSION)


# ------------------------------------------------------------------------------------------ lengths


def frames_on_cut(frames: int, native_fps: int, cut_fps: int) -> int | None:
    """``frames`` at ``native_fps`` on a ``cut_fps`` cut, hand-off frame included; ``None`` when the last one misses it."""

    if native_fps == cut_fps:
        return frames
    slow, fast = sorted((native_fps, cut_fps))
    if slow < 1 or fast > slow * FPS_CONVERSION_FACTOR or (frames - 1) * cut_fps % native_fps:
        return None
    return (frames - 1) * cut_fps // native_fps + 1


def lengths_on_cut(spec: Any, cut_fps: int) -> tuple[int, ...]:
    """The legal lengths of ``spec`` whose last frame falls on a ``cut_fps`` cut: the only ones to offer."""

    policy = frame_count_policy(spec)
    if policy is None:
        return ()
    return tuple(
        count
        for count in legal_frame_counts(spec)
        if frames_on_cut(count, policy["fps"], cut_fps) is not None
    )


def default_length_on_cut(spec: Any, cut_fps: int) -> int | None:
    """The workflow's default length, or the next longer (else the longest) one that fits a ``cut_fps`` cut."""

    policy, lengths = frame_count_policy(spec), lengths_on_cut(spec, cut_fps)
    if policy is None or not lengths:
        return None
    return next((count for count in lengths if count >= policy["default"]), lengths[-1])


def length_refusal(spec: Any, frames: int, cut_fps: int) -> str:
    """Why a take of ``frames`` cannot join a ``cut_fps`` cut, naming the nearest lengths that can; ``""`` when it can."""

    policy = frame_count_policy(spec)
    native = 0 if policy is None else policy["fps"]
    lengths = lengths_on_cut(spec, cut_fps)
    if not lengths:
        return f"A {native} fps take cannot be brought to a {cut_fps} fps cut."
    if frames in lengths:
        return ""
    below = [count for count in lengths if count < frames][-1:]
    above = [count for count in lengths if count > frames][:1]
    near = [str(count) for count in (*below, *above)]
    words = (
        f"The nearest lengths that do are {near[0]} and {near[1]}."
        if len(near) == 2
        else f"The nearest length that does is {near[0]}."
    )
    return f"{frames} frames at {native} fps do not land on a {cut_fps} fps cut. {words}"


# ------------------------------------------------------------------------------------------ the driving clip


def check_driving_clip(motion: MotionTake, number: int) -> None:
    """Refuse shot ``number`` (from 1) when its driving clip was never chosen, is gone or is another file now."""

    if not str(motion.driver_path or "").strip():
        raise MotionTakeError(f"Shot {number} follows a driving clip, and none was chosen.")
    path = Path(motion.driver_path).expanduser()
    try:
        digest = sha256_file(path)
    except OSError as exc:
        raise MotionTakeError(f"The driving clip is missing: {path}") from exc
    if digest != motion.driver_sha256:
        raise MotionTakeError(f"The driving clip changed since it was chosen: {path}")


def check_controls(spec: Any, motion: MotionTake, prompt: str) -> None:
    """Refuse controls the engine does not take, or values outside its limits, in the engine's own words."""

    try:
        resolve_operator_controls(
            spec, {"prompt": prompt, OPERATOR_CONTROLS_KEY: dict(motion.operator_controls)}
        )
    except ValueError as exc:
        raise MotionTakeError(str(exc)) from exc


#: ``(spec, form, request, output_root, cancel) -> PreparationOutcome`` (``prepare_for_form``'s shape).
Preparer = Callable[..., Any]


def prepare_driver_window(
    spec: Any,
    motion: MotionTake,
    *,
    picture: str | Path,
    output_root: str | Path,
    prepare: Preparer = prepare_for_form,
) -> dict[str, Any]:
    """Cut the take's window from its driving clip at the engine's rate; the sequence's ``driver`` block.

    ``picture`` is the hand-off frame: the window is scaled to cover the same frame. The window is not lined up with the
    original picture: the tested clips were not, and it would pull the person back to the place they began in."""

    from src.video.follow_clip import (
        source_orientation,  # the tree reads this module; keep it light
    )

    request: dict[str, Any] = {
        "start": motion.start,
        "end": None,
        "unit": "seconds",
        "fps_conversion": FPS_CONVERSION_WORKFLOW_RATE,
    }
    cover = working_cover(
        spec.backend_defaults.get("source_preparation"), source_orientation(Path(picture))
    )
    if cover:
        request["cover"] = list(cover)
    form = {"pose_video_path": motion.driver_path, "frame_count": motion.frame_count}
    outcome = prepare(spec, form, request, output_root)
    record = getattr(outcome, "record", None)
    if not getattr(outcome, "prepared", False) or record is None:
        reason = str(getattr(outcome, "message", "") or "The driving clip could not be prepared.")
        raise MotionTakeError(f"{reason} Nothing was queued.")
    if record["original"]["sha256"] != motion.driver_sha256:
        raise MotionTakeError(f"The driving clip changed since it was chosen: {motion.driver_path}")
    # The preparation holds the last pose of a short clip; a take that stands still at its end was never asked for.
    held = int(record["plan"].get("held_frames") or 0)
    if held:
        raise MotionTakeError(
            f"The driving clip gives {motion.frame_count - held} frames from {motion.start:g} s; "
            f"this length needs {motion.frame_count}."
        )
    return {
        "pose_video_path": motion.driver_path,
        "prepared_motion_source": dict(record),
        "window_start": 0,
        "window_end": motion.frame_count,
        "operator_controls": dict(motion.operator_controls),
    }


__all__ = [
    "DEFAULT_MOTION_CONTROLS",
    "DEFAULT_MOTION_FRAMES",
    "MOTION_FPS",
    "PROMPT_ENGINE_FOR_DRIVEN_ROOT",
    "MotionTake",
    "MotionTakeError",
    "check_controls",
    "check_driving_clip",
    "default_length_on_cut",
    "frames_on_cut",
    "length_refusal",
    "lengths_on_cut",
    "prepare_driver_window",
]
