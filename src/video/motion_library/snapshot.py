"""A point-in-time, read-only view of the catalog for the browser (PR-VID-MOTION-LIB-353).

Building a snapshot costs one ``stat`` per asset (presence, size, timestamp) and never hashes, decodes or
spawns a process, so the browser can refresh it freely.  It is plain data: the GUI filters and sorts it
locally while the operator types.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field

from src.video.motion_library.models import MotionAsset
from src.video.motion_library.ready_made import ready_made_assets
from src.video.motion_library.store import LibraryError, MotionLibraryStore
from src.video.motion_library.variants import VariantRef, group_variants
from src.video.motion_library.verification import FILE_UNREADABLE, FileCheck, quick_check


@dataclass(frozen=True, slots=True)
class LibrarySnapshot:
    configured: bool
    root: str = ""
    suggested_root: str = ""
    assets: tuple[MotionAsset, ...] = ()
    checks: Mapping[str, FileCheck] = field(default_factory=dict)
    thumbnails: Mapping[str, str] = field(default_factory=dict)
    #: The safely resolved file of each asset the in-app preview may play.
    media_paths: Mapping[str, str] = field(default_factory=dict)
    #: For a converted clip: whether its original animation file is still where it was recorded (one ``stat``).
    derivation_sources: Mapping[str, bool] = field(default_factory=dict)
    #: For a harvested clip: whether a file still exists where its original was recorded (one ``stat``; the bytes are not
    #: re-verified, and a missing original never affects the clip, which verifies on its own).
    harvest_sources: Mapping[str, bool] = field(default_factory=dict)
    #: PR-VID-MOTION-430: other catalog clips rendered from the same movement under the same parameters, per asset id.
    variants: Mapping[str, tuple[VariantRef, ...]] = field(default_factory=dict)
    issues: tuple[str, ...] = ()
    #: REFPACK-MOTION-LIB: the movements the app can draw; offers, not files (``ready_made``).
    ready_made: tuple[MotionAsset, ...] = ()
    revision: int = 0
    #: A refusal to open the library at all (corrupt or newer manifest, unusable folder).
    error: str = ""


def build_snapshot(store: MotionLibraryStore) -> LibrarySnapshot:
    assets = store.assets()
    checks: dict[str, FileCheck] = {}
    thumbnails: dict[str, str] = {}
    media_paths: dict[str, str] = {}
    derivation_sources: dict[str, bool] = {}
    harvest_sources: dict[str, bool] = {}
    for asset in assets:
        if asset.harvest is not None:
            try:
                harvest_sources[asset.asset_id] = bool(
                    asset.harvest.original_path and os.path.isfile(asset.harvest.original_path)
                )
            except OSError:
                harvest_sources[asset.asset_id] = False
        if asset.derivation is not None:
            try:
                derivation_sources[asset.asset_id] = bool(
                    asset.derivation.source_path and os.path.isfile(asset.derivation.source_path)
                )
            except OSError:
                derivation_sources[asset.asset_id] = False
        try:
            path = store.asset_path(asset)
            media_paths[asset.asset_id] = str(path)
            checks[asset.asset_id] = quick_check(asset, path)
        except LibraryError as exc:
            checks[asset.asset_id] = FileCheck(FILE_UNREADABLE, str(exc))
        thumb = store.thumbnail_path(asset)
        if thumb is not None and thumb.is_file():
            thumbnails[asset.asset_id] = str(thumb)
    groups = group_variants(assets)
    variants: dict[str, tuple[VariantRef, ...]] = {}
    for group in groups.values():
        for member in group.members:
            variants[member.asset_id] = tuple(
                m for m in group.members if m.asset_id != member.asset_id
            )
    issues = list(store.report.issues)
    if store.report.orphan_files:
        issues.append(
            f"{len(store.report.orphan_files)} copied file(s) in the library folder have no catalog record "
            "and were left untouched."
        )
    return LibrarySnapshot(
        configured=True,
        root=str(store.root),
        assets=assets,
        checks=checks,
        thumbnails=thumbnails,
        media_paths=media_paths,
        derivation_sources=derivation_sources,
        harvest_sources=harvest_sources,
        variants=variants,
        issues=tuple(issues),
        ready_made=ready_made_assets(),
        revision=store.revision,
    )


__all__ = ["LibrarySnapshot", "build_snapshot"]
