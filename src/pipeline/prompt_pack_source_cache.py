"""Pack file loading for the PromptPack job builder, with its fingerprint-keyed caches."""

from __future__ import annotations

import copy
import json
import logging
from pathlib import Path
from typing import Any, cast

from src.pipeline.prompt_pack_parser import PackRow
from src.promptpacks.storage import load_prompt_pack_document, prompt_pack_rows
from src.utils.config import ConfigManager
from src.utils.prompt_pack_utils import pack_json_path, path_fingerprint

#: The builder's own log channel, so the lines read as before the split.
_logger = logging.getLogger("src.pipeline.prompt_pack_job_builder")


class PromptPackSourceCache:
    """Loads a pack's metadata, rows and settings; a mixin of ``PromptPackNormalizedJobBuilder``, which owns the state."""

    _config_manager: ConfigManager
    _packs_dir: Path
    _pack_rows_cache: dict[tuple[Any, ...], list[PackRow]]
    _pack_metadata_cache: dict[tuple[Any, ...], dict[str, Any]]
    _pack_config_cache: dict[tuple[Any, ...], dict[str, Any] | None]

    def _resolve_pack_json_path(self, pack_id: str) -> Path | None:
        path = pack_json_path(pack_id, self._packs_dir)
        return path if path.exists() else None

    def _application_defaults_key(self) -> tuple[Any, ...]:
        """Changes when the saved application defaults change, so a cached resolution never outlives them."""
        key = getattr(self._config_manager, "application_defaults_key", None)
        return tuple(key()) if callable(key) else ()

    def _pack_source_fingerprint(self, pack_id: str) -> tuple[Any, ...]:
        json_path = self._resolve_pack_json_path(pack_id)
        return (path_fingerprint(json_path),)

    @staticmethod
    def _runtime_params_cache_key(runtime_params: dict[str, Any]) -> str:
        try:
            return json.dumps(runtime_params, sort_keys=True, default=str)
        except Exception:
            return repr(runtime_params)

    def _load_pack_metadata_cached(self, pack_path: Path) -> dict[str, Any]:
        cache_key = (path_fingerprint(pack_path),)
        cached = self._pack_metadata_cache.get(cache_key)
        if cached is not None:
            return copy.deepcopy(cached)
        try:
            metadata = load_prompt_pack_document(pack_path)
        except Exception as exc:
            _logger.warning("Failed to load native PromptPack '%s': %s", pack_path, exc)
            metadata = {}
        self._pack_metadata_cache[cache_key] = copy.deepcopy(metadata)
        return metadata

    def _load_pack_rows(self, pack_id: str) -> list[PackRow]:
        """Load structured prompt rows from the native JSON document."""
        path = self._resolve_pack_json_path(pack_id)
        if not path:
            _logger.warning("Pack file not found for '%s'", pack_id)
            return []
        cache_key = (path_fingerprint(path),)
        cached = self._pack_rows_cache.get(cache_key)
        if cached is not None:
            return list(cached)
        try:
            document = load_prompt_pack_document(path)
        except Exception as exc:
            _logger.warning("Failed to read prompt pack '%s': %s", pack_id, exc)
            return []
        rows = prompt_pack_rows(document)
        self._pack_rows_cache[cache_key] = list(rows)
        return rows

    def _load_pack_config(self, pack_id: str) -> dict[str, Any] | None:
        config_path = self._resolve_pack_json_path(pack_id)
        cache_key = (pack_id, path_fingerprint(config_path))
        if cache_key in self._pack_config_cache:
            cached = self._pack_config_cache[cache_key]
            return copy.deepcopy(cached) if isinstance(cached, dict) else cached
        try:
            if config_path is not None:
                loaded = load_prompt_pack_document(config_path).get("preset_data", {})
            else:
                loaded = self._config_manager.load_pack_config(pack_id)
            self._pack_config_cache[cache_key] = copy.deepcopy(loaded)
            return cast(dict[str, Any] | None, loaded)
        except Exception as exc:
            _logger.error("Failed to load pack config for '%s': %s", pack_id, exc)
            return None
