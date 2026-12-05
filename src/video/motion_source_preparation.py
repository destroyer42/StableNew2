"""Produce the exact driving-video frames a workflow will consume (PR-VID-MOTION-210).

``prepare_motion_source`` turns an operator's clip, window and optional frame-rate conversion into a
StableNew-owned, content-addressed MP4 holding exactly the frames of a ``FramePlan``, in order, and a
record of how it was made.  The flow, every step bounded and cancellable:

1. probe the clip with the PR-VID-196 inspector (no second probe implementation);
2. decode the window once with FFmpeg ``framemd5`` to learn how many frames really exist and each
   one's fingerprint, then build the plan from that truth;
3. encode the plan's frames losslessly (H.264 ``-qp 0``, the clip's own pixel format) to a private
   temporary file, with a hard output-size cap;
4. decode the result again and require every frame to fingerprint-equal the frame the plan selected
   (so "the file holds what the plan says" is verified, not assumed);
5. hash the bytes, publish them atomically under ``<sha256>.mp4`` (never overwritten with different
   content) and preview the published frames with the same inspector.

Nothing here queues, builds an NJR or touches a GUI: callers freeze the returned record into a job
through ``VideoWorkflowNjrBuilder``, which re-verifies every byte again at admission.  A failure or
cancellation publishes nothing and removes its temporary file.
"""

from __future__ import annotations

import dataclasses
import hashlib
import os
import threading
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any

from src.pipeline.video import resolve_ffmpeg_executable
from src.video.comfy_api_client import MAX_UPLOAD_BODY_BYTES
from src.video.driver_intent import driver_cover_size, working_cover
from src.video.driving_video_inspection import (
    MAX_PREVIEW_DECODE_PIXELS,
    STATUS_FAILED,
    DrivingVideoFacts,
    DrivingVideoInspection,
    ProcessRunner,
    inspect_driving_video,
    run_bounded_process,
)
from src.video.motion_source_plan import (
    DRIVER_LEAD_IN_FIELD,
    DRIVER_LENGTH_MODE_FIELD,
    FPS_CONVERSION_NONE,
    FPS_CONVERSION_WORKFLOW_RATE,
    LENGTH_FIT_DRIVER,
    LENGTH_MODE_LABELS,
    SCHEMA,
    FramePlan,
    MotionSourceContract,
    MotionSourceSettings,
    build_frame_plan,
    explain_plan,
    ffmpeg_filter_chain,
    frame_from_seconds,
    goes_back,
    last_source_frame_needed,
    length_mode_refusal,
    motion_source_contract,
    parse_driver_length,
    source_rate,
)

PREPARED_DIRNAME = "prepared_driving_videos"
PREPARED_SUFFIX = ".mp4"
_TEMP_PREFIX = ".preparing-"
_DRIVING_SUFFIXES = {".mp4", ".webm", ".mov", ".mkv"}

# --- bounds (all named and tested) ----------------------------------------------------------------
MAX_PREPARED_BYTES = 256 * 1024 * 1024
PASS_TIMEOUT_SECONDS = 120.0
DEADLINE_SECONDS = 420.0
VERSION_TIMEOUT_SECONDS = 10.0
MAX_MD5_STDOUT_BYTES = 4 * 1024 * 1024
MAX_VERSION_STDOUT_BYTES = 16 * 1024
HASH_CHUNK_BYTES = 1024 * 1024
#: Frames above this many pixels are refused before FFmpeg is asked to decode (and hold) a frame.
MAX_FRAME_PIXELS = MAX_PREVIEW_DECODE_PIXELS
# Fun Control runs Canny at source size before the graph's later resize. Keep the
# prepared input bounded for 12 GB-class hosts; other workflows remain lossless.
FUN_CONTROL_WORKFLOW_ID = "wan22_fun_control_5b_canny_i2v_v1"
#: The Fun Control workflows that decode the driver at its own size before their graph shrinks it (Canny, and the pose
#: trial whose extractor runs after the same decode); both get the same bounded preparation.
FUN_CONTROL_POSE_WORKFLOW_ID = "wan22_fun_control_5b_pose_i2v_v1"
FUN_CONTROL_WORKFLOW_IDS = frozenset({FUN_CONTROL_WORKFLOW_ID, FUN_CONTROL_POSE_WORKFLOW_ID})
FUN_CONTROL_MAX_SOURCE_EDGE = 832
FUN_CONTROL_RESIZE_FILTER = "bilinear"
#: The recorded policy of that resize; a record carrying it is the intended (scaled, not lossless) Fun Control input.
FUN_CONTROL_RESIZE_POLICY = "fun-control-canny-max-832"
#: V1-3 (D8): a driver scaled to cover the working frame uses the node's own "area" filter.
COVER_RESIZE_FILTER = "area"
#: ComfyUI refused a 107,409,268 byte driver upload (HTTP 413, limit 104,857,600); 1 MiB is left for the request.
MAX_UPLOADABLE_BYTES = MAX_UPLOAD_BODY_BYTES
STALE_TEMP_SECONDS = 24 * 3600

STATUS_PREPARED = "prepared"
STATUS_FAILED_PREPARATION = "failed"
STATUS_CANCELLED = "cancelled"

