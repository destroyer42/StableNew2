# Subsystem: Learning
# Role: Durable store for discovered-review experiments and scan index.

"""DiscoveredReviewStore — persists groups, items, and the scan index.

Directory layout under root:
    discovered_experiments/
        <group_id>/
            meta.json          — group metadata (no items)
            items.json         — list of DiscoveredReviewItem dicts
            review_state.json  — per-item rating state (mirrors items ratings)
        scan_index.json        — OutputScanIndexEntry records keyed by artifact_path
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

from src.controller.content_visibility_resolver import normalize_content_visibility_payload
from src.curation.curation_manifest import build_selection_event_block
from src.curation.models import SelectionEvent
from src.learning.discovered_review_models import (
    RATING_UNRATED,
    STATUS_CLOSED,
    STATUS_IGNORED,
    STATUS_IN_REVIEW,
    STATUS_WAITING_REVIEW,
    VALID_STATUSES,
    DiscoveredReviewExperiment,
    DiscoveredReviewHandle,
    OutputScanIndexEntry,
    _utc_now_iso,
)
from src.state.output_routing import resolve_output_artifact_path
from src.utils.atomic_io import atomic_write_text
from src.utils.file_cache import FileCache

logger = logging.getLogger(__name__)
REPO_ROOT = Path(__file__).resolve().parents[2]
OUTPUT_ROOT = REPO_ROOT / "output"

_SCAN_INDEX_FILE = "scan_index.json"
_GROUPS_DIR = "discovered_experiments"
_SELECTION_EVENTS_FILE = "selection_events.json"

#: What listing needs from each group's files: the parsed ``meta.json``, and the item count and paths.
_METAS = FileCache()
_ITEMS = FileCache()


class DiscoveredReviewStore:
    """Persist and query discovered-review experiments.

    All paths are rooted at *root* which defaults to ``data/learning``.
    """

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)
        self._groups_root = self.root / _GROUPS_DIR
        self._scan_index_path = self._groups_root / _SCAN_INDEX_FILE
        self._groups_root.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # Group CRUD
    # ------------------------------------------------------------------

    def save_group(self, experiment: DiscoveredReviewExperiment) -> None:
        """Persist meta, items, and review_state for *experiment*."""
        group_dir = self._groups_root / experiment.group_id
        group_dir.mkdir(parents=True, exist_ok=True)

        experiment.updated_at = _utc_now_iso()
        self._write_json(group_dir / "meta.json", experiment.to_meta_dict())
        items_payload = experiment.to_items_list()
        for item in items_payload:
            extra_fields = dict(item.get("extra_fields") or {})
            extra_fields["content_visibility"] = normalize_content_visibility_payload(
                extra_fields.get("content_visibility")
            )
            item["extra_fields"] = extra_fields
        self._write_json(group_dir / "items.json", items_payload)

        review_state = {
            item.item_id: {
                "rating": item.rating,
                "rating_notes": item.rating_notes,
                "rated_at": item.rated_at,
            }
            for item in experiment.items
        }
        self._write_json(group_dir / "review_state.json", review_state)

    def load_group(self, group_id: str) -> DiscoveredReviewExperiment | None:
        """Load the full experiment or return *None* if it doesn't exist."""
        group_dir = self._groups_root / group_id
        meta_path = group_dir / "meta.json"
        items_path = group_dir / "items.json"
        if not meta_path.exists():
            return None
        meta = self._read_json(meta_path) or {}
        items = self._read_json(items_path) or []

        repaired_paths = False
        availability_changed = False

        # Merge persisted review state into items
        review_state: dict[str, Any] = self._read_json(group_dir / "review_state.json") or {}
        for item_dict in items:
            iid = str(item_dict.get("item_id") or "")
            state = review_state.get(iid)
            if state:
                item_dict["rating"] = state.get("rating", RATING_UNRATED)
                item_dict["rating_notes"] = state.get("rating_notes", "")
                item_dict["rated_at"] = state.get("rated_at", "")
            extra_fields = dict(item_dict.get("extra_fields") or {})
            extra_fields["content_visibility"] = normalize_content_visibility_payload(
                extra_fields.get("content_visibility")
            )
            item_dict["extra_fields"] = extra_fields
            resolved_artifact = self._repair_output_path(str(item_dict.get("artifact_path") or ""))
            if resolved_artifact and resolved_artifact != str(item_dict.get("artifact_path") or ""):
                item_dict["artifact_path"] = resolved_artifact
                repaired_paths = True
            artifact_path = Path(str(item_dict.get("artifact_path") or ""))
            if artifact_path.is_file():
                if extra_fields.pop("artifact_unavailable_reason", None) is not None:
                    availability_changed = True
                if extra_fields.get("artifact_availability") != "available":
                    extra_fields["artifact_availability"] = "available"
                    availability_changed = True
            else:
                if extra_fields.get("artifact_availability") != "missing":
                    extra_fields["artifact_availability"] = "missing"
                    availability_changed = True
                if (
                    extra_fields.get("artifact_unavailable_reason")
                    != "artifact file is unavailable"
                ):
                    extra_fields["artifact_unavailable_reason"] = "artifact file is unavailable"
                    availability_changed = True
            item_dict["extra_fields"] = extra_fields
            resolved_manifest = self._repair_output_path(str(item_dict.get("manifest_path") or ""))
            if resolved_manifest and resolved_manifest != str(item_dict.get("manifest_path") or ""):
                item_dict["manifest_path"] = resolved_manifest
                repaired_paths = True

        experiment = DiscoveredReviewExperiment.from_meta_and_items(meta, items)
        if repaired_paths or availability_changed:
            self.save_group(experiment)
        return experiment

    def delete_group(self, group_id: str) -> bool:
        """Remove all files for *group_id*. Returns True if anything was removed."""
        import shutil

        group_dir = self._groups_root / group_id
        if group_dir.exists():
            shutil.rmtree(group_dir, ignore_errors=True)
            _METAS.forget(group_dir / "meta.json")
            _ITEMS.forget(group_dir / "items.json")
            return True
        return False

    def prune_missing_scanner_items(self, *, include_legacy: bool = False) -> dict[str, int]:
        """Remove missing items only from scanner-owned (optionally legacy) groups.

        Files and manifests are never touched.  A group that becomes empty is
        removed with its scanner review state, and its index references are
        discarded atomically with the next index write.
        """
        counts = {
            "groups_examined": 0,
            "missing_items": 0,
            "groups_removed": 0,
            "index_entries_removed": 0,
        }
        removable_origins = {"filesystem_scan"}
        if include_legacy:
            removable_origins.add("legacy_unknown")
        removed_groups: set[str] = set()
        for group_id in sorted(self.list_group_ids()):
            exp = self.load_group(group_id)
            if exp is None or exp.origin not in removable_origins:
                continue
            counts["groups_examined"] += 1
            retained = [item for item in exp.items if Path(item.artifact_path).is_file()]
            counts["missing_items"] += len(exp.items) - len(retained)
            if len(retained) == len(exp.items):
                continue
            if retained:
                exp.items = retained
                self.save_group(exp)
            else:
                self.delete_group(exp.group_id)
                removed_groups.add(exp.group_id)
                counts["groups_removed"] += 1
        index = self.load_scan_index()
        for path, entry in list(index.items()):
            if (not Path(path).is_file()) or entry.group_id in removed_groups:
                del index[path]
                counts["index_entries_removed"] += 1
        self.save_scan_index(index)
        return counts

    def preview_missing_cleanup(self) -> dict[str, int]:
        """Count stale references without mutating groups, images, or manifests."""
        counts = {
            "scanner_missing_items": 0,
            "legacy_missing_items": 0,
            "zero_available_groups": 0,
            "affected_scan_index_entries": 0,
        }
        for handle in self.list_handles():
            if handle.item_count > 0 and handle.available_item_count == 0:
                counts["zero_available_groups"] += 1
            if handle.origin == "filesystem_scan":
                counts["scanner_missing_items"] += handle.missing_item_count
            elif handle.origin == "legacy_unknown":
                counts["legacy_missing_items"] += handle.missing_item_count
        counts["affected_scan_index_entries"] = sum(
            not Path(path).is_file() for path in self.load_scan_index()
        )
        return counts

    def reset_filesystem_scan_state(self, *, include_legacy: bool = False) -> dict[str, int]:
        """Delete only scanner-owned persisted review projections and scan index."""
        origins = {"filesystem_scan"}
        if include_legacy:
            origins.add("legacy_unknown")
        removed = 0
        for group_id in sorted(self.list_group_ids()):
            exp = self.load_group(group_id)
            if (
                exp is not None
                and exp.origin in origins
                and exp.status in {STATUS_WAITING_REVIEW, STATUS_IN_REVIEW}
                and self.delete_group(exp.group_id)
            ):
                removed += 1
        index = self.load_scan_index()
        self.save_scan_index({})
        return {"groups_removed": removed, "index_entries_removed": len(index)}

    # ------------------------------------------------------------------
    # Status lifecycle
    # ------------------------------------------------------------------

    def transition_status(self, group_id: str, new_status: str) -> bool:
        """Change group status to *new_status*. Returns True on success."""
        if new_status not in VALID_STATUSES:
            logger.warning("Invalid status %r for group %s", new_status, group_id)
            return False
        exp = self.load_group(group_id)
        if exp is None:
            return False
        exp.transition_status(new_status)
        self.save_group(exp)
        return True

    def close_group(self, group_id: str) -> bool:
        return self.transition_status(group_id, STATUS_CLOSED)

    def ignore_group(self, group_id: str) -> bool:
        return self.transition_status(group_id, STATUS_IGNORED)

    def reopen_group(self, group_id: str) -> bool:
        return self.transition_status(group_id, STATUS_WAITING_REVIEW)

    def begin_review(self, group_id: str) -> bool:
        return self.transition_status(group_id, STATUS_IN_REVIEW)

    # ------------------------------------------------------------------
    # Per-item rating
    # ------------------------------------------------------------------

    def save_item_rating(
        self,
        group_id: str,
        item_id: str,
        rating: int,
        notes: str = "",
    ) -> bool:
        """Persist rating for a single item. Returns True on success."""
        exp = self.load_group(group_id)
        if exp is None:
            return False
        for item in exp.items:
            if item.item_id == item_id:
                item.rating = rating
                item.rating_notes = notes
                item.rated_at = _utc_now_iso()
                self.save_group(exp)
                return True
        return False

    def save_item_extra_fields(
        self,
        group_id: str,
        item_id: str,
        extra_fields: dict[str, Any],
    ) -> bool:
        """Merge extra_fields into a single stored item."""
        exp = self.load_group(group_id)
        if exp is None:
            return False
        for item in exp.items:
            if item.item_id != item_id:
                continue
            merged = dict(item.extra_fields or {})
            for key, value in (extra_fields or {}).items():
                if value is None:
                    merged.pop(str(key), None)
                else:
                    merged[str(key)] = value
            item.extra_fields = merged
            self.save_group(exp)
            return True
        return False

    # ------------------------------------------------------------------
    # Staged-curation selection events
    # ------------------------------------------------------------------

    def load_selection_events(self, group_id: str) -> list[SelectionEvent]:
        """Return staged-curation selection events for *group_id*."""
        group_dir = self._groups_root / group_id
        raw = self._read_json(group_dir / _SELECTION_EVENTS_FILE) or []
        events: list[SelectionEvent] = []
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            payload = dict(entry)
            payload.pop("schema", None)
            try:
                events.append(SelectionEvent.from_dict(payload))
            except Exception as exc:
                logger.warning("Skipping corrupt selection event for %s: %s", group_id, exc)
        return events

    def append_selection_event(self, group_id: str, event: SelectionEvent) -> bool:
        """Append a staged-curation selection event for *group_id*."""
        group_dir = self._groups_root / group_id
        if not (group_dir / "meta.json").exists():
            return False
        existing = self._read_json(group_dir / _SELECTION_EVENTS_FILE) or []
        if not isinstance(existing, list):
            existing = []
        existing.append(build_selection_event_block(event))
        self._write_json(group_dir / _SELECTION_EVENTS_FILE, existing)
        return True

    # ------------------------------------------------------------------
    # Handle listing
    # ------------------------------------------------------------------

    def list_group_ids(self) -> set[str]:
        """Ids of every stored group, from each group's ``meta.json`` alone.

        For callers that only need to know which groups exist (deduplicating a scan, walking groups to load them
        one by one). ``list_handles`` also counts every item's file, which is far more filesystem work.
        """
        ids: set[str] = set()
        for group_dir in sorted(self._groups_root.iterdir()):
            meta_path = group_dir / "meta.json"
            if not group_dir.is_dir() or not meta_path.exists():
                continue
            # Same rule as ``list_handles``: an unreadable meta still names its group by folder.
            meta = self._read_meta(meta_path)
            ids.add(str(meta.get("group_id") or group_dir.name))
        return ids

    def list_handles(
        self,
        status: str | None = None,
    ) -> list[DiscoveredReviewHandle]:
        """Return lightweight handles, optionally filtered by *status*.

        Results are sorted by ``created_at`` ascending (oldest first).

        ``meta.json`` and ``items.json`` are read again only when they changed. Whether each item's file is there is
        asked every time: a stored path that is still a file takes one stat, and only a path that no longer exists
        takes the (slow) output-route repair. The cost is per item, not per group: callers on the Tk thread must run
        it on a worker.
        """
        handles: list[DiscoveredReviewHandle] = []
        for group_dir in sorted(self._groups_root.iterdir()):
            if not group_dir.is_dir():
                continue
            meta_path = group_dir / "meta.json"
            if not meta_path.exists():
                continue
            meta = self._read_meta(meta_path)
            try:
                item_count, paths = self._read_item_paths(group_dir / "items.json")
                available_count = sum(map(self._artifact_is_available, paths))
                handle = DiscoveredReviewHandle(
                    group_id=str(meta.get("group_id") or group_dir.name),
                    display_name=str(meta.get("display_name") or ""),
                    stage=str(meta.get("stage") or ""),
                    status=str(meta.get("status") or STATUS_WAITING_REVIEW),
                    item_count=item_count,
                    varying_fields=tuple(meta.get("varying_fields") or []),
                    created_at=str(meta.get("created_at") or ""),
                    updated_at=str(meta.get("updated_at") or ""),
                    available_item_count=available_count,
                    missing_item_count=max(0, item_count - available_count),
                    origin=str(meta.get("origin") or "legacy_unknown"),
                )
            except Exception as exc:
                logger.warning("Skipping corrupt group dir %s: %s", group_dir, exc)
                continue
            if status is None or handle.status == status:
                handles.append(handle)
        return handles

    def _read_meta(self, path: Path) -> Any:
        """The parsed ``meta.json`` (``{}`` when unreadable). Shared between calls: do not change it."""
        return _METAS.read(path, lambda: self._read_json(path)) or {}

    def _read_item_paths(self, path: Path) -> tuple[int, tuple[str, ...]]:
        """``(item count, each item's artifact path)`` of an ``items.json``."""

        def load() -> tuple[int, tuple[str, ...]] | None:
            data = self._read_json(path)
            if data is None:
                return None
            raw_items = data or []
            paths = tuple(
                str(item.get("artifact_path") or "") for item in raw_items if isinstance(item, dict)
            )
            return (len(raw_items) if isinstance(raw_items, list) else 0), paths

        return _ITEMS.read(path, load) or (0, ())

    @classmethod
    def _artifact_is_available(cls, raw_path: str) -> bool:
        """Whether an item's artifact is on disk, at its stored path or where a route rebalance moved it."""
        if raw_path and os.path.isfile(raw_path):
            return True
        return Path(cls._repair_output_path(raw_path)).is_file()

    def list_handles_by_status(self, statuses: list[str]) -> list[DiscoveredReviewHandle]:
        """Return handles whose status is in *statuses*."""
        desired = set(statuses)
        return [h for h in self.list_handles() if h.status in desired]

    # ------------------------------------------------------------------
    # Scan index
    # ------------------------------------------------------------------

    def load_scan_index(self) -> dict[str, OutputScanIndexEntry]:
        """Return the scan index keyed by artifact_path."""
        raw = self._read_json(self._scan_index_path) or {}
        result: dict[str, OutputScanIndexEntry] = {}
        for path_str, entry_dict in raw.items():
            try:
                result[path_str] = OutputScanIndexEntry.from_dict(entry_dict)
            except Exception as exc:
                logger.warning("Skipping corrupt scan index entry %s: %s", path_str, exc)
        return result

    def save_scan_index(self, index: dict[str, OutputScanIndexEntry]) -> None:
        """Persist the full scan index."""
        self._write_json(
            self._scan_index_path,
            {k: v.to_dict() for k, v in index.items()},
        )

    def update_scan_index_entries(self, entries: list[OutputScanIndexEntry]) -> None:
        """Merge *entries* into the existing scan index."""
        index = self.load_scan_index()
        for entry in entries:
            index[entry.artifact_path] = entry
        self.save_scan_index(index)

    def is_artifact_in_index(self, artifact_path: str) -> bool:
        index = self.load_scan_index()
        return artifact_path in index

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _count_items(self, group_dir: Path) -> int:
        items_path = group_dir / "items.json"
        if not items_path.exists():
            return 0
        data = self._read_json(items_path)
        return len(data) if isinstance(data, list) else 0

    @staticmethod
    def _repair_output_path(raw_path: str) -> str:
        """Repair stale discovered-review paths after output-route rebalances."""
        raw = str(raw_path or "").strip()
        if not raw:
            return raw

        resolved = resolve_output_artifact_path(raw, base_output_dir=OUTPUT_ROOT)
        if resolved != raw:
            return resolved

        candidate = Path(raw)
        repo_candidate = REPO_ROOT / candidate
        if repo_candidate.exists():
            try:
                return str(repo_candidate.resolve())
            except Exception:
                return str(repo_candidate)
        return raw

    @staticmethod
    def _write_json(path: Path, data: Any) -> None:
        atomic_write_text(path, json.dumps(data, indent=2, sort_keys=True))
        _METAS.forget(path)
        _ITEMS.forget(path)

    @staticmethod
    def _read_json(path: Path) -> Any:
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("Failed to read %s: %s", path, exc)
            return None
