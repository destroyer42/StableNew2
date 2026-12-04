"""A still picture from a published clip, kept as a new content-addressed PNG under the Output root.

PHONE-MOTION PM-3 (Follow a movement from a clip) writes it; CLIP-REVIEW CR-4 may use it too. Tk-free, CPU only.

* ``last``: the clip's last generated frame, taken from the frames its job recorded while they exist and the published
  video is exactly what the job generated. A smoothed, trimmed, looped or upscaled clip is a different video, and a
  job with no recorded frames has none to use, so for those the **published video is decoded** and the caller says so.
* ``at``: the frame on screen at a presentation time of the published video (always decoded).

Nothing here changes the clip, and the PNG is never an item the phone is shown: it lives in ``continue_frames``, a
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
from pathlib import Path
from typing import Any, Final

from PIL import Image

from src.pipeline.video import resolve_ffmpeg_executable
from src.utils.managed_process import run_bounded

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
_SAFE_CODES: Final = frozenset(
    {"ffmpeg_unavailable", "clip_unreadable", "frame_unavailable", "cancelled", "bad_time"}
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


__all__ = [
    "FRAMES_FOLDER",
    "PICK_AT",
    "PICK_LAST",
    "SOURCE_DECODED",
    "SOURCE_RECORDED",
    "ClipFrameError",
    "ClipStill",
    "clip_still",
    "decode_frame",
    "kept_path",
    "published_is_generated",
]