# Pixel formats a lossless H.264 file can carry unchanged, and byte-identical renames of others.
_LOSSLESS_PIXEL_FORMATS = frozenset(
    {
        "yuv420p",
        "yuvj420p",
        "yuv422p",
        "yuvj422p",
        "yuv444p",
        "yuvj444p",
        "yuv420p10le",
        "yuv422p10le",
        "yuv444p10le",
    }
)
_PIXEL_FORMAT_ALIASES = {
    "nv12": "yuv420p",
    "nv21": "yuv420p",
    "p010le": "yuv420p10le",
    "yuva420p": "yuv420p",
    "yuva422p": "yuv422p",
    "yuva444p": "yuv444p",
}
#: Only the containers StableNew accepts for a driving video (``.mp4 .mov .webm .mkv``); a playlist or
#: script that merely carries one of those extensions is refused by FFmpeg instead of followed.
_DEMUXER_WHITELIST = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm"
_ENCODER_ARGS = ("-c:v", "libx264", "-qp", "0", "-preset", "medium", "-threads", "1")


class PreparedMotionSourceError(ValueError):
    """A prepared-motion-source record does not match the files or the form it claims to describe."""


@dataclass(frozen=True, slots=True)
class MotionSourceRequest:
    """One preparation: the clip, the registered workflow's contract and the operator's window.

    ``start``/``end`` are seconds or source frames according to ``unit``; seconds are converted with
    the clip's exact reported rate (nearest frame).  ``end`` is exclusive and optional."""

    clip_path: str
    contract: MotionSourceContract
    start: float = 0.0
    end: float | None = None
    unit: str = "seconds"
    fps_conversion: str = FPS_CONVERSION_NONE
    #: The display frame (width, height) the driver only needs to cover; ``None`` keeps the clip's own size.
    #: A larger clip is scaled down to cover it (same aspect, never cropped) and must stay uploadable.
    cover: tuple[int, int] | None = None
    #: The prepared clip is sent to ComfyUI as an upload (every registered workflow's driver is): the encode is capped at
    #: what one upload accepts and a larger result is refused here with ``output_too_large_to_upload`` (LIM-LONG), never
    #: left to fail as an HTTP 413 at submit.  Implied by ``cover``.
    for_upload: bool = False
    #: VUX-6: what a driver shorter than the clip does, and (lead-in) how long it holds still first, in clip seconds.
    length_mode: str = LENGTH_FIT_DRIVER
    driver_lead_in_s: float | None = None


@dataclass(frozen=True, slots=True)
class PreparationOutcome:
    status: str
    message: str = ""
    code: str = ""
    record: Mapping[str, Any] | None = None
    plan: FramePlan | None = None
    explanation: tuple[str, ...] = ()
    original: DrivingVideoFacts | None = None
    preview: DrivingVideoInspection | None = None
    preview_captions: tuple[str, ...] = ()
    elapsed_seconds: float = 0.0
    issues: tuple[str, ...] = field(default_factory=tuple)

    @property
    def prepared(self) -> bool:
        return self.status == STATUS_PREPARED and self.record is not None


class _Stop(Exception):
    def __init__(self, status: str, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


# --- files ----------------------------------------------------------------------------------------


def sha256_file(path: str | Path, cancel: threading.Event | None = None) -> str:
    """SHA-256 of a file in bounded chunks; a set ``cancel`` raises ``_Stop`` between chunks."""

    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(HASH_CHUNK_BYTES), b""):
            if cancel is not None and cancel.is_set():
                raise _Stop(STATUS_CANCELLED, "cancelled", "Preparation was cancelled.")
            digest.update(chunk)
    return digest.hexdigest()


def prepared_directory(output_root: str | Path) -> Path:
    return Path(output_root) / PREPARED_DIRNAME


def prepared_destination(output_root: str | Path, sha256: str) -> Path:
    """Content-addressed path of a prepared clip: its own SHA-256 is its name."""

    return prepared_directory(output_root) / f"{sha256}{PREPARED_SUFFIX}"


def _remove_stale_temporaries(directory: Path, now: float) -> None:
    """Best-effort removal of this module's own abandoned temporaries (a hard kill leaves one)."""

    try:
        for item in directory.glob(f"{_TEMP_PREFIX}*"):
            try:
                if now - item.stat().st_mtime > STALE_TEMP_SECONDS:
                    item.unlink()
            except OSError:
                continue
    except OSError:
        return


# --- FFmpeg commands (pure) -----------------------------------------------------------------------


def target_pixel_format(pixel_format: str) -> str | None:
    """The pixel format the lossless file uses for a clip's format, or None when unsupported."""

    name = str(pixel_format or "").strip()
    if name in _LOSSLESS_PIXEL_FORMATS:
        return name
    return _PIXEL_FORMAT_ALIASES.get(name)


def _input_args(ffmpeg: str | Path, video: str | Path) -> list[str]:
    return [
        str(ffmpeg),
        "-v",
        "error",
        "-nostdin",
        "-hide_banner",
        "-protocol_whitelist",
        "file",
        "-format_whitelist",
        _DEMUXER_WHITELIST,
        "-noautorotate",
        "-i",
        str(video),
        "-map",
        "0:v:0",
        "-an",
        "-sn",
        "-dn",
    ]


def build_window_md5_command(
    ffmpeg: str | Path,
    video: str | Path,
    first: int,
    last: int,
    pixel_format: str,
    resize: tuple[int, int] | None = None,
    resize_filter: str = FUN_CONTROL_RESIZE_FILTER,
) -> list[str]:
    """Fingerprint every source frame in ``[first, last]`` (decode order, stored orientation)."""

    return [
        *_input_args(ffmpeg, video),
        "-vf",
        f"select='between(n,{first},{last})'"
        + (f",scale={resize[0]}:{resize[1]}:flags={resize_filter}" if resize else ""),
        "-fps_mode",
        "passthrough",
        "-pix_fmt",
        pixel_format,
        "-f",
        "framemd5",
        "-",
    ]


