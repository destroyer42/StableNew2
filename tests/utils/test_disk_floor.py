"""The disk floor (src/utils/disk_floor.py): what it lets through and what it refuses. No real downloads."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.utils import disk_floor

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


def test_an_unknown_size_uses_the_free_space_alone_and_says_so(monkeypatch, tmp_path: Path) -> None:
    _free(monkeypatch, 100)
    disk_floor.require_room(tmp_path)
    _free(monkeypatch, 99)
    assert "size is unknown, so only the free space was checked" in disk_floor.refusal(tmp_path)
