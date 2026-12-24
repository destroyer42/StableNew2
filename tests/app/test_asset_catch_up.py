"""New model files get their registry row while no job runs, and the reading gives way to a job."""

from __future__ import annotations

import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.app import asset_catch_up
from src.app.asset_catch_up import BUSY_SECONDS, LOOK_SECONDS, AssetCatchUp
from src.assets import AssetRegistry
from tests.assets.checkpoint_fixtures import tensor_checkpoint


class World:
    def __init__(self, root: Path) -> None:
        self.models = root / "models" / "Stable-diffusion"
        self.registry = AssetRegistry(root, cache_path=root / "state" / "assets.json")
        self.job_runs = False
        self.refreshed = 0

    def add(self, name: str, *, age: float = 3600.0) -> Path:
        path = tensor_checkpoint(self.models / name, metadata={"note": name})
        when = time.time() - age
        os.utime(path, (when, when))
        return path

    def service(self, **kwargs) -> AssetCatchUp:
        ticks = iter(range(0, 10**9, 10))  # every question reaches the queue
        return AssetCatchUp(
            self.registry,
            busy=lambda: self.job_runs,
            on_checkpoints=self._refresh,
            clock=lambda: float(next(ticks)),
            **kwargs,
        )

    def _refresh(self) -> None:
        self.refreshed += 1


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def test_a_new_checkpoint_gets_its_hash_and_the_model_list_is_refreshed_once(world) -> None:
    path = world.add("new.safetensors")
    service = world.service()
    assert service.step() == LOOK_SECONDS
    assert world.registry.verified_sha256(path)
    assert service.step() == LOOK_SECONDS
    assert world.refreshed == 1


def test_nothing_is_read_while_a_job_runs(world) -> None:
    path = world.add("new.safetensors")
    world.job_runs = True
    service = world.service()
    assert service.step() == BUSY_SECONDS
    assert world.registry.verified_sha256(path) is None
    world.job_runs = False
    service.step()
    assert world.registry.verified_sha256(path)


def test_a_job_that_starts_during_a_read_stops_it_and_finished_files_stay(
    world, monkeypatch
) -> None:
    monkeypatch.setattr(asset_catch_up, "BATCH_BYTES", 1)  # one file at a time
    older, newer = world.add("older.safetensors", age=7200), world.add("newer.safetensors")
    real = world.registry.refresh

    def refresh(**kwargs):
        if kwargs["observed_files"][0].name == older.name:
            world.job_runs = True
        return real(**kwargs)

    monkeypatch.setattr(world.registry, "refresh", refresh)
    assert world.service().step() == BUSY_SECONDS
    assert world.registry.verified_sha256(newer)
    assert world.registry.verified_sha256(older) is None
    assert world.refreshed == 1


def test_a_file_that_is_still_arriving_waits(world) -> None:
    path = world.add("arriving.safetensors", age=0)
    world.service().step()
    assert world.registry.verified_sha256(path) is None


def test_one_run_reads_no_more_than_its_limit(world, monkeypatch) -> None:
    monkeypatch.setattr(asset_catch_up, "BATCH_BYTES", 1)
    older, newer = world.add("older.safetensors", age=7200), world.add("newer.safetensors")
    service = world.service(run_bytes=1)
    service.step()
    service.step()
    assert world.registry.verified_sha256(newer)
    assert world.registry.verified_sha256(older) is None


def test_a_file_that_cannot_be_read_does_not_hold_up_the_others(world, monkeypatch) -> None:
    good, bad = world.add("good.safetensors"), world.add("bad.safetensors")
    real, asked = Path.open, []

    def open_(path, *args, **kwargs):
        if path.name == bad.name:
            asked.append(path)
            raise PermissionError(13, "denied")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_)
    service = world.service()
    service.step()
    assert world.registry.verified_sha256(good)
    tries = len(asked)
    service.step()
    assert tries and len(asked) == tries  # not tried again until the file changes


def test_an_app_without_a_job_repository_starts_nothing() -> None:
    assert asset_catch_up.start_asset_catch_up(SimpleNamespace()) is None
