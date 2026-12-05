"""A still picture from a published clip, kept as a new PNG under the Output root.

Two writers share the decode. PHONE-MOTION PM-3 (Follow a movement from a clip) keeps a content-addressed working file
(``clip_still``). CLIP-REVIEW CR-4 (the clip screen's **Frame**) keeps a picture the owner chose (``keep_frame``): a
new PNG with lineage, in ``clip_stills``, a folder the review gateway publishes as ordinary images. Tk-free, CPU only.

* ``last``: the clip's last generated frame, taken from the frames its job recorded while they exist and the published
  video is exactly what the job generated. A smoothed, trimmed, looped or upscaled clip is a different video, and a
  job with no recorded frames has none to use, so for those the **published video is decoded** and the caller says so.
* ``at``: the frame on screen at a presentation time of the published video (always decoded).

Nothing here changes the clip. A follow's PNG is never an item the phone is shown: it lives in ``continue_frames``, a
working folder the review gateway never publishes. A decode is a bounded FFmpeg child that is handed the open file
(``fd:``), so FFmpeg never opens a path or follows a reference inside a file.
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import tempfile
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from fractions import Fraction
from io import BytesIO
from pathlib import Path
from typing import Any, Final

from PIL import Image
from PIL.PngImagePlugin import PngInfo

from src.pipeline.video import resolve_ffmpeg_executable
from src.utils.managed_process import run_bounded
from src.video.motion_source_plan import frame_from_seconds

log = logging.getLogger(__name__)

#: A folder directly under the Output root that the review gateway treats as working files.
FRAMES_FOLDER: Final = "continue_frames"
SUBFOLDER: Final = "follow"
PICK_LAST: Final = "last"
PICK_AT: Final = "at"
SOURCE_RECORDED: Final = "recorded"
SOURCE_DECODED: Final = "decoded"
_DECODE_TIMEOUT_S: Final = 60
#: The last frame is found by decoding from this long before the end (the seek is exact, so any clip is covered).
_TAIL_SECONDS: Final = 3
_INPUT_OPTIONS: Final = (
    "-hide_banner",
    "-v",
    "error",
    "-max_alloc",
    str(256 * 1024**2),
    "-protocol_whitelist",
    "fd",
    "-format_whitelist",
    "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi",
    "-probesize",
    str(2 * 1024**2),
    "-analyzeduration",
    "2000000",
)
#: CLIP-REVIEW CR-4: where a chosen frame is kept (directly under the Output root, and published by the review gateway
#: as an ordinary image), and the PNG text chunk that says where it came from.
STILLS_FOLDER: Final = "clip_stills"
LINEAGE_KEY: Final = "stablenew.clip_frame"
LINEAGE_VERSION: Final = 1
_SAFE_CODES: Final = frozenset(
    {
        "ffmpeg_unavailable",
        "clip_unreadable",
        "frame_unavailable",
        "cancelled",
        "bad_time",
        "time_outside",
    }
)


class ClipFrameError(Exception):
    """No picture was made. ``code`` is a short name safe to show; no path or tool output is carried."""

    def __init__(self, code: str) -> None:
        super().__init__(code if code in _SAFE_CODES else "frame_unavailable")
        self.code = str(self.args[0])


@dataclass(frozen=True, slots=True)
class ClipStill:
    """The picture, and how it was taken (the summary says it)."""

    path: Path
    sha256: str
    pick: str
    source: str
    #: The presentation time asked for (``at``), else ``None``.
    seconds: float | None = None
    #: The job that made the clip, when the evidence proved it; else ``""``.
    job_id: str = ""


Cancel = Callable[[], bool]


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def kept_path(root: Path, sha256: str) -> Path:
    return Path(root) / FRAMES_FOLDER / SUBFOLDER / f"{sha256}.png"


def _keep(root: Path, png: bytes) -> tuple[Path, str]:
    """The PNG under its own digest, written once (a picture already there is the same bytes)."""

    sha = _digest(png)
    target = kept_path(root, sha)
    if not target.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(f"part-{target.name}")
        try:
            partial.write_bytes(png)
            partial.replace(target)
        finally:
            partial.unlink(missing_ok=True)
    return target, sha


def _as_png(path: Path) -> bytes:
    """The file's bytes when it is already a PNG, else a lossless PNG of its pixels."""

    data = path.read_bytes()
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return data
    scratch = Path(tempfile.mkdtemp(prefix="still-", dir=path.parent))
    try:
        with Image.open(path) as image:
            image.convert("RGB").save(scratch / "still.png", format="PNG")
        return (scratch / "still.png").read_bytes()
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


