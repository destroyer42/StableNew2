"""Turn the untrusted bytes of a phone upload into a clean new file, or one closed refusal code.

Design: docs/roadmap/research/phone_upload.md, sections 3 and 4. This process never decodes the bytes. Pillow and FFmpeg
run as child processes that read them on stdin, under a memory limit, a time limit and an output limit, below normal
priority and without a GPU. Only what those children re-encoded is published, after it was measured again.

The limits bound what a hostile file can use up. They are not a sandbox: a child still runs as the PC's user.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import statistics
import struct
import sys
import tempfile
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any, BinaryIO, Literal, cast

from src.app import phone_upload_picture_worker as picture_worker
from src.app.site_library_video import INPUT_OPTIONS
from src.pipeline.video import resolve_ffmpeg_executable
from src.utils.atomic_io import atomic_publish_bytes
from src.utils.managed_process import CancelSignal, ProcessOutcome, run_bounded
from src.video.container_metadata import resolve_ffprobe_executable

MIB = 1024**2

PICTURE_BYTES = 16 * MIB
PICTURE_MIN_SIDE = 256
PICTURE_MAX_SIDE = 4096
VIDEO_BYTES = 64 * MIB
VIDEO_SECONDS = 30
VIDEO_LONG_SIDE = 1920
VIDEO_FPS = 60
VIDEO_FRAMES = 1800

MEMORY_LIMIT_MB = 1024
PICTURE_TIME_LIMIT = 60.0
#: For one whole video: measuring, encoding and checking share it.
VIDEO_TIME_LIMIT = 300.0
#: An uncompressed 4096 x 4096 RGB picture with its PNG framing fits.
PICTURE_RESULT_BYTES = 56 * MIB
VIDEO_RESULT_BYTES = 256 * MIB

Purpose = Literal["start_picture", "drag_video", "mask_video"]
RefusalCode = Literal[
    "not_allowed",  # this purpose does not take this type
    "wrong_type",  # the content is not the declared type
    "too_many_bytes",
    "unreadable",
    "not_one_frame",  # an animated picture
    "picture_size",
    "not_one_video_stream",
    "video_unsupported",  # a codec, pixel format or rotation this check does not take
    "video_hdr",  # HDR: without tone mapping the 8-bit copy would be washed out
    "video_size",
    "video_too_short",  # fewer than two frames
    "video_too_long",
    "video_too_fast",
    "video_too_many_frames",
    "time_limit",
    "memory_limit",
    "result_too_large",
    "cancelled",
    "check_unavailable",  # FFmpeg is missing, or the limited child could not be started
    "destination_exists",
    "write_failed",
]
#: The PC's fault, not the file's: the same upload may succeed later.
RETRYABLE: frozenset[str] = frozenset({"cancelled", "check_unavailable", "write_failed"})

_PICTURES = {"image/png": "PNG", "image/jpeg": "JPEG"}
_VIDEOS = {"video/mp4", "video/quicktime"}
_STILL_BRANDS = {b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1", b"msf1"} | {
    b"avif",
    b"avis",
}

# Later options win, so this narrows INPUT_OPTIONS to the one demuxer and to the codecs phones and editors write.
_VIDEO_INPUT = (
    *INPUT_OPTIONS,
    "-format_whitelist",
    "mov,mp4,m4a,3gp,3g2,mj2",
    "-f",
    "mov",
)
_CODECS = {"h264", "hevc", "av1", "vp9", "mpeg4", "mjpeg", "prores"}
_HDR_TRANSFERS = {"smpte2084", "arib-std-b67"}  # PQ and HLG
# Source pixel format -> (encoder, encoder's pixel format) that keeps every value.
_LOSSLESS = {
    "yuv420p": ("libx264", "yuv420p"),
    "yuvj420p": ("libx264", "yuvj420p"),
    "yuv422p": ("libx264", "yuv422p"),
    "yuvj422p": ("libx264", "yuvj422p"),
    "yuv444p": ("libx264", "yuv444p"),
    "yuvj444p": ("libx264", "yuvj444p"),
    "gbrp": ("libx264rgb", "gbrp"),
}
_RATES = [
    *(Fraction(n * 1000, 1001) for n in (24, 30, 60)),
    *(Fraction(n) for n in (8, 10, 12, 15, 16, 20, 24, 25, 30, 48, 50, 60)),
]


# How FFmpeg and x264 say that an allocation failed.
_NO_MEMORY = (b"Cannot allocate memory", b"malloc of size")


class UploadRefused(Exception):
    """The upload was not turned into a clean file. ``code`` is the whole message."""

    def __init__(self, code: RefusalCode) -> None:
        super().__init__(code)
        self.code: RefusalCode = code

    @property
    def retryable(self) -> bool:
        return self.code in RETRYABLE


@dataclass(frozen=True, slots=True)
class CleanMedia:
    """Facts measured on the clean file. ``frames`` is 1 and ``fps`` is ``None`` for a picture."""

    path: Path
    media_type: Literal["image/png", "video/mp4"]
    source_sha256: str
    sha256: str
    size: int
    width: int
    height: int
    frames: int = 1
    fps: Fraction | None = None


def clean_upload(
    data: bytes,
    purpose: Purpose,
    media_type: str,
    destination: str | os.PathLike[str],
    *,
    cancel: CancelSignal | None = None,
) -> CleanMedia:
    """Check ``data`` and write its clean copy to ``destination`` atomically; raise :class:`UploadRefused` otherwise.

    The result is a PNG for ``start_picture`` and an MP4 for the two video purposes, whatever was sent. An existing
    ``destination`` is never replaced.
    """

    if media_type not in (_PICTURES if purpose == "start_picture" else _VIDEOS) or purpose not in (
        "start_picture",
        "drag_video",
        "mask_video",
    ):
        raise UploadRefused("not_allowed")
    if len(data) > (PICTURE_BYTES if purpose == "start_picture" else VIDEO_BYTES):
        raise UploadRefused("too_many_bytes")
    if not _starts_as(data, media_type):
        raise UploadRefused("wrong_type")
    try:
        with _work_folder() as folder, _Children(data, folder, purpose, cancel) as children:
            if purpose == "start_picture":
                clean, width, height = _picture(children, _PICTURES[media_type])
                frames, fps = 1, None
            else:
                clean, width, height, frames, fps = _video(
                    children, folder, lossless=purpose == "mask_video"
                )
            path = atomic_publish_bytes(destination, clean)
    except FileExistsError:
        raise UploadRefused("destination_exists") from None
    except OSError:
        raise UploadRefused("write_failed") from None
    return CleanMedia(
        path=path,
        media_type="image/png" if purpose == "start_picture" else "video/mp4",
        source_sha256=hashlib.sha256(data).hexdigest(),
        sha256=hashlib.sha256(clean).hexdigest(),
        size=len(clean),
        width=width,
        height=height,
        frames=frames,
        fps=fps,
    )


def _starts_as(data: bytes, media_type: str) -> bool:
    """Whether the first bytes are the declared type's. The decoders are then held to that type."""

    if media_type == "image/png":
        return data.startswith(b"\x89PNG\r\n\x1a\n")
    if media_type == "image/jpeg":
        return data.startswith(b"\xff\xd8\xff")
    brand = data[8:12]
    if data[4:8] != b"ftyp" or brand in _STILL_BRANDS:
        return False
    return (brand == b"qt  ") == (media_type == "video/quicktime")


