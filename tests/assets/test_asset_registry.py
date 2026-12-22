from __future__ import annotations

import json
import struct
import sys
from pathlib import Path

import pytest

from src.assets import AssetKind, AssetRegistry
from src.utils.embedding_scanner import EmbeddingScanner
from src.utils.lora_scanner import LoRAScanner


def _safe(path: Path, metadata: dict[str, str] | None = None, payload: bytes = b"x") -> None:
    header = json.dumps({"__metadata__": metadata or {}}).encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(struct.pack("<Q", len(header)) + header + payload)


def test_identity_cache_duplicates_changes_and_active_embedding_root(tmp_path: Path) -> None:
    webui = tmp_path / "webui"
    cache = tmp_path / "state" / "assets.json"
    first = webui / "models" / "Lora" / "same.safetensors"
    duplicate = webui / "models" / "LyCORIS" / "copy.safetensors"
    _safe(first, {"ss_base_model_version": "sdxl"})
    duplicate.parent.mkdir(parents=True, exist_ok=True)
    duplicate.write_bytes(first.read_bytes())
    _safe(webui / "embeddings" / "active.safetensors")
    _safe(webui / "models" / "embeddings" / "legacy.safetensors")
    registry = AssetRegistry(webui, cache_path=cache)
    first_result = registry.refresh()
    assert first_result.hashes_computed == 3
    assert len(registry.snapshot.records_for(AssetKind.EMBEDDING)) == 1
    assert len(registry.snapshot.records_for(AssetKind.LORA)) == 1
    assert len(registry.snapshot.records_for(AssetKind.LORA)[0].locations) == 2
    second = registry.refresh()
    assert second.hashes_computed == 0
    assert second.hash_cache_hits == 3
    first.write_bytes(first.read_bytes() + b"changed")
    assert registry.refresh(kinds={AssetKind.LORA}).hashes_computed == 1


def test_registry_handles_corrupt_cache_and_legacy_projections_do_not_write_old_caches(
    tmp_path: Path,
) -> None:
    webui = tmp_path / "webui"
    cache = tmp_path / "state" / "assets.json"
    cache.parent.mkdir()
    cache.write_text("not json", encoding="utf-8")
    _safe(webui / "models" / "Lora" / "style.safetensors")
    _safe(webui / "embeddings" / "negative.safetensors")
    registry = AssetRegistry(webui, cache_path=cache)
    assert registry.refresh().hashes_computed == 2
    assert (
        LoRAScanner(webui, registry=registry).scan_loras()["style"].path.name == "style.safetensors"
    )
    assert EmbeddingScanner(str(webui), registry=registry).get_embedding_names() == ["negative"]
    assert not (tmp_path / "data" / "lora_cache.json").exists()
    assert not (tmp_path / "data" / "embedding_cache.json").exists()


def test_cached_snapshot_reads_only_the_persisted_cache_and_never_scans_or_hashes(tmp_path: Path) -> None:
    """PR-IMG-117: UI threads may read decisions from the last persisted snapshot without hashing anything."""

    webui = tmp_path / "webui"
    cache = tmp_path / "state" / "assets.json"
    lora = webui / "models" / "Lora" / "one.safetensors"
    _safe(lora, {"ss_base_model_version": "flux2_klein_4b"})

    cold = AssetRegistry(webui, cache_path=cache)
    assert cold.cached_snapshot().records == ()  # no cache yet: nothing is scanned or hashed
    assert not cache.exists()

    AssetRegistry(webui, cache_path=cache).refresh()
    warm = AssetRegistry(webui, cache_path=cache)
    (record,) = warm.cached_snapshot().records_for(AssetKind.LORA)
    assert record.embedded_metadata["ss_base_model_version"] == "flux2_klein_4b"

    _safe(webui / "models" / "Lora" / "added-later.safetensors")
    assert len(warm.cached_snapshot().records_for(AssetKind.LORA)) == 1  # a new file is invisible until a refresh


def _small_lora_library(tmp_path: Path) -> tuple[Path, Path]:
    webui = tmp_path / "webui"
    _safe(webui / "models" / "Lora" / "one.safetensors")
    return webui, tmp_path / "state" / "assets.json"


def _lora_names(registry: AssetRegistry) -> set[str]:
    return {
        location.path.stem
        for record in registry.cached_snapshot().records_for(AssetKind.LORA)
        for location in record.locations
    }


def test_a_held_cache_file_warns_keeps_the_entries_and_saves_next_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    webui, cache = _small_lora_library(tmp_path)
    AssetRegistry(webui, cache_path=cache).refresh()
    before = cache.read_bytes()
    _safe(webui / "models" / "Lora" / "two.safetensors", payload=b"two")

    real_replace = Path.replace

    def refused(source: Path, target: Path) -> Path:
        if target == cache:
            raise PermissionError(13, "Access is denied")
        return real_replace(source, target)

    with monkeypatch.context() as held:
        held.setattr(Path, "replace", refused)
        held.setattr("time.sleep", lambda _seconds: None)
        result = AssetRegistry(webui, cache_path=cache).refresh()

    assert result.hashes_computed == 1
    assert "Asset registry cache not saved" in caplog.text
    assert cache.read_bytes() == before
    assert list(cache.parent.glob("*.tmp")) == []
    # A new instance in the same process (one is made per lookup) still has the unsaved entry and hashes nothing.
    assert _lora_names(AssetRegistry(webui, cache_path=cache)) == {"one", "two"}
    assert AssetRegistry(webui, cache_path=cache).refresh().hashes_computed == 0
    assert "two.safetensors" in cache.read_text(encoding="utf-8")


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows refuses to replace an open file")
def test_a_reader_holding_the_cache_open_does_not_fail_the_refresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    webui, cache = _small_lora_library(tmp_path)
    AssetRegistry(webui, cache_path=cache).refresh()
    _safe(webui / "models" / "Lora" / "two.safetensors", payload=b"two")
    monkeypatch.setattr("time.sleep", lambda _seconds: None)

    with cache.open("rb"):
        assert AssetRegistry(webui, cache_path=cache).refresh().hashes_computed == 1

    assert "Asset registry cache not saved" in caplog.text
    AssetRegistry(webui, cache_path=cache).refresh()
    assert "two.safetensors" in cache.read_text(encoding="utf-8")


def test_each_save_uses_its_own_temp_name_and_an_unchanged_refresh_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    webui, cache = _small_lora_library(tmp_path)
    real_replace = Path.replace
    sources: list[str] = []

    def recording(source: Path, target: Path) -> Path:
        sources.append(source.name)
        return real_replace(source, target)

    monkeypatch.setattr(Path, "replace", recording)
    registry = AssetRegistry(webui, cache_path=cache)
    registry.refresh()
    registry.refresh()
    assert len(sources) == 1
    _safe(webui / "models" / "Lora" / "two.safetensors", payload=b"two")
    registry.refresh()
    assert len(set(sources)) == 2
    assert cache.with_suffix(".tmp").name not in sources
