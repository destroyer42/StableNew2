"""Which files beside a video are its frames: the Output index leaves them out and the phone is never sent one.

Comfy saves every frame of a clip as a PNG. Every image under the ``movie_clips`` route is one, and so is an image a
video manifest of its own run folder lists in ``frame_paths`` or names as the clip's poster. Nothing here imports the
Output Library, so its index and the publisher can both use it.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import PureWindowsPath
from typing import Any

from src.state.output_routing import OUTPUT_ROUTE_MOVIE_CLIPS

#: The still formats a frame is saved in. A GIF is a clip's result, not a frame.
FRAME_MIME_TYPES = frozenset({"image/png", "image/jpeg", "image/webp"})


def names_of(values: Any) -> set[str]:
    """The casefolded file names in a manifest's list of paths. The PC wrote them, with either slash."""

    if not isinstance(values, list):
        return set()
    return {
        PureWindowsPath(value).name.casefold()
        for value in values
        if isinstance(value, str) and value
    }


def is_frame_route(top_folder: str) -> bool:
    """Whether every image under this folder of the Output root is a frame (that route's outputs are movies)."""

    return top_folder.casefold() == OUTPUT_ROUTE_MOVIE_CLIPS.casefold()


def recorded_frames(manifest: Mapping[str, Any]) -> set[str]:
    """The frame and poster names a video manifest records; empty for any other manifest."""

    if not manifest.get("video_path"):
        return set()
    posters = [manifest.get("thumbnail_path")]
    artifact = manifest.get("artifact")
    if isinstance(artifact, Mapping):
        posters.append(artifact.get("thumbnail_path"))
    return names_of(manifest.get("frame_paths")) | names_of(posters)
