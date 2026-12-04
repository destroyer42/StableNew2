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

RC-0 (RECIPES-3): every write happens under the profile directory's lock (``store.state``); a save may name the
revision it read (``RecipeChanged`` when another writer got there first) and never recreates a deleted recipe
(``RecipeGone``); a delete moves the recipe, every revision, to ``archive/video/<id>__<time>/`` where ``restore`` finds
it; a list reads each recipe's newest revision only, from a cache of the immutable revision files. The one write path
the desktop and the phone share is ``src.app.clip_recipe_library``.
"""

from __future__ import annotations

import copy
import json
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.generation_profiles.contract import ProfileError, validate_phone_values
from src.generation_profiles.store import (
    GenerationProfileStore,
    ProfileStoreError,
    RecipeChanged,
    RecipeGone,
)
from src.utils.atomic_io import atomic_publish_json

SCHEMA_VERSION = 1
KIND_VIDEO = "video"
#: The clip forms a recipe may be saved for.
VIDEO_TARGETS = ("make_video", "rerun_clip", "continue_clip")
NAME_MAX = 60
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_REVISION_RE = re.compile(r"^r(\d{4,})\.json$")
#: Parsed revision files by path, kept while the file's size and time are as they were (a revision is immutable).
_PARSED: dict[str, tuple[int, int, VideoRecipe]] = {}
_PARSED_MAX = 8192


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


@dataclass(frozen=True)
class ArchivedRecipe:
    """A deleted clip recipe waiting in the archive (RC-0): every revision is still there."""

    entry_id: str
    recipe_id: str
    deleted_at: str
    surface: str
    receipt: str
    #: The newest readable revision (``None`` when no revision file could be read).
    latest: VideoRecipe | None
    revisions: int


class VideoRecipeShelf:
    """Clip recipes in a ``GenerationProfileStore``'s directory, kept by its rules."""

    def __init__(self, store: GenerationProfileStore) -> None:
        self._store = store

    @property
    def store(self) -> GenerationProfileStore:
        return self._store

    def _base(self) -> Path:
        return self._store.root / "profiles" / KIND_VIDEO

    def _directory(self, recipe_id: str) -> Path:
        if not _ID_RE.match(recipe_id):
            raise ProfileError(f"'{recipe_id}' is not a storable clip recipe id")
        return self._base() / recipe_id

    # ------------------------------------------------------------------ reading

    def _parse(self, path: Path) -> VideoRecipe:
        """One revision file, from the cache while its size and time are unchanged."""

        info = path.stat()
        key = str(path)
        cached = _PARSED.get(key)
        if cached is not None and cached[0] == info.st_mtime_ns and cached[1] == info.st_size:
            return cached[2]
        with path.open(encoding="utf-8") as handle:
            recipe = VideoRecipe.from_dict(json.load(handle))
        if len(_PARSED) >= _PARSED_MAX:
            _PARSED.pop(next(iter(_PARSED)), None)
        _PARSED[key] = (info.st_mtime_ns, info.st_size, recipe)
        return recipe

    def _numbered(self, directory: Path) -> list[tuple[int, Path]]:
        """The revision files of a directory by name, newest first (not read)."""

        if not directory.is_dir():
            return []
        found = [
            (int(match.group(1)), path)
            for path in directory.iterdir()
            if (match := _REVISION_RE.match(path.name))
        ]
        return sorted(found, key=lambda item: item[0], reverse=True)

    def _read(self, directory: Path, recipe_id: str, number: int, path: Path) -> VideoRecipe | None:
        try:
            recipe = self._parse(path)
            if recipe.recipe_id != recipe_id or recipe.revision != number:
                raise ProfileError("file name and content disagree")
            return recipe
        except (OSError, ValueError, ProfileError) as exc:
            self._store._note(f"skipped {KIND_VIDEO}/{recipe_id}/{path.name}: {exc}")
            return None

    def _revisions_in(self, directory: Path, recipe_id: str) -> list[VideoRecipe]:
        found = [
            recipe
            for number, path in self._numbered(directory)
            if (recipe := self._read(directory, recipe_id, number, path)) is not None
        ]
        return sorted(found, key=lambda item: item.revision)

    def _latest_in(self, directory: Path, recipe_id: str) -> VideoRecipe | None:
        for number, path in self._numbered(directory):
            recipe = self._read(directory, recipe_id, number, path)
            if recipe is not None:
                return recipe
        return None

    def revisions(self, recipe_id: str) -> list[VideoRecipe]:
        """Valid revisions, oldest first; a malformed file is skipped and reported, as profiles are."""

        try:
            directory = self._directory(recipe_id)
        except ProfileError:
            return []
        return self._revisions_in(directory, recipe_id)

    def latest(self, recipe_id: str) -> VideoRecipe | None:
        """The newest valid revision, reading only as many files as it takes to find it."""

        try:
            directory = self._directory(recipe_id)
        except ProfileError:
            return None
        return self._latest_in(directory, recipe_id)

    def load(self, recipe_id: str, revision: int | None = None) -> VideoRecipe | None:
        if revision is None:
            return self.latest(recipe_id)
        history = self.revisions(recipe_id)
        return next((item for item in history if item.revision == revision), None)

    def list_latest(self) -> list[VideoRecipe]:
        base = self._base()
        if not base.is_dir():
            return []
        latest = []
        for directory in sorted(base.iterdir()):
            if directory.is_dir() and _ID_RE.match(directory.name):
                newest = self._latest_in(directory, directory.name)
                if newest is not None:
                    latest.append(newest)
        return latest

    def scan(self) -> dict[str, int]:
        """Each recipe directory and the number of its newest revision file, from names alone (nothing is read).

        A reader keeps what it built from ``(id, number)`` pairs: a revision file never changes.
        """

        base = self._base()
        if not base.is_dir():
            return {}
        found: dict[str, int] = {}
        for directory in base.iterdir():
            if directory.is_dir() and _ID_RE.match(directory.name):
                numbers = [
                    int(m.group(1))
                    for entry in directory.iterdir()
                    if (m := _REVISION_RE.match(entry.name))
                ]
                found[directory.name] = max(numbers, default=0)
        return found

    def find_by_receipt(self, receipt: str) -> VideoRecipe | None:
        """The revision a request with this receipt wrote, in whichever revision of whichever recipe it is."""

        if not receipt:
            return None
        base = self._base()
        if not base.is_dir():
            return None
        for directory in sorted(base.iterdir()):
            if not directory.is_dir() or not _ID_RE.match(directory.name):
                continue
            for recipe in reversed(self._revisions_in(directory, directory.name)):
                if recipe.provenance.get("receipt") == receipt:
                    return recipe
        return None

    # ------------------------------------------------------------------ writing

    def save(
        self,
        name: str,
        target: str,
        values: Mapping[str, Any],
        *,
        settings_version: int = 1,
        recipe_id: str | None = None,
        provenance: Mapping[str, Any] | None = None,
        expected_revision: int | None = None,
    ) -> VideoRecipe:
        """A new clip recipe, or the next revision of ``recipe_id``; the revision written before is never touched.

        Under the directory's lock: ``recipe_id`` must still be stored (``RecipeGone``: a save never brings a deleted
        recipe back), ``expected_revision`` must be its newest (``RecipeChanged``), and a ``provenance`` receipt a
        revision already carries returns that revision instead of writing another.
        """

        state = self._store.state
        with state.lock:
            receipt = str((provenance or {}).get("receipt") or "")
            replayed = self.find_by_receipt(receipt)
            if replayed is not None:
                return replayed
            revision = 1
            if recipe_id is not None:
                directory = self._directory(recipe_id)
                if not directory.is_dir():
                    raise RecipeGone(f"{recipe_id} is no longer stored; it was not recreated.")
                newest = self._latest_in(directory, recipe_id)
                if newest is None:
                    raise ProfileStoreError(
                        f"{recipe_id} has stored files but no valid revision; it was not overwritten."
                    )
                if expected_revision is not None and newest.revision != expected_revision:
                    raise RecipeChanged(
                        f"{recipe_id} is at revision {newest.revision}, not {expected_revision}."
                    )
                numbers = [number for number, _path in self._numbered(directory)]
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
        state.wrote()
        return recipe

    def archive(
        self,
        recipe_id: str,
        *,
        expected_revision: int | None = None,
        surface: str = "",
        receipt: str = "",
    ) -> ArchivedRecipe | None:
        """Move the recipe, every revision, to the archive. ``None`` when it is not stored.

        ``expected_revision`` is the newest revision the deleter saw (``RecipeChanged`` when it is not).
        """

        state = self._store.state
        with state.lock:
            directory = self._directory(recipe_id)
            if not directory.is_dir():
                return None
            if expected_revision is not None:
                newest = self._latest_in(directory, recipe_id)
                if newest is not None and newest.revision != expected_revision:
                    raise RecipeChanged(
                        f"{recipe_id} is at revision {newest.revision}, not {expected_revision}."
                    )
            moved = self._store.archive_profile(
                KIND_VIDEO, recipe_id, surface=surface, receipt=receipt
            )
            if moved is None:
                return None
            entry = self._entry(moved)
        state.wrote()
        return entry

    def delete(
        self,
        recipe_id: str,
        *,
        expected_revision: int | None = None,
        surface: str = "",
        receipt: str = "",
    ) -> bool:
        """Archive the recipe (nothing is purged); whether there was one."""

        return (
            self.archive(
                recipe_id, expected_revision=expected_revision, surface=surface, receipt=receipt
            )
            is not None
        )

    def _entry(self, directory: Path) -> ArchivedRecipe:
        marker: Any = {}
        try:
            with (directory / "deleted.json").open(encoding="utf-8") as handle:
                marker = json.load(handle)
        except (OSError, ValueError):
            marker = {}
        marker = marker if isinstance(marker, dict) else {}
        recipe_id = str(marker.get("profile_id") or directory.name.rsplit("__", 1)[0])
        history = self._revisions_in(directory, recipe_id)
        return ArchivedRecipe(
            entry_id=directory.name,
            recipe_id=recipe_id,
            deleted_at=str(marker.get("deleted_at") or ""),
            surface=str(marker.get("surface") or ""),
            receipt=str(marker.get("receipt") or ""),
            latest=history[-1] if history else None,
            revisions=len(history),
        )

    def deleted(self) -> list[ArchivedRecipe]:
        """The deleted recipes, newest deletion first."""

        return [self._entry(Path(item["path"])) for item in self._store.archived(KIND_VIDEO)]

    def archived_by_receipt(self, receipt: str) -> ArchivedRecipe | None:
        """The archive entry a delete with this receipt made, so a replayed delete is answered."""

        if not receipt:
            return None
        for item in self._store.archived(KIND_VIDEO):
            if item["receipt"] == receipt:
                return self._entry(Path(item["path"]))
        return None

    def restore(self, entry_id: str) -> VideoRecipe | None:
        """Move an archived recipe back with every revision as it was; its newest revision.

        ``RecipeGone`` when the entry is not in the archive; ``ProfileStoreError`` when its id is in use again.
        """

        recipe_id = self._store.restore_archived(KIND_VIDEO, entry_id)
        return self.latest(recipe_id)


__all__ = [
    "KIND_VIDEO",
    "VIDEO_TARGETS",
    "ArchivedRecipe",
    "RecipeChanged",
    "RecipeGone",
    "VideoRecipe",
    "VideoRecipeShelf",
]
