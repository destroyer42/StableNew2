"""A family lookup that lives as long as the app answers from the registry snapshot as it is saved now."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from src.assets import AssetRegistry
from src.image_backends.model_policy import (
    FAMILY_SDXL,
    FAMILY_UNKNOWN,
    RegistryFamilyLookup,
    resolve_model_policy,
)
from tests.assets.checkpoint_fixtures import tensor_checkpoint

NAME = "added_later.safetensors"


class Library:
    def __init__(self, tmp_path: Path) -> None:
        self.root = tmp_path / "webui"
        self.cache = tmp_path / "state" / "assets.json"

    def open(self) -> AssetRegistry:
        return AssetRegistry(self.root, cache_path=self.cache)

    def add(self, name: str) -> None:
        """A new model file, and its row saved by another registry (as the background catch-up does)."""

        path = tensor_checkpoint(
            self.root / "models" / "Stable-diffusion" / name, metadata={"note": name}
        )
        self.open().refresh(checkpoint_paths=[path])


def family(lookup: RegistryFamilyLookup, name: str = NAME) -> str:
    return resolve_model_policy(name, family_lookup=lookup).family


def count_reads(monkeypatch: pytest.MonkeyPatch, cache: Path, *, held: bool = False) -> list[Path]:
    reads: list[Path] = []
    real = Path.read_text

    def read_text(path: Path, *args, **kwargs):
        if path == cache:
            reads.append(path)
            if held:
                raise PermissionError(13, "held open")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_text)
    return reads


@pytest.fixture
def library(tmp_path: Path) -> Library:
    return Library(tmp_path)


def test_a_model_saved_after_the_first_lookup_is_known(library) -> None:
    library.add("first.safetensors")
    lookup = RegistryFamilyLookup(library.open())
    assert family(lookup) == FAMILY_UNKNOWN

    library.add(NAME)

    assert family(lookup) == FAMILY_SDXL


def test_an_unchanged_snapshot_is_not_read_again(library, monkeypatch) -> None:
    library.add(NAME)
    lookup = RegistryFamilyLookup(library.open())
    assert family(lookup) == FAMILY_SDXL
    reads = count_reads(monkeypatch, library.cache)

    for _ in range(20):
        assert family(lookup) == FAMILY_SDXL

    assert reads == []


def test_a_held_snapshot_keeps_the_last_good_answer(library, monkeypatch) -> None:
    library.add(NAME)
    lookup = RegistryFamilyLookup(library.open())
    assert family(lookup) == FAMILY_SDXL
    os.utime(library.cache, ns=(1, 1))  # replaced by another process, and now held
    monkeypatch.setattr("src.assets.cache_file.time.sleep", lambda _seconds: None)
    reads = count_reads(monkeypatch, library.cache, held=True)

    assert family(lookup) == FAMILY_SDXL
    assert reads


@pytest.mark.parametrize("content", ['{"version": 2, "entries": {"half', "[1, 2, 3]"])
def test_a_damaged_snapshot_keeps_the_last_good_answer(library, content: str) -> None:
    library.add(NAME)
    lookup = RegistryFamilyLookup(library.open())
    assert family(lookup) == FAMILY_SDXL

    library.cache.write_text(content, encoding="utf-8")

    assert family(lookup) == FAMILY_SDXL
    assert family(RegistryFamilyLookup(library.open())) == FAMILY_SDXL
    assert library.cache.read_text(encoding="utf-8") == content  # a lookup never writes
