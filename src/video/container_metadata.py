"""Shared container metadata helpers for StableNew video exports."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PIL import Image, ImageSequence

from src.pipeline.video import resolve_ffmpeg_executable
from src.video.after_clip import retry_file_in_use
from src.video.motion.secondary_motion_provenance import extract_secondary_motion_summary

logger = logging.getLogger(__name__)

VIDEO_CONTAINER_METADATA_SCHEMA = "stablenew.media-metadata.v2.6"
_FFPROBE_TIMEOUT_SECONDS = 30
_FFMPEG_TIMEOUT_SECONDS = 300
_PUBLIC_DESCRIPTION_SOFT_LIMIT = 64 * 1024
#: Windows takes at most 32,767 characters of command line, quoting included; the rest is margin.
_COMMAND_LINE_LIMIT = 30_000
_COMMAND_LINE_IS_LIMITED = os.name == "nt"
_REDUCED_TEXT_LIMIT = 2_000
_IDENTITY_KEYS = (
    "schema",
    "media_type",
    "stage",
    "backend_id",
    "job_id",
    "run_id",
    "created_utc",
    "title",
    "manifest_path",
    "model_id",
    "workflow_id",
    "workflow_version",
    "output_role",
)
_VIDEO_SUFFIXES = {".mp4", ".mov", ".m4v", ".mkv", ".webm"}


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _first_non_empty_string(*values: Any) -> str:
    for value in values:
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return ""


def _dict_or_empty(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    values: list[str] = []
    for item in value:
        text = str(item or "").strip()
        if text:
            values.append(text)
    return values


def _truncate(text: str, limit: int) -> str:
    normalized = str(text or "").strip()
    if len(normalized) <= limit:
        return normalized
    return f"{normalized[: max(0, limit - 3)].rstrip()}..."


def resolve_ffprobe_executable() -> Path | None:
    """FFprobe beside the resolved FFmpeg, else the one on PATH (the repository's one convention)."""

    ffmpeg_path = resolve_ffmpeg_executable()
    if ffmpeg_path is not None:
        ffprobe_name = "ffprobe.exe" if os.name == "nt" else "ffprobe"
        sibling = ffmpeg_path.with_name(ffprobe_name)
        if sibling.exists() and sibling.is_file():
            return sibling
    which_path = shutil.which("ffprobe")
    if which_path:
        return Path(which_path)
    return None


_resolve_ffprobe_executable = resolve_ffprobe_executable  # historical private name; tests patch it


def build_public_media_payload(
    metadata_payload: Mapping[str, Any] | None,
    *,
    media_type: str,
    file_path: str | Path | None = None,
) -> dict[str, Any]:
    payload = dict(metadata_payload or {})
    config = _dict_or_empty(payload.get("config"))
    artifact = _dict_or_empty(payload.get("artifact"))
    generation = _dict_or_empty(payload.get("generation"))
    public_payload: dict[str, Any] = {
        "schema": VIDEO_CONTAINER_METADATA_SCHEMA,
        "media_type": media_type,
        "stage": _first_non_empty_string(payload.get("stage")),
        "backend_id": _first_non_empty_string(payload.get("backend_id")),
        "job_id": _first_non_empty_string(payload.get("job_id")),
        "run_id": _first_non_empty_string(payload.get("run_id")),
        "created_utc": _first_non_empty_string(
            payload.get("created_utc"),
            payload.get("timestamp"),
            datetime.now(UTC).isoformat(),
        ),
        "title": _first_non_empty_string(
            payload.get("title"),
            Path(str(file_path)).stem if file_path else "",
            Path(
                _first_non_empty_string(payload.get("primary_path"), payload.get("output_path"))
            ).stem,
        ),
        "prompt": _first_non_empty_string(
            payload.get("prompt"),
            payload.get("final_prompt"),
            generation.get("prompt"),
        ),
        "negative_prompt": _first_non_empty_string(
            payload.get("negative_prompt"),
            payload.get("final_negative_prompt"),
            generation.get("negative_prompt"),
        ),
        "source_image_path": _first_non_empty_string(
            payload.get("source_image_path"),
            payload.get("input_image_path"),
        ),
        "manifest_path": _first_non_empty_string(payload.get("manifest_path")),
        "thumbnail_path": _first_non_empty_string(payload.get("thumbnail_path")),
        "primary_path": _first_non_empty_string(
            payload.get("primary_path"),
            payload.get("output_path"),
            payload.get("video_path"),
            payload.get("gif_path"),
        ),
        "output_paths": _string_list(payload.get("output_paths")),
        "video_paths": _string_list(payload.get("video_paths")),
        "gif_paths": _string_list(payload.get("gif_paths")),
        "frame_path_count": int(payload.get("frame_path_count") or payload.get("frame_count") or 0),
        "fps": payload.get("fps"),
        "seed": payload.get("seed"),
        "model_id": _first_non_empty_string(payload.get("model_id"), generation.get("model")),
        "workflow_id": _first_non_empty_string(payload.get("workflow_id")),
        "workflow_version": _first_non_empty_string(payload.get("workflow_version")),
        "motion_profile": _first_non_empty_string(payload.get("motion_profile")),
        "config": config,
    }
    if artifact:
        public_payload["artifact"] = artifact
    compiled_inputs = _dict_or_empty(payload.get("compiled_inputs"))
    if compiled_inputs:
        public_payload["compiled_inputs"] = compiled_inputs
    end_anchor_path = _first_non_empty_string(payload.get("end_anchor_path"))
    if end_anchor_path:
        public_payload["end_anchor_path"] = end_anchor_path
    mid_anchor_paths = _string_list(payload.get("mid_anchor_paths"))
    if mid_anchor_paths:
        public_payload["mid_anchor_paths"] = mid_anchor_paths
    output_role = _first_non_empty_string(payload.get("output_role"))
    if output_role:
        # Which of a job's files this is (artifact_contract.OUTPUT_ROLES); read back by the Output Library.
        public_payload["output_role"] = output_role
    secondary_motion_summary = extract_secondary_motion_summary(payload)
    if secondary_motion_summary:
        public_payload["secondary_motion"] = secondary_motion_summary
    return {key: value for key, value in public_payload.items() if value not in (None, "", [], {})}


def _reduced_payload(public_payload: Mapping[str, Any], level: int) -> dict[str, Any]:
    """A shorter description that says it was shortened. 1: without the settings. 2: plain values only, long words
    cut. 3: only what names the clip. The manifest on disk always keeps the full record."""

    reduced = dict(public_payload)
    reduced.pop("config", None)
    if level >= 3:
        reduced = {key: reduced[key] for key in _IDENTITY_KEYS if key in reduced}
    elif level == 2:
        reduced = {
            key: _truncate(value, _REDUCED_TEXT_LIMIT) if isinstance(value, str) else value
            for key, value in reduced.items()
            if not isinstance(value, (dict, list))
        }
    reduced["metadata_truncated"] = True
    return reduced


def _command_fits(command: list[str]) -> bool:
    """Whether Windows takes this command line. It counts UTF-16 units; other systems have no such limit."""

    if not _COMMAND_LINE_IS_LIMITED:
        return True
    return len(subprocess.list2cmdline(command).encode("utf-16-le")) // 2 <= _COMMAND_LINE_LIMIT


def _metadata_command(
    ffmpeg_executable: Path, output_path: Path, temp_path: Path, tags: Mapping[str, str]
) -> list[str]:
    command = [str(ffmpeg_executable), "-i", str(output_path), "-map", "0", "-codec", "copy"]
    if output_path.suffix.lower() in {".mp4", ".mov", ".m4v"}:
        command.extend(["-movflags", "use_metadata_tags"])
    for key, value in tags.items():
        command.extend(["-metadata", f"{key}={value}"])
    command.extend(["-y", str(temp_path)])
    return command


def _ffmetadata_text(tags: Mapping[str, str]) -> str:
    """The tags as an ffmetadata file. A backslash keeps the next character, line breaks included."""

    def _escape(text: str) -> str:
        return re.sub(r"([=;#\\\r\n])", r"\\\1", text.replace("\0", ""))

    text = ";FFMETADATA1\n"
    for key, value in tags.items():
        # FFmpeg joins the next line to one that ends in a backslash, an escaped one too; a NUL ends it for sure.
        end = "\0\n" if value.endswith("\\") else "\n"
        text += f"{_escape(key)}={_escape(value)}{end}"
    return text


def _write_tags_through_file(
    ffmpeg_executable: Path, output_path: Path, temp_path: Path, tags: Mapping[str, str]
) -> bool:
    """For tags a command line cannot carry: the same copy, with the tags read from a file."""

    tags_path: Path | None = None
    try:
        handle, name = tempfile.mkstemp(prefix="stablenew_tags_", suffix=".ffmeta")
        tags_path = Path(name)
        with os.fdopen(handle, "wb") as stream:
            stream.write(_ffmetadata_text(tags).encode("utf-8", errors="replace"))
        command = _metadata_command(ffmpeg_executable, output_path, temp_path, {})
        source_end = command.index(str(output_path)) + 1
        # The first map wins a shared name: ours, then the clip's own (ComfyUI's prompt and workflow).
        command[source_end:source_end] = [
            *("-f", "ffmetadata", "-i", str(tags_path)),
            *("-map_metadata", "1", "-map_metadata", "0"),
        ]
        return _replace_with_tagged_copy(command, output_path, temp_path)
    except OSError as exc:
        logger.warning("Failed to write the tag file for %s: %s", output_path, exc)
        return False
    finally:
        if tags_path is not None:
            with contextlib.suppress(OSError):
                tags_path.unlink(missing_ok=True)


def _replace_with_tagged_copy(command: list[str], output_path: Path, temp_path: Path) -> bool:
    """Run FFmpeg into ``temp_path`` and swap it in only when it succeeded; otherwise the clip stays as it was."""

    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_FFMPEG_TIMEOUT_SECONDS,
        )
        if result.returncode != 0:
            logger.warning(
                "Failed to embed video metadata into %s: %s",
                output_path,
                (result.stderr or result.stdout or "").strip(),
            )
            temp_path.unlink(missing_ok=True)
            return False
        retry_file_in_use(lambda: temp_path.replace(output_path))
        return True
    except Exception as exc:
        logger.warning("Failed to embed video metadata into %s: %s", output_path, exc)
        # A temp file still held open stays behind; it must not fail the job whose clip is written.
        with contextlib.suppress(OSError):
            temp_path.unlink(missing_ok=True)
        return False


