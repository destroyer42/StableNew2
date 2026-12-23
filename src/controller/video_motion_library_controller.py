"""Motion Library support on the Video Workflow controller (PR-VID-MOTION-LIB-353).

A mixin so ``VideoWorkflowController`` keeps one surface for the Video Workflow tab.  Every call here is a
local catalog operation: nothing queues work, builds a job, starts a runtime or reaches the network.  The
heavy ones (hashing, FFprobe, FFmpeg frame decode) are meant to be called from a worker the view owns.

The library is a catalog of reference media, not a second job store: the canonical History repository is
only *read* (``add_job_to_motion_library``) and the Video Workflow job is still built, previewed and
submitted through the existing controller methods.
"""

from __future__ import annotations

import threading
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from src.video.driving_video_inspection import DrivingVideoInspection, inspect_driving_video
from src.video.follow_clip import source_orientation
from src.video.motion_library.config import (
    load_library_root,
    save_library_root,
    suggested_library_root,
)
from src.video.motion_library.handoff import HandoffPlan, plan_driving_handoff
from src.video.motion_library.harvest import (
    STATUS_REFUSED,
    HarvestOutcome,
    HarvestRequest,
    harvest_motion,
)
from src.video.motion_library.harvest_service import (
    FramePreview,
    HarvestSourceInfo,
    HarvestSourceRef,
    open_harvest_source,
    preview_frames,
)
from src.video.motion_library.harvest_workflow_preview import workflow_timing_lines
from src.video.motion_library.importer import (
    FolderImportReport,
    ImportOutcome,
    import_folder,
    import_history_video,
    import_video,
)
from src.video.motion_library.models import LOCATOR_LINKED, MotionAsset
from src.video.motion_library.ready_made import (
    ReadyMadeRefused,
    ensure_for_job,
    is_ready_made,
)
from src.video.motion_library.relink import RelinkOutcome, relink_asset
from src.video.motion_library.snapshot import LibrarySnapshot, build_snapshot
from src.video.motion_library.store import LibraryError, MotionLibraryStore
from src.video.motion_library.verification import FileCheck, quick_check


