"""Saved motion scenes: ordered rows of movements, kept beside the Motion Library (MOTION-SCENE-1).

A scene names its driver clips by content hash and says which frames of each to follow. It holds no path, face or source
picture; ``docs/work_packages/MOTION-SCENE_design.md`` has the record. This file is the only writer of
``<root>/motion_scenes.json`` and follows the library's own rules (``store.py``): complete atomic writes, a corrupt or
newer file refused and left untouched, and records this version cannot read written back as they were. Every call reads
the file again, so the PC and the phone never work from an old copy.
"""

from __future__ import annotations

import json
import math
import re
import threading
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from src.utils.atomic_io import atomic_write_json
from src.video.motion_library.store import (
    LibraryCorruptError,
    LibraryVersionError,
    validate_library_root,
)
from src.video.whole_driver_plan import MAX_JOIN_BLEND_FRAMES

SCENES_NAME: Final = "motion_scenes.json"
SCENES_SCHEMA: Final = "stablenew.motion-scenes"
SCENES_VERSION: Final = 1
MIN_PARTS: Final = 2
_MAX_BYTES: Final = 8 * 1024 * 1024
_MAX_NAME: Final = 120
_MAX_WORDS: Final = 32_768
_SHA: Final = re.compile(r"[0-9a-f]{64}")
_PART_KEYS: Final = frozenset(
    {"sha256", "start_frame", "frames", "fps", "words", "join_blend_frames"}
)
_SCENE_KEYS: Final = frozenset({"scene_id", "name", "created_at", "parts"})
_FILE_KEYS: Final = frozenset({"schema", "version", "scenes", "unparsed"})
#: One writer at a time in this process; each save reads, adds and replaces the whole file.
_LOCK = threading.Lock()


class MotionSceneError(ValueError):
    """A motion scene cannot be saved, read or run; the message is written for the operator."""


@dataclass(frozen=True, slots=True)
class ScenePart:
    """One movement: ``frames`` frames of the clip ``sha256`` from ``start_frame`` on, at the clip's own ``fps``."""

    sha256: str
    frames: int
    fps: float
    words: str = ""
    start_frame: int = 0
    #: Frames dissolved at the join before this part; 0 is a hard cut, and the first part has no join.
    join_blend_frames: int = 0

    def check(self) -> None:
        if not isinstance(self.sha256, str) or not _SHA.fullmatch(self.sha256):
            raise MotionSceneError("A part names its driver clip by its SHA-256.")
        if type(self.frames) is not int or self.frames < 1:
            raise MotionSceneError("A part follows one or more frames.")
        if type(self.start_frame) is not int or self.start_frame < 0:
            raise MotionSceneError("A part starts at frame 0 or later.")
        if (
            isinstance(self.fps, bool)
            or not isinstance(self.fps, int | float)
            or not math.isfinite(self.fps)
            or self.fps <= 0
        ):
            raise MotionSceneError("A part records its clip's frame rate.")
        if not isinstance(self.words, str) or len(self.words) > _MAX_WORDS:
            raise MotionSceneError("A part's words are text of ordinary length.")
        blend = self.join_blend_frames
        if type(blend) is not int or not 0 <= blend <= MAX_JOIN_BLEND_FRAMES:
            raise MotionSceneError(
                f"A part's join blend is 0 (off) to {MAX_JOIN_BLEND_FRAMES} frames."
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "sha256": self.sha256,
            "start_frame": self.start_frame,
            "frames": self.frames,
            "fps": self.fps,
            "words": self.words,
            "join_blend_frames": self.join_blend_frames,
        }

    @classmethod
    def from_dict(cls, data: Any) -> ScenePart:
        if not isinstance(data, Mapping) or set(data) != _PART_KEYS:
            raise MotionSceneError("Malformed motion scene part: missing or unknown fields.")
        part = cls(**data)
        part.check()
        return part