def build_video_container_tags(
    metadata_payload: Mapping[str, Any] | None,
    *,
    file_path: str | Path | None = None,
    reduce: int = 0,
    whole: bool = False,
) -> dict[str, str]:
    """``reduce`` shortens the description (see ``_reduced_payload``); 0 keeps everything up to the soft limit,
    and ``whole`` keeps everything past it too."""

    public_payload = build_public_media_payload(
        metadata_payload, media_type="video", file_path=file_path
    )
    description = _canonical_json(public_payload)
    if (
        reduce == 0
        and not whole
        and len(description.encode("utf-8")) > _PUBLIC_DESCRIPTION_SOFT_LIMIT
    ):
        reduce = 1
    if reduce:
        description = _canonical_json(_reduced_payload(public_payload, reduce))
    prompt = _truncate(str(public_payload.get("prompt") or ""), 180)
    comment_parts = [
        _first_non_empty_string(public_payload.get("stage")),
        _first_non_empty_string(public_payload.get("backend_id")),
        _first_non_empty_string(public_payload.get("model_id"), public_payload.get("workflow_id")),
        prompt,
    ]
    comment = " | ".join([part for part in comment_parts if part])
    tags = {
        "title": str(public_payload.get("title") or "video"),
        "description": description,
        "comment": comment or "StableNew video export",
        "software": "StableNew",
        "creation_time": str(public_payload.get("created_utc") or datetime.now(UTC).isoformat()),
        "artist": "StableNew",
        "genre": "AI-generated video",
        "stablenew_schema": VIDEO_CONTAINER_METADATA_SCHEMA,
    }
    manifest_path = str(public_payload.get("manifest_path") or "").strip()
    if manifest_path:
        tags["stablenew_manifest_path"] = manifest_path
    stage = str(public_payload.get("stage") or "").strip()
    if stage:
        tags["stablenew_stage"] = stage
    backend_id = str(public_payload.get("backend_id") or "").strip()
    if backend_id:
        tags["stablenew_backend_id"] = backend_id
    return tags


