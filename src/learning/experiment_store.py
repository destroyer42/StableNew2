"""Persist Learning sessions and their index while preserving closure decisions and batch associations."""

from __future__ import annotations

import copy
import json
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.learning.learning_record import evidence_file_lock
from src.utils.atomic_io import atomic_publish_json, atomic_write_text
from src.utils.file_cache import FileCache

#: The text of each session and index as last read. The phone makes a new store for many requests.
_TEXTS = FileCache()


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _slugify(value: str) -> str:
    text = re.sub(r"[^a-zA-Z0-9]+", "-", str(value or "").strip()).strip("-").lower()
    return text or "experiment"


@dataclass(frozen=True)
class LearningExperimentHandle:
    experiment_id: str
    display_name: str
    created_at: str
    updated_at: str
    session_path: Path


class LearningExperimentStore:
    INDEX_FILE = "index.json"
    SESSION_FILE = "session.json"
    META_FILE = "meta.json"

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = evidence_file_lock(self.root / self.INDEX_FILE)

    def create_experiment_id(self, display_name: str) -> str:
        stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
        return f"{stamp}_{_slugify(display_name)}_{uuid.uuid4().hex[:8]}"

    def save_session(
        self,
        *,
        display_name: str,
        payload: dict[str, Any],
        experiment_id: str | None = None,
        create_only: bool = False,
    ) -> LearningExperimentHandle:
        with self.lock:
            return self._save_session(
                display_name=display_name,
                payload=payload,
                experiment_id=experiment_id,
                create_only=create_only,
            )

    def _save_session(
        self,
        *,
        display_name: str,
        payload: dict[str, Any],
        experiment_id: str | None = None,
        create_only: bool = False,
    ) -> LearningExperimentHandle:
        resolved_id = str(experiment_id or self.create_experiment_id(display_name))
        if not create_only:
            previous = self._read_json(self.session_path_for(resolved_id))
            payload = self._carry_closure(
                previous, self._protect_batch_associations(previous, payload)
            )
        experiment_dir = self.root / resolved_id
        experiment_dir.mkdir(parents=True, exist_ok=True)
        now = _utc_now_iso()
        if create_only:
            atomic_publish_json(
                experiment_dir / self.SESSION_FILE, payload, indent=2, sort_keys=True
            )
            _TEXTS.forget(experiment_dir / self.SESSION_FILE)

        meta_path = experiment_dir / self.META_FILE
        previous = self._read_json(meta_path) or {}
        created_at = str(previous.get("created_at") or now)
        meta = {
            "experiment_id": resolved_id,
            "display_name": str(display_name or resolved_id),
            "created_at": created_at,
            "updated_at": now,
            "schema_version": 1,
        }
        self._write_json(meta_path, meta)
        if not create_only:
            self._write_json(experiment_dir / self.SESSION_FILE, payload)

        index = self._load_index()
        index["last_experiment_id"] = resolved_id
        entries = index.setdefault("entries", {})
        entries[resolved_id] = {
            "display_name": meta["display_name"],
            "created_at": created_at,
            "updated_at": now,
        }
        self._save_index(index)
        return LearningExperimentHandle(
            experiment_id=resolved_id,
            display_name=meta["display_name"],
            created_at=created_at,
            updated_at=now,
            session_path=experiment_dir / self.SESSION_FILE,
        )

    CLOSURE_KEY = "closure"

    @classmethod
    def _carry_closure(
        cls, previous: dict[str, Any] | None, incoming: dict[str, Any]
    ) -> dict[str, Any]:
        """An ordinary save never adds, changes or drops the operator's closure; only ``set_closure`` does."""
        carried = {k: v for k, v in incoming.items() if k != cls.CLOSURE_KEY}
        if previous and cls.CLOSURE_KEY in previous:
            carried[cls.CLOSURE_KEY] = copy.deepcopy(previous[cls.CLOSURE_KEY])
        return carried

    def set_closure(self, experiment_id: str, closure: dict[str, Any] | None) -> bool:
        """Set or (with ``None``) remove the session's closure block; nothing else is written.

        Runs under the store lock and replaces ``session.json`` atomically. The index, metadata, job associations,
        drafts and the ratings file are untouched. Returns ``False`` when there is no saved session.
        """
        with self.lock:
            path = self.session_path_for(experiment_id)
            payload = self._read_json(path)
            if payload is None:
                return False
            if closure is None:
                payload.pop(self.CLOSURE_KEY, None)
            else:
                payload[self.CLOSURE_KEY] = copy.deepcopy(closure)
            self._write_json(path, payload)
            return True

    @staticmethod
    def _protect_batch_associations(
        previous: dict[str, Any] | None, incoming: dict[str, Any]
    ) -> dict[str, Any]:
        """A stale open draft cannot erase admitted batch IDs or terminal evidence."""
        old_experiment = (previous or {}).get("current_experiment") or {}
        marker = (old_experiment.get("metadata") or {}).get("qualification_batch")
        if not marker:
            return incoming
        new_experiment = incoming.get("current_experiment") or {}
        old_plan = (previous or {}).get("plan") or []
        new_plan = incoming.get("plan") or []
        if (
            old_experiment.get("experiment_id") != new_experiment.get("experiment_id")
            or old_experiment.get("execution_snapshot_json")
            != new_experiment.get("execution_snapshot_json")
            or [(v.get("variant_id"), v.get("job_id")) for v in old_plan]
            != [(v.get("variant_id"), v.get("job_id")) for v in new_plan]
        ):
            raise ValueError(
                "Saved batch associations changed; reconcile the Library experiment before saving or rerunning"
            )
        result = copy.deepcopy(incoming)
        metadata = result["current_experiment"].setdefault("metadata", {})
        metadata.setdefault("qualification_batch", copy.deepcopy(marker))
        for key in ("observed_seed_vector", "observed_subseed_vector", "observed_launch_profile"):
            if key in old_experiment.get("metadata", {}):
                metadata.setdefault(key, copy.deepcopy(old_experiment["metadata"][key]))
        terminal = {"completed", "uncontrolled", "failed", "cancelled"}
        for index, (old, new) in enumerate(zip(old_plan, new_plan, strict=True)):
            if (
                old.get("status") in terminal
                and new.get("status") not in terminal
                and not (new.get("execution_metadata") or {}).get("action_required")
            ):
                result["plan"][index] = copy.deepcopy(old)
        return result

    def load_session(self, experiment_id: str) -> dict[str, Any] | None:
        session_path = self.root / str(experiment_id) / self.SESSION_FILE
        return self._read_unchanged(session_path)

    def load_last_session(self) -> tuple[str, dict[str, Any]] | None:
        experiment_id = self.get_last_experiment_id()
        if not experiment_id:
            return None
        payload = self.load_session(experiment_id)
        if not isinstance(payload, dict):
            return None
        return experiment_id, payload

    def get_last_experiment_id(self) -> str | None:
        index = self._load_index()
        experiment_id = index.get("last_experiment_id")
        return str(experiment_id) if experiment_id else None

    def set_last_experiment_id(self, experiment_id: str | None) -> None:
        with self.lock:
            index = self._load_index()
            index["last_experiment_id"] = str(experiment_id) if experiment_id else None
            self._save_index(index)

    def list_handles(self) -> list[LearningExperimentHandle]:
        handles: list[LearningExperimentHandle] = []
        index = self._load_index(self._read_unchanged)
        entries = index.get("entries", {})
        if not isinstance(entries, dict):
            entries = {}
        for experiment_id, meta in entries.items():
            if not isinstance(meta, dict):
                continue
            handles.append(
                LearningExperimentHandle(
                    experiment_id=str(experiment_id),
                    display_name=str(meta.get("display_name") or experiment_id),
                    created_at=str(meta.get("created_at") or ""),
                    updated_at=str(meta.get("updated_at") or ""),
                    session_path=self.root / str(experiment_id) / self.SESSION_FILE,
                )
            )
        handles.sort(key=lambda item: (item.updated_at, item.experiment_id), reverse=True)
        return handles

    def session_path_for(self, experiment_id: str) -> Path:
        return self.root / str(experiment_id) / self.SESSION_FILE

    def _load_index(
        self, read: Callable[[Path], dict[str, Any] | None] | None = None
    ) -> dict[str, Any]:
        data = (read or self._read_json)(self.root / self.INDEX_FILE)
        if not isinstance(data, dict):
            return {"last_experiment_id": None, "entries": {}}
        data.setdefault("last_experiment_id", None)
        data.setdefault("entries", {})
        return data

    def _save_index(self, payload: dict[str, Any]) -> None:
        self._write_json(self.root / self.INDEX_FILE, payload)

    @classmethod
    def _read_unchanged(cls, path: Path) -> dict[str, Any] | None:
        """``_read_json``, opening the file only when it changed. Each call parses anew: callers edit the result."""
        return cls._parse(_TEXTS.read(path, lambda: cls._read_text(path)))

    @classmethod
    def _read_json(cls, path: Path) -> dict[str, Any] | None:
        """Read the file now; every read that leads to a write uses this."""
        return cls._parse(cls._read_text(path))

    @staticmethod
    def _read_text(path: Path) -> str | None:
        try:
            return path.read_text(encoding="utf-8") if path.exists() else None
        except Exception:
            return None

    @staticmethod
    def _parse(text: str | None) -> dict[str, Any] | None:
        try:
            data = None if text is None else json.loads(text)
        except (ValueError, RecursionError):
            return None
        return data if isinstance(data, dict) else None

    @staticmethod
    def _write_json(path: Path, payload: dict[str, Any]) -> None:
        atomic_write_text(path, json.dumps(payload, indent=2, sort_keys=True))
        _TEXTS.forget(path)