def build_file_md5_command(ffmpeg: str | Path, video: str | Path, pixel_format: str) -> list[str]:
    """Fingerprint every frame of a prepared file."""

    return [
        *_input_args(ffmpeg, video),
        "-fps_mode",
        "passthrough",
        "-pix_fmt",
        pixel_format,
        "-f",
        "framemd5",
        "-",
    ]


def build_encode_command(
    ffmpeg: str | Path,
    video: str | Path,
    plan: FramePlan,
    pixel_format: str,
    destination: str | Path,
    resize: tuple[int, int] | None = None,
    *,
    compact_timestamps: bool = False,
    resize_filter: str = FUN_CONTROL_RESIZE_FILTER,
    max_bytes: int | None = None,
) -> list[str]:
    """Write exactly the plan's frames, losslessly, with no metadata and a hard size cap (``max_bytes``, default
    ``MAX_PREPARED_BYTES``; FFmpeg stops one byte past it, so a result over the cap is detectable)."""

    scale = f"scale={resize[0]}:{resize[1]}:flags={resize_filter}" if resize else ""
    return [
        *_input_args(ffmpeg, video),
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
        "-vf",
        ffmpeg_filter_chain(plan, compact_timestamps=compact_timestamps, per_frame_filter=scale),
        "-frames:v",
        str(plan.output_frames),
        "-fps_mode",
        "passthrough",
        *_ENCODER_ARGS,
        "-pix_fmt",
        pixel_format,
        "-fflags",
        "+bitexact",
        "-flags:v",
        "+bitexact",
        "-fs",
        str((MAX_PREPARED_BYTES if max_bytes is None else max_bytes) + 1),
        "-y",
        "-f",
        "mp4",
        str(destination),
    ]


