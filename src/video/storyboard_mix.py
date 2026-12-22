"""How the prompt-driven and motion-driven rows of one Continue become sequence segments (STORY-MIX; Tk-free).

Kept apart from the submission service, which still owns the tree, the store and the one ``submit_njrs`` call. A Continue
whose rows all run the root's engine at the cut's own rate builds exactly what it always did.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from src.video.ltx25_loras import LTX_LORAS_KEY
from src.video.sequence_admission import declared_target_sizes
from src.video.sequence_plan import FPS_CONVERSION_RIFE_X4_NEAREST
from src.video.storyboard_motion import (
    MotionTakeError,
    check_controls,
    check_driving_clip,
    frames_on_cut,
    length_refusal,
    prepare_driver_window,
)
from src.video.storyboard_requests import ContinueRequest, ContinueRow
from src.video.storyboard_tree import TreeRoot
from src.video.wan_helper_loras import HELPER_LORAS_KEY
from src.video.workflow_frame_count import frame_count_policy, parse_frame_count

AFTER_A_STILL: Final = (
    "A motion-driven take continues a clip, so it cannot be the first one after a still picture."
)
#: The root settings that describe the root's own engine, and so never reach a job whose first shot runs another.
_ENGINE_SETTINGS: Final = ("workflow_id", "workflow_version", "frame_count", "motion_profile")

SpecFor = Callable[[Mapping[str, Any]], Any]


@dataclass(frozen=True, slots=True)
class Shot:
    """One row, the engine it runs on and its length, at that engine's rate and on the Storyboard's cut."""

    row: ContinueRow
    spec: Any
    frames: int
    fps: int
    on_cut: int


def resolve_shots(
    rows: Sequence[ContinueRow], form: Mapping[str, Any], root: TreeRoot, spec_for: SpecFor
) -> tuple[Shot, ...]:
    """Each row's engine and length. Raises :class:`MotionTakeError` for a length that misses the cut's frames."""

    shots: list[Shot] = []
    cut_fps = int(root.fps)
    for row in rows:
        if row.motion is None:
            spec, wanted = spec_for(form), form.get("frame_count")
        else:
            wanted = row.motion.frame_count
            try:
                spec = spec_for(
                    {
                        "workflow_id": row.motion.workflow_id,
                        "workflow_version": row.motion.workflow_version,
                    }
                )
            except KeyError as exc:  # its text would be quoted by str()
                raise MotionTakeError(str(exc.args[0] if exc.args else exc)) from exc
        policy = frame_count_policy(spec)
        frames = parse_frame_count(spec, wanted)
        fps = cut_fps if policy is None else int(policy["fps"])
        on_cut = frames_on_cut(frames, fps, cut_fps)
        if on_cut is None:
            raise MotionTakeError(length_refusal(spec, frames, cut_fps))
        shots.append(Shot(row, spec, frames, fps, on_cut))
    return tuple(shots)


def is_mixed(shots: Sequence[Shot], cut_fps: float) -> bool:
    """Whether any shot follows a driving clip or runs at another rate than the cut."""

    return any(shot.row.motion is not None or shot.fps != int(cut_fps) for shot in shots)


def check_shots(shots: Sequence[Shot], root: TreeRoot, *, after_still: bool, chained: bool) -> None:
    """Refuse what no engine can do, before anything is recorded. ``after_still``: the takes start from a picture."""

    for number, shot in enumerate(shots, start=1):
        motion = shot.row.motion
        if motion is not None and after_still and not (chained and number > 1):
            raise MotionTakeError(AFTER_A_STILL)
        sizes = declared_target_sizes(shot.spec)
        if sizes is not None and (int(root.width), int(root.height)) not in sizes:
            names = " or ".join(f"{width}x{height}" for width, height in sorted(sizes))
            kind = "prompt-driven" if motion is None else "motion-driven"
            raise MotionTakeError(
                f"A {kind} take is made at {names}, and this Storyboard is {root.width}x{root.height}."
            )
        if motion is not None:
            check_driving_clip(motion, number)
            check_controls(shot.spec, motion, shot.row.prompt)


def shot_notes(
    shots: Sequence[Shot], form: Mapping[str, Any], cut_fps: float, *, opted_in: bool
) -> tuple[str, ...]:
    """What to say before queueing; none of it blocks."""

    notes: list[str] = []
    experimental = dict.fromkeys(
        f"{shot.spec.workflow_id} {shot.spec.workflow_version}"
        for shot in shots
        if shot.row.motion is not None and getattr(shot.spec, "is_experimental", False)
    )
    if experimental and not opted_in:
        notes.append(
            f"{', '.join(experimental)} is experimental; queueing a motion-driven take needs your opt-in."
        )
    driven = [str(n) for n, shot in enumerate(shots, start=1) if shot.row.motion is not None]
    left_out = [
        name
        for key, name in ((HELPER_LORAS_KEY, "helper LoRAs are"), (LTX_LORAS_KEY, "LTX LoRA is"))
        if form.get(key)
    ]
    if driven and left_out:
        names = (
            f"Shot {driven[0]} follows" if len(driven) == 1 else f"Shots {_listed(driven)} follow"
        )
        notes.extend(
            f"{names} a driving clip, so the {name} left out there." for name in left_out
        )
    for number, shot in enumerate(shots, start=1):
        if shot.fps != int(cut_fps):
            notes.append(
                f"Shot {number} is made as {shot.frames} frames at {shot.fps} fps and joins the {int(cut_fps)} fps "
                f"clip as {shot.on_cut}."
            )
    return tuple(notes)


def checked_shots(
    request: ContinueRequest,
    form: Mapping[str, Any],
    root: TreeRoot,
    spec_for: SpecFor,
    *,
    after_still: bool,
) -> tuple[tuple[Shot, ...], tuple[str, ...]]:
    """The shots of a Continue and the notes for its preview; raises for one that cannot be made."""

    shots = resolve_shots(request.rows, form, root, spec_for)
    if not is_mixed(shots, root.fps):
        return shots, ()
    check_shots(shots, root, after_still=after_still, chained=request.mode == "sequential")
    return shots, shot_notes(shots, form, root.fps, opted_in=request.experimental_opt_in)


def _listed(items: Sequence[str]) -> str:
    return f"{', '.join(items[:-1])} and {items[-1]}"


def _plain_job(
    shots: Sequence[Shot], seeds: Sequence[str], form: Mapping[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    segments: list[dict[str, Any]] = []
    for shot, seed in zip(shots, seeds, strict=True):
        row = shot.row
        segment: dict[str, Any] = {"frame_count": shot.frames, "prompt": row.prompt, "seed": seed}
        if row.negative_prompt.strip():
            segment["negative_prompt"] = row.negative_prompt
        segments.append(segment)
    job_form = {**form, "prompt": shots[0].row.prompt, "seed": seeds[0]}
    return job_form, {"segments": segments}


def take_job(
    shots: Sequence[Shot],
    seeds: Sequence[str],
    form: Mapping[str, Any],
    cut_fps: float,
    *,
    negative_for: Callable[[Any, Mapping[str, Any]], str],
    picture: str,
    output_root: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """``(form, sequence intent)`` for one job whose first shot starts from ``picture``.

    Rows that all run the root's engine at the cut's rate state only what they always did. Otherwise every segment states
    its engine, length and negative prompt: a blank negative is the Storyboard's, else that engine's default, never
    another shot's. The form names the first shot's engine, because the job's own stage carries it."""

    if not is_mixed(shots, cut_fps):
        return _plain_job(shots, seeds, form)
    segments: list[dict[str, Any]] = []
    for shot, seed in zip(shots, seeds, strict=True):
        own = shot.row.negative_prompt
        segment: dict[str, Any] = {
            "workflow_id": shot.spec.workflow_id,
            "workflow_version": shot.spec.workflow_version,
            "frame_count": shot.frames,
            "prompt": shot.row.prompt,
            "negative_prompt": own if own.strip() else negative_for(shot.spec, form),
            "seed": seed,
        }
        if shot.row.motion is not None:
            segment["driver"] = prepare_driver_window(
                shot.spec, shot.row.motion, picture=picture, output_root=output_root
            )
            # It starts from one frame, so without this a moving camera would stop dead at the join.
            segment["camera_join"] = True
        segments.append(segment)
    first = shots[0]
    job_form = dict(form)
    if first.row.motion is not None:
        for key in _ENGINE_SETTINGS:
            job_form.pop(key, None)
        job_form.update(
            {
                "workflow_id": first.spec.workflow_id,
                "workflow_version": first.spec.workflow_version,
                "frame_count": first.frames,
            }
        )
    job_form.update({"prompt": first.row.prompt, "seed": seeds[0]})
    intent: dict[str, Any] = {"segments": segments}
    if any(shot.fps != int(cut_fps) for shot in shots):
        intent["assembly"] = {"fps_conversion": FPS_CONVERSION_RIFE_X4_NEAREST}
    intent["fps"] = int(cut_fps)
    return job_form, intent


__all__ = [
    "AFTER_A_STILL",
    "Shot",
    "checked_shots",
    "resolve_shots",
    "take_job",
]
