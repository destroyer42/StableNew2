"""Neutral, spec-declared generation-length contract (PR-VID-190).

A workflow opts into an operator-selectable frame count by declaring both a ``frame_count`` input
binding and ``backend_defaults["frame_count_policy"]``::

    {"default": 49, "minimum": 17, "maximum": 81, "step": 4, "offset": 1, "fps": 24}

A length ``n`` is legal when ``minimum <= n <= maximum`` and ``(n - offset) % step == 0`` (for Wan's
VAE that is the ``4n+1`` rule).  Illegal values are rejected, never rounded.  Nothing here branches
on a workflow or model name, and FPS is reported, not chosen.

A policy may also declare ``advisory_above`` (VID-A14B-SPEED-374): legal lengths above it stay selectable, but
the form shows :func:`frame_count_advisory` for them (longer run, more memory, motion may loop back).
``run_up_to`` (LIMITS-VIDEO) is the longest length anyone has run: a longer legal one is warned about and run.
``preset_maximum`` is the longest length a motion preset picks, when that is below ``maximum``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

FRAME_COUNT_INPUT = "frame_count"


def frame_count_policy(spec: Any) -> dict[str, int] | None:
    """The declared policy, or None when the workflow does not accept a frame count."""

    if FRAME_COUNT_INPUT not in tuple(getattr(spec, "declared_input_names", ()) or ()):
        return None
    raw = (getattr(spec, "backend_defaults", None) or {}).get("frame_count_policy")
    if not isinstance(raw, Mapping):
        return None
    try:
        policy = {
            key: int(raw[key]) for key in ("default", "minimum", "maximum", "step", "offset", "fps")
        }
    except (KeyError, TypeError, ValueError):
        return None
    if policy["step"] < 1 or policy["fps"] < 1 or policy["minimum"] > policy["maximum"]:
        return None
    for key in ("advisory_above", "run_up_to", "preset_maximum"):
        above = raw.get(key)
        if isinstance(above, int) and not isinstance(above, bool):
            if policy["minimum"] <= above < policy["maximum"]:
                policy[key] = above
    return policy


def legal_frame_counts(spec: Any) -> list[int]:
    policy = frame_count_policy(spec)
    if policy is None:
        return []
    return [
        count
        for count in range(policy["minimum"], policy["maximum"] + 1)
        if (count - policy["offset"]) % policy["step"] == 0
    ]


def approximate_seconds(frame_count: int, fps: int) -> float:
    return round(frame_count / fps, 1) if fps else 0.0


def frame_count_projection(spec: Any) -> dict[str, Any] | None:
    """What an operator form needs: the default, the legal choices and their durations."""

    policy = frame_count_policy(spec)
    if policy is None:
        return None
    projection: dict[str, Any] = {
        "default": policy["default"],
        "fps": policy["fps"],
        "choices": [
            {"frames": count, "seconds": approximate_seconds(count, policy["fps"])}
            for count in legal_frame_counts(spec)
        ],
    }
    for key in ("advisory_above", "run_up_to", "preset_maximum"):
        if key in policy:
            projection[key] = policy[key]
    return projection


def length_not_run(projection: Any, frame_count: Any) -> int | None:
    """The policy's ``run_up_to`` when ``frame_count`` is longer than it, else None."""

    if not isinstance(projection, Mapping):
        return None
    run_up_to = projection.get("run_up_to")
    try:
        frames = int(frame_count)
    except (TypeError, ValueError):
        return None
    if not isinstance(run_up_to, int) or isinstance(run_up_to, bool) or frames <= run_up_to:
        return None
    return run_up_to


def frame_count_advisory(projection: Any, frame_count: Any) -> str:
    """Inline advisory for a legal length above ``advisory_above`` or ``run_up_to`` (else an empty string)."""

    if not isinstance(projection, Mapping):
        return ""
    run_up_to = length_not_run(projection, frame_count)
    if run_up_to is not None:
        return (
            f"No clip longer than {run_up_to} frames has been run here. It runs anyway; expect a much longer run "
            "and more memory, and the motion may drift or loop back toward the starting pose."
        )
    above = projection.get("advisory_above")
    try:
        frames = int(frame_count)
    except (TypeError, ValueError):
        return ""
    if not isinstance(above, int) or isinstance(above, bool) or frames <= above:
        return ""
    return (
        f"Longer than {above} frames: expect a longer run and more RAM, and the motion may drift "
        "or loop back toward the starting pose."
    )


def parse_frame_count(spec: Any, value: Any) -> int:
    """Validate an operator frame count against the spec; empty means the declared default."""

    policy = frame_count_policy(spec)
    name = getattr(spec, "display_name", None) or getattr(spec, "workflow_id", "workflow")
    if policy is None:
        raise ValueError(f"'{name}' does not accept a frame count.")
    text = str(value if value is not None else "").strip()
    if not text:
        return policy["default"]
    try:
        count = int(text)
    except (TypeError, ValueError) as exc:
        raise ValueError("Frame count must be a whole number of frames.") from exc
    legal = legal_frame_counts(spec)
    if count not in legal:
        examples = ", ".join(str(item) for item in legal[:4])
        raise ValueError(
            f"'{name}' cannot generate {count} frames. Choose a length from "
            f"{policy['minimum']} to {policy['maximum']} that is {policy['offset']} more than a "
            f"multiple of {policy['step']} (for example {examples}, ... {legal[-1]})."
        )
    return count


def interpolation_requested(value: Any) -> bool:
    """Whether a stage-config ``interpolation`` block asks for RIFE smoothing (the runtime is resolved at dispatch)."""

    return isinstance(value, Mapping) and bool(value.get("enabled"))


def interpolation_source_fps(
    spec: Any, stage_config: Mapping[str, Any], *, outcome: str = "Nothing was generated."
) -> int:
    """The encoded frame rate RIFE multiplies, from the output policy for saved frames.

    Shared by Queue admission and dispatch (N1 follow-up): a workflow that declares no frame rate is a fixed spec fact.
    """

    from src.video.frames_out import frames_output_fps

    output_fps = frames_output_fps(spec)
    if output_fps is not None:
        return output_fps

    policy = frame_count_policy(spec)
    raw = stage_config.get("fps") or (policy or {}).get("fps") or 0
    try:
        fps = int(raw)
    except (TypeError, ValueError):
        fps = 0
    if fps < 1:
        raise ValueError(
            f"Workflow '{spec.workflow_id}' declares no frame rate, so RIFE smoothing cannot "
            f"choose an output rate. {outcome} Turn off RIFE smoothing for this job, or choose a "
            "workflow that declares a frame rate."
        )
    return fps


__all__ = [
    "FRAME_COUNT_INPUT",
    "approximate_seconds",
    "frame_count_advisory",
    "frame_count_policy",
    "frame_count_projection",
    "interpolation_requested",
    "interpolation_source_fps",
    "legal_frame_counts",
    "length_not_run",
    "parse_frame_count",
]
