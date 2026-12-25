"""Assemble a sequence's frames into one movie with the ASM-332 engine, inside the sequence job (PR-VID-SEQ-330-CORE).

No second job and no second encoder: the frames of every segment, in segment order with each later segment's overlap
frames dropped, are frozen as an ASM-332 *frame sequence* (``MODE_SEQUENCE``: every image is exactly one frame) and
``run_movie_assembly`` encodes them with the shared BT.709 chain and ``VideoEncodeSettings``. The engine re-hashes every
frame before it encodes, honours the job's cancel token and removes any partial output on failure or cancel.

VUX-9c adds two steps before the frames are handed over, both only for a plan that asks for them:

* the frame-rate join (:func:`convert_segment_frame_rate`): a segment made at a lower rate (A14B at 16 fps) is raised to
  the plan's rate (24 fps) with RIFE x4, then the frame nearest in time to each output frame (a storyboard take also
  lowers a 24 fps shot to its cut's 16, the same way).  An output frame that
  falls exactly on a native frame is a byte copy of it, so both ends (the carried frame and the hand-off frame) are
  kept exactly.  Without RIFE, or when RIFE fails, the nearest native frame is used and a judder warning is recorded;
* the seam blend (:func:`blend_seam`): a segment's first N kept frames dissolve from the hand-off frame before them.
  No frame is added or removed.
"""

from __future__ import annotations

import math
import shutil
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from fractions import Fraction
from pathlib import Path
from typing import Any, Final

from PIL import Image

from src.controller.runtime_state import CancellationError, CancelToken
from src.video.cut_sound import SoundSpan, add_cut_sound
from src.video.movie_assembly_compiler import (
    RESOLUTION_MATCH_FIRST,
    AssemblyIntentClip,
    MovieAssemblyAdmissionError,
    MovieAssemblyIntent,
    freeze_movie_assembly,
)
from src.video.movie_assembly_engine import MovieAssemblyOutcome, run_movie_assembly
from src.video.movie_assembly_models import MODE_SEQUENCE, MovieAssemblySpec
from src.video.rife_runtime import find_rife_executable
from src.video.sequence_ledger import sha256_of
from src.video.sequence_plan import (
    FPS_CONVERSION_FACTOR,
    FPS_CONVERSION_RIFE_X4_NEAREST,
    SequenceAssembly,
    SequencePlan,
)
from src.video.svd_errors import SVDExportError, SVDPostprocessError
from src.video.video_interpolation import (
    InterpolatedFrames,
    VideoInterpolationRequest,
    interpolate_frames_to_dir,
)

#: The join used when RIFE is missing or fails: the nearest native frame (it judders).
JOIN_NEAREST_FALLBACK: Final = "nearest"
#: A frame of the joined segment: ``("native", i)`` is native frame ``i``; ``("rife", j)`` is RIFE output ``j``.
SOURCE_NATIVE: Final = "native"
SOURCE_RIFE: Final = "rife"


class SequenceAssemblyError(RuntimeError):
    """The sequence's frames could not be assembled into a movie."""


def _nearest(value: Fraction) -> int:
    """``value`` rounded to the nearest whole number, a half rounded up (exact, no float)."""

    return math.floor(value + Fraction(1, 2))


