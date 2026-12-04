"""SYNC-SPEED-3 (2): a new artifact makes the Output index read its own folder, not the library, and a busy queue
waits for the next whole walk (hermetic: temporary roots, synthetic files)."""

from __future__ import annotations

import os
from pathlib import Path
from threading import Event

import pytest
from PIL import Image

from src.app import site_output_library as output_library
from src.app.site_library_index import LibraryIndex, PreviewCache
from src.app.site_library_reconcile import Reconciliation
from src.app.site_output_library import LibraryItem, full_rescan_due
from src.app.site_rating_sync import root_identity

FOLDERS = ("Pipeline/run_a", "Pipeline/run_b", "Reprocess/run_c")


class Library:
    def __init__(self, tmp_path: Path) -> None:
        self.root = tmp_path / "output"
        for folder in FOLDERS:
            for number in range(3):
                self.add(f"{folder}/img{number}.png")
        previews = PreviewCache((tmp_path / "cache").resolve(), 0)
        self.index = LibraryIndex(self.root, root_identity(self.root), previews)
        self.index.initialize()
        self.scan = Reconciliation(self.index)

    def add(self, relative: str) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (4, 4), (len(relative), 1, 2)).save(path)
        old = (
            path.stat().st_mtime - 60
        )  # settled: the index does not wait for a file that is still being written
        os.utime(path, (old, old))
        return path

    def inventory(self, *, full: bool) -> str:
        def basic(path, mime, version, sidecar):
            item = LibraryItem(path.relative_to(self.root).as_posix(), mime, version)
            return item.row(sidecar, enriched=False)

        return self.scan.inventory(Event(), lambda: None, basic, full=full)

    def paths(self) -> set[str]:
        with self.index.connection() as db:
            return {row[0] for row in db.execute("SELECT path FROM media")}


@pytest.fixture
def library(tmp_path, monkeypatch):
    # A file's creation time is its own on Windows: do not wait for the settle time of files made a moment ago.
    monkeypatch.setattr(Reconciliation, "_stable", lambda *_args: True)
    found = Library(tmp_path)
    assert found.inventory(full=True) == "complete"
    return found


def listed(monkeypatch) -> list[str]:
    """The folders the index lists from now on."""

    folders: list[str] = []
    real = os.scandir

    def counting(path="."):
        folders.append(Path(path).as_posix())
        return real(path)

    monkeypatch.setattr(os, "scandir", counting)
    return folders


def test_a_new_artifact_is_found_by_reading_its_own_folder(library, monkeypatch):
    new = library.add("Pipeline/run_b/new.png")
    os.utime(library.root / "Pipeline/run_b", None)
    folders = listed(monkeypatch)

    assert library.inventory(full=False) == "complete"

    assert "Pipeline/run_b/new.png" in library.paths()
    reads = {Path(folder).relative_to(library.root).as_posix() for folder in folders}
    assert "Pipeline/run_b" in reads
    assert not reads & {"Pipeline/run_a", "Reprocess/run_c"}  # the other folders were not read
    assert new.is_file()


def test_nothing_new_reads_no_folder(library, monkeypatch):
    folders = listed(monkeypatch)

    assert library.inventory(full=False) == "complete"

    assert folders == []


def test_a_whole_walk_reads_every_folder(library, monkeypatch):
    folders = listed(monkeypatch)

    library.inventory(full=True)

    reads = {Path(folder).relative_to(library.root).as_posix() for folder in folders}
    assert set(FOLDERS) <= reads  # what a new artifact no longer costs


@pytest.mark.parametrize(
    ("now", "next_full", "last_full", "requested", "idle", "due"),
    [
        (0.0, 0.0, None, False, True, True),  # the first look after start
        (0.0, 0.0, None, False, False, True),  # ... even when a job is running
        (50.0, 120.0, 0.0, False, True, False),  # not yet
        (130.0, 120.0, 0.0, False, True, True),  # idle: every 2 minutes, as before
        (130.0, 120.0, 0.0, False, False, False),  # a job is running: not now
        (1799.0, 1790.0, 0.0, False, False, False),
        (1801.0, 1790.0, 0.0, False, False, True),  # ... but not never
        (10.0, 120.0, 0.0, True, False, True),  # asked for (Refresh)
    ],
)
def test_a_running_job_waits_for_the_next_whole_walk(
    now, next_full, last_full, requested, idle, due
):
    assert full_rescan_due(now, next_full, last_full, requested=requested, idle=idle) is due


def test_the_busy_wait_is_much_longer_than_the_regular_one():
    assert output_library._BUSY_RESCAN_SECONDS >= 10 * output_library._RESCAN_SECONDS
