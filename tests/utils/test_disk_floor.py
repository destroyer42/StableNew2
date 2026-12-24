"""The disk floor (src/utils/disk_floor.py) and the places that start a model download. No real downloads."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.utils import disk_floor
from src.video.depth_map_resolver import DepthMapResolver

GIB = disk_floor.GIB


def _free(monkeypatch: pytest.MonkeyPatch, gib: float) -> None:
    monkeypatch.setattr(disk_floor, "_free_bytes", lambda _folder: int(gib * GIB))


def test_the_floor_must_remain_after_the_download(monkeypatch, tmp_path: Path) -> None:
    _free(monkeypatch, 120)
    assert disk_floor.refusal(tmp_path, 20 * GIB) == ""
    reason = disk_floor.refusal(tmp_path / "not" / "there" / "yet", 21 * GIB)
    drive = tmp_path.resolve().drive or tmp_path.resolve().anchor
    assert reason == (
        f"Download not started: drive {drive} has 120.0 GB free, this download needs 21.0 GB, "
        "and 100 GB must stay free. Free at least 1.0 GB and try again."
    )
    with pytest.raises(disk_floor.DiskFloorRefused, match="needs 21.0 GB"):
        disk_floor.require_room(tmp_path, 21 * GIB)


def test_the_output_drive_warns_under_the_floor_and_clears_only_with_some_room(
    monkeypatch, tmp_path: Path
) -> None:
    _free(monkeypatch, 100)
    assert disk_floor.filling_up(tmp_path) == ""
    assert "100.0 GB free" in disk_floor.filling_up(tmp_path, warned=True)
    _free(monkeypatch, 99)
    text = disk_floor.filling_up(tmp_path / "not" / "there" / "yet")
    assert "99.0 GB free" in text and "at least 105 GB" in text
    assert str(tmp_path) not in text
    _free(monkeypatch, 105)
    assert disk_floor.filling_up(tmp_path, warned=True) == ""


def test_an_unknown_size_uses_the_free_space_alone_and_says_so(monkeypatch, tmp_path: Path) -> None:
    _free(monkeypatch, 100)
    disk_floor.require_room(tmp_path)
    _free(monkeypatch, 99)
    assert "size is unknown, so only the free space was checked" in disk_floor.refusal(tmp_path)


class _Pipelines:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def __call__(self, task: str, **kwargs):
        self.calls.append(kwargs)
        return object()


@pytest.fixture
def transformers(monkeypatch, tmp_path: Path) -> _Pipelines:
    pipelines = _Pipelines()
    monkeypatch.setitem(sys.modules, "transformers", SimpleNamespace(pipeline=pipelines))
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "hub"))
    return pipelines


def test_the_depth_model_download_is_refused_before_it_starts(
    monkeypatch, transformers: _Pipelines
) -> None:
    _free(monkeypatch, 5)
    with pytest.raises(disk_floor.DiskFloorRefused, match="100 GB must stay free"):
        DepthMapResolver(model_id="org/depth")._load_estimator()
    assert transformers.calls == []


@pytest.mark.parametrize("local_files_only", [False, True])
def test_a_depth_model_that_needs_no_download_loads_on_a_full_drive(
    monkeypatch, tmp_path: Path, transformers: _Pipelines, local_files_only: bool
) -> None:
    _free(monkeypatch, 5)
    if not local_files_only:
        snapshot = tmp_path / "hub" / "models--org--depth" / "snapshots" / "abc"
        snapshot.mkdir(parents=True)
        (snapshot / "model.safetensors").write_bytes(b"x")
    DepthMapResolver(model_id="org/depth", local_files_only=local_files_only)._load_estimator()
    assert len(transformers.calls) == 1