@contextmanager
def _work_folder() -> Iterator[Path]:
    """A private temporary folder that is gone afterwards, also when a child was ended while writing."""

    folder = Path(tempfile.mkdtemp(prefix="stablenew-upload-"))
    try:
        yield folder
    finally:
        # Windows can hold an ended child's file for a moment.
        for _ in range(20):
            shutil.rmtree(folder, ignore_errors=True)
            if not folder.exists():
                break
            time.sleep(0.1)


class _Children:
    """Runs the limited children for one upload, all against one deadline."""

    def __init__(
        self, data: bytes, folder: Path, purpose: Purpose, cancel: CancelSignal | None
    ) -> None:
        self._cancel = cancel
        self._folder = folder
        limit = PICTURE_TIME_LIMIT if purpose == "start_picture" else VIDEO_TIME_LIMIT
        self._deadline = time.monotonic() + limit
        # stdin must be seekable (an MP4's index is often at its end), so it is a file, which deletes itself on close.
        self.source = cast(BinaryIO, tempfile.TemporaryFile(dir=folder))  # noqa: SIM115 - closed in __exit__
        try:
            self.source.write(data)
            self.source.flush()
        except BaseException:
            self.source.close()
            raise

    def __enter__(self) -> _Children:
        return self

    def __exit__(self, *_: object) -> None:
        self.source.close()

    def run(self, command: Sequence[str], stdin: BinaryIO, max_output: int) -> ProcessOutcome:
        """One child's outcome. A child ended at a limit or never started raises; a failed one is the caller's to read."""

        stdin.seek(0)
        outcome = run_bounded(
            command,
            timeout_seconds=self._deadline - time.monotonic(),
            max_stdout_bytes=max_output,
            max_stderr_bytes=4096,
            stdin_file=stdin,
            below_normal=True,
            cancel=self._cancel,
            cwd=self._folder,
            env=_child_environment(self._folder),
            memory_limit_mb=MEMORY_LIMIT_MB,
            # Only a host other than Windows may run without the limit (the hosted tests).
            allow_unenforced_memory_limit=True,
        )
        if outcome.launch_error:
            raise UploadRefused("check_unavailable")
        if outcome.cancelled:
            raise UploadRefused("cancelled")
        if outcome.timed_out:
            raise UploadRefused("time_limit")
        if outcome.output_truncated:
            raise UploadRefused("result_too_large")
        return outcome

    def tool(self, command: Sequence[str], stdin: BinaryIO, max_output: int = 4 * MIB) -> bytes:
        """The output of one FFmpeg or FFprobe child that must succeed."""

        outcome = self.run(command, stdin, max_output)
        if outcome.returncode != 0:
            # Read here only to choose the code; the text goes nowhere.
            no_memory = any(words in outcome.stderr for words in _NO_MEMORY)
            raise UploadRefused("memory_limit" if no_memory else "unreadable")
        return outcome.stdout