def fun_control_resize(width: int, height: int, workflow_id: str) -> tuple[int, int] | None:
    """Return even dimensions with a maximum edge of 832 for Fun Control, else None.

    Preserve aspect ratio and source frames; a scaled derivative is never advertised
    as a lossless pixel copy of the original. The operator's source stays untouched.
    """

    if (
        workflow_id not in FUN_CONTROL_WORKFLOW_IDS
        or max(width, height) <= FUN_CONTROL_MAX_SOURCE_EDGE
    ):
        return None
    if width <= 0 or height <= 0:
        raise ValueError("The driving video's dimensions are invalid.")
    edge = FUN_CONTROL_MAX_SOURCE_EDGE
    if width >= height:
        size = (edge, (height * edge // width) // 2 * 2)
    else:
        size = ((width * edge // height) // 2 * 2, edge)
    if min(size) < 2:
        raise ValueError("The video is too narrow to resize safely for Fun Control.")
    return size


def parse_framemd5(stdout: bytes) -> list[str]:
    """Per-frame MD5 hex strings from ``-f framemd5`` output (comment lines skipped)."""

    digests: list[str] = []
    for raw in stdout.decode("utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        digest = line.rsplit(",", 1)[-1].strip().lower()
        if len(digest) == 32 and all(char in "0123456789abcdef" for char in digest):
            digests.append(digest)
    return digests


# --- orchestration --------------------------------------------------------------------------------


def _resolve_settings(
    request: MotionSourceRequest, facts: DrivingVideoFacts, rate: Fraction | None
) -> MotionSourceSettings:
    def to_frame(value: float) -> int:
        if value < 0:
            raise _Stop(
                STATUS_FAILED_PREPARATION,
                "window_invalid",
                "A window cannot start before the clip.",
            )
        if request.unit == "frames":
            if float(value) != int(value):
                raise _Stop(
                    STATUS_FAILED_PREPARATION, "window_invalid", "Frame numbers must be whole."
                )
            return int(value)
        if request.unit != "seconds":
            raise _Stop(
                STATUS_FAILED_PREPARATION, "window_invalid", f"Unknown unit {request.unit!r}."
            )
        if rate is None:
            raise _Stop(
                STATUS_FAILED_PREPARATION,
                "frame_rate_unknown",
                "The clip reports no frame rate, so a window in seconds cannot be placed. "
                "Enter frame numbers instead.",
            )
        return frame_from_seconds(value, rate)

    settings = MotionSourceSettings(
        start_frame=to_frame(request.start),
        end_frame=None if request.end is None else to_frame(request.end),
        fps_conversion=request.fps_conversion,
        length_mode=request.length_mode,
        driver_lead_in_s=request.driver_lead_in_s,
    )
    try:
        settings.validate()
    except ValueError as exc:
        raise _Stop(STATUS_FAILED_PREPARATION, "window_invalid", str(exc)) from exc
    if settings.fps_conversion == FPS_CONVERSION_WORKFLOW_RATE:
        if rate is None:
            raise _Stop(
                STATUS_FAILED_PREPARATION,
                "frame_rate_unknown",
                "The clip reports no frame rate, so it cannot be converted to the workflow's rate.",
            )
        if facts.fps_is_variable_suspected:
            raise _Stop(
                STATUS_FAILED_PREPARATION,
                "variable_frame_rate",
                "The clip may be variable frame rate, so a rate conversion cannot be exact. Prepare "
                "without conversion, or re-encode the clip at a constant rate first.",
            )
    return settings


class _Run:
    """The state shared by the steps of one preparation (deadline, cancellation, runner)."""

    def __init__(
        self,
        runner: ProcessRunner,
        cancel: threading.Event | None,
        clock: Callable[[], float],
    ) -> None:
        self.runner, self.cancel, self.clock = runner, cancel, clock
        self.started = clock()

    def check(self) -> None:
        if self.cancel is not None and self.cancel.is_set():
            raise _Stop(STATUS_CANCELLED, "cancelled", "Preparation was cancelled.")
        if self.clock() - self.started > DEADLINE_SECONDS:
            raise _Stop(
                STATUS_FAILED_PREPARATION,
                "deadline_exceeded",
                f"Preparation stopped after {DEADLINE_SECONDS:g} seconds.",
            )

    def run(self, command: Sequence[str], *, max_stdout: int, what: str) -> Any:
        self.check()
        remaining = DEADLINE_SECONDS - (self.clock() - self.started)
        outcome = self.runner(
            command,
            timeout_seconds=max(1.0, min(PASS_TIMEOUT_SECONDS, remaining)),
            max_stdout_bytes=max_stdout,
            cancel=self.cancel,
        )
        if outcome.cancelled:
            raise _Stop(STATUS_CANCELLED, "cancelled", "Preparation was cancelled.")
        if outcome.launch_error:
            raise _Stop(
                STATUS_FAILED_PREPARATION,
                "ffmpeg_unavailable",
                f"FFmpeg could not be started: {outcome.launch_error}",
            )
        if outcome.timed_out:
            raise _Stop(
                STATUS_FAILED_PREPARATION,
                "timeout",
                f"FFmpeg did not finish {what} within {PASS_TIMEOUT_SECONDS:g} seconds.",
            )
        if outcome.output_truncated:
            raise _Stop(
                STATUS_FAILED_PREPARATION,
                "output_too_large",
                f"FFmpeg produced too much output {what}.",
            )
        if outcome.returncode != 0:
            tail = outcome.stderr.decode("utf-8", errors="replace").strip().splitlines()
            reason = f" ({tail[-1][:120]})" if tail else ""
            raise _Stop(
                STATUS_FAILED_PREPARATION, "ffmpeg_failed", f"FFmpeg failed {what}{reason}."
            )
        return outcome


def _ffmpeg_version(run: _Run, ffmpeg: str | Path) -> str:
    try:
        outcome = run.runner(
            [str(ffmpeg), "-version"],
            timeout_seconds=VERSION_TIMEOUT_SECONDS,
            max_stdout_bytes=MAX_VERSION_STDOUT_BYTES,
            cancel=run.cancel,
        )
    except Exception:  # noqa: BLE001 - provenance only; never the reason a preparation fails
        return "unknown"
    lines = outcome.stdout.decode("utf-8", errors="replace").splitlines() if outcome.stdout else []
    return lines[0].strip()[:160] if lines else "unknown"


def _rate_text(rate: Fraction) -> str:
    return f"{rate.numerator}/{rate.denominator}"


def _preview_indices(frames: int) -> list[int]:
    return sorted({0, (frames - 1) // 2, frames - 1})


def prepare_motion_source(
    request: MotionSourceRequest,
    *,
    output_root: str | Path,
    cancel: threading.Event | None = None,
    runner: ProcessRunner = run_bounded_process,
    ffmpeg: str | Path | None = None,
    ffprobe: str | Path | None = None,
    inspect: Callable[..., DrivingVideoInspection] = inspect_driving_video,
    clock: Callable[[], float] = time.monotonic,
    compact_timestamps: bool = False,
) -> PreparationOutcome:
    """Prepare ``request`` into ``output_root``.  Never raises for a bad clip; publishes only on success."""

    run = _Run(runner, cancel, clock)
    root = Path(output_root).resolve()  # absolute: no relative name can read as an FFmpeg option
    temporary: Path | None = None
    plan: FramePlan | None = None
    facts: DrivingVideoFacts | None = None
    resize: tuple[int, int] | None = None
    resize_filter, resize_policy = FUN_CONTROL_RESIZE_FILTER, FUN_CONTROL_RESIZE_POLICY
    bounded_for_upload = request.for_upload or request.cover is not None

    def finish(status: str, message: str = "", code: str = "", **extra: Any) -> PreparationOutcome:
        return PreparationOutcome(
            status=status,
            message=message,
            code=code,
            plan=plan,
            explanation=explain_plan(plan, request.contract) if plan is not None else (),
            original=facts,
            elapsed_seconds=max(0.0, clock() - run.started),
            **extra,
        )

    try:
        run.check()  # a cancel that arrived before any work started outranks every other outcome
        clip = Path(str(request.clip_path or "").strip()).expanduser()
        if not clip.is_file():
            raise _Stop(
                STATUS_FAILED_PREPARATION, "file_missing", f"Driving video does not exist: {clip}"
            )
        if clip.suffix.lower() not in _DRIVING_SUFFIXES:
            raise _Stop(
                STATUS_FAILED_PREPARATION,
                "unsupported_file",
                f"Driving video must be one of {', '.join(sorted(_DRIVING_SUFFIXES))}: {clip}",
            )
        clip = clip.resolve()
        executable = ffmpeg if ffmpeg is not None else resolve_ffmpeg_executable()
        if executable is None:
            raise _Stop(
                STATUS_FAILED_PREPARATION,
                "ffmpeg_unavailable",
                "FFmpeg was not found. Install FFmpeg or set STABLENEW_FFMPEG_PATH.",
            )

        run.check()
        probe = inspect(
            clip, runner=runner, ffprobe=ffprobe, ffmpeg=executable, frame_count=0, cancel=cancel
        )
        if probe.status == STATUS_FAILED or probe.facts is None:
            if cancel is not None and cancel.is_set():
                raise _Stop(STATUS_CANCELLED, "cancelled", "Preparation was cancelled.")
            reason = probe.issues[0].message if probe.issues else "The clip could not be read."
            raise _Stop(STATUS_FAILED_PREPARATION, "probe_failed", reason)
        facts = probe.facts
        if facts.coded_width * facts.coded_height > MAX_FRAME_PIXELS:
            raise _Stop(
                STATUS_FAILED_PREPARATION,
                "frame_too_large",
                f"Frames are {facts.coded_width}x{facts.coded_height}; exact preparation is limited to "
                f"{MAX_FRAME_PIXELS / 1e6:.0f} megapixels per frame.",
            )
        try:
            resize = fun_control_resize(
                facts.coded_width, facts.coded_height, request.contract.workflow_id
            )
            if (
                request.cover is not None
                and request.contract.workflow_id not in FUN_CONTROL_WORKFLOW_IDS
            ):
                resize = driver_cover_size(
                    facts.coded_width, facts.coded_height, facts.rotation_quadrants, request.cover
                )
                resize_filter, resize_policy = COVER_RESIZE_FILTER, "driver-cover"
        except ValueError as exc:
            raise _Stop(STATUS_FAILED_PREPARATION, "unsafe_geometry", str(exc)) from exc
        pixel_format = target_pixel_format(facts.pixel_format)
        if pixel_format is None:
            raise _Stop(
                STATUS_FAILED_PREPARATION,
                "unsupported_pixel_format",
                f"The clip's pixel format ({facts.pixel_format or 'unknown'}) cannot be kept "
                "losslessly. Re-encode the clip to a standard 4:2:0 or 4:2:2 format first.",
            )
        rate = source_rate(facts)
        settings = _resolve_settings(request, facts, rate)
        try:
            last_needed = last_source_frame_needed(settings, request.contract, rate)
        except ValueError as exc:
            raise _Stop(STATUS_FAILED_PREPARATION, "window_invalid", str(exc)) from exc
        if (
            facts.frame_count is not None
            and settings.start_frame >= facts.frame_count
            and (facts.frame_count_basis == "reported")
        ):
            raise _Stop(
                STATUS_FAILED_PREPARATION,
                "no_frames_in_window",
                f"The clip has {facts.frame_count} frames; the window starts at frame "
                f"{settings.start_frame}.",
            )

        original_stat = clip.stat()
        original_sha = sha256_file(clip, cancel)

        # 1. How many frames really exist from the start, and what each one looks like.
        window = parse_framemd5(
            run.run(
                build_window_md5_command(
                    executable,
                    clip,
                    settings.start_frame,
                    last_needed,
                    pixel_format,
                    resize,
                    resize_filter,
                ),
                max_stdout=MAX_MD5_STDOUT_BYTES,
                what="while reading the window",
            ).stdout
        )
        if not window:
            raise _Stop(
                STATUS_FAILED_PREPARATION,
                "no_frames_in_window",
                "The clip has no decodable frames at or after the window start.",
            )
        plan = build_frame_plan(settings, request.contract, rate=rate, available_frames=len(window))

        # 2. Encode exactly that plan to a private temporary file.
        directory = prepared_directory(root)
        directory.mkdir(parents=True, exist_ok=True)
        _remove_stale_temporaries(directory, time.time())
        temporary = directory / f"{_TEMP_PREFIX}{uuid.uuid4().hex}{PREPARED_SUFFIX}"
        run.run(
            build_encode_command(
                executable,
                clip,
                plan,
                pixel_format,
                temporary,
                resize,
                compact_timestamps=compact_timestamps,
                resize_filter=resize_filter,
                max_bytes=MAX_UPLOADABLE_BYTES if bounded_for_upload else None,
            ),
            max_stdout=MAX_VERSION_STDOUT_BYTES,
            what="while writing the prepared clip",
        )
        if not temporary.is_file():
            raise _Stop(
                STATUS_FAILED_PREPARATION, "encode_failed", "FFmpeg wrote no prepared clip."
            )
        size = temporary.stat().st_size
        if size > MAX_PREPARED_BYTES:
            raise _Stop(
                STATUS_FAILED_PREPARATION,
                "output_too_large",
                f"The lossless prepared clip would exceed {MAX_PREPARED_BYTES // (1024 * 1024)} MB "
                "(the clip's resolution is too high for exact preparation). Choose a lower-resolution clip.",
            )
        if bounded_for_upload and size > MAX_UPLOADABLE_BYTES:
            raise _Stop(
                STATUS_FAILED_PREPARATION,
                "output_too_large_to_upload",
                f"The prepared driver is more than ComfyUI accepts in one upload "
                f"({MAX_UPLOADABLE_BYTES // (1024 * 1024)} MB), even scaled to the working size. "
                "Choose a shorter duration or a lower-resolution or less detailed clip.",
            )

        # 3. The file must hold precisely what the plan selected.
        expected = [window[index - settings.start_frame] for index in plan.source_indices]
        actual = parse_framemd5(
            run.run(
                build_file_md5_command(executable, temporary, pixel_format),
                max_stdout=MAX_MD5_STDOUT_BYTES,
                what="while verifying the prepared clip",
            ).stdout
        )
        if actual != expected:
            raise _Stop(
                STATUS_FAILED_PREPARATION,
                "verification_failed",
                f"The prepared clip does not match the plan ({len(actual)} of {len(expected)} frames "
                "decoded, or a frame differs). Nothing was kept.",
            )

        # 4. The source must not have changed while it was being read.
        after = clip.stat()
        if (after.st_size, after.st_mtime_ns) != (original_stat.st_size, original_stat.st_mtime_ns):
            raise _Stop(
                STATUS_FAILED_PREPARATION,
                "source_changed",
                "The driving video changed while it was being prepared. Nothing was kept.",
            )

        # 5. Check and preview the finished bytes with the shared inspector, then publish them by
        #    content hash.  Nothing is published unless every check has passed.
        derived_sha = sha256_file(temporary, cancel)
        positions = [
            max(0.0, (index - 0.5) / float(plan.output_rate))
            for index in _preview_indices(plan.output_frames)
        ]
        preview = inspect(
            temporary,
            runner=runner,
            ffprobe=ffprobe,
            ffmpeg=executable,
            positions=positions,
            cancel=cancel,
        )
        derived_facts = preview.facts
        if derived_facts is None or derived_facts.frame_count != plan.output_frames:
            raise _Stop(
                STATUS_FAILED_PREPARATION,
                "verification_failed",
                "The prepared clip does not report the planned number of frames.",
            )
        if resize is not None and (derived_facts.coded_width, derived_facts.coded_height) != resize:
            raise _Stop(
                STATUS_FAILED_PREPARATION,
                "verification_failed",
                "The prepared clip does not report the requested safe frame dimensions.",
            )
        if derived_facts.rotation_quadrants != facts.rotation_quadrants:
            raise _Stop(
                STATUS_FAILED_PREPARATION,
                "verification_failed",
                "This FFmpeg build did not keep the clip's rotation metadata, so the prepared clip "
                "would be turned differently from the original. Nothing was kept.",
            )
        destination = prepared_destination(root, derived_sha)
        run.check()
        if not destination.is_file() or sha256_file(destination, cancel) != derived_sha:
            os.replace(temporary, destination)
            temporary = None
        preview = dataclasses.replace(preview, path=str(destination))
        # A frame the inspector could not decode simply has no thumbnail: captions follow the
        # frames that exist, matched by their seek position, never by order.
        wanted = dict(zip(positions, _preview_indices(plan.output_frames), strict=True))
        captions = tuple(
            f"Output frame {wanted[frame.position_seconds]} "
            f"(source frame {plan.source_indices[wanted[frame.position_seconds]]})"
            for frame in preview.frames
            if frame.position_seconds in wanted
        )
        record = _build_record(
            request=request,
            settings=settings,
            plan=plan,
            original_facts=facts,
            original_path=clip,
            original_sha=original_sha,
            original_size=original_stat.st_size,
            derived_path=destination,
            derived_sha=derived_sha,
            derived_size=destination.stat().st_size,
            derived_facts=derived_facts,
            pixel_format=pixel_format,
            frame_digest=hashlib.sha256("\n".join(expected).encode("ascii")).hexdigest(),
            version=_ffmpeg_version(run, executable),
            resize=resize,
            resize_filter=resize_filter,
            resize_policy=resize_policy,
        )
        scaled = ""
        if resize:
            change = f"{facts.coded_width}x{facts.coded_height} to {resize[0]}x{resize[1]}"
            scaled = (
                f" Scaled {change} to cover the working frame; original unchanged."
                if resize_policy == "driver-cover"
                else f" Fun Control safety resize: {change} before Canny; original unchanged."
            )
        return finish(
            STATUS_PREPARED,
            f"Prepared {plan.output_frames} frames ({derived_sha[:12]})." + scaled,
            record=record,
            preview=preview,
            preview_captions=captions,
        )
    except _Stop as stop:
        return finish(stop.status, stop.message, stop.code)
    except OSError as exc:
        return finish(
            STATUS_FAILED_PREPARATION, f"Preparation could not use the disk: {exc}", "io_error"
        )
    except ValueError as exc:
        return finish(STATUS_FAILED_PREPARATION, str(exc), "window_invalid")
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def _build_record(
    *,
    request: MotionSourceRequest,
    settings: MotionSourceSettings,
    plan: FramePlan,
    original_facts: DrivingVideoFacts,
    original_path: Path,
    original_sha: str,
    original_size: int,
    derived_path: Path,
    derived_sha: str,
    derived_size: int,
    derived_facts: DrivingVideoFacts,
    pixel_format: str,
    frame_digest: str,
    version: str,
    resize: tuple[int, int] | None,
    resize_filter: str,
    resize_policy: str,
) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "original": {
            "path": str(original_path),
            "sha256": original_sha,
            "size_bytes": original_size,
            "container_format": original_facts.container_format,
            "codec_name": original_facts.codec_name,
            "pixel_format": original_facts.pixel_format,
            "width": original_facts.display_width,
            "height": original_facts.display_height,
            "coded_width": original_facts.coded_width,
            "coded_height": original_facts.coded_height,
            "rotation_quadrants": original_facts.rotation_quadrants,
            "frame_rate": original_facts.fps_rational,
            "frame_count": original_facts.frame_count,
            "frame_count_basis": original_facts.frame_count_basis,
        },
        "derived": {
            "path": str(derived_path),
            "sha256": derived_sha,
            "size_bytes": derived_size,
            "frames": plan.output_frames,
            "width": derived_facts.display_width,
            "height": derived_facts.display_height,
            "coded_width": derived_facts.coded_width,
            "coded_height": derived_facts.coded_height,
            "rotation_quadrants": derived_facts.rotation_quadrants,
            "pixel_format": pixel_format,
            "frame_rate": _rate_text(plan.output_rate),
            "frames_md5_sha256": frame_digest,
        },
        "settings": {
            **settings.to_record(),
            "requested": {"start": request.start, "end": request.end, "unit": request.unit},
        },
        "contract": request.contract.to_record(),
        "plan": plan.to_record(),
        "processing": {
            "tool": "ffmpeg",
            "tool_version": version,
            "video_codec": "libx264",
            "lossless": resize is None,
            "resize": {
                "width": resize[0],
                "height": resize[1],
                "filter": resize_filter,
                "policy": resize_policy,
            }
            if resize
            else None,
            "encoder_args": list(_ENCODER_ARGS[2:]) + ["-pix_fmt", pixel_format],
            "frame_selection": "select+shuffleframes+settb+setpts+fps+tpad"
            if goes_back(plan)
            else "select+settb+setpts+fps+tpad",
            "orientation": "stored orientation kept; display rotation preserved as metadata",
            "verification": (
                "every output frame equals the planned resized source frame (framemd5)"
                if resize
                else "every output frame equals the planned source frame (framemd5)"
            ),
        },
    }


# --- admission-time verification --------------------------------------------------------------------


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _same_path(left: str, right: str) -> bool:
    def norm(value: str) -> str:
        return os.path.normcase(os.path.abspath(str(Path(value).expanduser())))

    return norm(left) == norm(right)


def validate_prepared_record(
    record: Any,
    *,
    original_path: str | Path,
    contract: MotionSourceContract,
    hash_file: Callable[[str | Path], str] = sha256_file,
) -> dict[str, Any]:
    """Re-verify a prepared-source record against the form and the bytes on disk.

    Raises ``PreparedMotionSourceError`` (never accepts) when the record is malformed, was made for
    another clip, workflow, version or length, or when either the original or the prepared bytes
    are missing or differ from what was recorded.  Returns an independent copy of the record."""

    data = _mapping(record)
    if data.get("schema") != SCHEMA:
        raise PreparedMotionSourceError("The prepared motion source record is not recognised.")
    original, derived = _mapping(data.get("original")), _mapping(data.get("derived"))
    recorded = _mapping(data.get("contract"))
    if not (original and derived and recorded):
        raise PreparedMotionSourceError("The prepared motion source record is incomplete.")
    for key, expected in contract.to_record().items():
        if key in {"runtime_revision", "consumption_rule"}:
            continue
        if recorded.get(key) != expected:
            raise PreparedMotionSourceError(
                f"The motion source was prepared for {key.replace('_', ' ')} {recorded.get(key)!r}, "
                f"but the form now has {expected!r}. Prepare it again."
            )
    plan = _mapping(data.get("plan"))
    indices = plan.get("source_indices")
    if (
        not isinstance(indices, list)
        or len(indices) != contract.output_frames
        or derived.get("frames") != contract.output_frames
    ):
        raise PreparedMotionSourceError("The prepared motion source record is inconsistent.")
    # Reject old, validly-hashed but oversized Fun Control derivatives at admission.
    if contract.workflow_id in FUN_CONTROL_WORKFLOW_IDS:
        try:
            # Older records hold display dimensions only; a phone-video rotation
            # swaps axes but must never change the Canny decode-size verdict.
            original_size = (
                int(original.get("coded_width") or original.get("width") or 0),
                int(original.get("coded_height") or original.get("height") or 0),
            )
            if "coded_width" not in original and int(original.get("rotation_quadrants") or 0) % 2:
                original_size = original_size[::-1]
            required_resize = fun_control_resize(*original_size, contract.workflow_id)
        except (TypeError, ValueError) as exc:
            raise PreparedMotionSourceError("Invalid original video geometry.") from exc
        detail = _mapping(_mapping(data.get("processing")).get("resize"))
        if required_resize is not None:
            if (
                (
                    derived.get("coded_width", derived.get("width")),
                    derived.get("coded_height", derived.get("height")),
                )
                != required_resize
                or (detail.get("width"), detail.get("height")) != required_resize
                or detail.get("policy") != FUN_CONTROL_RESIZE_POLICY
            ):
                raise PreparedMotionSourceError(
                    "This Fun Control source was prepared without the required safe resize. "
                    "Prepare it again before running Canny."
                )
        elif detail:
            raise PreparedMotionSourceError(
                "This Fun Control source records a safe resize its driving video does not need. Prepare it again."
            )
    if not _same_path(str(original.get("path") or ""), str(original_path)):
        raise PreparedMotionSourceError(
            "The motion source was prepared from a different driving video. Prepare it again."
        )
    derived_path = Path(str(derived.get("path") or ""))
    derived_sha = str(derived.get("sha256") or "")
    if derived_path.name != f"{derived_sha}{PREPARED_SUFFIX}" or len(derived_sha) != 64:
        raise PreparedMotionSourceError("The prepared clip is not content-addressed by its hash.")
    for label, path, expected in (
        ("driving video", Path(str(original.get("path") or "")), str(original.get("sha256") or "")),
        ("prepared motion source", derived_path, derived_sha),
    ):
        try:
            actual = hash_file(path)
        except OSError as exc:
            raise PreparedMotionSourceError(f"The {label} is no longer readable: {path}") from exc
        if actual != expected:
            raise PreparedMotionSourceError(f"The {label} changed since it was prepared: {path}")
    try:
        derived_size = derived_path.stat().st_size
    except OSError:  # the hash read just succeeded; a custom ``hash_file`` may not touch the disk
        derived_size = 0
    if derived_size > MAX_UPLOADABLE_BYTES:
        raise PreparedMotionSourceError(
            f"The prepared motion source is {derived_size // (1024 * 1024)} MB, more than ComfyUI accepts in one "
            f"upload ({MAX_UPLOADABLE_BYTES // (1024 * 1024)} MB). Prepare it again at a shorter length or from a "
            "lower-resolution clip."
        )
    return {key: _copy(value) for key, value in data.items()}


def _copy(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _copy(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_copy(item) for item in value]
    return value


def requested_driver_length(spec: Any, request: Mapping[str, Any]) -> tuple[str, float | None]:
    """The length mode a preparation request names, refused where the workflow cannot run it."""

    mode, start = parse_driver_length(
        request.get(DRIVER_LENGTH_MODE_FIELD), request.get(DRIVER_LEAD_IN_FIELD)
    )
    refusal = length_mode_refusal(spec, mode)
    if refusal:
        raise ValueError(refusal)
    return mode, start


def _length_words(length: tuple[str, float | None]) -> str:
    lead_in = "" if length[1] is None else f" (lead-in {length[1]:g} s)"
    return f"'{LENGTH_MODE_LABELS[length[0]]}'{lead_in}"


def verify_driver_length(
    spec: Any, form: Mapping[str, Any], record: Mapping[str, Any] | None
) -> None:
    """Admission: the job runs the length mode the form asked for, on a workflow that can (VUX-6).

    The prepared record says what the frames are.  A form that names no mode takes the record's (a re-run,
    or a surface without the choice, keeps it); one that names another mode, or names one without a
    prepared driver, is refused rather than queued as something else."""

    said = str(form.get(DRIVER_LENGTH_MODE_FIELD) or "").strip()
    asked = parse_driver_length(said, form.get(DRIVER_LEAD_IN_FIELD))
    if record is None:
        if asked[0] != LENGTH_FIT_DRIVER:
            raise ValueError(
                length_mode_refusal(spec, asked[0])
                or f"{_length_words(asked)} needs the driver prepared for it. Prepare the driver "
                "first (Prepare Motion Source)."
            )
        return
    settings = _mapping(record.get("settings"))
    made = parse_driver_length(settings.get("length_mode"), settings.get("driver_lead_in_s"))
    if said and asked != made:
        raise ValueError(
            f"The driver was prepared as {_length_words(made)}, but the form asks for "
            f"{_length_words(asked)}. Prepare the driver again."
        )
    refusal = length_mode_refusal(spec, made[0])
    if refusal:
        raise ValueError(refusal)


def _default_cover(spec: Any) -> tuple[int, int] | None:
    """The working frame the registered workflow's graph crops a driver to (large enough for either source orientation),
    for a request that names no ``cover``: a 4K driver is then scaled down to it instead of being uploaded as it is
    (LIM-LONG: a 121-frame lossless 4K driver was over ComfyUI's upload limit).  ``None`` when the workflow declares no
    source-preparation targets."""

    defaults = getattr(spec, "backend_defaults", None)
    policy = defaults.get("source_preparation") if isinstance(defaults, Mapping) else None
    return working_cover(policy if isinstance(policy, Mapping) else None)


def prepare_for_form(
    spec: Any,
    form: Mapping[str, Any],
    request: Mapping[str, Any],
    output_root: str | Path,
    cancel: threading.Event | None = None,
) -> PreparationOutcome:
    """Prepare the clip the form names for the form's registered workflow and length.

    ``request`` carries the operator's ``start``, ``end``, ``unit`` and ``fps_conversion``, and the optional
    ``cover`` frame (width, height) a large driver is scaled down to (V1-3; the workflow's own working frame when the
    request names none), and the optional
    ``driver_length_mode`` / ``driver_lead_in_s`` (VUX-6).  A
    workflow that cannot honestly offer preparation returns a failed outcome, not an exception."""

    try:
        length_mode, lead_in_s = requested_driver_length(spec, request)
        contract = motion_source_contract(spec, form.get("frame_count"))
        cover = request.get("cover") or _default_cover(spec)
        window = MotionSourceRequest(
            clip_path=str(form.get("pose_video_path") or ""),
            contract=contract,
            start=float(request.get("start") or 0),
            end=None if request.get("end") in (None, "") else float(request["end"]),
            unit=str(request.get("unit") or "seconds"),
            fps_conversion=str(request.get("fps_conversion") or FPS_CONVERSION_NONE),
            cover=None if not cover else (int(cover[0]), int(cover[1])),
            for_upload=True,
            length_mode=length_mode,
            driver_lead_in_s=lead_in_s,
        )
    except (ValueError, TypeError, IndexError) as exc:
        return PreparationOutcome(
            status=STATUS_FAILED_PREPARATION, message=str(exc), code="unavailable"
        )
    return prepare_motion_source(window, output_root=output_root, cancel=cancel)


__all__ = [
    "DEADLINE_SECONDS",
    "COVER_RESIZE_FILTER",
    "FUN_CONTROL_MAX_SOURCE_EDGE",
    "FUN_CONTROL_POSE_WORKFLOW_ID",
    "FUN_CONTROL_WORKFLOW_ID",
    "FUN_CONTROL_WORKFLOW_IDS",
    "fun_control_resize",
    "MAX_PREPARED_BYTES",
    "MAX_UPLOADABLE_BYTES",
    "PREPARED_DIRNAME",
    "STATUS_CANCELLED",
    "STATUS_FAILED_PREPARATION",
    "STATUS_PREPARED",
    "MotionSourceRequest",
    "PreparationOutcome",
    "PreparedMotionSourceError",
    "build_encode_command",
    "build_file_md5_command",
    "build_window_md5_command",
    "parse_framemd5",
    "prepare_for_form",
    "prepare_motion_source",
    "prepared_destination",
    "requested_driver_length",
    "sha256_file",
    "target_pixel_format",
    "validate_prepared_record",
    "verify_driver_length",
]
