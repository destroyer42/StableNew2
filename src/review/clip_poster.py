"""The still a clip's own run already saved, for a small picture of it. Tk-free; reads manifests, decodes nothing."""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from pathlib import Path, PureWindowsPath
from typing import Any

#: A video manifest is small; anything larger is not read.
_MANIFEST_LIMIT = 4 * 1024 * 1024


def _manifests(clip: Path) -> Iterator[Mapping[str, Any]]:
    """The manifests beside ``clip``, the one with its own name first."""

    folder = clip.parent / "manifests"
    named = folder / f"{clip.stem}.json"
    for path in (named, *(other for other in sorted(folder.glob("*.json")) if other != named)):
        try:
            if path.stat().st_size > _MANIFEST_LIMIT:
                continue
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            continue
        if isinstance(payload, Mapping):
            yield payload


def _names_clip(manifest: Mapping[str, Any], name: str) -> bool:
    videos = manifest.get("video_paths")
    listed = [manifest.get("video_path"), *(videos if isinstance(videos, list) else ())]
    return any(
        isinstance(value, str) and PureWindowsPath(value).name.casefold() == name
        for value in listed
    )


def clip_poster(clip: Path) -> Path | None:
    """The poster (or first saved frame) the manifest of ``clip`` records, while that file exists; else ``None``.

    ``clip`` is where the run published it: a Discard moves the clip but not its manifest.
    """

    name = clip.name.casefold()
    for manifest in _manifests(clip):
        if not _names_clip(manifest, name):
            continue
        artifact = manifest.get("artifact")
        frames = manifest.get("frame_paths")
        for value in (
            manifest.get("thumbnail_path"),
            artifact.get("thumbnail_path") if isinstance(artifact, Mapping) else None,
            frames[0] if isinstance(frames, list) and frames else None,
        ):
            if not isinstance(value, str) or not value:
                continue
            for found in (Path(value), clip.parent / PureWindowsPath(value).name):
                if found.is_file():
                    return found
    return None


__all__ = ["clip_poster"]
