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
    assert any("User data backed up to" in line and "archived" in line for line in log)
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
        "phone-uploads-archived": "all",
    }


# --- archived phone uploads --------------------------------------------------------------------------------------------


def _phone_sources(tmp_path: Path, monkeypatch) -> tuple[Path, list[Source]]:
    from src.review import archive

    output = tmp_path / "output"
    monkeypatch.setattr(archive, "configured_output_root", lambda *_: output)
    wanted = ("phone-uploads", "phone-uploads-archived")
    return output, [item for item in default_sources(tmp_path) if item.label in wanted]


def _discard(output: Path, name: str, data: bytes) -> Path:
    """An upload moved to the archive the way Review's Discard does it."""

    from src.review.archive import archive_file

    upload = _write(output / "phone_uploads" / "2026-12" / name, data)
    outcome = archive_file(upload, output_root=output, protected_roots=())
    assert outcome.status == "moved" and not upload.exists()
    return Path(outcome.target)


def test_archived_phone_uploads_are_copied_go_off_the_pc_and_restore(tmp_path, monkeypatch):
    output, sources = _phone_sources(tmp_path, monkeypatch)
    _write(output / "phone_uploads" / "2026-12" / "kept.png", b"kept")
    archived = _discard(output, "gone.png", b"archived")

    outcome = _run(tmp_path, sources)
    sent = _off(tmp_path, _share(tmp_path))

    name = "phone-uploads-archived/2026-12/gone.png"
    assert outcome.status == "made" and outcome.detail == ""
    assert _names(outcome.path) == {"phone-uploads/2026-12/kept.png", name}
    assert sent.status == "made" and (sent.path / name).read_bytes() == b"archived"
    manifest = _manifest(outcome.path)
    archived.unlink()
    origin = Path(manifest["sources"]["phone-uploads-archived"])
    shutil.copyfile(outcome.path / name, origin / "2026-12" / "gone.png")
    assert archived.read_bytes() == b"archived"


@pytest.mark.parametrize("empty", [False, True])
def test_a_missing_or_empty_upload_archive_is_fine(tmp_path, monkeypatch, empty):
    output, sources = _phone_sources(tmp_path, monkeypatch)
    _write(output / "phone_uploads" / "2026-12" / "kept.png", b"kept")
    if empty:
        (output / "_archive" / "phone_uploads").mkdir(parents=True)

    outcome = _run(tmp_path, sources)

    assert outcome.status == "made" and outcome.detail == ""
    assert _names(outcome.path) == {"phone-uploads/2026-12/kept.png"}


def test_a_locked_archived_upload_is_left_out_and_copied_next_time(tmp_path, monkeypatch):
    output, sources = _phone_sources(tmp_path, monkeypatch)
    _write(output / "phone_uploads" / "2026-12" / "kept.png", b"kept")
    _discard(output, "busy.png", b"busy")
    copy_bytes = backup._copy_bytes

    def locked(source, target, closing):
        if source.name == "busy.png":
            raise PermissionError(13, "Permission denied")
        return copy_bytes(source, target, closing)

    monkeypatch.setattr(backup, "_copy_bytes", locked)
    first = _run(tmp_path, sources)
    monkeypatch.setattr(backup, "_copy_bytes", copy_bytes)
    second = _run(tmp_path, sources, now=NOW + timedelta(days=1))

    name = "phone-uploads-archived/2026-12/busy.png"
    assert first.status == "made" and "busy.png" in first.detail
    assert name not in _names(first.path)
    assert second.status == "made" and name in _names(second.path)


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


# --- a network share as the folder -------------------------------------------------------------------------------------

_LONG_NAME = "r" * 230 + ".json"
_FORMS = [
    (r"\\server\share\folder", r"\\?\UNC\server\share\folder"),
    (r"\\?\UNC\server\share\folder", r"\\?\UNC\server\share\folder"),
    (r"C:\folder", r"\\?\C:\folder"),
    (r"\\?\C:\folder", r"\\?\C:\folder"),
]


