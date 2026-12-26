"""OUTPUT-COPY-RESTORE: kept pictures and clips go to the off-PC folder and come back. Temporary folders only."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from datetime import datetime
from pathlib import Path

import pytest

from src.app import job_database_care as care
from src.app import kept_output_copy as kept
from src.app.off_pc_copy import PART_SUFFIX
from src.app.storage_notices import OffPcNotice
from src.photo_optimize.paths import io_path
from tests.app.test_job_database_care import (
    _database,
    inline_threads,  # noqa: F401 - autouse fixture: inline worker, no real second drive, no notices
)
from tests.app.test_output_backup_gaps import Care, _off_pc_notice
from tests.app.test_user_data_backup import (
    _share,
    _tree,
    _write,
    no_acl_change,  # noqa: F401 - autouse fixture: no icacls
)
from tools import copy_kept_outputs, restore_kept_output

ROOMY = 400_000_000_000


class Pc:
    """A PC with a small job database, an output folder, review decisions and an off-PC folder."""

    def __init__(self, tmp_path: Path) -> None:
        self.database = _write(tmp_path / "state" / "jobs.sqlite3", b"d" * 1000)
        self.records = tmp_path / "learning" / "learning_records.jsonl"
        self.records.parent.mkdir()
        self.output = tmp_path / "output"
        self.share = _share(tmp_path)
        self.target = self.share / kept.KEPT_FOLDER_NAME

    def decide(
        self,
        path: Path,
        disposition: str,
        *,
        favorite: bool = False,
        digest: str = "",
        at: str = "2026-12-25T10:00:00",
    ) -> str:
        digest = digest or _sha(path.read_bytes())
        facts = {
            "record_kind": "review_disposition",
            "review_disposition": disposition,
            "artifact_sha256": digest,
            "image_path": str(path),
        }
        if favorite:
            facts["review_favorite"] = True
        row = {"run_id": "r", "timestamp": at, "metadata": facts}
        with open(self.records, "a", encoding="utf-8") as stream:
            stream.write(json.dumps(row) + "\n")
        return digest

    def make(self, name: str, data: bytes, disposition: str = "retain", **kwargs) -> str:
        return self.decide(_write(self.output / name, data), disposition, **kwargs)

    def copy(self, **kwargs):
        return kept.copy_kept_outputs_off_pc(self.database, str(self.share), self.records, **kwargs)

    def files(self) -> dict[str, bytes]:
        folder = self.target / kept.FILES_FOLDER_NAME
        return {Path(name).name: data for name, data in _tree(folder).items()}

    def marks(self) -> dict[str, str]:
        return {digest: entry["mark"] for digest, entry in kept.read_list(self.target).items()}


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def pc(tmp_path, monkeypatch) -> Pc:
    monkeypatch.setattr(kept, "_differs", set())
    _free(monkeypatch, ROOMY)
    return Pc(tmp_path)


def _free(monkeypatch, free: int) -> None:
    usage = shutil._ntuple_diskusage(2 * ROOMY, 2 * ROOMY - free, free)
    monkeypatch.setattr(kept.shutil, "disk_usage", lambda _path: usage)


def test_only_marked_files_are_copied_and_a_later_pass_adds_later_marks(pc):
    picture = pc.make("a.png", b"picture")
    clip = pc.make("b.MP4", b"clip", favorite=True)
    pc.make("c.png", b"deleted", "discard")
    pc.make("d.png", b"held", "hold")
    _write(pc.output / "e.png", b"never decided")

    outcome = pc.copy()

    assert (outcome.status, outcome.detail) == ("made", "")
    assert pc.files() == {f"{picture}.png": b"picture", f"{clip}.mp4": b"clip"}
    assert pc.marks() == {picture: "keep", clip: "favorite"}
    assert kept.read_list(pc.target)[picture]["path"] == str(pc.output / "a.png")

    before = _tree(pc.share)
    assert pc.copy().status == "recent"
    assert _tree(pc.share) == before

    later = pc.decide(pc.output / "e.png", "retain")
    assert pc.copy().status == "made"
    assert set(pc.files()) == {f"{picture}.png", f"{clip}.mp4", f"{later}.png"}


def test_a_finished_file_stays_when_the_pc_file_or_its_mark_goes(pc):
    gone, unmarked = pc.make("a.png", b"gone"), pc.make("b.png", b"unmarked")
    pc.copy()
    files = pc.files()
    (pc.output / "a.png").unlink()
    pc.decide(pc.output / "b.png", "discard")
    folder = pc.target / kept.FILES_FOLDER_NAME / gone[:2]
    half = _write(folder / f"{gone}.png{PART_SUFFIX}", b"ha")
    foreign = _write(folder / f"note.txt{PART_SUFFIX}", b"not ours")

    assert pc.copy().status == "recent"

    assert not half.exists() and foreign.exists()
    foreign.unlink()
    assert pc.files() == files
    assert pc.marks() == {gone: "keep", unmarked: ""}


def test_mark_copy_lose_restore_compare(pc, capsys):
    digest = pc.make("Pipeline/run 1/a.png", b"the picture", favorite=True)
    path = pc.output / "Pipeline" / "run 1" / "a.png"
    os.utime(path, ns=(10**18, 10**18))
    pc.copy()
    shutil.rmtree(pc.output)
    share = ["--share", str(pc.share)]
    before = _tree(pc.share)

    assert restore_kept_output.main([*share, "find", "RUN 1"]) == 0
    assert digest in capsys.readouterr().out
    assert restore_kept_output.main([*share, "restore", digest]) == 0

    assert _sha(path.read_bytes()) == digest
    assert abs(path.stat().st_mtime_ns - 10**18) < 2 * 10**9
    assert _tree(pc.output) == {
        "Pipeline/run 1/a.png": b"the picture"
    }  # nothing half-written stays
    assert _tree(pc.share) == before


@pytest.mark.parametrize("links", [True, False])
def test_restore_never_overwrites_and_refuses_a_damaged_copy(pc, monkeypatch, links):
    if not links:

        def refuse(*_args):
            raise OSError("no hard links here")

        monkeypatch.setattr(kept.os, "link", refuse)
    digest = pc.make("a.png", b"good")
    pc.copy()
    path = _write(pc.output / "a.png", b"something newer")
    share = ["--share", str(pc.share)]

    assert restore_kept_output.main([*share, "restore", digest]) == 1
    assert path.read_bytes() == b"something newer"

    other = pc.output / "back" / "a.png"
    assert kept.restore_kept(pc.target, digest, other) == other
    assert other.read_bytes() == b"good"

    _write(pc.target / kept.FILES_FOLDER_NAME / digest[:2] / f"{digest}.png", b"rot!")
    with pytest.raises(OSError, match="damaged"):
        kept.restore_kept(pc.target, digest, pc.output / "new" / "a.png")
    assert list((pc.output / "new").iterdir()) == []
    assert restore_kept_output.main([*share, "restore", "0" * 64]) == 1


def test_restore_keeps_a_file_that_appears_while_it_copies(pc, monkeypatch):
    digest = pc.make("a.png", b"good")
    pc.copy()
    path = pc.output / "a.png"
    path.unlink()
    real = kept._publish

    def slow(*args):
        real(*args)
        path.write_bytes(b"made meanwhile")

    monkeypatch.setattr(kept, "_publish", slow)
    with pytest.raises(FileExistsError):
        kept.restore_kept(pc.target, digest)
    assert _tree(pc.output) == {"a.png": b"made meanwhile"}


def test_a_different_file_on_the_share_is_never_replaced(pc, monkeypatch):
    digest = pc.make("a.png", b"good")
    there = pc.target / kept.FILES_FOLDER_NAME / digest[:2] / f"{digest}.png"
    real = kept._copy_bytes

    def raced(source, target, stop):
        found = real(source, target, stop)
        there.write_bytes(b"other")
        return found

    monkeypatch.setattr(kept, "_copy_bytes", raced)
    outcome = pc.copy()
    assert outcome.status == "failed" and "already there" in outcome.detail
    assert pc.files() == {there.name: b"other"}
    monkeypatch.setattr(kept, "_copy_bytes", real)
    pc.copy()
    assert pc.files() == {there.name: b"other"}


def test_a_file_that_reads_back_wrong_gets_no_name(pc, monkeypatch):
    pc.make("a.png", b"good")
    monkeypatch.setattr("src.app.off_pc_copy._digest", lambda _path, _stop: "0" * 64)

    # The list is written first and does not read back either, so nothing at all is named.
    assert pc.copy().status == "failed"
    assert _tree(pc.share) == {}

    monkeypatch.undo()
    _free(monkeypatch, ROOMY)
    real = kept._publish

    def damaged(partial, *args):
        partial.write_bytes(b"baad")
        real(partial, *args)

    monkeypatch.setattr(kept, "_publish", damaged)
    outcome = pc.copy()
    assert outcome.status == "failed" and "not written correctly" in outcome.detail
    assert pc.files() == {}


def test_changed_and_missing_files_are_counted_and_not_copied_or_read_again(pc, monkeypatch):
    pc.make("a.png", b"before")
    _write(pc.output / "a.png", b"after it was marked")
    pc.make("b.png", b"moved away")
    (pc.output / "b.png").unlink()

    first = pc.copy()

    assert first.status == "recent" and pc.files() == {}
    assert "1 marked files are no longer" in first.detail and "1 files changed" in first.detail
    monkeypatch.setattr(kept, "_put_kept", lambda *_args: pytest.fail("read again"))
    assert pc.copy().detail == first.detail


def test_a_job_or_closing_stops_the_copy_and_the_next_pass_goes_on(pc, monkeypatch):
    favorite = pc.make("z.png", b"favorite", favorite=True)
    digests = {favorite} | {pc.make(f"{n}.png", b"%d" % n) for n in range(3)}
    running: list[bool] = []
    monkeypatch.setattr("src.app.user_data_backup.JOB_LOOK_SECONDS", 0.0)
    real = kept._put_kept

    def then_a_job_starts(*args):
        done = real(*args)
        running.append(True)
        return done

    monkeypatch.setattr(kept, "_put_kept", then_a_job_starts)
    assert pc.copy(job_running=lambda: bool(running)).status == "busy"
    assert set(pc.files()) == {f"{favorite}.png"}  # favorites go first
    assert set(pc.marks()) == digests  # every file there has its line already
    assert pc.copy(job_running=lambda: True).status == "busy"
    assert pc.copy(closing=lambda: True).status == "cancelled"

    monkeypatch.setattr(kept, "_put_kept", real)
    assert pc.copy().status == "made"
    assert set(pc.files()) == {f"{digest}.png" for digest in digests}


def test_it_copies_nothing_unless_room_stays_free_for_the_other_backups(pc, monkeypatch):
    pc.make("a.png", b"x" * 500)
    listing = 2 * len(kept._list_bytes(kept._updated({}, kept.read_marks(pc.records))))
    enough = 500 + 10_000_000_000 + listing

    _free(monkeypatch, enough - 1)
    outcome = pc.copy()
    assert outcome.status == "low_disk" and "must stay free for the other backups" in outcome.detail
    assert _tree(pc.share) == {}

    _free(monkeypatch, enough)
    assert pc.copy().status == "made"


def test_it_warns_before_the_share_is_full(pc, monkeypatch):
    monkeypatch.setattr(kept, "_now", lambda: datetime(2026, 12, 26, 10))
    monkeypatch.setattr(kept, "KEEP_FREE_BYTES", 1000)
    # The first mark is ten days old: 2,000 bytes in ten days is 6,000 a month.
    pc.make("old.png", b"o" * 1000, at="2026-12-16T10:00:00")
    pc.make("new.png", b"n" * 1000, at="2026-12-25T10:00:00")
    _free(monkeypatch, 6000)
    assert pc.copy().filling_up == ""

    _free(monkeypatch, 5999)
    assert "lasts about 30 days" in pc.copy().filling_up

    # Marks from before the last 30 days are no growth; then only the fixed floor counts.
    monkeypatch.setattr(kept, "_now", lambda: datetime(2027, 6, 1))
    _free(monkeypatch, 1000)
    assert pc.copy().filling_up == ""
    _free(monkeypatch, 999)
    text = pc.copy().filling_up
    assert "filling up" in text and "lasts" not in text


def test_the_month_counts_only_marked_files_with_a_readable_time(monkeypatch):
    monkeypatch.setattr(kept, "_now", lambda: datetime(2026, 12, 31))
    marks = {
        "a": kept.Mark("a", "keep", "", "2026-12-30T00:00:00"),
        "b": kept.Mark("b", "", "", "2026-01-01T00:00:00"),
        "c": kept.Mark("c", "keep", "", "2026-02-01T00:00:00"),
        "d": kept.Mark("d", "keep", "", "no time"),
    }
    assert kept._month_bytes(marks, dict.fromkeys("abcd", 100)) == 100
    assert kept._month_bytes({}, {}) == 0
    assert kept._age_days("2026-12-30T00:00:00+00:00", kept._now()) == pytest.approx(1, abs=0.6)


def test_the_filling_up_notice_stands_beside_a_failure_and_ends_with_the_folder():
    notice = OffPcNotice()
    text = kept._filling_up(12_300_000_000, 19_000_000_000)
    assert "12.3 GB free" in text and "19.0 GB a month" in text and "19 days" in text
    notice.note_room(text)
    assert _off_pc_notice() == text
    notice.note("job database", "failed")
    assert "copying failed" in (_off_pc_notice() or "") and text in (_off_pc_notice() or "")
    notice.note("job database", "made")
    assert _off_pc_notice() == text
    notice.note_room("")
    assert _off_pc_notice() is None
    notice.note_room(text)
    notice.note("user data", "off")
    assert _off_pc_notice() is None


@pytest.mark.parametrize(
    ("answer", "stops"),
    [
        ((200, {"paused": False, "running": None}), False),
        ((200, {"paused": True, "running": None}), True),
        ((200, {"paused": False, "running": {"id": "j"}}), True),
        ((500, {"error": "x"}), True),
        ((200, {}), True),
        (copy_kept_outputs.NotRunning("closed"), True),
    ],
)
def test_the_hand_command_runs_only_while_the_open_queue_is_free(
    pc, monkeypatch, capsys, answer, stops
):
    def call(*_args, **_kwargs):
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(copy_kept_outputs, "call", call)
    pc.make("a.png", b"good")
    places = ["--share", str(pc.share), "--records", str(pc.records)]
    code = copy_kept_outputs.main([*places, "--database", str(pc.database)])
    assert (code, bool(pc.files())) == ((1, False) if stops else (0, True))
    assert ("busy" if stops else "made") in capsys.readouterr().out


def test_the_size_limit_counts_what_is_there(pc, monkeypatch):
    pc.make("a.png", b"x" * 600)
    monkeypatch.setattr(kept, "LIMIT_BYTES", 1000)
    assert pc.copy().status == "made"
    before = _tree(pc.share)

    pc.make("b.png", b"y" * 600)
    outcome = pc.copy()

    assert outcome.status == "limit" and "limit" in outcome.detail
    assert _tree(pc.share) == before
    notice = OffPcNotice()
    notice.note("kept pictures and clips", outcome.status)
    assert "kept pictures and clips: its size limit is reached" in (_off_pc_notice() or "")


def test_a_damaged_list_is_reported_and_never_written_over(pc):
    pc.make("a.png", b"good")
    path = _write(pc.target / kept.LIST_NAME, b'{"schema": "stablenew.kept-files.v1", "fil')
    assert pc.copy().status == "failed"
    assert _tree(pc.target) == {kept.LIST_NAME: path.read_bytes()}

    escape = {"schema": kept.LIST_SCHEMA, "files": {"a" * 64: {"file": "../../x.png", "path": "x"}}}
    path.write_text(json.dumps(escape), encoding="utf-8")
    with pytest.raises(ValueError, match="damaged entry"):
        kept.read_list(pc.target)


def test_long_paths_are_copied_and_restored(pc, tmp_path):
    deep = tmp_path / "output" / ("d" * 90) / ("e" * 90) / ("f" * 60 + ".png")
    assert len(str(deep)) > 260
    os.makedirs(io_path(str(deep.parent)))
    long = Path(io_path(str(deep)))
    long.write_bytes(b"deep")
    digest = pc.decide(deep, "retain", digest=_sha(b"deep"))

    assert pc.copy().status == "made"
    long.unlink()
    assert kept.restore_kept(pc.target, digest) == deep
    assert long.read_bytes() == b"deep"


@pytest.mark.skipif(os.name != "nt", reason="a UNC name of a local folder needs Windows")
def test_a_share_named_the_unc_way_works(pc):
    drive, rest = os.path.splitdrive(str(pc.share))
    unc = Path(f"//localhost/{drive[0]}$" + rest.replace(os.sep, "/"))
    try:
        reachable = unc.is_dir()
    except OSError:
        reachable = False
    if not reachable:
        pytest.skip("the administrative share of this drive is closed")
    digest = pc.make("a.png", b"good")
    pc.share, pc.target = unc, unc / kept.KEPT_FOLDER_NAME

    assert pc.copy().status == "made"
    (pc.output / "a.png").unlink()
    assert kept.restore_kept(pc.target, digest).read_bytes() == b"good"


@pytest.mark.parametrize(
    ("path", "suffix"),
    [
        (r"\\nas\share\out\a.PNG", ".png"),
        (r"C:\out.d\a", ""),
        ("/home/x/a.webm", ".webm"),
        ("a.not-a-suffix", ""),
    ],
)
def test_the_name_on_the_share_takes_only_a_plain_suffix(path, suffix):
    assert kept._suffix(path) == suffix


def test_the_switch_is_off_until_it_is_set_to_true(tmp_path, monkeypatch):
    monkeypatch.setattr("src.utils.settings_storage.resolve_settings_dir", lambda: tmp_path)
    assert kept.kept_records_path() is None
    for value, on in ((False, False), ("yes", False), (True, True)):
        _write(tmp_path / "settings.json", json.dumps({kept.KEPT_SETTING: value}).encode())
        assert (kept.kept_records_path() is not None) is on


def test_the_care_pass_runs_it_only_when_switched_on_and_clears_its_notice(
    pc, tmp_path, monkeypatch
):
    _database(tmp_path)
    digest = pc.make("a.png", b"good")
    switch: list[Path | None] = [None]
    app = Care(tmp_path, monkeypatch, off_pc=lambda: str(pc.share), kept_records=lambda: switch[0])
    app.tick()
    assert not pc.target.exists()

    switch[0] = pc.records
    _free(monkeypatch, 5)
    monkeypatch.setattr(
        care, "copy_job_database_off_pc", lambda *_a, **_k: care.BackupOutcome("recent")
    )
    log = app.tick()
    assert "kept pictures and clips copy not made" in log and "folder is filling up" in log
    assert "folder is filling up" in (_off_pc_notice() or "")
    assert "kept pictures and clips: too little free space there" in (_off_pc_notice() or "")
    assert not pc.target.exists()

    switch[0] = None
    app.tick()
    assert "kept pictures" not in (_off_pc_notice() or "")
    assert "filling up" not in (_off_pc_notice() or "")

    switch[0] = pc.records
    _free(monkeypatch, ROOMY)
    assert "Kept pictures and clips also copied off this PC" in app.tick()
    assert set(pc.files()) == {f"{digest}.png"}
