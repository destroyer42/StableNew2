"""USER-DATA-BACKUP: the daily dated copy of the user data that exists only on this PC. Temporary folders only."""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from src.app import user_data_backup as backup
from src.app.user_data_backup import Source, back_up_user_data, copies, default_sources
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