def frame_rate_join_sources(
    native_frames: int, native_fps: int, output_fps: int, *, rife_factor: int | None
) -> list[tuple[str, int]]:
    """Where each output frame of a segment brought from ``native_fps`` to ``output_fps`` comes from (pure).

    Output frame ``k`` plays at ``k / output_fps`` s, native frame ``i`` at ``i / native_fps`` s and RIFE output ``j`` at
    ``j / (rife_factor * native_fps)`` s.  Each output frame takes the source nearest in time; one that falls exactly on
    a native frame takes that frame itself.  Without RIFE (``rife_factor`` ``None``) every frame is a native frame.
    Raises ``SequenceAssemblyError`` unless the last native frame falls exactly on an output frame."""

    if native_frames < 1 or native_fps < 1 or output_fps < 1 or native_fps == output_fps:
        raise SequenceAssemblyError(
            f"a {native_frames}-frame segment at {native_fps} fps cannot be brought to {output_fps} fps"
        )
    span = Fraction((native_frames - 1) * output_fps, native_fps)
    if span.denominator != 1:
        raise SequenceAssemblyError(
            f"the last of {native_frames} frames at {native_fps} fps does not fall on a {output_fps} fps frame"
        )
    sources: list[tuple[str, int]] = []
    for k in range(int(span) + 1):
        position = Fraction(k * native_fps, output_fps)  # in native frames
        if position.denominator == 1:
            sources.append((SOURCE_NATIVE, int(position)))
        elif rife_factor is None:
            sources.append((SOURCE_NATIVE, _nearest(position)))
        else:
            index = _nearest(position * rife_factor)
            sources.append(
                (SOURCE_NATIVE, index // rife_factor)
                if index % rife_factor == 0
                else (SOURCE_RIFE, index)
            )
    return sources


@dataclass(frozen=True, slots=True)
class FrameRateJoin:
    """One segment's frames at the plan's rate, and how they were made (recorded in the ledger's assembly)."""

    frames: tuple[Path, ...]
    #: ``rife_x4_nearest``, or ``nearest`` when RIFE was missing or failed.
    method: str
    native_fps: int
    output_fps: int
    native_frames: int
    rife_frames_used: int = 0
    rife_model: str | None = None
    warning: str | None = None
    sources: tuple[tuple[str, int], ...] = field(default=(), repr=False)

    def to_record(self) -> dict[str, Any]:
        return {
            "declared": FPS_CONVERSION_RIFE_X4_NEAREST,
            "method": self.method,
            "native_fps": self.native_fps,
            "output_fps": self.output_fps,
            "native_frames": self.native_frames,
            "converted_frames": len(self.frames),
            "rife_frames_used": self.rife_frames_used,
            "rife_model": self.rife_model,
            "warning": self.warning,
        }


#: ``interpolate_frames_to_dir``'s shape: RIFE over the native frames, ``multiplier`` outputs per frame.
FrameInterpolator = Callable[..., InterpolatedFrames]


def convert_segment_frame_rate(
    frames: Sequence[Path],
    *,
    native_fps: int,
    output_fps: int,
    out_dir: Path,
    request: VideoInterpolationRequest | None = None,
    cancel_token: CancelToken | None = None,
    interpolate_frames: FrameInterpolator | None = None,
    find_rife: Callable[[str | None], Any] | None = None,
) -> FrameRateJoin:
    """Bring ``frames`` (one segment, native rate) to ``output_fps`` as PNGs in ``out_dir`` (VUX-9c, STORY-MIX).

    RIFE x4 makes the in-between frames when a RIFE runtime resolves (``request`` names its executable and models);
    otherwise, or when it fails, the nearest native frames are used and the join records a judder warning.  A cancel
    is never swallowed.  Every frame that falls on a native frame is a byte copy of it.  ``interpolate_frames`` and
    ``find_rife`` default to ``interpolate_frames_to_dir`` and ``find_rife_executable`` (looked up when called)."""

    interpolate = interpolate_frames or interpolate_frames_to_dir
    locate = find_rife or find_rife_executable
    paths = [Path(path) for path in frames]
    base = request or VideoInterpolationRequest()
    rife_request = replace(base, multiplier=FPS_CONVERSION_FACTOR)
    method, warning, rife = FPS_CONVERSION_RIFE_X4_NEAREST, None, None
    moved = "raised" if native_fps < output_fps else "lowered"
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    scratch = out_dir.with_name(f"{out_dir.name}_rife")
    try:
        if locate(rife_request.executable_path) is None:
            method = JOIN_NEAREST_FALLBACK
            warning = (
                f"RIFE was not found, so this segment was {moved} from {native_fps} to {output_fps} fps with the "
                "nearest frames, which judders."
            )
        else:
            try:
                rife = interpolate(
                    frame_paths=paths,
                    out_dir=scratch / "frames",
                    work_dir=scratch / "work",
                    source_fps=native_fps,
                    request=rife_request,
                    cancel_token=cancel_token,
                )
                if len(rife.paths) != len(paths) * FPS_CONVERSION_FACTOR:
                    raise SVDPostprocessError(
                        f"RIFE made {len(rife.paths)} frames from {len(paths)}, not "
                        f"{len(paths) * FPS_CONVERSION_FACTOR}"
                    )
            except CancellationError:
                raise
            except (SVDPostprocessError, SVDExportError, OSError) as exc:
                rife = None
                method = JOIN_NEAREST_FALLBACK
                detail = f"{type(exc).__name__}: {exc}"[:300]
                warning = (
                    f"RIFE failed ({detail}), so this segment was {moved} from {native_fps} to {output_fps} fps "
                    "with the nearest frames, which judders."
                )
        sources = frame_rate_join_sources(
            len(paths),
            native_fps,
            output_fps,
            rife_factor=None if rife is None else FPS_CONVERSION_FACTOR,
        )
        written: list[Path] = []
        for k, (kind, index) in enumerate(sources):
            if cancel_token is not None and cancel_token.is_cancelled():
                raise CancellationError("the video sequence was cancelled")
            if kind == SOURCE_NATIVE:
                origin = paths[index]
            else:
                assert rife is not None
                origin = rife.paths[index]
            target = out_dir / f"frame_{k:06d}.png"
            shutil.copyfile(origin, target)
            written.append(target)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    return FrameRateJoin(
        frames=tuple(written),
        method=method,
        native_fps=native_fps,
        output_fps=output_fps,
        native_frames=len(paths),
        rife_frames_used=sum(1 for kind, _ in sources if kind == SOURCE_RIFE),
        rife_model=None if rife is None else rife.model,
        warning=warning,
        sources=tuple(sources),
    )


def blend_seam(
    handoff: Path, head: Sequence[Path], blend_frames: int, *, out_dir: Path
) -> list[Path]:
    """``head`` with its first ``blend_frames`` frames dissolved from ``handoff`` (VUX-9c); the count is unchanged.

    Frame ``i`` (0-based) of the blend is ``handoff`` and ``head[i]`` mixed with ``(i + 1) / (blend_frames + 1)`` of
    ``head[i]``, so the cut eases from the hand-off frame into the new segment's motion.  The blended frames are new
    PNGs in ``out_dir``; every other frame is ``head``'s own."""

    frames = [Path(path) for path in head]
    if blend_frames <= 0:
        return frames
    if blend_frames >= len(frames):
        raise SequenceAssemblyError(
            f"a {blend_frames}-frame seam blend needs more than {len(frames)} frames after the seam"
        )
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    with Image.open(handoff) as opened:
        start = opened.convert("RGB")
    try:
        for i in range(blend_frames):
            with Image.open(frames[i]) as opened:
                frame = opened.convert("RGB")
            try:
                if frame.size != start.size:
                    raise SequenceAssemblyError(
                        f"the seam blend needs one frame size: {frames[i].name} is "
                        f"{frame.size[0]}x{frame.size[1]}, the hand-off frame {start.size[0]}x{start.size[1]}"
                    )
                blended = Image.blend(start, frame, (i + 1) / (blend_frames + 1))
                target = out_dir / f"blend_{i:06d}.png"
                blended.save(target)
                blended.close()
                frames[i] = target
            finally:
                frame.close()
    finally:
        start.close()
    return frames


def freeze_sequence_assembly(frames: Sequence[Path], plan: SequencePlan) -> MovieAssemblySpec:
    """The frozen ASM-332 spec for ``frames`` (already ordered and trimmed) at the plan's frame rate."""

    if not frames:
        raise SequenceAssemblyError("there are no frames to assemble")
    try:
        spec = freeze_movie_assembly(
            MovieAssemblyIntent(
                clips=tuple(AssemblyIntentClip(str(frame)) for frame in frames),
                mode=MODE_SEQUENCE,
                fps=plan.fps,
                resolution=RESOLUTION_MATCH_FIRST,
                transition_seconds=0.0,
                codec=plan.assembly.codec,
                quality=plan.assembly.quality,
                clip_name=plan.assembly.clip_name,
            )
        )
    except MovieAssemblyAdmissionError as exc:
        raise SequenceAssemblyError(str(exc)) from exc
    sizes = {(clip.width, clip.height) for clip in spec.clips}
    if len(sizes) != 1:
        found = ", ".join(f"{width}x{height}" for width, height in sorted(sizes))
        raise SequenceAssemblyError(
            f"the segments' frames are not all one size ({found}); the movie is not assembled from mixed sizes"
        )
    if spec.fps != plan.fps or spec.transition_seconds != 0.0:
        raise SequenceAssemblyError(
            "the frozen assembly does not match the plan's frame rate or cuts"
        )
    return spec


def _sound_finish(
    sound: Sequence[SoundSpan], fps: int, cancel_token: CancelToken | None
) -> dict[str, Any]:
    """The engine's ``finish`` step that adds ``sound``; nothing for a silent sequence."""

    if not sound:
        return {}

    def finish(movie: Path) -> dict[str, Any]:
        record = add_cut_sound(
            movie, sound, fps=fps, hash_file=sha256_of, cancel_token=cancel_token
        )
        return {"sound": record}

    return {"finish": finish}


def assemble_sequence_frames(
    frames: Sequence[Path],
    plan: SequencePlan,
    *,
    run_dir: Path,
    job_id: str,
    cancel_token: CancelToken | None = None,
    file_stem: str = "",
    manifest_extra: Mapping[str, Any] | None = None,
    sound: Sequence[SoundSpan] = (),
) -> MovieAssemblyOutcome:
    """Encode ``frames`` as one movie under ``run_dir`` (raises ``CancellationError`` on cancel). ``file_stem``
    (NAME-INFO) names the movie when the plan keeps the default name; ``manifest_extra`` adds records to its
    manifest (the sequence's licence attestation). ``sound`` is where the clips' own sound goes (SOUND-REST)."""

    spec = freeze_sequence_assembly(frames, plan)
    if file_stem and plan.assembly.clip_name == SequenceAssembly().clip_name:
        spec = replace(spec, clip_name=file_stem)
    outcome = run_movie_assembly(
        spec,
        run_dir=run_dir,
        cancel_token=cancel_token,
        job_id=job_id,
        manifest_extra=manifest_extra,
        verify_inputs=False,  # VIDEO-GAPS: frozen (hashed) just above, in this call
        **_sound_finish(sound, plan.fps, cancel_token),
    )
    if outcome.timeline.total_frames != len(frames) or outcome.timeline.fps != plan.fps:
        Path(outcome.output_path).unlink(missing_ok=True)
        raise SequenceAssemblyError(
            f"the assembled timeline ({outcome.timeline.total_frames} frames at {outcome.timeline.fps} fps) does "
            f"not match the {len(frames)} frames at {plan.fps} fps that were handed to the engine"
        )
    if not Path(outcome.output_path).is_file() or Path(outcome.output_path).stat().st_size == 0:
        raise SequenceAssemblyError("the assembly reported success but wrote no movie")
    return outcome


__all__ = [
    "JOIN_NEAREST_FALLBACK",
    "SOURCE_NATIVE",
    "SOURCE_RIFE",
    "FrameInterpolator",
    "FrameRateJoin",
    "SequenceAssemblyError",
    "assemble_sequence_frames",
    "blend_seam",
    "convert_segment_frame_rate",
    "frame_rate_join_sources",
    "freeze_sequence_assembly",
]