# -- the recorded frame ------------------------------------------------------------------------------------------------


def _result_metadata(result: Any) -> Mapping[str, Any]:
    metadata = result.get("metadata") if isinstance(result, Mapping) else None
    if isinstance(metadata, Mapping):
        return metadata
    if isinstance(metadata, list):
        for item in reversed(metadata):
            if isinstance(item, Mapping):
                return item
    return {}


def _same_file(left: str, right: str) -> bool:
    try:
        return bool(left and right) and Path(left).resolve() == Path(right).resolve()
    except OSError:
        return False


def published_is_generated(repository: Any, job_id: str, clip: Path) -> bool:
    """Whether ``clip`` is exactly what the job generated: its primary output, with no smoothing, trim, loop or upscale
    (those record a native clip or an interpolation in the backend manifest). Any doubt is ``False``."""

    try:
        job = repository.get_job_model(job_id)
        artifact = _result_metadata(getattr(job, "result", None)).get("video_workflow_artifact")
        if not isinstance(artifact, Mapping) or not _same_file(
            str(artifact.get("primary_path") or ""), str(clip)
        ):
            return False
        for text in artifact.get("manifest_paths") or ():
            manifest = Path(str(text))
            if manifest.is_file():
                backend = json.loads(manifest.read_text(encoding="utf-8"))
                if isinstance(backend, Mapping) and (
                    backend.get("interpolation") or backend.get("native_video_path")
                ):
                    return False
        return True
    except Exception as error:  # noqa: BLE001 - any doubt means the published video is decoded instead
        log.debug("A clip's job could not be checked for finishing (%s)", type(error).__name__)
        return False


def _recorded_last(repository: Any, job_id: str) -> Path | None:
    from src.video.storyboard_root import recorded_clip_frames

    try:
        frames = recorded_clip_frames(repository, job_id)
    except Exception as error:  # noqa: BLE001 - the clip is decoded instead
        log.debug("A clip's recorded frames could not be read (%s)", type(error).__name__)
        return None
    return Path(frames[-1]) if frames else None


# -- the decoded frame -------------------------------------------------------------------------------------------------


def _decode(
    ffmpeg: Path,
    clip: Path,
    output: list[str],
    target: Path,
    cancel: Cancel | None,
    before: list[str],
) -> bool:
    command = [
        str(ffmpeg),
        *_INPUT_OPTIONS,
        "-nostdin",
        *before,
        "-i",
        "fd:",
        "-map",
        "0:V:0",
        "-an",
        "-sn",
        "-dn",
        "-map_metadata",
        "-1",
        *output,
        "-y",
        str(target),
    ]
    with clip.open("rb") as stream:
        outcome = run_bounded(
            command,
            timeout_seconds=_DECODE_TIMEOUT_S,
            max_stdout_bytes=64 * 1024,
            max_stderr_bytes=4096,
            stdin_file=stream,
            below_normal=True,
            cancel=cancel,
            memory_limit_mb=1024,
            allow_unenforced_memory_limit=True,
        )
    return outcome.returncode == 0 and target.is_file() and target.stat().st_size > 0


def decode_frame(
    clip: Path,
    pick: str,
    *,
    at_seconds: float | None = None,
    fps: float | None = None,
    cancel: threading.Event | Cancel | None = None,
    ffmpeg: Path | None = None,
) -> bytes:
    """The PNG of the clip's last frame, or of the frame on screen at ``at_seconds``; raises ``ClipFrameError``."""

    tool = ffmpeg or resolve_ffmpeg_executable()
    if tool is None:
        raise ClipFrameError("ffmpeg_unavailable")
    signal: Cancel | None = cancel.is_set if isinstance(cancel, threading.Event) else cancel
    if pick == PICK_LAST:
        before, output = ["-sseof", f"-{_TAIL_SECONDS}"], ["-update", "1"]
    elif pick == PICK_AT and at_seconds is not None and at_seconds >= 0:
        # The frame whose presentation time is ``at_seconds``: start half a frame before it.
        half = 0.5 / fps if fps and fps > 0 else 0.005
        before, output = ["-ss", f"{max(at_seconds - half, 0.0):.6f}"], ["-frames:v", "1"]
    else:
        raise ClipFrameError("bad_time")
    try:
        with tempfile.TemporaryDirectory(prefix="still-") as scratch:
            target = Path(scratch) / "still.png"
            if not _decode(tool, clip, output, target, signal, before):
                if signal is not None and signal():
                    raise ClipFrameError("cancelled")
                raise ClipFrameError("frame_unavailable")
            return target.read_bytes()
    except OSError as error:
        raise ClipFrameError("clip_unreadable") from error


