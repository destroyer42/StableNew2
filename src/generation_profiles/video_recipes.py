"""Clip recipes beside the Custom generation profiles (PHONE-CONTROL P5, design section 6).

Generation profiles are image-only, so a clip recipe is one more kind next to them, not a parallel store: the same
per-user directory, the same layout and the same rule that a revision is immutable once written::

    profiles/video/<recipe id>/r0001.json   one immutable file per revision

A clip recipe holds the clip settings a phone sheet sends (engine id, length in seconds, motion preset, motion words,
prompt, seed policy, smoothing) under the target it was saved for. Built-in motion presets stay built-in; a recipe
only names one. Nothing here queues, compiles or validates against an engine list: the phone layer checks the values
against the clip settings when it saves and when a recipe is used.

Another feature (a motion-prompt picker, say) reads and writes here through ``GenerationProfileService.video_recipes``:
``list_latest()``, ``load(id, revision)``, ``save(name, target, values, settings_version=1, recipe_id=None,
provenance=...)`` and ``delete(id)``. A saved motion prompt is a clip recipe for ``make_video`` (or ``rerun_clip``)
whose ``values`` hold ``motion`` and, optionally, ``preset``; keys are the clip sheets' own (``clip_sets``) and values
are plain scalars. ``provenance`` is the caller's own small mapping (``surface``: ``phone`` or ``desktop`` decides the
``recipes`` section's ``source``; other keys, such as where a prompt came from, are kept as written). Such a recipe
appears in the phone's ``recipes`` section and fills the clip sheets like any other.
"""

from __future__ import annotations

import copy
import json
import re
import shutil
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.generation_profiles.contract import ProfileError, validate_phone_values
from src.generation_profiles.store import GenerationProfileStore, ProfileStoreError
from src.utils.atomic_io import atomic_publish_json

SCHEMA_VERSION = 1
KIND_VIDEO = "video"
#: The clip forms a recipe may be saved for.
VIDEO_TARGETS = ("make_video", "rerun_clip", "continue_clip")
NAME_MAX = 60
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_REVISION_RE = re.compile(r"^r(\d{4,})\.json$")


def _whole(value: Any, label: str) -> int:
    if type(value) is not int:
        raise ProfileError(f"{label} must be a whole number")
    return value


def _name(value: Any) -> str:
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= NAME_MAX:
        raise ProfileError(f"a clip recipe needs a name of 1 to {NAME_MAX} characters")
    return value.strip()


@dataclass(frozen=True)
class VideoRecipe:
    """One immutable revision of a clip recipe."""

    recipe_id: str
    revision: int
    name: str
    target: str
    values: Mapping[str, Any]
    settings_version: int = 1
    provenance: Mapping[str, Any] = field(default_factory=dict)
    created_at: str = ""
    schema_version: int = SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version != SCHEMA_VERSION:
            raise ProfileError(f"unsupported clip recipe schema {self.schema_version}")
        if not _ID_RE.match(self.recipe_id):
            raise ProfileError("a clip recipe id must be a plain token")
        if type(self.revision) is not int or self.revision < 1:
            raise ProfileError("revision must be a positive whole number")
        if type(self.settings_version) is not int or self.settings_version < 1:
            raise ProfileError("settings_version must be a positive whole number")
        if self.target not in VIDEO_TARGETS:
            raise ProfileError(f"'{self.target}' is not a clip form")
        object.__setattr__(self, "name", _name(self.name))
        object.__setattr__(self, "values", validate_phone_values(self.values))
        if not isinstance(self.provenance, Mapping):
            raise ProfileError("provenance must be an object")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "kind": KIND_VIDEO,
            "recipe_id": self.recipe_id,
            "revision": self.revision,
            "name": self.name,
            "target": self.target,
            "values": dict(self.values),
            "settings_version": self.settings_version,
            "provenance": copy.deepcopy(dict(self.provenance)),
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: Any) -> VideoRecipe:
        if not isinstance(data, Mapping) or data.get("kind") != KIND_VIDEO:
            raise ProfileError("not a clip recipe")
        values = data.get("values")
        provenance = data.get("provenance", {})
        if not isinstance(values, Mapping) or not isinstance(provenance, Mapping):
            raise ProfileError("values and provenance must be objects")
        return cls(
            recipe_id=str(data.get("recipe_id") or ""),
            revision=_whole(data.get("revision"), "revision"),
            name=_name(data.get("name")),
            target=str(data.get("target") or ""),
            values=dict(values),
            settings_version=_whole(data.get("settings_version", 1), "settings_version"),
            provenance=copy.deepcopy(dict(provenance)),
            created_at=str(data.get("created_at") or ""),
            schema_version=_whole(data.get("schema_version"), "schema_version"),
        )


