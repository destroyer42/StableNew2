"""SYNC-SPEED-3 (2): a new artifact makes the Output index read its own folder, not the library, and a busy queue
waits for the next whole walk (hermetic: temporary roots, synthetic files)."""

from __future__ import annotations

import os
import shutil
import sqlite3
from pathlib import Path
from threading import Event, Thread, current_thread

import pytest
from PIL import Image

from src.app import site_library_index, site_library_reconcile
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


# -- OUTPUT-INDEX-LIMIT: a tree larger than the scan's limits -----------------------------------------------------------


def age(library: Library, folder: str, days: float) -> None:
    """Give a folder's files an age: the scan reads the folder with the newest file first."""

    for path in (library.root / folder).iterdir():
        stamp = path.stat().st_mtime - days * 86400
        os.utime(path, (stamp, stamp))


@pytest.fixture
def aged(library):
    """``Reprocess/run_c`` is the newest of the three indexed folders, ``Pipeline/run_a`` the oldest."""

    age(library, "Pipeline/run_a", 3)
    age(library, "Pipeline/run_b", 2)
    age(library, "Reprocess/run_c", 1)
    assert library.inventory(full=True) == "complete"
    return library


def limit(monkeypatch, *, media: int = 100, entries: int = 1000) -> None:
    monkeypatch.setattr(site_library_reconcile, "_MEDIA_LIMIT", media)
    monkeypatch.setattr(site_library_reconcile, "_ENTRY_LIMIT", entries)


def limited(library: Library) -> int:
    with library.index.connection() as db:
        return db.execute("SELECT limited FROM status").fetchone()[0]


@pytest.mark.parametrize("folder", ["Pipeline/000_new", "AAA/run", "zzz/run"])
def test_a_limited_full_scan_reads_a_new_run_folder_first(aged, monkeypatch, folder):
    limit(monkeypatch, media=2)
    added = [f"{folder}/new{number}.png" for number in range(2)]
    for relative in added:
        aged.add(relative)
    aged.scan = Reconciliation(aged.index)  # as after a restart: nothing is known
    with aged.index.connection() as db:
        db.execute("DELETE FROM media")

    assert aged.inventory(full=True) == "incomplete"

    assert aged.paths() == set(added)
    assert limited(aged) == 1


def test_a_limit_inside_a_folder_leaves_out_its_oldest_files(aged, monkeypatch):
    limit(monkeypatch, media=2)
    for number, days in enumerate((5, 0.001, 4)):
        path = aged.add(f"Pipeline/run_d/{number}.png")
        stamp = path.stat().st_mtime - days * 86400
        os.utime(path, (stamp, stamp))
    with aged.index.connection() as db:
        db.execute("DELETE FROM media")

    aged.inventory(full=True)

    assert aged.paths() == {"Pipeline/run_d/1.png", "Pipeline/run_d/2.png"}


@pytest.mark.parametrize("bound", [{"media": 3}, {"entries": 7}])
def test_the_scan_after_a_limited_one_finds_a_new_run_folder_in_any_top_folder(
    aged, monkeypatch, bound
):
    limit(monkeypatch, **bound)
    aged.scan = Reconciliation(aged.index)
    assert aged.inventory(full=True) == "incomplete"

    # Pipeline's folders were not read, yet they are known.
    for folder in ("Pipeline/000_new", "Reprocess/000_new", "Pipeline/run_a"):
        aged.add(f"{folder}/late.png")

    assert aged.inventory(full=False) == "complete"
    assert {
        "Pipeline/000_new/late.png",
        "Reprocess/000_new/late.png",
        "Pipeline/run_a/late.png",
    } <= aged.paths()


def test_a_limited_scan_prunes_what_it_read_and_what_is_gone_never_what_it_did_not_reach(
    aged, monkeypatch
):
    monkeypatch.setattr(site_library_reconcile, "_PRUNE_BATCH", 2)
    monkeypatch.setattr(site_library_reconcile, "_PRUNE_FOLDERS", 1)
    for number in range(5):
        aged.add(f"Pipeline/gone_a/{number}.png")
        aged.add(f"Pipeline/gone_b/{number}.png")
    assert aged.inventory(full=True) == "complete"
    shutil.rmtree(aged.root / "Pipeline/gone_a")
    shutil.rmtree(aged.root / "Pipeline/gone_b")
    (aged.root / "Reprocess/run_c/img0.png").unlink()  # in the folder that is read
    (aged.root / "Pipeline/run_a/img0.png").unlink()  # in a folder that is not reached
    age(aged, "Reprocess/run_c", -0.5)
    limit(monkeypatch, media=2)

    assert aged.inventory(full=True) == "incomplete"

    assert aged.paths() == {
        f"{folder}/img{number}.png" for folder in FOLDERS for number in range(3)
    } - {"Reprocess/run_c/img0.png"}


def test_a_complete_scan_prunes_every_gone_row_in_batches(aged, monkeypatch):
    monkeypatch.setattr(site_library_reconcile, "_PRUNE_BATCH", 2)
    for number in range(3):
        (aged.root / f"Pipeline/run_a/img{number}.png").unlink()
    shutil.rmtree(aged.root / "Pipeline/run_b")

    assert aged.inventory(full=True) == "complete"

    assert aged.paths() == {f"Reprocess/run_c/img{number}.png" for number in range(3)}


def test_a_folder_deleted_during_a_full_scan_is_not_an_error(aged, monkeypatch):
    walk = aged.scan._folders

    def walk_then_delete(*args):
        found = walk(*args)
        shutil.rmtree(aged.root / "Pipeline/run_b")
        return found

    monkeypatch.setattr(aged.scan, "_folders", walk_then_delete)

    assert aged.inventory(full=True) == "complete"

    assert not any(path.startswith("Pipeline/run_b/") for path in aged.paths())


def test_a_limited_full_scan_warns_once_with_the_counts(aged, monkeypatch, caplog):
    caplog.set_level("WARNING", logger=site_library_reconcile.__name__)
    assert aged.inventory(full=True) == "complete"
    assert caplog.records == []
    limit(monkeypatch, media=4)

    assert aged.inventory(full=True) == "incomplete"

    (record,) = caplog.records
    assert "4 media files (limit 4)" in record.getMessage()
    assert "of 6 folders were not read in full" in record.getMessage()


def test_nothing_opens_the_index_while_a_connection_is_closing(tmp_path, monkeypatch):
    """The last close of a WAL database holds an exclusive lock while it checkpoints; a connection opened meanwhile
    failed "database is locked" on a slow disk (the scan thread closing as the phone publisher opened)."""

    store = PreviewCache((tmp_path / "cache").resolve(), 0)
    store.initialize()
    closing, release, opened = Event(), Event(), Event()

    class SlowClose(sqlite3.Connection):
        def close(self) -> None:
            if current_thread().name == "closer":
                closing.set()
                release.wait(10)
            super().close()

    connect = sqlite3.connect
    monkeypatch.setattr(
        site_library_index.sqlite3,
        "connect",
        lambda *args, **kwargs: connect(*args, factory=SlowClose, **kwargs),
    )

    def use(done: Event | None = None) -> None:
        with store.connection():
            if done:
                done.set()

    closer = Thread(target=use, name="closer")
    opener = Thread(target=use, args=(opened,))
    closer.start()
    try:
        assert closing.wait(10)
        opener.start()
        assert not opened.wait(0.2)
    finally:
        release.set()
        closer.join(10)
    assert opened.wait(10)
    opener.join(10)
