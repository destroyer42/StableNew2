"""Which files beside a video are its frames: the Output index leaves them out and the phone is never sent one.

Comfy saves every frame of a clip as a PNG. Every image under the ``movie_clips`` route is one, and so is an image a
video manifest of its own run folder lists in ``frame_paths`` or names as the clip's poster. Eight runs that wrote no
manifest are named one by one. Nothing here imports the Output Library, so its index and the publisher can both use it.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import PureWindowsPath
from typing import Any

from src.state.output_routing import OUTPUT_ROUTE_MOVIE_CLIPS

#: The still formats a frame is saved in. A GIF is a clip's result, not a frame.
FRAME_MIME_TYPES = frozenset({"image/png", "image/jpeg", "image/webp"})

#: The frames of eight clip runs of 2026-11-29 (00:56 to 01:19), which wrote no manifest at all, so nothing beside them
#: says what they are. Comfy named each frame of a run with that run's own 32-character id, and only those ids match.
_UNRECORDED_RUNS = (
    "wan_a14b_e4acedc8db85674e078cda7448c7b641",
    "wan_a14b_6c18503603a66b83eb8190ba9ca7764d",
    "wan_a14b_18f656f0f96a51e62ed66d609dd8563e",
    "ltx25_db77827ed44695ddd745ade7b938d83f",
    "wan_a14b_5769f4a9644ced2746329aec9d0f3264",
    "wan_a14b_582e2ec5e42814104f67cf59764e1fe4",
    "wan_a14b_a559a46db5fa5a76809f3e182bbce7ad",
    "ltx25_be51501acb2b864cfe841bf0b03edd5b",
)
_UNRECORDED_FRAME = re.compile(rf"(?:{'|'.join(_UNRECORDED_RUNS)})_\d{{5}}_\.png")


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


def is_unrecorded_run_frame(name: str) -> bool:
    """Whether this file name is a frame of one of the eight runs that recorded nothing."""

    return _UNRECORDED_FRAME.fullmatch(name.casefold()) is not None


def recorded_frames(manifest: Mapping[str, Any]) -> set[str]:
    """The frame and poster names a video manifest records; empty for any other manifest."""

    if not manifest.get("video_path"):
        return set()
    posters = [manifest.get("thumbnail_path")]
    artifact = manifest.get("artifact")
    if isinstance(artifact, Mapping):
        posters.append(artifact.get("thumbnail_path"))
    return names_of(manifest.get("frame_paths")) | names_of(posters)