def write_video_container_metadata(
    path: str | Path,
    metadata_payload: Mapping[str, Any] | None,
    *,
    additional_tags: Mapping[str, str] | None = None,
) -> bool:
    output_path = Path(path)
    suffix = output_path.suffix.lower()
    if suffix == ".gif":
        return _write_gif_metadata(output_path, metadata_payload)
    if suffix not in _VIDEO_SUFFIXES:
        return False
    ffmpeg_executable = resolve_ffmpeg_executable()
    if ffmpeg_executable is None:
        logger.debug(
            "Skipping video container metadata for %s because FFmpeg is unavailable", output_path
        )
        return False
    temp_path = output_path.with_name(f"{output_path.stem}.metadata_tmp{output_path.suffix}")
    extra_tags = {
        str(key).strip(): str(value)
        for key, value in (additional_tags or {}).items()
        if str(key).strip()
    }
    # Every tag is an ffmpeg argument, and Windows refuses a command line over 32,767 characters (WinError 206).
    # Tags too long for that go through a file, whole.
    tags = build_video_container_tags(metadata_payload, file_path=output_path, whole=True)
    tags.update(extra_tags)
    command = _metadata_command(ffmpeg_executable, output_path, temp_path, tags)
    over_soft_limit = len(tags["description"].encode("utf-8")) > _PUBLIC_DESCRIPTION_SOFT_LIMIT
    if over_soft_limit or not _command_fits(command):
        if _write_tags_through_file(ffmpeg_executable, output_path, temp_path, tags):
            return True
    # The file way failed: shorten the description step by step, so the clip still keeps its tags.
    fits = False
    for reduce in range(4):
        tags = build_video_container_tags(metadata_payload, file_path=output_path, reduce=reduce)
        tags.update(extra_tags)
        command = _metadata_command(ffmpeg_executable, output_path, temp_path, tags)
        fits = _command_fits(command)
        if fits:
            break
    if not fits:
        logger.warning(
            "Video metadata for %s is still too long for the command line after shortening; "
            "the tags will probably not be written",
            output_path,
        )
    elif reduce:
        logger.warning(
            "Video metadata for %s was shortened to fit the command line (step %d of 3); "
            "the manifest keeps the full record",
            output_path,
            reduce,
        )
    return _replace_with_tagged_copy(command, output_path, temp_path)


