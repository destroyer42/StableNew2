"""The check implementations and the one entry point.

Where each check came from is in ``docs/work_packages/MATRIX-M2_check_library.md``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

from tools.matrix.checks import edits, media, metadata
from tools.matrix.checks.base import CheckResult, Context, fail, ok


def output_exists(output: Any, intent: Mapping[str, Any], ctx: Context) -> CheckResult:
    name = "output_exists"
    problem = media.file_problem(output)
    if problem:
        return fail(name, problem)
    path = Path(str(output))
    if media.is_image(path):
        problem = media.decode_image(path)
        return fail(name, problem) if problem else ok(name, "picture exists and decodes")
    if path.suffix.lower() == ".gif":
        try:
            media.count_frames(path)
        except RuntimeError as exc:
            return fail(name, str(exc))
        return ok(name, "clip exists and decodes")
    try:
        frames = media.count_frames(path)
    except RuntimeError as exc:
        return fail(name, str(exc))
    return (
        ok(name, f"clip exists and decodes ({frames} frames)")
        if frames > 0
        else fail(name, "clip has no frames")
    )


def metadata_matches_intent(output: Any, intent: Mapping[str, Any], ctx: Context) -> CheckResult:
    name = "metadata_matches_intent"
    if "metadata" not in ctx:
        problem = media.file_problem(output)
        if problem:
            return fail(name, problem)
    payload, reason = metadata.load_payload(Path(str(output or "")), ctx)
    if payload is None:
        return fail(name, reason)
    problems = metadata.intent_problems(payload, intent)
    return (
        fail(name, "; ".join(problems))
        if problems
        else ok(name, "recorded metadata matches the intent")
    )


def lora_recorded(output: Any, intent: Mapping[str, Any], ctx: Context) -> CheckResult:
    name = "lora_recorded"
    if "metadata" not in ctx:
        problem = media.file_problem(output)
        if problem:
            return fail(name, problem)
    payload, reason = metadata.load_payload(Path(str(output or "")), ctx)
    if payload is None:
        return fail(name, reason)
    found = metadata.lora_names(payload)
    wanted = str(ctx.get("lora_name") or "").strip()
    if not found:
        return fail(name, "no LoRA is recorded in the metadata")
    if wanted and Path(wanted).stem.lower() not in found:
        return fail(
            name, f"LoRA {wanted!r} is not among the recorded ones: {', '.join(sorted(found))}"
        )
    return ok(name, f"LoRA recorded: {', '.join(sorted(found))}")


def frame_count(output: Any, intent: Mapping[str, Any], ctx: Context) -> CheckResult:
    name = "frame_count"
    problem = media.file_problem(output)
    if problem:
        return fail(name, problem)
    try:
        got = media.count_frames(Path(str(output)))
    except RuntimeError as exc:
        return fail(name, str(exc))
    expected = ctx.get("frames", intent.get("frames"))
    if expected is None:
        return (
            ok(name, f"{got} frames (a clip)")
            if got >= 2
            else fail(name, f"only {got} frame(s), not a clip")
        )
    try:
        want = int(expected)
    except (TypeError, ValueError):
        return fail(name, f"expected frame count is not a number: {expected!r}")
    return (
        ok(name, f"{got} frames, as expected")
        if got == want
        else fail(name, f"{got} frames, expected {want}")
    )


def audio_stream_present(output: Any, intent: Mapping[str, Any], ctx: Context) -> CheckResult:
    name = "audio_stream_present"
    problem = media.file_problem(output)
    if problem:
        return fail(name, problem)
    try:
        count = media.audio_streams(Path(str(output)))
    except RuntimeError as exc:
        return fail(name, str(exc))
    return (
        ok(name, f"{count} audio stream(s)")
        if count > 0
        else fail(name, "the clip has no audio stream")
    )


Check = Callable[[Any, Mapping[str, Any], Context], CheckResult]

CHECKS: dict[str, Check] = {
    "output_exists": output_exists,
    "metadata_matches_intent": metadata_matches_intent,
    "lora_recorded": lora_recorded,
    "frame_count": frame_count,
    "audio_stream_present": audio_stream_present,
    "outside_mask_unchanged": edits.outside_mask_unchanged,
    "outpaint_size": edits.outpaint_size,
    "controlnet_recorded": edits.controlnet_recorded,
}


def run_check(
    name: str, output: Any, intent: Mapping[str, Any] | None = None, context: Context | None = None
) -> CheckResult:
    """Run one check; never raises. An unknown check name is a ``ran_fail`` (never a silent pass)."""

    impl = CHECKS.get(name)
    if impl is None:
        return fail(name, "no implementation for this check")
    try:
        return impl(output, intent or {}, context or {})
    except Exception as exc:  # a check bug must not read as a pass or crash a sitting
        return fail(name, f"check crashed: {type(exc).__name__}: {exc}")


def run_checks(
    names: Iterable[str],
    output: Any,
    intent: Mapping[str, Any] | None = None,
    context: Context | None = None,
) -> list[CheckResult]:
    return [run_check(n, output, intent, context) for n in names]


def unimplemented(names: Iterable[str]) -> list[str]:
    return sorted({n for n in names if n not in CHECKS})
