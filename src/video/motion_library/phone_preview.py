"""Looping previews of Motion Library clips for the phone's Create > Movements grid (PHONE-MOTION PM-2).

A small, silent, 12 fps H.264 copy of the first 8 seconds of a library clip, and a poster picture, made by the CPU FFmpeg
only (no GPU, no model, no job). Tk-free. The clip is handed to FFmpeg as an open file (``fd:``), so FFmpeg never opens
a path of the library or follows a reference inside a file, and its container metadata, which can name the PC's folders,
is not copied. The copies live beside the sync ledger under ``(asset sha256, recipe version)``; a change to the recipe
bumps ``RECIPE`` and so makes them again. Nothing here is uploaded: the review-gateway sync does that.
"""

from __future__ import annotations

import hashlib
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from src.pipeline.video import resolve_ffmpeg_executable
from src.utils.managed_process import run_bounded

log = logging.getLogger(__name__)

#: Part of every cached name: change the look of a preview and this, and the old ones are left unused.
RECIPE = "p1"
PREVIEW_SECONDS = 8
PREVIEW_FPS = 12
PREVIEW_EDGE = 360
POSTER_EDGE = 240
#: The gateway refuses more (OD-M4); a preview over its cap is encoded again once, coarser.
PREVIEW_MAX_BYTES = 1024 * 1024
POSTER_MAX_BYTES = 64 * 1024
_CRF_STEPS = (28, 34)
_POSTER_QUALITY_STEPS = (5, 12, 24)  # mjpeg -q:v, best first
_ENCODE_TIMEOUT_S = 180
_POSTER_TIMEOUT_S = 60
#: The input restrictions the review gateway's other transcodes use: only these containers, only the open file.
_INPUT_OPTIONS = (
    "-hide_banner",
    "-v",
    "error",
    "-max_alloc",
    str(96 * 1024**2),
    "-protocol_whitelist",
    "fd",
    "-format_whitelist",
    "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi",
    "-probesize",
    str(1024**2),
    "-analyzeduration",
    "1000000",
)

Cancel = Callable[[], bool]


