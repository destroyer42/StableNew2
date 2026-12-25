"""The registry survives a busy file, sees other writers, and an old row never speaks for a present file."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from src.assets import AssetKind, AssetRegistry, cache_file
from src.assets.cache_diagnostics import CacheState
from src.assets.checkpoint_structure import STRUCTURE_CONTRACT
from src.assets.compatibility import CompatibilityStatus
from src.image_backends.comfy_sdxl_assets import SdxlAssetError, SdxlAssetResolver
from src.image_backends.forge_klein_lora import find_lora_record
from src.image_backends.model_policy import RegistryFamilyLookup
from src.learning.embedding_experiment import STATUS_UNVERIFIED
from src.learning.embedding_inventory import registry_resolver
from tests.assets.checkpoint_fixtures import tensor_checkpoint

NAME = "example.safetensors"


class Library:
    def __init__(self, tmp_path: Path) -> None:
        self.root = tmp_path / "webui"
        self.models = self.root / "models" / "Stable-diffusion"
        self.loras = self.root / "models" / "Lora"
        self.cache = tmp_path / "state" / "assets.json"

    def open(self) -> AssetRegistry:
        return AssetRegistry(self.root, cache_path=self.cache)

    def checkpoint(self, place: str, note: str = "a") -> Path:
        return tensor_checkpoint(self.models / place, metadata={"note": note})

    def lora(self, name: str, note: str = "a") -> Path:
        return tensor_checkpoint(self.loras / name, metadata={"note": note})


@pytest.fixture
def library(tmp_path: Path) -> Library:
    return Library(tmp_path)


class Hold:
    """Refuse reads of the cache file, as a scanner holding it open does."""

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, cache: Path, refusals: int | None = None
    ) -> None:
        self.on, self.reads = True, 0
        self.waited = 0.0
        real = Path.read_text

        def read_text(path: Path, *args, **kwargs):
            if path == cache:
                self.reads += 1
                if self.on and (refusals is None or self.reads <= refusals):
                    raise PermissionError(13, "held open")
            return real(path, *args, **kwargs)

        monkeypatch.setattr(Path, "read_text", read_text)
        monkeypatch.setattr(cache_file.time, "sleep", self._sleep)

    def _sleep(self, seconds: float) -> None:
        self.waited += seconds


# --- (1) a file that cannot be read for a moment ------------------------------------------------------------------


def test_a_hold_shorter_than_the_bound_is_waited_out_by_a_fresh_process(
    library, monkeypatch
) -> None:
    path = library.lora("one.safetensors")
    library.open().refresh(kinds={AssetKind.LORA})
    cache_file.forget(library.cache)
    hold = Hold(monkeypatch, library.cache, refusals=cache_file.READ_ATTEMPTS - 1)
    result = library.open().refresh(kinds={AssetKind.LORA})
    assert result.hashes_computed == 0
    assert result.snapshot.records[0].locations[0].path == path.resolve()
    assert 1.0 < hold.waited < 3.0


def test_a_longer_hold_does_not_fail_a_job_and_the_new_row_is_saved_later(
    library, monkeypatch, caplog
) -> None:
    library.lora("one.safetensors")
    library.open().refresh(kinds={AssetKind.LORA})
    # Another process has replaced the file since, and now it is held.
    os.utime(library.cache, ns=(1, 1))
    before = library.cache.read_bytes()
    library.lora("two.safetensors", "b")
    hold = Hold(monkeypatch, library.cache)

    result = library.open().refresh(kinds={AssetKind.LORA})

    assert result.hashes_computed == 1  # only the new file, never the whole library
    assert len(result.snapshot.records) == 2
    assert library.cache.read_bytes() == before
    assert "cannot be read for now" in caplog.text
    hold.on = False
    assert library.open().refresh(kinds={AssetKind.LORA}).hashes_computed == 0
    cache_file.forget(library.cache)
    assert len(library.open().cached_snapshot().records) == 2


def test_a_registry_that_met_a_held_file_reads_it_once_it_is_free(library, monkeypatch) -> None:
    path = library.checkpoint(NAME)
    library.open().refresh(checkpoint_paths=[path])
    cache_file.forget(library.cache)
    registry = library.open()
    hold = Hold(monkeypatch, library.cache)
    assert registry.verified_sha256(path) is None
    assert registry.cache_state is CacheState.UNAVAILABLE
    reads = hold.reads
    registry.cached_snapshot()
    assert hold.reads == reads  # not asked again at every lookup
    hold.on = False
    registry._retry_at = 0.0
    assert registry.verified_sha256(path)
    assert registry.cache_state is CacheState.OK


def test_a_damaged_file_is_reported_and_never_replaced_by_an_empty_one(library, caplog) -> None:
    library.cache.parent.mkdir(parents=True)
    library.cache.write_text('{"version": 2, "entries": {"half', encoding="utf-8")
    library.loras.mkdir(parents=True)
    result = library.open().refresh(kinds={AssetKind.LORA})
    assert result.snapshot.records == ()
    assert library.cache.read_text(encoding="utf-8").endswith('{"half')
    assert "cannot be used: " + CacheState.UNREADABLE.value in caplog.text
    # With rows to save, the damaged file is copied aside first.
    library.lora("one.safetensors")
    library.open().refresh(kinds={AssetKind.LORA})
    assert library.cache.with_suffix(".unreadable").read_text(encoding="utf-8").endswith('{"half')
    assert library.open().cache_state is CacheState.UNLOADED
    assert len(library.open().cached_snapshot().records) == 1


# --- (2) temp files of a killed writer ----------------------------------------------------------------------------


def test_only_old_temp_files_of_this_registry_are_removed(library) -> None:
    state = library.cache.parent
    state.mkdir(parents=True)
    old = time.time() - 2 * cache_file.TEMP_MIN_AGE_SECONDS
    abandoned = ["assets.ab12_xyz.tmp", "assets.tmp"]
    others = ["other.ab12_xyz.tmp", "assets.mine.tmp", "assets.ab12_xyz.tmp.txt", "assets_2.tmp"]
    for name in (*abandoned, *others):
        (state / name).write_text("x", encoding="utf-8")
        os.utime(state / name, (old, old))
    fresh = state / "assets.cd34_xyz.tmp"
    fresh.write_text("x", encoding="utf-8")
    (state / "assets.ef56_xyz.tmp").mkdir()
    library.lora("one.safetensors")
    library.open().refresh(kinds={AssetKind.LORA})
    left = {item.name for item in state.iterdir()}
    assert not left & set(abandoned)
    assert left >= {*others, fresh.name, "assets.ef56_xyz.tmp", "assets.json"}


# --- (3) other writers, new files, and the row format -------------------------------------------------------------


def test_a_long_lived_registry_sees_what_another_one_saved(library) -> None:
    path = library.checkpoint(NAME)
    lookup = library.open()
    assert lookup.verified_sha256(path) is None
    library.open().refresh(checkpoint_paths=[path])
    assert lookup.verified_sha256(path)
    assert len(lookup.cached_snapshot().records) == 1


def test_an_unchanged_registry_file_costs_one_stat_and_no_read_per_lookup(
    library, monkeypatch
) -> None:
    library.lora("one.safetensors")
    library.open().refresh(kinds={AssetKind.LORA})
    registry = library.open()
    registry.cached_snapshot()
    hold = Hold(monkeypatch, library.cache)
    asked = []
    real = cache_file.signature_of
    monkeypatch.setattr(
        "src.assets.registry.signature_of", lambda path: asked.append(path) or real(path)
    )
    for _ in range(50):
        registry.cached_snapshot()
    assert len(asked) == 50
    # A new instance, as every job makes, does not parse the same file again either.
    assert len(library.open().cached_snapshot().records) == 1
    assert hold.reads == 0


def test_files_without_a_row_are_listed_without_opening_one(library, monkeypatch) -> None:
    known, new = library.checkpoint("known.safetensors"), library.checkpoint("new.safetensors", "b")
    lora = library.lora("style.safetensors")
    library.open().refresh(checkpoint_paths=[known])
    registry = library.open()
    registry.cached_snapshot()
    monkeypatch.setattr(Path, "open", lambda *_a, **_k: pytest.fail("must not open a file"))
    waiting = registry.files_without_evidence()
    monkeypatch.undo()
    assert {Path(item.path) for item in waiting} == {new, lora}
    result = registry.refresh(observed_files=waiting)
    assert (result.hashes_computed, registry.files_without_evidence()) == (2, ())
    assert registry.verified_sha256(known)


def test_an_older_row_format_is_read_again_from_the_header_only(library, monkeypatch) -> None:
    path = library.checkpoint(NAME)
    library.open().refresh(checkpoint_paths=[path])
    monkeypatch.setattr("src.assets.registry.STRUCTURE_CONTRACT", STRUCTURE_CONTRACT + "-next")
    registry = library.open()
    (item,) = registry.files_without_evidence()
    result = registry.refresh(observed_files=[item])
    assert (result.hashes_computed, result.counters.bytes_hashed) == (0, 0)
    assert result.counters.header_reads == 1


# --- (4) and (5) rows of files that are gone ----------------------------------------------------------------------


def test_a_moved_checkpoint_keeps_its_hash_without_being_read(library) -> None:
    old = library.checkpoint("old/" + NAME)
    library.open().refresh(checkpoint_paths=[old])
    digest = library.open().verified_sha256(old)
    new = library.models / "new" / NAME
    new.parent.mkdir()
    old.rename(new)
    result = library.open().refresh(checkpoint_paths=[new])
    assert (result.hashes_computed, result.counters.bytes_hashed) == (0, 0)
    assert library.open().verified_sha256(new) == digest


@pytest.mark.parametrize("change", ["copied", "touched", "renamed"])
def test_anything_but_a_plain_move_is_hashed(library, change) -> None:
    old = library.checkpoint("old/" + NAME)
    library.open().refresh(checkpoint_paths=[old])
    stat = old.stat()
    new = library.models / "new" / ("other.safetensors" if change == "renamed" else NAME)
    new.parent.mkdir()
    new.write_bytes(old.read_bytes())
    later = 5_000_000_000 if change == "touched" else 0
    os.utime(new, ns=(stat.st_atime_ns, stat.st_mtime_ns + later))
    if change != "copied":
        old.unlink()
    assert library.open().refresh(checkpoint_paths=[new]).hashes_computed == 1


def _stale_and_present(library: Library) -> Path:
    old = library.checkpoint("old/" + NAME, "older bytes")
    library.open().refresh(checkpoint_paths=[old])
    old.unlink()
    new = library.checkpoint("new/" + NAME, "present bytes")
    library.open().refresh(checkpoint_paths=[new])
    assert len(library.open().cached_snapshot().records) == 2
    return new


def test_comfyui_gets_the_present_file_although_an_older_row_has_its_name(library) -> None:
    new = _stale_and_present(library)
    registry = library.open()
    resolver = SdxlAssetResolver(
        registry=registry, folders=lambda: {"checkpoints": [library.models]}
    )
    found = resolver.resolve("checkpoint", NAME)
    assert (Path(found.path), found.sha256) == (new, registry.verified_sha256(new))
    # Two present files with that name stay a refusal.
    other = library.checkpoint("third/" + NAME, "other bytes")
    library.open().refresh(checkpoint_paths=[other])
    with pytest.raises(SdxlAssetError, match="several different files"):
        resolver.resolve("checkpoint", NAME)


def test_the_family_of_a_present_file_does_not_conflict_with_a_missing_one(library) -> None:
    old = library.checkpoint("old/" + NAME)
    new = library.models / "new" / NAME
    new.parent.mkdir(parents=True)
    new.write_bytes(b"not a model header")
    library.open().refresh(checkpoint_paths=[old, new])
    lookup = RegistryFamilyLookup(library.open())
    assert lookup(NAME).status is CompatibilityStatus.CONFLICTING
    new.unlink()
    assert lookup(NAME).status is CompatibilityStatus.RESOLVED
    old.unlink()  # with no file left, the rows answer as they did before
    assert lookup(NAME).status is CompatibilityStatus.CONFLICTING


def test_a_lora_name_is_not_ambiguous_because_of_a_missing_file(library) -> None:
    old = library.lora("a/style.safetensors", "older")
    new = library.lora("b/style.safetensors", "newer")
    library.open().refresh(kinds={AssetKind.LORA})
    old.unlink()
    record, reason = find_lora_record(library.open().cached_snapshot(), "style")
    assert reason == "" and record.locations[0].path == new.resolve()


def test_many_registries_share_one_snapshot_until_the_file_or_an_unsaved_row_changes(
    library, monkeypatch
) -> None:
    """PHONE-SECTIONS-SLOW: the phone sections judge every checkpoint with a registry of its own."""

    library.lora("one.safetensors")
    library.open().refresh(kinds={AssetKind.LORA})
    cache_file.forget(library.cache)
    made = []
    real = AssetRegistry._make_snapshot
    monkeypatch.setattr(
        AssetRegistry, "_make_snapshot", lambda self: made.append(self) or real(self)
    )
    snapshots = [library.open().cached_snapshot() for _ in range(10)]
    assert len(made) == 1
    assert all(snapshot is snapshots[0] for snapshot in snapshots)

    library.lora("two.safetensors", "b")
    library.open().refresh(kinds={AssetKind.LORA})  # published to the file
    assert len(library.open().cached_snapshot().records) == 2

    library.lora("three.safetensors", "c")
    with monkeypatch.context() as held:
        held.setattr(AssetRegistry, "_save", lambda _self: False)
        library.open().refresh(kinds={AssetKind.LORA})  # known to this process only
    assert len(library.open().cached_snapshot().records) == 3


@pytest.mark.parametrize("same_bytes", [True, False])
def test_an_embedding_name_is_not_ambiguous_because_of_a_missing_file(library, same_bytes) -> None:
    old = tensor_checkpoint(library.root / "embeddings" / "a" / "word.safetensors")
    library.open().refresh(kinds={AssetKind.EMBEDDING})
    new = library.root / "embeddings" / "b" / "word.safetensors"
    new.parent.mkdir()
    new.write_bytes(old.read_bytes() + (b"" if same_bytes else b"x"))
    old.unlink()
    # Saved through the new file alone, so the row of the old place is still there.
    found = [item for item in library.open().files_without_evidence() if Path(item.path) == new]
    library.open().refresh(observed_files=found)
    registry = library.open()
    asset = registry_resolver("sdxl", registry)("word")
    assert (asset.status, asset.sha256) == (STATUS_UNVERIFIED, registry.verified_sha256(new))