def clip_still(
    root: Path,
    clip: Path,
    *,
    pick: str = PICK_LAST,
    at_seconds: float | None = None,
    fps: float | None = None,
    job_id: str = "",
    repository: Any = None,
    cancel: threading.Event | Cancel | None = None,
    ffmpeg: Path | None = None,
) -> ClipStill:
    """The still the follow starts from, kept under ``root``; raises ``ClipFrameError``."""

    if pick == PICK_LAST and job_id and repository is not None:
        recorded = _recorded_last(repository, job_id)
        if recorded is not None and published_is_generated(repository, job_id, clip):
            try:
                path, sha = _keep(root, _as_png(recorded))
                return ClipStill(path, sha, pick, SOURCE_RECORDED, None, job_id)
            except (OSError, ValueError) as error:
                log.debug("A recorded frame could not be kept (%s)", type(error).__name__)
    png = decode_frame(clip, pick, at_seconds=at_seconds, fps=fps, cancel=cancel, ffmpeg=ffmpeg)
    path, sha = _keep(root, png)
    return ClipStill(
        path, sha, pick, SOURCE_DECODED, at_seconds if pick == PICK_AT else None, job_id
    )


# -- CLIP-REVIEW CR-4: a frame the owner chose, kept as a picture -------------------------------------------------------


@dataclass(frozen=True, slots=True)
class FrameLineage:
    """Where a picture came from: the job that made the clip (``""`` when the evidence cannot prove it), the clip's
    SHA-256 and the frame's number (the first frame is 0)."""

    job_id: str
    artifact_sha256: str
    frame: int

    def text(self, source: str) -> str:
        """The PNG text chunk: one short line of JSON, never a path."""

        return json.dumps(
            {
                "v": LINEAGE_VERSION,
                "job_id": self.job_id,
                "artifact_sha256": self.artifact_sha256,
                "frame": self.frame,
                "source": source,
            },
            sort_keys=True,
            separators=(",", ":"),
        )


@dataclass(frozen=True, slots=True)
class ClipFrame:
    """The picture kept, and how it was made. ``written`` is ``False`` when the same frame was already there."""

    path: Path
    lineage: FrameLineage
    source: str
    written: bool
    width: int
    height: int


def frame_path(root: Path, artifact_sha256: str, frame: int) -> Path:
    """Where a frame of a clip is kept: named by the clip's digest and the frame, so asking again finds it."""

    return Path(root) / STILLS_FOLDER / f"{artifact_sha256[:16]}_frame{frame:06d}.png"


def frame_number(seconds: float, rate: Fraction, frames: int) -> int:
    """The frame nearest a presentation time of a clip of ``frames`` frames; the PC rounds what the phone measured.

    A time at the clip's very end (a clip paused where it stopped) is its last frame; later is outside it.
    """

    if seconds < 0 or frames < 1:
        raise ClipFrameError("bad_time")
    frame = frame_from_seconds(seconds, rate)
    if frame >= frames:
        if frame > frames:
            raise ClipFrameError("time_outside")
        frame = frames - 1
    return frame


def recorded_frame(repository: Any, job_id: str, frame: int, frames: int) -> Path | None:
    """The generated PNG of this frame when the job recorded it and it is still on disk, else ``None``.

    The recorded sequence must be as long as the clip: otherwise its numbers are not the clip's. The 7-day clean-up
    keeps a clip's first and last frames and recycles the others, so a frame in between may be gone.
    """

    from src.video.frames_out import natural_frame_order

    try:
        job = repository.get_job_model(job_id)
        artifact = _result_metadata(getattr(job, "result", None)).get("video_workflow_artifact")
        paths = natural_frame_order(artifact.get("frame_paths") or ()) if artifact else []
        found = Path(paths[frame]) if len(paths) == frames and 0 <= frame < frames else None
        return found if found is not None and found.is_file() else None
    except Exception as error:  # noqa: BLE001 - the clip is decoded instead
        log.debug("A clip's recorded frame could not be found (%s)", type(error).__name__)
        return None


