"""Reading a finished picture or clip without ever raising.

Lifted from: ``tools/qualification/cnet_sdxl/collect.py`` (``_picture_of`` / ``_pixel_sha``: a picture counts only if
the file exists and decodes), ``tools/qualification/vid184s/output_scoring.py`` (``probe``: ffprobe frame count with
``-count_frames``) and ``src/video/container_metadata.py`` (the ffprobe lookup and the GIF fallback).
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
_TIMEOUT = 60


def file_problem(path: Any) -> str:
    """Empty string when ``path`` is a non-empty regular file, else the plain reason."""

    if path is None or str(path) == "":
        return "no output path was given"
    p = Path(str(path))
    try:
        if not p.exists():
            return f"output file is missing: {p.name}"
        if not p.is_file():
            return f"output is not a file: {p.name}"
        if p.stat().st_size == 0:
            return f"output file is empty: {p.name}"
    except OSError as exc:
        return f"output file cannot be read: {exc}"
    return ""


def is_image(path: Path) -> bool:
    return path.suffix.lower() in IMAGE_SUFFIXES


def decode_image(path: Path) -> str:
    """Empty string when the picture fully decodes and is not a single flat colour, else the reason."""

    try:
        from PIL import Image

        with Image.open(path) as image:
            rgb = image.convert("RGB")
            if rgb.width < 1 or rgb.height < 1:
                return "picture has no pixels"
            lo_hi = rgb.getextrema()
            if all(lo == hi for lo, hi in lo_hi):
                return "picture is one flat colour (blank output)"
    except Exception as exc:  # unreadable or truncated picture
        return f"picture does not decode: {type(exc).__name__}: {exc}"
    return ""


def ffprobe_json(path: Path, *args: str) -> dict[str, Any]:
    """Run ffprobe and return its JSON; raises ``RuntimeError`` with a plain reason (callers turn it into ran_fail)."""

    from src.video.container_metadata import resolve_ffprobe_executable

    exe = resolve_ffprobe_executable()
    if exe is None:
        raise RuntimeError("ffprobe was not found, so the clip cannot be inspected")
    try:
        done = subprocess.run(
            [str(exe), "-v", "error", *args, "-of", "json", str(path)],
            capture_output=True,
            text=True,
            timeout=_TIMEOUT,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"ffprobe could not run: {exc}") from exc
    if done.returncode != 0:
        raise RuntimeError(
            f"clip does not decode: {(done.stderr or '').strip()[:200] or 'ffprobe failed'}"
        )
    try:
        data = json.loads(done.stdout or "{}")
    except ValueError as exc:
        raise RuntimeError(f"ffprobe output is not JSON: {exc}") from exc
    return data if isinstance(data, dict) else {}


def count_frames(path: Path) -> int:
    """Decoded video frames; ``RuntimeError`` when unreadable."""

    if path.suffix.lower() == ".gif":
        try:
            from PIL import Image

            with Image.open(path) as image:
                return int(getattr(image, "n_frames", 1))
        except Exception as exc:
            raise RuntimeError(f"gif does not decode: {exc}") from exc
    data = ffprobe_json(
        path, "-count_frames", "-select_streams", "v:0", "-show_entries", "stream=nb_read_frames"
    )
    streams = data.get("streams") or []
    if not streams:
        raise RuntimeError("clip has no video stream")
    try:
        return int(streams[0]["nb_read_frames"])
    except (KeyError, TypeError, ValueError) as exc:
        raise RuntimeError("clip frame count could not be read") from exc


def audio_streams(path: Path) -> int:
    """Number of audio streams; ``RuntimeError`` when unreadable."""

    if path.suffix.lower() == ".gif":
        return 0
    data = ffprobe_json(path, "-select_streams", "a", "-show_entries", "stream=codec_type")
    return len(data.get("streams") or [])
