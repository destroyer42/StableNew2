"""OFF-PC-COPY-2: the Motion Library and the job database backup in the off-PC folder. Temporary folders only."""

from __future__ import annotations

import json
import shutil
from datetime import timedelta
from pathlib import Path

import pytest

from src.app import job_database_care as care
from src.app import off_pc_copy as off_pc
from src.app import user_data_backup as backup
from tests.app.test_job_database_care import (
    _database,
    _start,
    inline_threads,  # noqa: F401 - autouse fixture: inline worker, no real second drive
)
from tests.app.test_user_data_backup import (
    NOW,
    _photos,
    _share,
    _tree,
    _write,
    no_acl_change,  # noqa: F401 - autouse fixture: no icacls
)

CLIP, OTHER, THUMB = "a" * 64 + ".mp4", "b" * 64 + ".mp4", "c" * 64 + ".png"


def _asset(name: str, path: str, mode: str = "managed", thumbnail: str = "") -> dict:
    locator = {"mode": mode, "path": path}
    return {"asset_id": name, "name": name, "locator": locator, "thumbnail": thumbnail}


def _list_assets(root: Path, *assets: dict) -> None:
    _write(root / "library.json", json.dumps({"assets": list(assets)}).encode())


def _library(tmp_path: Path) -> Path:
    root = tmp_path / "library"
    _write(root / "managed" / CLIP, b"clip" * 1000)
    _write(root / "managed" / f"{OTHER}.0123abcd.partial", b"half an import")
    _write(root / "thumbs" / THUMB, b"thumb")
    borrowed = _asset("borrowed", str(tmp_path / "elsewhere.mp4"), "linked")
    _list_assets(root, _asset("walk", CLIP, thumbnail=THUMB), borrowed)
    return root


def _off_library(tmp_path: Path, share: Path, root: Path, **kwargs):
    database = tmp_path / "state" / "jobs.sqlite3"
    return off_pc.copy_motion_library_off_pc(database, str(share), str(root), **kwargs)


def _off_database(tmp_path: Path, share: Path, **kwargs):
    database = tmp_path / "state" / "jobs.sqlite3"
    return off_pc.copy_job_database_off_pc(database, str(share), **kwargs)


def _daily(tmp_path: Path, day: int, data: bytes = b"database") -> Path:
    name = f"jobs-202601{day:02d}T000000Z.sqlite3"
    return _write(tmp_path / "state" / "backups" / name, data)


def _count_writes(monkeypatch) -> list[str]:
    written: list[str] = []
    real = off_pc._copy_bytes

    def counting(source, target, closing):
        written.append(Path(source).name)
        return real(source, target, closing)

    monkeypatch.setattr(off_pc, "_copy_bytes", counting)
    return written


def test_the_library_is_copied_once_and_only_changes_are_written_again(tmp_path, monkeypatch):
    share, root = _share(tmp_path), _library(tmp_path)
    target = share / off_pc.OFF_PC_LIBRARY_FOLDER_NAME
    written = _count_writes(monkeypatch)

    first = _off_library(tmp_path, share, root, now=NOW)

    assert first.status == "made" and "1 clips are only linked" in first.detail
    assert "borrowed" in first.detail and "walk" not in first.detail
    version = f"library-versions/library-{NOW:%Y%m%dT%H%M%SZ}.json"
    listing = (root / "library.json").read_bytes()
    assert _tree(target) == {
        "library.json": listing,
        version: listing,
        f"managed/{CLIP}": b"clip" * 1000,
        f"thumbs/{THUMB}": b"thumb",
    }
    assert sorted(written) == [CLIP, THUMB]

    written.clear()
    assert _off_library(tmp_path, share, root).status == "recent"
    assert written == []

    _write(root / "thumbs" / THUMB, b"another thumb")
    assert _off_library(tmp_path, share, root).status == "made"
    assert written == [THUMB]
    assert (target / "thumbs" / THUMB).read_bytes() == b"another thumb"


def test_a_removed_clip_stays_and_only_old_versions_and_own_partials_are_deleted(tmp_path):
    share, root = _share(tmp_path), _library(tmp_path)
    target = share / off_pc.OFF_PC_LIBRARY_FOLDER_NAME
    assert _off_library(tmp_path, share, root, now=NOW).status == "made"
    foreign = [
        "library.json.bak",
        "notes.partial",
        f"managed/theirs{off_pc.PART_SUFFIX}",
        f"managed/{CLIP}.0123abcd.partial",
        "managed/theirs.mp4",
        "library-versions/library-mine.json",
        "library-versions/library-20000101T000000Z.json.bak",
    ]
    for name in foreign:
        _write(target / name, b"theirs")
    _write(target / "managed" / f"{OTHER}{off_pc.PART_SUFFIX}", b"half")

    (root / "managed" / CLIP).unlink()
    for day in range(1, 10):
        _list_assets(root, _asset(f"day {day}", OTHER))
        _write(root / "managed" / OTHER, b"other")
        assert _off_library(tmp_path, share, root, now=NOW + timedelta(days=day)).status == "made"

    kept = _tree(target)
    assert kept[f"managed/{CLIP}"] == b"clip" * 1000
    assert all(kept[name] == b"theirs" for name in foreign)
    assert f"managed/{OTHER}{off_pc.PART_SUFFIX}" not in kept
    versions = sorted(
        path.name
        for path in (target / "library-versions").iterdir()
        if off_pc._LIBRARY_VERSION.fullmatch(path.name)
    )
    assert versions == [
        f"library-{NOW + timedelta(days=day):%Y%m%dT%H%M%SZ}.json" for day in range(3, 10)
    ]