def _write_gif_metadata(path: Path, metadata_payload: Mapping[str, Any] | None) -> bool:
    temp_path = path.with_name(f"{path.stem}.metadata_tmp{path.suffix}")
    comment_value = build_video_container_tags(metadata_payload, file_path=path).get(
        "description", ""
    )
    try:
        with Image.open(path) as image:
            frames = [frame.copy() for frame in ImageSequence.Iterator(image)]
            if not frames:
                return False
            save_kwargs: dict[str, Any] = {
                "format": "GIF",
                "save_all": True,
                "append_images": frames[1:],
                "comment": comment_value.encode("utf-8"),
            }
            if "duration" in image.info:
                save_kwargs["duration"] = image.info["duration"]
            if "loop" in image.info:
                save_kwargs["loop"] = image.info["loop"]
            if "disposal" in image.info:
                save_kwargs["disposal"] = image.info["disposal"]
            frames[0].save(temp_path, **save_kwargs)
        temp_path.replace(path)
        return True
    except Exception as exc:
        logger.warning("Failed to embed GIF metadata into %s: %s", path, exc)
        temp_path.unlink(missing_ok=True)
        return False


def read_video_container_metadata(path: str | Path) -> dict[str, str]:
    input_path = Path(path)
    if input_path.suffix.lower() == ".gif":
        return _read_gif_metadata(input_path)
    ffprobe_executable = _resolve_ffprobe_executable()
    if ffprobe_executable is None:
        return {}
    try:
        result = subprocess.run(
            [
                str(ffprobe_executable),
                "-v",
                "error",
                "-show_entries",
                "format_tags",
                "-of",
                "json",
                str(input_path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_FFPROBE_TIMEOUT_SECONDS,
        )
        if result.returncode != 0:
            return {}
        payload = json.loads(result.stdout or "{}")
        tags = payload.get("format", {}).get("tags", {})
        if not isinstance(tags, dict):
            return {}
        return {str(key): str(value) for key, value in tags.items()}
    except Exception:
        return {}


def _read_gif_metadata(path: Path) -> dict[str, str]:
    try:
        with Image.open(path) as image:
            comment = image.info.get("comment")
            if isinstance(comment, bytes):
                return {"comment": comment.decode("utf-8", errors="replace")}
            if isinstance(comment, str):
                return {"comment": comment}
            return {}
    except Exception:
        return {}


__all__ = [
    "VIDEO_CONTAINER_METADATA_SCHEMA",
    "build_public_media_payload",
    "build_video_container_tags",
    "read_video_container_metadata",
    "write_video_container_metadata",
]