class VideoMotionLibraryControllerMixin:
    """Requires ``list_workflow_specs``, ``workflow_record`` and ``_job_service`` on the host controller."""

    # ------------------------------------------------------------------ opening

    def _motion_library_slot(self) -> dict[str, Any]:
        slot = self.__dict__.get("_motion_library_state")
        if slot is None:
            slot = {"lock": threading.Lock(), "store": None, "root": ""}
            self.__dict__["_motion_library_state"] = slot
        return slot

    def motion_library_configured_root(self) -> str:
        return load_library_root()

    def motion_library_suggested_root(self) -> str:
        return str(suggested_library_root())

    def configure_motion_library(self, root: str | Path) -> MotionLibraryStore:
        """Remember an explicit library folder (outside Git) and open it."""

        resolved = save_library_root(root)
        return self._open_motion_library(str(resolved))

    def motion_library(self) -> MotionLibraryStore:
        """The open store for the configured folder; raises ``LibraryError`` when none is configured."""

        root = load_library_root()
        if not root:
            raise LibraryError("No Motion Library folder is configured. Choose one first.")
        return self._open_motion_library(root)

    def _open_motion_library(self, root: str) -> MotionLibraryStore:
        slot = self._motion_library_slot()
        with slot["lock"]:
            if slot["store"] is not None and slot["root"] == root:
                return slot["store"]  # type: ignore[no-any-return]
            store = MotionLibraryStore(root)
            slot["store"], slot["root"] = store, root
            return store

    def motion_library_snapshot(self) -> LibrarySnapshot:
        """What the browser shows (one ``stat`` per asset).  A missing folder or an unopenable library is
        reported inside the snapshot, never raised, so the panel can explain it."""

        root = load_library_root()
        suggested = str(suggested_library_root())
        if not root:
            return LibrarySnapshot(configured=False, suggested_root=suggested)
        try:
            store = self._open_motion_library(root)
            store.reload()
        except (LibraryError, OSError) as exc:
            return LibrarySnapshot(
                configured=True, root=root, suggested_root=suggested, error=str(exc)
            )
        return replace(build_snapshot(store), suggested_root=suggested)

    # ------------------------------------------------------------------ import

    def import_motion_video(
        self,
        path: str | Path,
        *,
        mode: str = LOCATOR_LINKED,
        annotations: Mapping[str, Any] | None = None,
        cancel: threading.Event | None = None,
    ) -> ImportOutcome:
        return import_video(
            self.motion_library(),
            path,
            mode=mode,
            annotations=annotations,
            inspect=lambda p, c: inspect_driving_video(p, cancel=c),
            cancel=cancel,
        )

    def import_motion_folder(
        self,
        folder: str | Path,
        *,
        mode: str = LOCATOR_LINKED,
        annotations: Mapping[str, Any] | None = None,
        cancel: threading.Event | None = None,
    ) -> FolderImportReport:
        return import_folder(
            self.motion_library(),
            folder,
            mode=mode,
            annotations=annotations,
            inspect=lambda p, c: inspect_driving_video(p, cancel=c),
            cancel=cancel,
        )

    def add_job_to_motion_library(
        self,
        job_id: str,
        *,
        mode: str = LOCATOR_LINKED,
        motion_label: str = "",
        motion_achieved: bool | None = None,
        good_for_motion: bool | None = None,
        known_artifacts: str = "",
        reuse_conditions: str = "",
        annotations: Mapping[str, Any] | None = None,
        cancel: threading.Event | None = None,
    ) -> ImportOutcome:
        """Keep one completed job's recorded video as a motion reference.  The job is re-read from the
        canonical repository; nothing is replayed, copied into History or queued."""

        store = self.motion_library()
        repository: Any = getattr(self._job_service(), "history_store", None)  # type: ignore[attr-defined]
        reader = getattr(repository, "get_job", None)
        entry = reader(str(job_id)) if callable(reader) else None
        return import_history_video(
            store,
            entry,
            mode=mode,
            annotations=annotations,
            motion_label=motion_label,
            motion_achieved=motion_achieved,
            good_for_motion=good_for_motion,
            known_artifacts=known_artifacts,
            reuse_conditions=reuse_conditions,
            inspect=lambda p, c: inspect_driving_video(p, cancel=c),
            cancel=cancel,
        )

    # ------------------------------------------------------------------ catalog edits

    def annotate_motion_asset(self, asset_id: str, changes: Mapping[str, Any]) -> MotionAsset:
        return self.motion_library().annotate(asset_id, changes)

    def annotate_motion_origin(self, asset_id: str, changes: Mapping[str, Any]) -> MotionAsset:
        return self.motion_library().update_origin(asset_id, changes)

    def relink_motion_asset(
        self, asset_id: str, new_path: str | Path, cancel: threading.Event | None = None
    ) -> RelinkOutcome:
        return relink_asset(self.motion_library(), asset_id, new_path, cancel=cancel)

    # ------------------------------------------------------------------ read-only inspection

    def motion_asset_quick_check(self, asset_id: str) -> FileCheck:
        """One ``stat``: present / size changed / timestamp moved.  Never hashes."""

        store = self.motion_library()
        asset = store.require(asset_id)
        try:
            return quick_check(asset, store.asset_path(asset))
        except LibraryError as exc:
            return FileCheck("unreadable", str(exc))

    def inspect_motion_asset(
        self, asset_id: str, cancel: threading.Event | None = None
    ) -> DrivingVideoInspection:
        """Bounded facts plus start/middle/end preview frames of the cataloged file (read-only)."""

        store = self.motion_library()
        asset = store.require(asset_id)
        return inspect_driving_video(store.asset_path(asset), cancel=cancel)

    # ------------------------------------------------------------------ handoff

    def plan_motion_library_handoff(
        self,
        asset_id: str,
        workflow_id: str,
        workflow_version: str = "",
        cancel: threading.Event | None = None,
        *,
        start_picture: str = "",
        seconds: float | None = None,
    ) -> HandoffPlan:
        """Verify the clip and check the selected workflow's declared driving-video contract.

        Only describes; the tab fills its own form and the operator still previews and submits.  A
        ready-made movement is first drawn for ``start_picture`` and ``seconds`` and kept in the library."""

        meta: Mapping[str, Any] | None = None
        for spec in self.list_workflow_specs():  # type: ignore[attr-defined]
            if spec.get("workflow_id") == workflow_id and (
                not workflow_version or spec.get("workflow_version") == workflow_version
            ):
                meta = spec
                break
        if meta is None and workflow_version:
            # A version the picker does not list: the Storyboard's continuation workflow is sequence-only.
            try:
                meta = self.workflow_record(workflow_id, workflow_version)  # type: ignore[attr-defined]
            except KeyError:
                pass  # not registered: refused below as no workflow selected
        if is_ready_made(asset_id) and meta is not None:
            try:
                asset_id = self.ready_made_clip(
                    asset_id, meta, source_orientation(Path(start_picture)), seconds, cancel
                )
            except ReadyMadeRefused as refused:
                return HandoffPlan(
                    ok=False,
                    asset_id=asset_id,
                    workflow_id=workflow_id,
                    workflow_version=str(meta.get("workflow_version") or ""),
                    refusal=str(refused),
                )
        return plan_driving_handoff(self.motion_library(), asset_id, meta, cancel=cancel)

    def ready_made_clip(
        self,
        asset_id: str,
        meta: Mapping[str, Any],
        orientation: str,
        seconds: float | None,
        cancel: threading.Event | None = None,
    ) -> str:
        """REFPACK-MOTION-LIB: the library clip of a ready-made movement for this engine, picture shape and length (drawn
        when the library has none).  Raises ``ReadyMadeRefused``."""

        workflow_id, version = str(meta["workflow_id"]), str(meta["workflow_version"])
        spec = self._workflow_registry.get(workflow_id, version)  # type: ignore[attr-defined]
        return ensure_for_job(
            self.motion_library(),
            asset_id,
            spec=spec,
            record=meta,
            orientation=orientation,
            seconds=seconds,
            cancel=cancel,
        ).asset_id

    # ------------------------------------------------------------------ Harvest Motion (PR-VID-MOTION-400)

    def motion_library_ready(self) -> bool:
        """True when a Motion Library folder is configured (a harvest needs somewhere to keep the clip)."""

        return bool(load_library_root())

    def _history_reader(self) -> Any:
        repository: Any = getattr(self._job_service(), "history_store", None)  # type: ignore[attr-defined]
        reader = getattr(repository, "get_job", None)
        return (lambda job_id: reader(str(job_id))) if callable(reader) else None

    def open_harvest_source(
        self, ref: HarvestSourceRef, cancel: threading.Event | None = None
    ) -> HarvestSourceInfo:
        """Hash and probe the exact file and establish its lineage from History/the library.  Read-only; nothing is
        queued, copied or written.  The library need not be configured to look at a video."""

        try:
            store: MotionLibraryStore | None = self.motion_library()
        except (LibraryError, OSError):
            store = None
        return open_harvest_source(ref, store=store, history=self._history_reader(), cancel=cancel)

    def preview_harvest_frames(
        self,
        path: str,
        frames: Any,
        rate: Any,
        cancel: threading.Event | None = None,
        label: str = "Frame",
    ) -> tuple[tuple[FramePreview, ...], tuple[str, ...]]:
        return preview_frames(path, frames, rate, cancel=cancel, label=label)

    def harvest_workflow_timing(
        self, form: Any, window_frames: int, rate: Any, convert: bool
    ) -> tuple[str, ...]:
        """Advisory: what Prepare Motion Source would consume of this window for the form's selected workflow."""

        try:
            spec = self._njr_builder.spec_for(form)  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 - an unknown workflow only means no preview
            spec = None
        return workflow_timing_lines(
            spec,
            (form or {}).get("frame_count") if hasattr(form or {}, "get") else None,
            window_frames=window_frames,
            rate=rate,
            convert_to_workflow_rate=convert,
        )

    def harvest_motion_window(
        self, request: HarvestRequest, cancel: threading.Event | None = None
    ) -> HarvestOutcome:
        """Cut one action window into the Motion Library (offline asset operation; no job, no runtime)."""

        try:
            store = self.motion_library()
        except (LibraryError, OSError) as exc:
            return HarvestOutcome(STATUS_REFUSED, str(exc), "library_unavailable")
        return harvest_motion(store, request, cancel=cancel)


__all__ = ["VideoMotionLibraryControllerMixin"]