class PreviewFailed(Exception):
    """No preview was made. ``code`` is a short name safe to log; no path or tool output is carried."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class PhonePreview:
    """The cached copies of one clip. The poster is optional: a clip with a preview but no poster is still shown."""

    preview: Path
    preview_sha256: str
    preview_bytes: int
    poster: Path | None = None
    poster_sha256: str = ""
    poster_bytes: int = 0


def preview_paths(folder: Path, asset_sha256: str) -> tuple[Path, Path]:
    return folder / f"{asset_sha256}-{RECIPE}.mp4", folder / f"{asset_sha256}-{RECIPE}.jpg"


def _digest(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(block)
    return sha.hexdigest()


def _size(path: Path) -> int:
    try:
        return path.stat().st_size if path.is_file() else 0
    except OSError:
        return 0


def cached_preview(folder: Path, asset_sha256: str) -> PhonePreview | None:
    """The copies already made for this clip and recipe, or ``None``. A file over its cap is not used."""

    video, picture = preview_paths(folder, asset_sha256)
    video_bytes = _size(video)
    if not 0 < video_bytes <= PREVIEW_MAX_BYTES:
        return None
    poster_bytes = _size(picture)
    has_poster = 0 < poster_bytes <= POSTER_MAX_BYTES
    try:
        return PhonePreview(
            video,
            _digest(video),
            video_bytes,
            picture if has_poster else None,
            _digest(picture) if has_poster else "",
            poster_bytes if has_poster else 0,
        )
    except OSError:
        return None


def _scale(edge: int) -> str:
    return f"scale=w='min(iw,{edge})':h='min(ih,{edge})':force_original_aspect_ratio=decrease:force_divisible_by=2"


def _ffmpeg(
    ffmpeg: Path,
    source: Path,
    output: list[str],
    target: Path,
    cancel: Cancel | None,
    timeout: float,
) -> bool:
    command = [
        str(ffmpeg),
        *_INPUT_OPTIONS,
        "-nostdin",
        "-i",
        "fd:",
        "-map",
        "0:V:0",
        "-an",
        "-sn",
        "-dn",
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
        *output,
        "-y",
        str(target),
    ]
    with source.open("rb") as stream:
        outcome = run_bounded(
            command,
            timeout_seconds=timeout,
            max_stdout_bytes=64 * 1024,
            max_stderr_bytes=4096,
            stdin_file=stream,
            below_normal=True,
            cancel=cancel,
            memory_limit_mb=1024,
            allow_unenforced_memory_limit=True,
        )
    return outcome.returncode == 0 and target.is_file() and target.stat().st_size > 0


def _encode_preview(
    ffmpeg: Path, source: Path, target: Path, cancel: Cancel | None, crf: int
) -> bool:
    return _ffmpeg(
        ffmpeg,
        source,
        [
            "-t",
            str(PREVIEW_SECONDS),
            "-vf",
            f"fps={PREVIEW_FPS},{_scale(PREVIEW_EDGE)}",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            str(crf),
            "-pix_fmt",
            "yuv420p",
            "-threads",
            "2",
            "-fflags",
            "+bitexact",
            "-flags:v",
            "+bitexact",
            "-movflags",
            "+faststart",
        ],
        target,
        cancel,
        _ENCODE_TIMEOUT_S,
    )


def _encode_poster(
    ffmpeg: Path, source: Path, target: Path, cancel: Cancel | None, quality: int
) -> bool:
    return _ffmpeg(
        ffmpeg,
        source,
        [
            "-frames:v",
            "1",
            "-vf",
            _scale(POSTER_EDGE),
            "-c:v",
            "mjpeg",
            "-pix_fmt",
            "yuvj420p",
            "-q:v",
            str(quality),
            "-update",
            "1",
        ],
        target,
        cancel,
        _POSTER_TIMEOUT_S,
    )


def _within_cap(
    encode: Callable[[int], bool], steps: tuple[int, ...], partial: Path, cap: int
) -> bool:
    """Try each setting, finest first, until the result is within ``cap``; ``False`` when none is."""

    for step in steps:
        partial.unlink(missing_ok=True)
        if encode(step) and 0 < _size(partial) <= cap:
            return True
    return False


def make_preview(
    source: Path,
    folder: Path,
    asset_sha256: str,
    *,
    cancel: threading.Event | Cancel | None = None,
    ffmpeg: Path | None = None,
) -> PhonePreview:
    """Make (or find) the preview and poster of ``source`` under ``folder``; raises ``PreviewFailed``.

    The caller has already checked that ``source`` is the clip ``asset_sha256`` names. A preview that cannot be made
    within 1 MiB even at the coarser setting is a failure (the clip simply has none); a poster that cannot be made is
    left out.
    """

    found = cached_preview(folder, asset_sha256)
    if found is not None:
        return found
    tool = ffmpeg or resolve_ffmpeg_executable()
    if tool is None:
        raise PreviewFailed("ffmpeg_unavailable")
    signal: Cancel | None = cancel.is_set if isinstance(cancel, threading.Event) else cancel
    folder.mkdir(parents=True, exist_ok=True)
    video, picture = preview_paths(folder, asset_sha256)
    partial_video = video.with_name(f"part-{video.name}")
    partial_picture = picture.with_name(f"part-{picture.name}")
    try:
        try:
            made = _within_cap(
                lambda crf: _encode_preview(tool, source, partial_video, signal, crf),
                _CRF_STEPS,
                partial_video,
                PREVIEW_MAX_BYTES,
            )
        except OSError as error:
            raise PreviewFailed(type(error).__name__) from error
        if signal is not None and signal():
            raise PreviewFailed("cancelled")
        if not made:
            raise PreviewFailed("encode_failed")
        try:
            poster_made = _within_cap(
                lambda quality: _encode_poster(tool, source, partial_picture, signal, quality),
                _POSTER_QUALITY_STEPS,
                partial_picture,
                POSTER_MAX_BYTES,
            )
        except OSError:
            poster_made = False
        # The poster goes first: a video with no poster is a complete answer, a poster alone never is.
        if poster_made:
            partial_picture.replace(picture)
        else:
            log.info("A movement poster was not made (the preview is kept without one)")
        partial_video.replace(video)
    finally:
        partial_video.unlink(missing_ok=True)
        partial_picture.unlink(missing_ok=True)
    found = cached_preview(folder, asset_sha256)
    if found is None:
        raise PreviewFailed("not_cached")
    return found


__all__ = [
    "POSTER_MAX_BYTES",
    "PREVIEW_MAX_BYTES",
    "RECIPE",
    "PhonePreview",
    "PreviewFailed",
    "cached_preview",
    "make_preview",
    "preview_paths",
]
