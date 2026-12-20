"""REFPACK-PHONE: the phone half of the face-reference unit (PR 1019).

The ``pose_set`` control and section are ``pose_set.py`` (REFPACK-POSE-SET). This module is the ``refpack`` section: the
library pictures by SHA-256 (name is the file name only; the OpenPose library and the ``identity_references`` folder) and
the Face reference default (``identity_unit.DEFAULT_MODEL``, weight 0.8). ``run_pack``'s ``row_units`` names a picture by
digest; ``row_units`` here turns it into a unit before the row's own units. Nothing is downloaded; a digest the library
does not hold is ``choice_unavailable``.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from src.app.phone_control.plan import ActionRefused, Section, SectionSource
from src.conditioning import identity_unit

log = logging.getLogger(__name__)

#: The gateway feature that takes the section and ``run_pack``'s ``row_units``.
FEATURE = "row_units"
MAX_PICTURES = 300
MAX_ROW_UNITS = 20
POSE_PREFIX = "app_made/"

#: Tests replace this with a registry that points at a temporary library.
RegistryFactory = Callable[[], Any]
_registry_factory: RegistryFactory | None = None


def set_registry_factory(factory: RegistryFactory | None) -> None:
    global _registry_factory
    _registry_factory = factory


def _registry() -> Any:
    if _registry_factory is not None:
        return _registry_factory()
    from src.assets import AssetRegistry

    return AssetRegistry()


def pictures() -> list[dict[str, str]]:
    """The library's pictures: ``{name, digest, kind}``; a pose picture is one the app made or any under the library."""

    from src.conditioning.openpose_catalog import cached_listing, refresh_listing

    registry = _registry()
    listing = cached_listing(registry)
    if not listing.entries:
        listing = refresh_listing(registry)
    found = []
    for entry in sorted(listing.entries, key=lambda item: item.identity)[:MAX_PICTURES]:
        found.append(
            {
                "name": entry.identity.rsplit("/", 1)[-1][:120],
                "digest": entry.sha256,
                "kind": "pose" if entry.identity.startswith(POSE_PREFIX) else "library",
                "identity": entry.identity,
            }
        )
    return [*found, *_identity_pictures()]


#: Digest of a reference-folder file by (path, size, mtime), so a refresh reads only what changed.
_DIGESTS: dict[tuple[str, int, int], str] = {}
_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp"})


def _identity_pictures() -> list[dict[str, str]]:
    """The ``identity_references`` folder (state dir): the pictures a face unit reads. Missing folder: none."""

    from src.conditioning.openpose_library import (
        OpenPoseInputError,
        identity_reference_root,
        read_bounded_file,
    )

    try:
        root = identity_reference_root()
        names = sorted(
            path
            for path in root.rglob("*")
            if path.suffix.lower() in _IMAGE_SUFFIXES and path.is_file()
        )[:MAX_PICTURES]
    except OSError:
        return []
    found = []
    for path in names:
        try:
            stat = path.stat()
            key = (str(path), stat.st_size, stat.st_mtime_ns)
            digest = _DIGESTS.get(key)
            if digest is None:
                digest = hashlib.sha256(read_bounded_file(path)).hexdigest()
                _DIGESTS[key] = digest
            identity = path.relative_to(root).as_posix()
        except (OSError, OpenPoseInputError, ValueError):
            continue
        found.append(
            {"name": path.name[:120], "digest": digest, "kind": "face", "identity": identity}
        )
    return found


def _public(items: Sequence[Mapping[str, str]]) -> list[dict[str, str]]:
    """``kind`` is ``face`` for the reference folder, ``pose`` for the app-made set and ``library`` for the rest of the
    OpenPose library; the phone offers a face unit the first and last kinds and a pose unit the library's."""

    found = []
    for item in items:
        base = {"name": item["name"], "digest": item["digest"]}
        found.append({**base, "kind": item["kind"]})
    return found


def section() -> Section:
    return Section(
        "refpack",
        {
            "pictures": _public(pictures()),
            "face": {"model": identity_unit.DEFAULT_MODEL, "weight": identity_unit.DEFAULT_WEIGHT},
        },
    )


def row_units(raw: Any, rows: Sequence[int]) -> dict[int, tuple[dict[str, Any], ...]]:
    """``{row: units}`` from ``[{row, kind, picture}]``: one face unit, then one pose unit, per row. ``picture`` is a
    library SHA-256; an unknown digest, a row outside the run or a repeated kind is refused."""

    if raw in (None, []):
        return {}
    if not isinstance(raw, list) or len(raw) > MAX_ROW_UNITS:
        raise ActionRefused("setting_invalid")
    # A face unit reads the reference folder first; a pose unit only the OpenPose library.
    faces: dict[str, dict[str, str]] = {}
    poses: dict[str, dict[str, str]] = {}
    for item in pictures():
        (faces if item["kind"] == "face" else poses).setdefault(item["digest"], item)
    for digest, item in poses.items():
        faces.setdefault(digest, item)
    found: dict[int, dict[str, dict[str, Any]]] = {}
    for entry in raw:
        if not isinstance(entry, Mapping) or set(entry) != {"row", "kind", "picture"}:
            raise ActionRefused("setting_invalid")
        row, kind, digest = entry["row"], entry["kind"], entry["picture"]
        if type(row) is not int or row not in rows or kind not in ("face", "pose"):
            raise ActionRefused("setting_invalid")
        picture = (
            (faces if kind == "face" else poses).get(digest) if isinstance(digest, str) else None
        )
        if picture is None:
            raise ActionRefused("choice_unavailable")
        if kind in found.setdefault(row, {}):
            raise ActionRefused("setting_invalid")
        if kind == "face":
            unit = identity_unit.new_identity_unit(picture["identity"])
        else:
            from src.gui_v2.controlnet_guidance import new_unit

            unit = new_unit("openpose", asset=picture["identity"])
        found[row][kind] = unit
    return {
        row: tuple(units[kind] for kind in ("face", "pose") if kind in units)
        for row, units in found.items()
    }


def section_sources() -> tuple[SectionSource, ...]:
    return (SectionSource(lambda: (section(),), build_every=60.0, feature=FEATURE),)


__all__ = ["FEATURE", "pictures", "row_units", "section", "section_sources"]