@dataclass(frozen=True, slots=True)
class MotionScene:
    scene_id: str
    name: str
    created_at: str
    parts: tuple[ScenePart, ...]

    def check(self) -> None:
        if not isinstance(self.scene_id, str) or not self.scene_id:
            raise MotionSceneError("A motion scene needs an id.")
        if (
            not isinstance(self.name, str)
            or not self.name.strip()
            or len(self.name) > _MAX_NAME
            or not isinstance(self.created_at, str)
        ):
            raise MotionSceneError(
                f"A motion scene needs a name of at most {_MAX_NAME} characters."
            )
        if len(self.parts) < MIN_PARTS:
            raise MotionSceneError("A motion scene has two or more parts.")
        for part in self.parts:
            part.check()

    def to_dict(self) -> dict[str, Any]:
        return {
            "scene_id": self.scene_id,
            "name": self.name,
            "created_at": self.created_at,
            "parts": [part.to_dict() for part in self.parts],
        }

    @classmethod
    def from_dict(cls, data: Any) -> MotionScene:
        if (
            not isinstance(data, Mapping)
            or set(data) != _SCENE_KEYS
            or not isinstance(data["parts"], list)
        ):
            raise MotionSceneError("Malformed motion scene: missing or unknown fields.")
        scene = cls(
            scene_id=data["scene_id"],
            name=data["name"],
            created_at=data["created_at"],
            parts=tuple(ScenePart.from_dict(part) for part in data["parts"]),
        )
        scene.check()
        return scene


@dataclass(slots=True)
class _File:
    scenes: list[MotionScene] = field(default_factory=list)
    unparsed: list[Any] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)


class MotionSceneStore:
    def __init__(self, root: str | Path) -> None:
        self.path = validate_library_root(root) / SCENES_NAME

    def scenes(self) -> tuple[MotionScene, ...]:
        """The readable scenes, oldest first."""

        return tuple(self._read().scenes)

    def require(self, scene_id: str) -> MotionScene:
        found = self._read()
        for scene in found.scenes:
            if scene.scene_id == scene_id:
                return scene
        if any(
            isinstance(raw, Mapping) and raw.get("scene_id") == scene_id for raw in found.unparsed
        ):
            raise MotionSceneError(
                "This motion scene was saved by a newer StableNew, so it cannot run here. It is kept unchanged."
            )
        raise MotionSceneError("This motion scene is not saved here any more.")

    def save(self, name: str, parts: Sequence[ScenePart], *, scene_id: str = "") -> MotionScene:
        """Add a scene; nothing is written when it is refused. A ``scene_id`` saved before answers that scene."""

        scene = MotionScene(
            scene_id=scene_id or uuid.uuid4().hex,
            name=str(name or "").strip(),
            created_at=datetime.now(UTC).isoformat(timespec="seconds"),
            parts=tuple(parts),
        )
        scene.check()
        with _LOCK:
            found = self._read()
            for kept in found.scenes:
                if scene_id and kept.scene_id == scene_id:
                    return kept
            self.path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_json(
                self.path,
                {
                    **found.extra,
                    "schema": SCENES_SCHEMA,
                    "version": SCENES_VERSION,
                    "scenes": [item.to_dict() for item in (*found.scenes, scene)],
                    "unparsed": found.unparsed,
                },
                indent=2,
                ensure_ascii=False,
            )
        return scene

    def _read(self) -> _File:
        found = _File()
        if not self.path.exists():
            return found
        try:
            if self.path.stat().st_size > _MAX_BYTES:
                raise ValueError("it is unreasonably large")
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise LibraryCorruptError(
                f"The saved motion scenes ({self.path}) are unreadable and were left untouched: {exc}"
            ) from exc
        version = payload.get("version") if isinstance(payload, dict) else None
        if (
            not isinstance(payload, dict)
            or payload.get("schema") != SCENES_SCHEMA
            or type(version) is not int
            or version < 1
            or not isinstance(payload.get("scenes", []), list)
            or not isinstance(payload.get("unparsed", []), list)
        ):
            raise LibraryCorruptError(
                f"{self.path} is not a StableNew motion scene file; it was left untouched."
            )
        if version > SCENES_VERSION:
            raise LibraryVersionError(
                f"The motion scenes were saved by a newer StableNew (version {version}); they were left untouched."
            )
        found.extra = {key: value for key, value in payload.items() if key not in _FILE_KEYS}
        found.unparsed = list(payload.get("unparsed", []))
        seen: set[str] = set()
        for raw in payload.get("scenes", []):
            try:
                scene = MotionScene.from_dict(raw)
            except (MotionSceneError, TypeError):
                found.unparsed.append(raw)
                continue
            if scene.scene_id in seen:
                found.unparsed.append(raw)
                continue
            seen.add(scene.scene_id)
            found.scenes.append(scene)
        return found


__all__ = [
    "MIN_PARTS",
    "SCENES_NAME",
    "MotionScene",
    "MotionSceneError",
    "MotionSceneStore",
    "ScenePart",
]
