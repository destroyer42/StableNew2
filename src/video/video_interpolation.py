"""Backend-neutral RIFE smoothing of a finished video file (PR-VID-SMOOTH-302).

Native SVD smooths its frames in process (``SVDPostprocessRunner``). A Comfy clip arrives as an encoded file, so
this module decodes it with FFmpeg, runs the *same* RIFE stage with the *same* model choice and factor rule, and
re-encodes with StableNew's one encoder (``export_video_mp4``), so the result gets the same quality settings,
colour tags and cancellation as every other clip. The original file is never touched.

The request is a small plain block (``{"enabled", "multiplier", "executable_path", "model_dir"}``) so any backend
can carry it in its stage config; ``normalize_interpolation_request`` validates it before anything dispatches.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from PIL import Image

from src.controller.runtime_state import CancellationError, CancelToken
from src.pipeline.video import (
    VideoEncodeCancelled,
    VideoEncodeSettings,
    resolve_ffmpeg_executable,
    run_ffmpeg,
)
from src.video.comfy_finishing_passes import FILM_METHOD
from src.video.rife_runtime import (
    default_rife_multiplier,
    get_rife_multiplier_validation_error,
)
from src.video.setting_block import SettingBlock
from src.video.svd_config import SVDConfig
from src.video.svd_errors import SVDExportError, SVDPostprocessError
from src.video.svd_postprocess import SVDPostprocessRunner, validate_svd_postprocess_config
from src.video.video_export import export_image_sequence_video, export_video_mp4

RIFE_METHOD = "rife"
#: The names an ``interpolation`` block is read by (:class:`SettingBlock`).
INTERPOLATION_SETTINGS = ("enabled", "multiplier", "method", "executable_path", "model_dir")
DECODE_TIMEOUT_SECONDS = 600.0
# Bound the decoded clip held in memory: the smoothed clip is up to 4x this many frames.
MAX_SOURCE_FRAMES = 400
# VID-FRAME: a stitched cut can be far longer, so it is interpolated this many frames at a time.
CUT_CHUNK_FRAMES = 200
#: CONT-SMOOTH: the frozen ``cut_interpolation["scope"]`` of a Continue take; RIFE smooths only the newly made segments
#: and the lead-in goes into the movie as it was. Absent (every job queued before) smooths the whole assembled cut.
SMOOTH_SCOPE_NEW_SEGMENTS = "new_segments"
#: The temporary folder a smoothing pass makes beside its clip (``<stem>_smooth_work``); removed when it ends.
WORK_DIR_SUFFIX = "_smooth_work"


@dataclass(frozen=True)
class VideoInterpolationRequest:
    """What the operator asked for, already validated."""

    multiplier: int | None = None
    executable_path: str | None = None
    model_dir: str | None = None
    #: "rife" (the default) or "film" (opt-in, a ComfyUI pass; VIDEO-13A).
    method: str = RIFE_METHOD


@dataclass(frozen=True)
class VideoInterpolationResult:
    """What ran, for the manifest."""

    source_video_path: str
    video_path: str
    input_frame_count: int
    output_frame_count: int
    input_fps: int
    output_fps: int
    multiplier: int
    model: str | None = None
    commands: list[list[str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def normalize_interpolation_request(value: Any) -> VideoInterpolationRequest | None:
    """Validate a stage-config ``interpolation`` block; ``None`` when absent or not enabled.

    Raises ``ValueError`` (a readable message, before any dispatch) for an unsupported factor.  Whether a RIFE
    runtime resolves is not checked here (owner: warn and run): without one the clip is kept unsmoothed.
    """

    if not isinstance(value, Mapping):
        return None
    value = SettingBlock(value, INTERPOLATION_SETTINGS)
    if not bool(value.get("enabled")):
        return None
    raw_multiplier = value.get("multiplier")
    multiplier: int | None = None
    if raw_multiplier not in (None, ""):
        try:
            multiplier = int(raw_multiplier)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"RIFE interpolation multiplier {raw_multiplier!r} is not a number"
            ) from exc
        error = get_rife_multiplier_validation_error(multiplier)
        if error:
            raise ValueError(error)
    method = str(value.get("method") or RIFE_METHOD).strip().lower()
    if method not in (RIFE_METHOD, FILM_METHOD):
        raise ValueError(
            f"Unknown interpolation method {method!r} (expected {RIFE_METHOD} or {FILM_METHOD})"
        )
    executable_path = str(value.get("executable_path") or "").strip() or None
    model_dir = str(value.get("model_dir") or "").strip() or None
    return VideoInterpolationRequest(
        multiplier=multiplier, executable_path=executable_path, model_dir=model_dir, method=method
    )


def _decode_frames(
    *, video_path: Path, work_dir: Path, cancel_token: CancelToken | None
) -> list[Image.Image]:
    ffmpeg = resolve_ffmpeg_executable()
    if ffmpeg is None:
        raise SVDExportError("FFmpeg is not available to decode the clip for interpolation")
    frame_dir = work_dir / "decoded_frames"
    if frame_dir.exists():
        shutil.rmtree(frame_dir, ignore_errors=True)
    frame_dir.mkdir(parents=True, exist_ok=True)
    command = [
        str(ffmpeg),
        "-v",
        "error",
        "-i",
        str(video_path),
        "-fps_mode",
        "passthrough",
        "-y",
        str(frame_dir / "frame_%06d.png"),
    ]
    try:
        completed = run_ffmpeg(
            command,
            timeout_seconds=DECODE_TIMEOUT_SECONDS,
            cancel=None if cancel_token is None else cancel_token.is_cancelled,
        )
    except VideoEncodeCancelled as exc:
        raise CancellationError("video interpolation cancelled") from exc
    if completed.returncode != 0:
        raise SVDExportError(f"FFmpeg could not decode the clip: {completed.stderr.strip()}")
    paths = sorted(frame_dir.glob("frame_*.png"))
    if not paths:
        raise SVDExportError("FFmpeg decoded no frames from the clip")
    if len(paths) > MAX_SOURCE_FRAMES:
        raise SVDExportError(
            f"The clip has {len(paths)} frames; interpolation handles at most {MAX_SOURCE_FRAMES}."
        )
    frames: list[Image.Image] = []
    for path in paths:
        with Image.open(path) as image:
            frames.append(image.convert("RGB"))
    return frames


def interpolate_video_file(
    *,
    video_path: str | Path,
    output_dir: str | Path,
    source_fps: int,
    request: VideoInterpolationRequest,
    cancel_token: CancelToken | None = None,
    status_callback: Callable[[dict[str, Any]], None] | None = None,
) -> VideoInterpolationResult:
    """Smooth ``video_path`` into a new ``<stem>_smooth.mp4`` beside the other outputs."""

    source = Path(video_path)
    root = Path(output_dir)
    work_dir = root / f"{source.stem}{WORK_DIR_SUFFIX}"

    def _load() -> list[Image.Image]:
        return _decode_frames(video_path=source, work_dir=work_dir, cancel_token=cancel_token)

    return _smooth(
        load_frames=_load,
        source_label=str(source),
        output_path=root / f"{source.stem}_smooth.mp4",
        work_dir=work_dir,
        source_fps=source_fps,
        request=request,
        cancel_token=cancel_token,
        status_callback=status_callback,
    )


def interpolate_frame_files(
    *,
    frame_paths: Sequence[str | Path],
    output_dir: str | Path,
    stem: str,
    source_fps: int,
    request: VideoInterpolationRequest,
    cancel_token: CancelToken | None = None,
    status_callback: Callable[[dict[str, Any]], None] | None = None,
) -> VideoInterpolationResult:
    """Smooth lossless frame files straight into ``<stem>_smooth.mp4``.

    A frames-out workflow (PR-VID-WAN-324) never needs the encoded clip decoded again, so RIFE sees the
    original PNGs and the only lossy step is the one final encode.
    """

    root = Path(output_dir)
    paths = [Path(path) for path in frame_paths]
    if not paths:
        raise SVDExportError("No frames were provided for interpolation")
    if len(paths) > MAX_SOURCE_FRAMES:
        raise SVDExportError(
            f"The clip has {len(paths)} frames; interpolation handles at most {MAX_SOURCE_FRAMES}."
        )

    def _load() -> list[Image.Image]:
        frames: list[Image.Image] = []
        for path in paths:
            with Image.open(path) as image:
                frames.append(image.convert("RGB"))
        return frames

    return _smooth(
        load_frames=_load,
        source_label=str(paths[0].parent),
        output_path=root / f"{stem}_smooth.mp4",
        work_dir=root / f"{stem}{WORK_DIR_SUFFIX}",
        source_fps=source_fps,
        request=request,
        cancel_token=cancel_token,
        status_callback=status_callback,
    )


def interpolate_cut_frames(
    *,
    frame_paths: Sequence[str | Path],
    output_path: str | Path,
    source_fps: int,
    request: VideoInterpolationRequest,
    cancel_token: CancelToken | None = None,
    context_frame_path: str | Path | None = None,
    earlier_output_paths: Sequence[str | Path] = (),
) -> VideoInterpolationResult:
    """Smooth a stitched cut of any length: RIFE in chunks to PNGs on disk, then one encode.

    Each chunk but the last also reads the next chunk's first frame, so the in-between frames at the join are made,
    and drops that frame's own output; every source frame appears exactly ``multiplier`` times, as in one pass.

    CONT-SMOOTH: a Continue take smooths only what it made. ``earlier_output_paths`` are the cut's earlier frames
    *already smoothed* (the parent take's own smoothed frames, ``multiplier`` for each source frame before the
    hand-off); they go into the movie as they are. ``context_frame_path`` is the hand-off frame, the cut's last earlier
    source frame: RIFE reads it before the new frames so the in-betweens between it and the first new frame are made,
    and its own output starts the new part. The movie therefore has the same frame count as smoothing the whole cut
    and one frame rate, and RIFE only runs on the new frames. The result counts the whole cut's source frames."""

    paths = [Path(path) for path in frame_paths]
    earlier = [Path(path) for path in earlier_output_paths]
    context = None if context_frame_path is None else Path(context_frame_path)
    if not paths:
        raise SVDExportError("No frames were provided for interpolation")
    if source_fps < 1:
        raise ValueError("source_fps must be a positive integer")
    if earlier and context is None:
        raise SVDExportError("Earlier smoothed frames need the hand-off frame as context")
    target = Path(output_path)
    work_dir = target.with_name(f"{target.stem}_work")
    earlier_sources = 0
    try:
        frames = interpolate_frames_to_dir(
            frame_paths=[context, *paths] if context is not None else paths,
            out_dir=work_dir / "frames",
            work_dir=work_dir / "rife",
            source_fps=source_fps,
            request=request,
            cancel_token=cancel_token,
        )
        if earlier:
            if len(earlier) % frames.multiplier:
                raise SVDExportError(
                    f"The {len(earlier)} earlier smoothed frames are not a whole number of x{frames.multiplier} frames"
                )
            earlier_sources = len(earlier) // frames.multiplier
        ordered = [*earlier, *frames.paths]
        export_image_sequence_video(
            image_paths=ordered,
            output_path=target,
            fps=source_fps * frames.multiplier,
            settings=VideoEncodeSettings(),
            cancel_token=cancel_token,
            require_all_frames=True,
        )
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
    return VideoInterpolationResult(
        source_video_path=str(paths[0].parent),
        video_path=str(target),
        # The whole cut's source frames: the earlier ones, the hand-off (once) and the new ones.
        input_frame_count=earlier_sources + len(paths) + (1 if context is not None else 0),
        output_frame_count=len(ordered),
        input_fps=int(source_fps),
        output_fps=int(source_fps) * frames.multiplier,
        multiplier=frames.multiplier,
        model=frames.model,
    )