def _child_environment(folder: Path) -> dict[str, str]:
    """Only what the tools need to start: none of the app's settings or secrets, and no GPU."""

    kept = ("SYSTEMROOT", "WINDIR", "PATH", "LD_LIBRARY_PATH", "LANG")
    environment = {name: os.environ[name] for name in kept if name in os.environ}
    return environment | {
        "TEMP": str(folder),
        "TMP": str(folder),
        "TMPDIR": str(folder),
        "CUDA_VISIBLE_DEVICES": "-1",
    }


# ---------------------------------------------------------------------------------------------------------- pictures

_WORKER_CODES: dict[int | None, RefusalCode] = {
    picture_worker.EXIT_NOT_ONE_FRAME: "not_one_frame",
    picture_worker.EXIT_SIZE: "picture_size",
    picture_worker.EXIT_MEMORY: "memory_limit",
}


def _picture(children: _Children, kind: str) -> tuple[bytes, int, int]:
    worker = str(Path(picture_worker.__file__).resolve())
    command = [sys.executable, "-I", worker, kind, str(PICTURE_MIN_SIDE), str(PICTURE_MAX_SIDE)]
    outcome = children.run(command, children.source, PICTURE_RESULT_BYTES)
    if outcome.returncode != 0:
        raise UploadRefused(_WORKER_CODES.get(outcome.returncode, "unreadable"))
    width, height = _plain_png_size(outcome.stdout)
    if min(width, height) < PICTURE_MIN_SIDE or max(width, height) > PICTURE_MAX_SIDE:
        raise UploadRefused("picture_size")
    return outcome.stdout, width, height


def _plain_png_size(png: bytes) -> tuple[int, int]:
    """Size of the child's PNG, which must be 8-bit RGB and hold nothing but header, pixels and end."""

    names = []
    offset = 8
    while offset + 12 <= len(png):
        length, name = struct.unpack(">I4s", png[offset : offset + 8])
        names.append(name)
        offset += 12 + length
    if (
        not png.startswith(b"\x89PNG\r\n\x1a\n")
        or offset != len(png)
        or len(names) < 3
        or (names[0], names[-1]) != (b"IHDR", b"IEND")
        or set(names[1:-1]) != {b"IDAT"}
        or png[24:26] != b"\x08\x02"
    ):
        raise UploadRefused("unreadable")
    width, height = struct.unpack(">II", png[16:24])
    return width, height


# ------------------------------------------------------------------------------------------------------------ videos


@dataclass(frozen=True, slots=True)
class _Timing:
    rate: Fraction
    frames: int