def _same_path(found: Path | str, windows: str, elsewhere: str) -> bool:
    """Off Windows there is no prefix: the path stays what it was."""

    wanted = windows if os.name == "nt" else elsewhere
    return os.path.abspath(found) == os.path.abspath(wanted)


@pytest.mark.parametrize(("plain", "extended"), _FORMS)
def test_only_a_long_path_gets_the_windows_form_of_its_kind(plain, extended):
    assert backup._long(Path(plain)) == Path(plain)
    long = backup._long(Path(f"{plain}\\{_LONG_NAME}"))
    assert _same_path(long, f"{extended}\\{_LONG_NAME}", f"{plain}\\{_LONG_NAME}")


@pytest.mark.parametrize(("plain", "extended"), _FORMS)
def test_the_clean_up_always_uses_the_windows_form_of_its_kind(monkeypatch, plain, extended):
    removed = []
    with monkeypatch.context() as patch:  # nothing is looked up: these places do not exist
        patch.setattr(Path, "is_dir", lambda _path: True)
        patch.setattr(Path, "is_symlink", lambda _path: False)
        patch.setattr(Path, "is_junction", lambda _path: False)
        patch.setattr(backup.shutil, "rmtree", removed.append)
        backup._remove(Path(plain))

    assert len(removed) == 1 and _same_path(removed[0], extended, plain)


def _network_form(folder: Path) -> Path:
    """``folder`` through this PC's own administrative share; off Windows the folder itself."""

    if os.name != "nt":
        return folder
    drive, rest = os.path.splitdrive(folder.resolve())
    share = Path(f"\\\\localhost\\{drive[0]}${rest}")
    if not os.path.isdir(share):
        pytest.skip("this account cannot reach the PC's own administrative share")
    return share


def test_a_share_gets_the_whole_copy_and_loses_only_the_backups_own_leftovers(tmp_path):
    share = _network_form(_share(tmp_path))
    target = share / backup.OFF_PC_FOLDER_NAME
    long_file = Path("records") / ("r" * 60) / ("s" * 150 + ".json")
    old = target / "user-data-20200105T000000Z"
    _write(old / backup.MANIFEST_NAME, b'{"made": "20200105T000000Z", "sources": {}}')
    _write(backup._long(old / long_file), b"old")
    partial = target / "user-data-20200106T000000Z.partial"
    _write(backup._long(partial / long_file), b"half")
    _write(target / "mine.partial" / "file.txt", b"theirs")
    home = tmp_path / "home"
    _write(home / "short.json", b"short")
    _write(backup._long(home / long_file), b"long")
    made = _run(tmp_path, [Source("packs", home)])

    outcome = _off(tmp_path, share)

    assert (outcome.status, outcome.detail) == ("made", "")
    assert {path.name for path in target.iterdir()} == {"mine.partial", outcome.path.name}
    assert _names(outcome.path) == {"packs/short.json", f"packs/{long_file.as_posix()}"}
    for folder in (made.path, outcome.path):
        assert (folder / "packs" / "short.json").read_bytes() == b"short"
        assert backup._long(folder / "packs" / long_file).read_bytes() == b"long"
    assert _off(tmp_path, share).status == "recent"


def test_a_clean_up_that_fails_costs_neither_the_new_copy_nor_an_older_one(tmp_path, monkeypatch):
    share, sources = _share(tmp_path), _photos(tmp_path)
    first = _run(tmp_path, sources).path
    older = _off(tmp_path, share).path
    leftover = _write(older.parent / "user-data-20200106T000000Z.partial" / "half.txt", b"x")
    newer = _run(tmp_path, sources, now=NOW + timedelta(days=1)).path
    before = _tree(first), _tree(newer), _tree(older)

    def refuse(*_args, **_kwargs):
        raise OSError("the network name is gone")

    with monkeypatch.context() as patch:
        patch.setattr(backup.shutil, "rmtree", refuse)
        outcome = _off(tmp_path, share)

    assert outcome.status == "made" and _tree(outcome.path) == _tree(newer)
    assert (_tree(first), _tree(newer), _tree(older)) == before
    assert leftover.is_file()