#: VIDEO-GAPS: RIFE's scratch frames are read once by ffmpeg and deleted; level 1 is lossless and several times faster
#: to write than Pillow's default 6, which cost ~15 s for 312 frames.
SCRATCH_PNG_COMPRESS_LEVEL = 1


@dataclass(frozen=True)
class InterpolatedFrames:
    """RIFE's frames on disk: ``multiplier`` per source frame, output ``i`` at source time ``i / multiplier``."""

    paths: list[Path]
    multiplier: int
    model: str | None = None


def interpolate_frames_to_dir(
    *,
    frame_paths: Sequence[str | Path],
    out_dir: str | Path,
    work_dir: str | Path,
    source_fps: int,
    request: VideoInterpolationRequest,
    cancel_token: CancelToken | None = None,
) -> InterpolatedFrames:
    """RIFE over frames of any length, in chunks, to PNGs in ``out_dir`` (``work_dir`` is RIFE's scratch folder).

    Each chunk but the last also reads the next chunk's first frame, so the in-between frames at the join are made,
    and drops that frame's own output; every source frame appears exactly ``multiplier`` times, as in one pass.  The
    caller removes ``out_dir`` and ``work_dir``."""

    paths = [Path(path) for path in frame_paths]
    if not paths:
        raise SVDExportError("No frames were provided for interpolation")
    if source_fps < 1:
        raise ValueError("source_fps must be a positive integer")
    multiplier = request.multiplier or default_rife_multiplier(source_fps)
    config = _postprocess_config(source_fps, multiplier, request)
    target_dir = Path(out_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    metadata: dict[str, Any] | None = None
    for start in range(0, len(paths), CUT_CHUNK_FRAMES):
        if cancel_token is not None and cancel_token.is_cancelled():
            raise CancellationError("video interpolation cancelled")
        chunk = paths[start : start + CUT_CHUNK_FRAMES + 1]
        frames: list[Image.Image] = []
        for path in chunk:
            with Image.open(path) as image:
                frames.append(image.convert("RGB"))
        keep = min(CUT_CHUNK_FRAMES, len(chunk)) * multiplier
        try:
            frames, metadata = SVDPostprocessRunner(cancel_token=cancel_token).process_frames(
                frames=frames, config=config, work_dir=Path(work_dir)
            )
            for frame in frames[:keep]:
                written.append(target_dir / f"frame_{len(written):06d}.png")
                frame.save(written[-1], format="PNG", compress_level=SCRATCH_PNG_COMPRESS_LEVEL)
        finally:
            for frame in frames:
                frame.close()
    interpolation = dict((metadata or {}).get("interpolation") or {})
    return InterpolatedFrames(
        paths=written, multiplier=multiplier, model=interpolation.get("model")
    )


def _postprocess_config(
    source_fps: int, multiplier: int, request: VideoInterpolationRequest
) -> SVDConfig:
    config = SVDConfig.from_dict(
        {
            "inference": {"fps": int(source_fps)},
            "postprocess": {
                "interpolation": {
                    "enabled": True,
                    "multiplier": multiplier,
                    "executable_path": request.executable_path,
                    "model_dir": request.model_dir,
                }
            },
        }
    )
    valid, reason = validate_svd_postprocess_config(config)
    if not valid:
        raise SVDPostprocessError(reason or "RIFE interpolation is not available")
    return config


def _smooth(
    *,
    load_frames: Callable[[], list[Image.Image]],
    source_label: str,
    output_path: Path,
    work_dir: Path,
    source_fps: int,
    request: VideoInterpolationRequest,
    cancel_token: CancelToken | None,
    status_callback: Callable[[dict[str, Any]], None] | None,
) -> VideoInterpolationResult:
    if source_fps < 1:
        raise ValueError("source_fps must be a positive integer")
    multiplier = request.multiplier or default_rife_multiplier(source_fps)
    config = _postprocess_config(source_fps, multiplier, request)

    frames: list[Image.Image] = []
    input_count = 0
    try:
        frames = load_frames()
        input_count = len(frames)
        smoothed, metadata = SVDPostprocessRunner(
            status_callback=status_callback, cancel_token=cancel_token
        ).process_frames(frames=frames, config=config, work_dir=work_dir / "rife")
        frames = smoothed
        interpolation = dict((metadata or {}).get("interpolation") or {})
        output_fps = int(source_fps) * multiplier
        export_video_mp4(
            frames=frames, output_path=output_path, fps=output_fps, cancel_token=cancel_token
        )
    finally:
        for image in frames:
            image.close()
        shutil.rmtree(work_dir, ignore_errors=True)
    return VideoInterpolationResult(
        source_video_path=source_label,
        video_path=str(output_path),
        input_frame_count=input_count,
        output_frame_count=len(frames),
        input_fps=int(source_fps),
        output_fps=output_fps,
        multiplier=multiplier,
        model=interpolation.get("model"),
        commands=[list(command) for command in interpolation.get("commands") or []],
    )


__all__ = [
    "InterpolatedFrames",
    "VideoInterpolationRequest",
    "VideoInterpolationResult",
    "interpolate_cut_frames",
    "interpolate_frame_files",
    "interpolate_frames_to_dir",
    "interpolate_video_file",
    "normalize_interpolation_request",
]