def _video(
    children: _Children, folder: Path, *, lossless: bool
) -> tuple[bytes, int, int, int, Fraction]:
    ffmpeg, ffprobe = resolve_ffmpeg_executable(), resolve_ffprobe_executable()
    if ffmpeg is None or ffprobe is None:
        raise UploadRefused("check_unavailable")
    source = children.source
    pixel_format = _check_header(_streams(children, str(ffprobe), source))
    timing = _measure(children, str(ffprobe), source)

    steps = ["setpts=PTS-STARTPTS", f"fps={timing.rate}"]
    if lossless:
        if pixel_format not in _LOSSLESS:
            raise UploadRefused("video_unsupported")
        encoder, encoded_format = _LOSSLESS[pixel_format]
        quality = ["-qp", "0", "-preset", "fast"]
    else:
        steps += ["crop=trunc(iw/2)*2:trunc(ih/2)*2", "format=yuv420p"]
        encoder, encoded_format = "libx264", "yuv420p"
        # The short look-ahead keeps a 1920 x 1920 clip well under the memory limit.
        quality = ["-crf", "14", "-preset", "fast", "-rc-lookahead", "10"]
    read = [str(ffmpeg), *_VIDEO_INPUT, "-nostdin", "-xerror", "-threads", "4", "-i", "fd:"]
    frames = ["-map", "0:V:0", "-vf", ",".join(steps), "-frames:v", str(timing.frames)]
    frames += ["-fps_mode", "passthrough"]
    output = folder / "clean.mp4"
    children.tool(
        [
            *read,
            *frames,
            *("-an", "-sn", "-dn", "-map_metadata", "-1", "-map_chapters", "-1"),
            *("-c:v", encoder, *quality, "-pix_fmt", encoded_format, "-threads", "4"),
            # Closed captions inside the picture stream would otherwise be copied.
            *("-a53cc", "0", "-fflags", "+bitexact", "-flags:v", "+bitexact"),
            *("-movflags", "+faststart", "-fs", str(VIDEO_RESULT_BYTES)),
            *("-f", "mp4", str(output)),
        ],
        source,
    )
    if not output.is_file():
        raise UploadRefused("unreadable")
    if output.stat().st_size >= VIDEO_RESULT_BYTES:
        raise UploadRefused("result_too_large")

    # The clean file is measured the same way as the source, and is what the answer describes.
    with output.open("rb") as clean:
        streams = _streams(children, str(ffprobe), clean)
        _check_header(streams)
        measured = _measure(children, str(ffprobe), clean)
        same_rate = abs(measured.rate - timing.rate) <= timing.rate / 200
        if len(streams) != 1 or measured.frames != timing.frames or not same_rate:
            raise UploadRefused("unreadable")
        if lossless:
            hashes = ["-fps_mode", "passthrough", "-f", "framemd5", "pipe:1"]
            before = _frame_hashes(children.tool([*read, *frames, *hashes[2:]], source))
            after = _frame_hashes(children.tool([*read, "-map", "0:V:0", *hashes], clean))
            if len(before) != timing.frames or before != after:
                raise UploadRefused("video_unsupported")
        clean.seek(0)
        content = clean.read()
    stream = streams[0]
    return content, int(stream["width"]), int(stream["height"]), timing.frames, timing.rate


def _probe_json(
    children: _Children, ffprobe: str, stream: BinaryIO, options: Sequence[str]
) -> dict[str, Any]:
    command = [ffprobe, *_VIDEO_INPUT, *options, "-of", "json", "-i", "fd:"]
    try:
        answer = json.loads(children.tool(command, stream))
    except (ValueError, RecursionError):
        raise UploadRefused("unreadable") from None
    return answer if isinstance(answer, dict) else {}


def _streams(children: _Children, ffprobe: str, stream: BinaryIO) -> list[dict[str, Any]]:
    entries = (
        "stream=codec_type,codec_name,pix_fmt,color_transfer,width,height,avg_frame_rate,nb_frames"
        ":stream_disposition=attached_pic:stream_side_data=rotation"
    )
    found = _probe_json(children, ffprobe, stream, ["-show_entries", entries]).get("streams", [])
    return [item for item in found if isinstance(item, dict)]


