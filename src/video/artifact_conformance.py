"""Offline checks for one selected Comfy history output node. No localization or dispatch."""

from __future__ import annotations

import ntpath
import re
from collections.abc import Mapping
from dataclasses import dataclass
from fractions import Fraction
from typing import Literal

from src.video.frames_out import COUNT_MATCH, natural_frame_order, reconcile_frame_count


@dataclass(frozen=True)
class PngFrames:
    paths: tuple[str, ...]
    fps: Fraction  # StableNew encoder rate, never inferred from SaveImage


@dataclass(frozen=True)
class Mp4Evidence:
    """Caller-supplied stream observations keyed to the relative output name."""

    path: str
    codec: str
    frame_count: int
    fps: Fraction


def _relative_name(item: object) -> str:
    if not isinstance(item, Mapping) or item.get("type") != "output":
        raise ValueError("Expected a generated output descriptor")
    name = item.get("filename")
    folder = item.get("subfolder", "")
    if not isinstance(name, str) or "/" in name or not isinstance(folder, str):
        raise ValueError("Invalid output name")
    parts = [*folder.split("/"), name] if folder else [name]
    if any(
        not part or part in (".", "..") or "\\" in part or ntpath.isreserved(part) for part in parts
    ):
        raise ValueError("Unsafe relative output name")
    return "/".join(parts)


def _check_timing(count: int, fps: Fraction) -> None:
    if type(count) is not int or count <= 0:
        raise ValueError("Expected a positive integer frame count")
    if isinstance(fps, bool) or not isinstance(fps, (int, Fraction)) or fps <= 0:
        raise ValueError("Expected a positive rational frame rate")


def validate_comfy_artifact(
    node: Mapping[str, object],
    *,
    mode: Literal["frames", "h264_mp4"],
    frame_count: int,
    fps: Fraction,
    stream: Mp4Evidence | None = None,
) -> PngFrames | Mp4Evidence:
    """Validate outputs[node_id] against an explicit contract, without inspecting media.

    Collection labels are transport details. A direct video needs independent stream
    evidence even when Comfy marks it animated. Never extract frames from a video.
    """
    _check_timing(frame_count, fps)
    if not isinstance(node, Mapping):
        raise ValueError("Invalid output node")
    items = []
    for key in ("images", "videos", "gifs"):
        collection = node.get(key, [])
        if not isinstance(collection, list):
            raise ValueError(f"Invalid {key} collection")
        items.extend(collection)
    if not items:
        raise ValueError("Missing output descriptors")
    paths = tuple(_relative_name(item) for item in items)
    if mode == "h264_mp4":
        if len(paths) != 1 or not paths[0].lower().endswith(".mp4"):
            raise ValueError("Expected one direct MP4")
        if not isinstance(stream, Mp4Evidence) or stream.path != paths[0] or stream.codec != "h264":
            raise ValueError("Missing matching H.264 evidence")
        item = items[0]
        if (
            item.get("format", "mp4") not in ("mp4", "video/mp4", "video/h264-mp4")
            or item.get("codec", "h264") != "h264"
        ):
            raise ValueError("Conflicting MP4 metadata")
        _check_timing(stream.frame_count, stream.fps)
        if (stream.frame_count, stream.fps) != (frame_count, fps):
            raise ValueError("MP4 frame count or rate mismatch")
        return stream

    if mode != "frames" or stream is not None:
        raise ValueError("Incompatible output contract")
    if node.get("animated", False) not in (False, [False]):
        raise ValueError("Expected still PNG frames")
    prefixes = set()
    for path, item in zip(paths, items, strict=True):
        match = re.fullmatch(r"(.*?)([0-9]+)_?\.png", path, re.IGNORECASE)
        if (
            not match
            or item.get("animated", False) is not False
            or item.get("format", "png") not in ("png", "image/png")
        ):
            raise ValueError("Expected numbered still PNG frames")
        prefixes.add(match[1])
    if len(prefixes) != 1:
        raise ValueError("Mixed PNG sequences")
    ordered = natural_frame_order(paths)
    report = reconcile_frame_count(ordered, frame_count)
    if report["status"] != COUNT_MATCH:
        raise ValueError(f"PNG frame count or index mismatch: {report['status']}")
    return PngFrames(tuple(path.as_posix() for path in ordered), Fraction(fps))