class VideoRecipeShelf:
    """Clip recipes in a ``GenerationProfileStore``'s directory, kept by its rules."""

    def __init__(self, store: GenerationProfileStore) -> None:
        self._store = store

    def _directory(self, recipe_id: str) -> Path:
        if not _ID_RE.match(recipe_id):
            raise ProfileError(f"'{recipe_id}' is not a storable clip recipe id")
        return self._store.root / "profiles" / KIND_VIDEO / recipe_id

    def revisions(self, recipe_id: str) -> list[VideoRecipe]:
        """Valid revisions, oldest first; a malformed file is skipped and reported, as profiles are."""

        try:
            directory = self._directory(recipe_id)
        except ProfileError:
            return []
        if not directory.is_dir():
            return []
        found: dict[int, VideoRecipe] = {}
        for path in sorted(directory.iterdir()):
            match = _REVISION_RE.match(path.name)
            if not match:
                continue
            try:
                with path.open(encoding="utf-8") as handle:
                    recipe = VideoRecipe.from_dict(json.load(handle))
                if recipe.recipe_id != recipe_id or recipe.revision != int(match.group(1)):
                    raise ProfileError("file name and content disagree")
                found[recipe.revision] = recipe
            except (OSError, ValueError, ProfileError) as exc:
                self._store._note(f"skipped {KIND_VIDEO}/{recipe_id}/{path.name}: {exc}")
        return [found[number] for number in sorted(found)]

    def load(self, recipe_id: str, revision: int | None = None) -> VideoRecipe | None:
        history = self.revisions(recipe_id)
        if not history:
            return None
        if revision is None:
            return history[-1]
        return next((item for item in history if item.revision == revision), None)

    def list_latest(self) -> list[VideoRecipe]:
        base = self._store.root / "profiles" / KIND_VIDEO
        if not base.is_dir():
            return []
        latest = []
        for directory in sorted(base.iterdir()):
            if directory.is_dir():
                history = self.revisions(directory.name)
                if history:
                    latest.append(history[-1])
        return latest

    def save(
        self,
        name: str,
        target: str,
        values: Mapping[str, Any],
        *,
        settings_version: int = 1,
        recipe_id: str | None = None,
        provenance: Mapping[str, Any] | None = None,
    ) -> VideoRecipe:
        """A new clip recipe, or the next revision of ``recipe_id``; the revision written before is never touched."""

        revision = 1
        if recipe_id is not None:
            history = self.revisions(recipe_id)
            directory = self._directory(recipe_id)
            if not history and directory.is_dir():
                raise ProfileStoreError(
                    f"{recipe_id} has stored files but no valid revision; it was not overwritten."
                )
            numbers = [
                int(m.group(1))
                for p in (directory.iterdir() if directory.is_dir() else ())
                if (m := _REVISION_RE.match(p.name))
            ]
            revision = max(numbers, default=0) + 1
        recipe = VideoRecipe(
            recipe_id=recipe_id or f"clip-{uuid.uuid4().hex[:12]}",
            revision=revision,
            name=name,
            target=target,
            values=dict(values),
            settings_version=settings_version,
            provenance={**dict(provenance or {}), "owner": "operator"},
            created_at=self._store.now(),
        )
        path = self._directory(recipe.recipe_id) / f"r{recipe.revision:04d}.json"
        try:
            atomic_publish_json(path, recipe.to_dict(), indent=2, ensure_ascii=False)
        except (OSError, TypeError, ValueError) as exc:
            raise ProfileStoreError(f"Could not save the clip recipe: {exc}") from exc
        return recipe

    def delete(self, recipe_id: str) -> bool:
        directory = self._directory(recipe_id)
        if not directory.is_dir():
            return False
        try:
            shutil.rmtree(directory)
        except OSError as exc:
            raise ProfileStoreError(f"Could not delete {recipe_id}: {exc}") from exc
        return True


__all__ = [
    "KIND_VIDEO",
    "VIDEO_TARGETS",
    "VideoRecipe",
    "VideoRecipeShelf",
]