def _check_header(streams: list[dict[str, Any]]) -> str:
    """Refuse on what the header admits to, before a frame is decoded for measuring. Returns the pixel format."""

    videos = [
        item
        for item in streams
        if item.get("codec_type") == "video"
        and not item.get("disposition", {}).get("attached_pic")  # cover art, dropped
    ]
    if len(videos) != 1:
        raise UploadRefused("not_one_video_stream")
    video = videos[0]
    if video.get("codec_name") not in _CODECS:
        raise UploadRefused("video_unsupported")
    if video.get("color_transfer") in _HDR_TRANSFERS:
        raise UploadRefused("video_hdr")
    try:
        sides = int(video["width"]), int(video["height"])
        turns = [float(side.get("rotation", 0)) for side in video.get("side_data_list", [])]
        frames = int(video.get("nb_frames", 0))
    except (KeyError, TypeError, ValueError):
        raise UploadRefused("unreadable") from None
    if min(sides) < 2 or max(sides) > VIDEO_LONG_SIDE:
        raise UploadRefused("video_size")
    if any(turn % 90 for turn in turns):
        raise UploadRefused("video_unsupported")
    if frames > VIDEO_FRAMES:
        raise UploadRefused("video_too_many_frames")
    return str(video.get("pix_fmt"))


def _measure(children: _Children, ffprobe: str, stream: BinaryIO) -> _Timing:
    """Decode every frame and apply the caps to what came out, not to what the header says."""

    answer = _probe_json(
        children,
        ffprobe,
        stream,
        [
            *("-threads", "4", "-select_streams", "V:0"),
            *("-read_intervals", f"%+#{VIDEO_FRAMES + 1}"),
            "-show_entries",
            "stream=time_base:frame=best_effort_timestamp,width,height",
        ],
    )
    try:
        base = Fraction(answer["streams"][0]["time_base"])
        frames = answer.get("frames", [])
        sizes = {(int(frame["width"]), int(frame["height"])) for frame in frames}
        times = [int(frame["best_effort_timestamp"]) * base for frame in frames]
    except (KeyError, IndexError, TypeError, ValueError, ZeroDivisionError):
        raise UploadRefused("unreadable") from None
    if len(times) > VIDEO_FRAMES:
        raise UploadRefused("video_too_many_frames")
    if any(max(size) > VIDEO_LONG_SIDE for size in sizes):
        raise UploadRefused("video_size")
    if len(times) < 2:
        raise UploadRefused("video_too_short" if times else "unreadable")
    gaps = [after - before for before, after in zip(times, times[1:], strict=False)]
    if len(sizes) != 1 or min(gaps) <= 0:
        raise UploadRefused("unreadable")
    return _timing(times, gaps)


def _timing(times: list[Fraction], gaps: list[Fraction]) -> _Timing:
    """The constant rate for these frame times, and how many frames that makes."""

    length = times[-1] - times[0]
    if length >= VIDEO_SECONDS:  # a frame starts at or after the limit
        raise UploadRefused("video_too_long")
    average = (len(times) - 1) / length
    if average > VIDEO_FPS * Fraction(101, 100):  # phones jitter around 60
        raise UploadRefused("video_too_fast")
    rate = _nearest_rate(average)
    if all(
        abs((moment - times[0]) * rate - index) < Fraction(2, 5)
        for index, moment in enumerate(times)
    ):
        return _Timing(rate, len(times))  # already constant: every frame is kept exactly once
    # Uneven, such as a screen recording that pauses: use the usual gap, so that motion keeps its frames.
    rate = _nearest_rate(1 / statistics.median(gaps))
    return _Timing(rate, min(round(length * rate) + 1, VIDEO_FRAMES))


def _nearest_rate(measured: Fraction) -> Fraction:
    measured = min(measured, Fraction(VIDEO_FPS))
    nearest = min(_RATES, key=lambda rate: abs(rate - measured))
    if abs(nearest - measured) <= measured / 200:
        return nearest
    return max(measured.limit_denominator(1001), Fraction(1, 1001))


def _frame_hashes(report: bytes) -> list[bytes]:
    return [line.split(b",")[-1].strip() for line in report.splitlines() if line[:1] == b"0"]


__all__ = [
    "RETRYABLE",
    "CleanMedia",
    "Purpose",
    "RefusalCode",
    "UploadRefused",
    "clean_upload",
]
