"""USER-DATA-BACKUP: the daily dated copy of the user data that exists only on this PC. Temporary folders only."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from src.app import user_data_backup as backup
from src.app.user_data_backup import (
    Source,
    back_up_user_data,
    copies,
    copy_off_pc,
    default_sources,
    off_pc_folder,
)
from tests.app.test_job_database_care import (
    _database,
    _first_pass,
    _start,
    care,
    inline_threads,  # noqa: F401 - autouse fixture: inline worker, no real second drive
)

NOW = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def no_acl_change(monkeypatch):
    monkeypatch.setattr(backup, "_restrict", lambda _folder: None)


def _write(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _user_data(tmp_path: Path) -> list[Source]:
    home = tmp_path / "home"
    _write(home / "packs" / "one.json", b'{"prompt": "a"}')
    _write(home / "packs" / "sub" / "two.txt", b"b")
    _write(home / "packs" / "picture.png", b"png")
    _write(home / "gateway" / "settings.dpapi", b"\x01\x02sealed")
    _write(home / "gateway" / "preview.mp4", b"clip")
    _write(home / "gateway" / "model.safetensors", b"model")
    ledger = sqlite3.connect(home / "gateway" / "ledger.sqlite3")
    ledger.execute("PRAGMA journal_mode = WAL")
    ledger.execute("CREATE TABLE published (id TEXT)")
    ledger.execute("INSERT INTO published VALUES ('x')")
    ledger.commit()  # left in the write-ahead log: a raw copy of the file would miss it
    _user_data.open_ledger = ledger  # type: ignore[attr-defined]
    _write(home / "one-file.json", b"{}")
    return [
        Source("packs", home / "packs"),
        Source("gateway", home / "gateway"),
        Source("motion", home / "one-file.json"),
        Source("absent", home / "nothing"),
    ]


def _run(tmp_path: Path, sources: list[Source], **kwargs):
    kwargs.setdefault("now", NOW)
    return back_up_user_data(tmp_path / "state" / "jobs.sqlite3", sources, **kwargs)


def _drive(tmp_path: Path) -> Path:
    (tmp_path / "drive").mkdir(exist_ok=True)
    return tmp_path / "drive" / "daily"


def _manifest(folder: Path) -> dict:
    return json.loads((folder / backup.MANIFEST_NAME).read_text(encoding="utf-8"))


def test_copy_has_the_user_data_and_a_manifest_but_no_pictures_clips_or_models(tmp_path):
    outcome = _run(tmp_path, _user_data(tmp_path), off_disk_dir=_drive(tmp_path))

    assert outcome.status == "made" and outcome.detail == ""
    assert outcome.path == tmp_path / "drive" / "user-data" / "user-data-20261201T080000Z"
    entries = {item["file"]: item for item in _manifest(outcome.path)["files"]}
    assert set(entries) == {
        "packs/one.json",
        "packs/sub/two.txt",
        "gateway/settings.dpapi",
        "gateway/ledger.sqlite3",
        "motion/one-file.json",
    }
    for name, item in entries.items():
        data = (outcome.path / name).read_bytes()
        assert (item["size"], item["sha256"]) == (len(data), hashlib.sha256(data).hexdigest())
    assert (outcome.path / "gateway" / "settings.dpapi").read_bytes() == b"\x01\x02sealed"
    copied = sqlite3.connect(outcome.path / "gateway" / "ledger.sqlite3")
    assert copied.execute("SELECT id FROM published").fetchall() == [("x",)]
    copied.close()
    assert not list(outcome.path.parent.glob("*.partial"))


def test_restore_from_a_copy_gives_back_the_files(tmp_path):
    sources = _user_data(tmp_path)
    outcome = _run(tmp_path, sources, off_disk_dir=_drive(tmp_path))
    _user_data.open_ledger.close()  # type: ignore[attr-defined]
    home = tmp_path / "home"
    shutil.rmtree(home)

    manifest = _manifest(outcome.path)
    for item in manifest["files"]:
        label, _, relative = item["file"].partition("/")
        origin = Path(manifest["sources"][label])
        target = origin if origin.name == relative else origin / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(outcome.path / item["file"], target)

    assert (home / "packs" / "sub" / "two.txt").read_bytes() == b"b"
    assert (home / "one-file.json").read_bytes() == b"{}"
    restored = sqlite3.connect(home / "gateway" / "ledger.sqlite3")
    assert restored.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    assert restored.execute("SELECT id FROM published").fetchall() == [("x",)]
    restored.close()


def test_one_copy_a_day_and_none_while_a_job_runs(tmp_path):
    sources = _user_data(tmp_path)

    assert _run(tmp_path, sources, job_running=lambda: True).status == "busy"
    assert _run(tmp_path, sources).status == "made"
    assert _run(tmp_path, sources, now=NOW + timedelta(hours=23)).status == "recent"
    assert _run(tmp_path, sources, now=NOW + timedelta(hours=25)).status == "made"


def test_a_file_over_a_size_bound_is_left_out_and_named(tmp_path):
    home = tmp_path / "home"
    _write(home / "a.json", b"1234")
    _write(home / "big.json", b"x" * 100)
    _write(home / "c.json", b"123456")
    sources = [Source("data", home)]

    outcome = _run(tmp_path, sources, max_file_bytes=50, max_copy_bytes=8)

    assert outcome.status == "made"
    assert "data/big.json" in outcome.detail and "data/c.json" in outcome.detail
    manifest = _manifest(outcome.path)
    assert [item["file"] for item in manifest["files"]] == ["data/a.json"]
    assert [item["file"] for item in manifest["skipped"]] == ["data/big.json", "data/c.json"]


def test_retention_removes_only_its_own_dated_folders(tmp_path):
    sources = _user_data(tmp_path)
    drive = _drive(tmp_path)
    folder = tmp_path / "drive" / "user-data"
    for keep in ("mine", "user-data-notes", "user-data-20200101T000000Z"):  # no manifest
        _write(folder / keep / "file.json", b"{}")
    _write(tmp_path / "drive" / "daily" / "jobs-20200101T000000Z.sqlite3", b"db")

    for day in range(4):
        _run(tmp_path, sources, now=NOW + timedelta(days=day), off_disk_dir=drive, keep_off_disk=2)

    assert [path.name for _made, path in copies(folder)] == [
        "user-data-20261204T080000Z",
        "user-data-20261203T080000Z",
    ]
    assert (folder / "mine" / "file.json").is_file()
    assert (folder / "user-data-notes" / "file.json").is_file()
    assert (folder / "user-data-20200101T000000Z" / "file.json").is_file()
    assert (tmp_path / "drive" / "daily" / "jobs-20200101T000000Z.sqlite3").is_file()


def test_a_long_record_name_is_still_copied_and_pruned(tmp_path):
    home = tmp_path / "home"
    name = "r" * 150 + ".json"
    _write(backup._long(home / name), b"{}")
    sources = [Source("records-with-a-long-folder-name", home)]

    first = _run(tmp_path, sources, off_disk_dir=_drive(tmp_path), keep_off_disk=1)
    assert first.status == "made" and first.detail == ""
    assert backup._long(first.path / sources[0].label / name).read_bytes() == b"{}"

    later = NOW + timedelta(days=1)
    _run(tmp_path, sources, now=later, off_disk_dir=_drive(tmp_path), keep_off_disk=1)
    assert not first.path.exists()


def test_without_the_second_drive_the_copy_stays_beside_the_database_backups(tmp_path):
    sources = _user_data(tmp_path)

    for day in range(3):
        outcome = _run(
            tmp_path,
            sources,
            now=NOW + timedelta(days=day),
            off_disk_dir=tmp_path / "no-drive" / "daily",
        )

    local = tmp_path / "state" / "backups" / "user-data"
    assert outcome.status == "made" and "only on drive C" in outcome.detail
    assert len(copies(local)) == backup.KEEP_LOCAL_COPIES
    assert not (tmp_path / "no-drive").exists()


def test_a_failed_copy_leaves_no_folder_behind(tmp_path, monkeypatch):
    sources = _user_data(tmp_path)

    def refuse(*_args, **_kwargs):
        raise OSError("read refused")

    monkeypatch.setattr(backup, "_copy_file", refuse)
    outcome = _run(tmp_path, sources)

    assert outcome.status == "failed" and "read refused" in outcome.detail
    assert list((tmp_path / "state" / "backups" / "user-data").iterdir()) == []


def test_closing_stops_the_copy(tmp_path):
    answers = iter([False, True])

    outcome = _run(tmp_path, _user_data(tmp_path), closing=lambda: next(answers, True))

    assert outcome.status == "cancelled"
    assert list((tmp_path / "state" / "backups" / "user-data").iterdir()) == []


def test_private_catalogue_is_read_from_the_main_checkout_of_a_worktree(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    main = tmp_path / "Main"
    linked = tmp_path / "linked"
    _write(
        linked / ".git", f"gitdir: {(main / '.git' / 'worktrees' / 'linked').as_posix()}\n".encode()
    )

    sources = {source.label: source.path for source in default_sources(linked)}

    assert sources["private-catalogue"] == main / "docs" / "private"
    assert sources["learning"] == linked / "data" / "learning"
    assert sources["review-gateway"] == tmp_path / "local" / "StableNew" / "review-gateway"


def test_the_care_pass_makes_the_copy_and_shows_a_failure(tmp_path, monkeypatch):
    database = _database(tmp_path)
    sources = _user_data(tmp_path)
    original = care.schedule_job_database_care
    wanted = [sources]
    monkeypatch.setattr(
        care,
        "schedule_job_database_care",
        lambda root, app, *, warn: original(root, app, warn=warn, user_data=lambda: wanted[0]),
    )

    root, warnings, log = _start(database)
    _first_pass(root)
    assert any("User data backed up to" in line for line in log)
    assert len(copies(tmp_path / "backups" / "user-data")) == 1

    shutil.rmtree(tmp_path / "backups" / "user-data")
    wanted[0] = [Source("absent", tmp_path / "nothing")]
    root, warnings, log = _start(database)
    _first_pass(root)
    assert any("User data backup failed" in line for line in log)
    assert warnings == []


# --- source pictures ---------------------------------------------------------------------------------------------------


def _photos(tmp_path: Path) -> list[Source]:
    home = tmp_path / "home"
    _write(home / "photos" / "assets" / "p1" / "original" / "mine.png", b"mine")
    _write(home / "photos" / "assets" / "p1" / "outputs" / "result.png", b"generated")
    _write(home / "photos" / "assets" / "p1" / "sidecar.json", b"{}")
    _write(home / "photos" / "staging_runs" / "run" / "original" / "x.png", b"generated")
    _write(home / "uploads" / "2026-12" / "phone.jpg", b"phone")
    _write(home / "uploads" / "2026-12" / "phone.part", b"half")
    return [
        Source("photos", home / "photos", "originals"),
        Source("uploads", home / "uploads", "all"),
    ]


def _names(folder: Path) -> set[str]:
    return {item["file"] for item in _manifest(folder)["files"]}


def test_source_pictures_are_copied_but_never_the_generated_ones(tmp_path):
    outcome = _run(tmp_path, _photos(tmp_path))

    assert outcome.status == "made" and outcome.detail == ""
    assert _names(outcome.path) == {
        "photos/assets/p1/original/mine.png",
        "photos/assets/p1/sidecar.json",
        "uploads/2026-12/phone.jpg",
    }


def test_only_new_or_changed_pictures_are_written_and_each_copy_stays_complete(
    tmp_path, monkeypatch
):
    sources = _photos(tmp_path)
    first = _run(tmp_path, sources)
    upload = tmp_path / "home" / "uploads" / "2026-12" / "phone.jpg"
    _write(upload, b"phone, changed")
    _write(upload.with_name("new.jpg"), b"new")
    written = []
    original = backup._copy_bytes

    def count(source, target, closing):
        written.append(source.name)
        return original(source, target, closing)

    monkeypatch.setattr(backup, "_copy_bytes", count)
    second = _run(tmp_path, sources, now=NOW + timedelta(days=1))

    assert sorted(written) == ["new.jpg", "phone.jpg", "sidecar.json"]
    assert (first.path / "uploads/2026-12/phone.jpg").read_bytes() == b"phone"
    assert (second.path / "uploads/2026-12/phone.jpg").read_bytes() == b"phone, changed"
    shutil.rmtree(first.path)  # what retention does: the linked picture must survive it
    for item in _manifest(second.path)["files"]:
        data = (second.path / item["file"]).read_bytes()
        assert item["sha256"] == hashlib.sha256(data).hexdigest()


def test_a_drive_without_hard_links_gets_full_copies(tmp_path, monkeypatch):
    sources = _photos(tmp_path)
    _run(tmp_path, sources)

    def refuse(*_args):
        raise OSError("not supported")

    monkeypatch.setattr(backup.os, "link", refuse)
    outcome = _run(tmp_path, sources, now=NOW + timedelta(days=1))

    assert outcome.detail == ""
    assert (outcome.path / "photos/assets/p1/original/mine.png").read_bytes() == b"mine"


@pytest.mark.parametrize("cause", ["bound", "space"])
def test_pictures_that_do_not_fit_never_cost_the_small_files(tmp_path, monkeypatch, cause):
    sources = _photos(tmp_path)
    if cause == "space":
        usage = shutil._ntuple_diskusage(100, 90, 10)
        monkeypatch.setattr(backup.shutil, "disk_usage", lambda _path: usage)
        outcome = _run(tmp_path, sources)
    else:
        outcome = _run(tmp_path, sources, max_picture_bytes=1)

    assert outcome.status == "made" and "phone.jpg" in outcome.detail
    assert _names(outcome.path) == {"photos/assets/p1/sidecar.json"}


def test_default_sources_name_the_picture_folders(tmp_path):
    from src.app.phone_control.file_upload import FOLDER
    from src.conditioning.openpose_library import IDENTITY_REFERENCE_SUBDIRS

    sources = {source.label: source for source in default_sources(tmp_path)}

    uploads, identities = sources["phone-uploads"], sources["identity-references"]
    assert uploads.path.name == FOLDER
    assert identities.path == tmp_path.joinpath("state", *IDENTITY_REFERENCE_SUBDIRS)
    assert {label: item.pictures for label, item in sources.items() if item.pictures} == {
        "photo-optimize": "originals",
        "photo-optimize-old": "originals",
        "phone-uploads": "all",
        "identity-references": "all",
    }


# --- the off-PC copy ---------------------------------------------------------------------------------------------------


def _off(tmp_path: Path, folder: Path | str, **kwargs):
    return copy_off_pc(tmp_path / "state" / "jobs.sqlite3", str(folder), **kwargs)


def _share(tmp_path: Path) -> Path:
    (tmp_path / "share").mkdir(exist_ok=True)
    return tmp_path / "share"


def _tree(folder: Path) -> dict[str, bytes]:
    return {
        path.relative_to(folder).as_posix(): path.read_bytes()
        for path in folder.rglob("*")
        if path.is_file()
    }


def _junction(link: Path, target: Path) -> None:
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def test_the_newest_copy_goes_off_the_pc_once_and_replaces_only_the_older_one(tmp_path):
    share = _share(tmp_path)
    _write(share / "holiday.txt", b"theirs")
    target = share / backup.OFF_PC_FOLDER_NAME
    sources = _photos(tmp_path)
    first = _run(tmp_path, sources)

    assert _off(tmp_path, share).status == "made"
    assert _tree(target / first.path.name) == _tree(first.path)
    assert _off(tmp_path, share).status == "recent"

    drive = _drive(tmp_path)
    second = _run(tmp_path, sources, now=NOW + timedelta(days=1), off_disk_dir=drive)
    outcome = _off(tmp_path, share, off_disk_dir=drive)
    assert outcome.path == target / second.path.name
    assert [path for _made, path in copies(target)] == [outcome.path]
    assert first.path.is_dir() and (share / "holiday.txt").read_bytes() == b"theirs"


def test_no_folder_a_missing_one_and_no_copy_yet_are_told_apart(tmp_path):
    share = _share(tmp_path)
    assert _off(tmp_path, "").status == "off"
    assert _off(tmp_path, share).status == "waiting"
    _run(tmp_path, _photos(tmp_path))
    assert _off(tmp_path, tmp_path / "unplugged").status == "missing"
    assert not (tmp_path / "unplugged").exists()
    assert _off(tmp_path, "relative/folder").status == "failed"
    assert _off(tmp_path, tmp_path / "state" / "backups" / "user-data").status == "failed"
    assert _off(tmp_path, share, job_running=lambda: True).status == "busy"
    assert list(share.iterdir()) == []


def test_a_full_target_is_reported_and_left_alone(tmp_path, monkeypatch):
    _run(tmp_path, _photos(tmp_path))
    usage = shutil._ntuple_diskusage(100, 90, 10)
    monkeypatch.setattr(backup.shutil, "disk_usage", lambda _path: usage)

    outcome = _off(tmp_path, _share(tmp_path))

    assert outcome.status == "low_disk"
    assert list((tmp_path / "share" / backup.OFF_PC_FOLDER_NAME).iterdir()) == []


@pytest.mark.parametrize("fault", ["source", "target", "write", "closing"])
def test_an_incomplete_off_pc_copy_never_counts_and_the_older_one_stays(
    tmp_path, monkeypatch, fault
):
    share, sources = _share(tmp_path), _photos(tmp_path)
    _run(tmp_path, sources)
    good = _off(tmp_path, share).path
    newer = _run(tmp_path, sources, now=NOW + timedelta(days=1)).path
    answers = iter([False, False] if fault == "closing" else [])
    if fault == "source":
        (newer / "photos/assets/p1/sidecar.json").write_bytes(b"[]")
    elif fault == "target":
        monkeypatch.setattr(backup, "_digest", lambda _path, _closing: "damaged")
    elif fault == "write":

        def refuse(*_args):
            raise OSError("the network name is gone")

        monkeypatch.setattr(backup, "_copy_bytes", refuse)

    outcome = _off(tmp_path, share, closing=lambda: next(answers, fault == "closing"))

    assert outcome.status == ("cancelled" if fault == "closing" else "failed")
    assert list(good.parent.iterdir()) == [good]


def test_nothing_the_backup_did_not_make_is_ever_removed(tmp_path):
    share, sources = _share(tmp_path), _photos(tmp_path)
    target = share / backup.OFF_PC_FOLDER_NAME
    outside = tmp_path / "outside"
    _write(outside / "keep.txt", b"keep")
    _write(outside / backup.MANIFEST_NAME, b'{"made": "20200103T000000Z", "sources": {}}')
    _write(target / "mine" / "file.txt", b"x")
    _write(target / "user-data-20200101T000000Z" / "no-manifest.txt", b"x")
    _write(target / "user-data-20200102T000000Z" / backup.MANIFEST_NAME, b'{"made": "other"}')
    _junction(target / "user-data-20200103T000000Z", outside)
    _junction(target / "user-data-20200104T000000Z.partial", outside)
    old = target / "user-data-20200105T000000Z"
    _write(old / backup.MANIFEST_NAME, b'{"made": "20200105T000000Z", "sources": {}}')
    _junction(old / "link", outside)  # inside a folder that may go: only the link goes
    _write(target / "user-data-20200106T000000Z.partial" / "half.txt", b"x")
    _run(tmp_path, sources)

    outcome = _off(tmp_path, share)

    assert outcome.status == "made"
    assert {path.name for path in target.iterdir()} == {
        "mine",
        "user-data-20200101T000000Z",
        "user-data-20200102T000000Z",
        "user-data-20200103T000000Z",
        "user-data-20200104T000000Z.partial",
        outcome.path.name,
    }
    assert set(_tree(outside)) == {"keep.txt", backup.MANIFEST_NAME}


def test_the_folder_setting_is_read_from_the_settings_file(tmp_path, monkeypatch):
    monkeypatch.setenv("STABLENEW_SETTINGS_DIR", str(tmp_path))
    assert off_pc_folder() == ""
    _write(tmp_path / "settings.json", b"not json")
    assert off_pc_folder() == ""
    _write(tmp_path / "settings.json", b'{"user_data_off_pc_dir": " X:/copy "}')
    assert off_pc_folder() == "X:/copy"


def test_the_care_pass_reports_the_off_pc_copy(tmp_path, monkeypatch):
    database = _database(tmp_path)
    sources, chosen = _photos(tmp_path), [""]
    original = care.schedule_job_database_care
    monkeypatch.setattr(
        care,
        "schedule_job_database_care",
        lambda root, app, *, warn: original(
            root, app, warn=warn, user_data=lambda: sources, off_pc=lambda: chosen[0]
        ),
    )
    root, warnings, log = _start(database)

    def one_pass() -> str:
        """Run the tick, then every poll it leads to; the next tick stays queued."""

        before = len(log)
        root.run_next()
        while polls := [item for item in root.scheduled if item[0] == care.POLL_MS]:
            root.scheduled.remove(polls[0])
            polls[0][1]()
        return "\n".join(log[before:])

    assert "No off-PC copy of the user data is set" in one_pass()
    assert "off-PC" not in one_pass()  # said once
    chosen[0] = str(tmp_path / "unplugged")
    assert "cannot be reached" in one_pass()
    chosen[0] = str(_share(tmp_path))
    assert "also copied off this PC" in one_pass()
    assert warnings == []


# --- the Motion Library and the job database off the PC (OFF-PC-COPY-2) -------------------------------------------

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
    return backup.copy_motion_library_off_pc(database, str(share), str(root), **kwargs)


def _off_database(tmp_path: Path, share: Path, **kwargs):
    database = tmp_path / "state" / "jobs.sqlite3"
    return backup.copy_job_database_off_pc(database, str(share), **kwargs)


def _daily(tmp_path: Path, day: int, data: bytes = b"database") -> Path:
    name = f"jobs-202601{day:02d}T000000Z.sqlite3"
    return _write(tmp_path / "state" / "backups" / name, data)


def _count_writes(monkeypatch) -> list[str]:
    written: list[str] = []
    real = backup._copy_bytes

    def counting(source, target, closing):
        written.append(Path(source).name)
        return real(source, target, closing)

    monkeypatch.setattr(backup, "_copy_bytes", counting)
    return written


def test_the_library_is_copied_once_and_only_changes_are_written_again(tmp_path, monkeypatch):
    share, root = _share(tmp_path), _library(tmp_path)
    target = share / backup.OFF_PC_LIBRARY_FOLDER_NAME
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
    target = share / backup.OFF_PC_LIBRARY_FOLDER_NAME
    assert _off_library(tmp_path, share, root, now=NOW).status == "made"
    foreign = [
        "library.json.bak",
        "notes.partial",
        f"managed/theirs{backup.PART_SUFFIX}",
        f"managed/{CLIP}.0123abcd.partial",
        "managed/theirs.mp4",
        "library-versions/library-mine.json",
        "library-versions/library-20000101T000000Z.json.bak",
    ]
    for name in foreign:
        _write(target / name, b"theirs")
    _write(target / "managed" / f"{OTHER}{backup.PART_SUFFIX}", b"half")

    (root / "managed" / CLIP).unlink()
    for day in range(1, 10):
        _list_assets(root, _asset(f"day {day}", OTHER))
        _write(root / "managed" / OTHER, b"other")
        assert _off_library(tmp_path, share, root, now=NOW + timedelta(days=day)).status == "made"

    kept = _tree(target)
    assert kept[f"managed/{CLIP}"] == b"clip" * 1000
    assert all(kept[name] == b"theirs" for name in foreign)
    assert f"managed/{OTHER}{backup.PART_SUFFIX}" not in kept
    versions = sorted(
        path.name
        for path in (target / "library-versions").iterdir()
        if backup._LIBRARY_VERSION.fullmatch(path.name)
    )
    assert versions == [
        f"library-{NOW + timedelta(days=day):%Y%m%dT%H%M%SZ}.json" for day in range(3, 10)
    ]


@pytest.mark.parametrize("fault", ["read_back", "closing", "job"])
def test_a_library_copy_cut_short_keeps_the_previous_listing(tmp_path, monkeypatch, fault):
    share, root = _share(tmp_path), _library(tmp_path)
    target = share / backup.OFF_PC_LIBRARY_FOLDER_NAME
    assert _off_library(tmp_path, share, root, now=NOW).status == "made"
    before = _tree(target)
    _write(root / "managed" / OTHER, b"x" * (3 * 1024 * 1024))
    _list_assets(root, _asset("new", OTHER))
    monkeypatch.setattr(backup, "JOB_LOOK_SECONDS", 0.0)
    answers = iter([False, False, False])  # the second block of the large file stops it
    kwargs = {}
    if fault == "read_back":
        monkeypatch.setattr(backup, "_digest", lambda _path, _closing: "damaged")
    else:
        kwargs["closing" if fault == "closing" else "job_running"] = lambda: next(answers, True)

    outcome = _off_library(tmp_path, share, root, **kwargs)

    assert outcome.status == {"read_back": "failed", "closing": "cancelled", "job": "busy"}[fault]
    assert _tree(target) == before


def test_the_newest_verified_backup_goes_off_the_pc_and_two_are_kept(tmp_path, monkeypatch):
    share = _share(tmp_path)
    target = share / backup.OFF_PC_DATABASE_FOLDER_NAME
    _write(tmp_path / "state" / "jobs.sqlite3", b"live")
    _write(tmp_path / "state" / "backups" / "jobs-20260109T000000Z.sqlite3.partial", b"half")
    assert _off_database(tmp_path, share).status == "no_backup"
    assert list(share.iterdir()) == []
    foreign = ["jobs-before-compact-20250101.sqlite3", "jobs.sqlite3", "mine.partial"]
    for name in foreign:
        _write(target / name, b"theirs")
    _write(target / f"jobs-20250101T000000Z.sqlite3{backup.PART_SUFFIX}", b"half")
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
    monkeypatch.setattr(backup.shutil, "disk_usage", lambda _path: usage)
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