@pytest.mark.parametrize("fault", ["read_back", "closing", "job"])
def test_a_library_copy_cut_short_keeps_the_previous_listing(tmp_path, monkeypatch, fault):
    share, root = _share(tmp_path), _library(tmp_path)
    target = share / off_pc.OFF_PC_LIBRARY_FOLDER_NAME
    assert _off_library(tmp_path, share, root, now=NOW).status == "made"
    before = _tree(target)
    _write(root / "managed" / OTHER, b"x" * (3 * 1024 * 1024))
    _list_assets(root, _asset("new", OTHER))
    monkeypatch.setattr(backup, "JOB_LOOK_SECONDS", 0.0)
    answers = iter([False, False, False])  # the second block of the large file stops it
    kwargs = {}
    if fault == "read_back":
        monkeypatch.setattr(off_pc, "_digest", lambda _path, _closing: "damaged")
    else:
        kwargs["closing" if fault == "closing" else "job_running"] = lambda: next(answers, True)

    outcome = _off_library(tmp_path, share, root, **kwargs)

    assert outcome.status == {"read_back": "failed", "closing": "cancelled", "job": "busy"}[fault]
    assert _tree(target) == before


def test_the_newest_verified_backup_goes_off_the_pc_and_two_are_kept(tmp_path, monkeypatch):
    share = _share(tmp_path)
    target = share / off_pc.OFF_PC_DATABASE_FOLDER_NAME
    _write(tmp_path / "state" / "jobs.sqlite3", b"live")
    _write(tmp_path / "state" / "backups" / "jobs-20260109T000000Z.sqlite3.partial", b"half")
    assert _off_database(tmp_path, share).status == "no_backup"
    assert list(share.iterdir()) == []
    foreign = ["jobs-before-compact-20250101.sqlite3", "jobs.sqlite3", "mine.partial"]
    for name in foreign:
        _write(target / name, b"theirs")
    _write(target / f"jobs-20250101T000000Z.sqlite3{off_pc.PART_SUFFIX}", b"half")
    written = _count_writes(monkeypatch)

    for day in (1, 2, 3):
        _daily(tmp_path, day, f"database {day}".encode())
        assert _off_database(tmp_path, share).status == "made"
    assert _off_database(tmp_path, share).status == "recent"

    assert written == [f"jobs-202601{day:02d}T000000Z.sqlite3" for day in (1, 2, 3)]
    assert _tree(target) == {
        **dict.fromkeys(foreign, b"theirs"),
        "jobs-20260102T000000Z.sqlite3": b"database 2",
        "jobs-20260103T000000Z.sqlite3": b"database 3",
    }


@pytest.mark.parametrize("part", ["library", "database"])
def test_a_missing_or_full_share_is_reported_and_never_created(tmp_path, monkeypatch, part):
    root = _library(tmp_path)
    _daily(tmp_path, 1)

    def run(share: Path, **kwargs):
        if part == "library":
            return _off_library(tmp_path, share, root, **kwargs)
        return _off_database(tmp_path, share, **kwargs)

    assert run(tmp_path / "unplugged").status == "missing"
    assert not (tmp_path / "unplugged").exists()
    share = _share(tmp_path)
    assert run(share, job_running=lambda: True).status == "busy"
    assert run(share, closing=lambda: True).status == "cancelled"
    usage = shutil._ntuple_diskusage(100, 90, 10)
    monkeypatch.setattr(off_pc.shutil, "disk_usage", lambda _path: usage)
    assert run(share).status == "low_disk"
    assert _tree(share) == {}


def test_a_cancelled_database_copy_leaves_nothing_half_written(tmp_path):
    share = _share(tmp_path)
    _daily(tmp_path, 1, b"x" * (3 * 1024 * 1024))
    answers = iter([False, False])

    outcome = _off_database(tmp_path, share, closing=lambda: next(answers, True))

    assert outcome.status == "cancelled"
    assert _tree(share) == {}


def test_one_failed_off_pc_part_does_not_stop_the_others(tmp_path, monkeypatch):
    database = _database(tmp_path)
    share, library, sources = _share(tmp_path), _library(tmp_path), _photos(tmp_path)
    original = care.schedule_job_database_care
    monkeypatch.setattr(
        care,
        "schedule_job_database_care",
        lambda root, app, *, warn: original(
            root,
            app,
            warn=warn,
            user_data=lambda: sources,
            off_pc=lambda: str(share),
            library_root=lambda: str(library),
        ),
    )

    def broken(*_args, **_kwargs):
        raise KeyError("boom")

    monkeypatch.setattr(care, "copy_motion_library_off_pc", broken)
    root, _warnings, log = _start(database)

    root.run_next()
    while polls := [item for item in root.scheduled if item[0] == care.POLL_MS]:
        root.scheduled.remove(polls[0])
        polls[0][1]()

    text = "\n".join(log)
    assert "User data also copied off this PC" in text
    assert "Off-PC Motion Library copy not made: KeyError" in text
    assert "Job database also copied off this PC" in text