def usable_recorded_frame(
    repository: Any, job_id: str, clip: Path, frame: int, frames: int
) -> Path | None:
    """``recorded_frame``, when ``clip`` is exactly what the job generated (a smoothed, trimmed, looped or upscaled
    clip is another video, so its paused time is not a recorded frame number), else ``None``."""

    if not job_id or repository is None or not published_is_generated(repository, job_id, clip):
        return None
    return recorded_frame(repository, job_id, frame, frames)


def _with_lineage(png: bytes, lineage: FrameLineage, source: str) -> tuple[bytes, int, int]:
    """The same pixels as a fresh PNG that carries only the lineage chunk, never an engine's embedded workflow."""

    with Image.open(BytesIO(png)) as image:
        image.load()
        info = PngInfo()
        info.add_text(LINEAGE_KEY, lineage.text(source))
        out = BytesIO()
        image.save(out, format="PNG", pnginfo=info)
        return out.getvalue(), image.width, image.height


def read_lineage(path: Path) -> dict[str, Any] | None:
    """The lineage chunk of a kept frame, or ``None`` for any other picture."""

    try:
        with Image.open(path) as image:
            found = json.loads(str(getattr(image, "text", {}).get(LINEAGE_KEY, "")))
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) else None


def keep_frame(
    root: Path,
    clip: Path,
    *,
    artifact_sha256: str,
    frame: int,
    rate: Fraction,
    last: bool = False,
    job_id: str = "",
    recorded: Path | None = None,
    cancel: threading.Event | Cancel | None = None,
    ffmpeg: Path | None = None,
) -> ClipFrame:
    """Keep frame ``frame`` of ``clip`` as a new PNG under ``root``; raises ``ClipFrameError``.

    The recorded PNG is used when ``recorded`` names one (the exact generated frame, lossless); otherwise the published
    video is decoded (``last`` takes its final frame). The clip is only read. The name says the clip and the frame, so
    a request made again finds the picture and writes nothing: there is one file per frame.
    """

    lineage = FrameLineage(job_id, artifact_sha256, frame)
    target = frame_path(root, artifact_sha256, frame)
    if target.is_file():
        found = read_lineage(target) or {}
        try:
            with Image.open(target) as image:
                width, height = image.size
        except OSError as error:
            raise ClipFrameError("frame_unavailable") from error
        source = str(found.get("source") or SOURCE_DECODED)
        return ClipFrame(target, lineage, source, False, width, height)
    source = SOURCE_DECODED
    png: bytes | None = None
    if recorded is not None:
        try:
            png = _as_png(recorded)
            source = SOURCE_RECORDED
        except (OSError, ValueError) as error:
            log.debug("A recorded frame could not be read (%s)", type(error).__name__)
    if png is None:
        png = decode_frame(
            clip,
            PICK_LAST if last else PICK_AT,
            at_seconds=float(Fraction(frame) / rate),
            fps=float(rate),
            cancel=cancel,
            ffmpeg=ffmpeg,
        )
    try:
        data, width, height = _with_lineage(png, lineage, source)
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(f"part-{target.name}")
        try:
            partial.write_bytes(data)
            partial.replace(target)
        finally:
            partial.unlink(missing_ok=True)
    except (OSError, ValueError) as error:
        raise ClipFrameError("frame_unavailable") from error
    return ClipFrame(target, lineage, source, True, width, height)


__all__ = [
    "FRAMES_FOLDER",
    "LINEAGE_KEY",
    "PICK_AT",
    "PICK_LAST",
    "SOURCE_DECODED",
    "SOURCE_RECORDED",
    "STILLS_FOLDER",
    "ClipFrame",
    "ClipFrameError",
    "ClipStill",
    "FrameLineage",
    "clip_still",
    "decode_frame",
    "frame_number",
    "frame_path",
    "keep_frame",
    "kept_path",
    "published_is_generated",
    "read_lineage",
    "recorded_frame",
    "usable_recorded_frame",
]
