"""PC-LEARNED-PARSE: the learning records are parsed once, only new lines are read, and no reader can change them."""

from __future__ import annotations

import copy
import json
import os
import pickle
import threading
from pathlib import Path
from typing import Any

import pytest

from src.learning import record_store
from src.learning.decision_rates import read_current_decisions
from src.learning.intelligence_sources import read_rating_log
from src.learning.record_store import RecordStore, read_records, rows_of_kind
from src.utils import part_times


def _line(number: int, **metadata: Any) -> bytes:
    row = {
        "run_id": f"run-{number}",
        "primary_model": "test.safetensors",
        "metadata": {"record_kind": "review_disposition", "tags": ["a", ["b"]], **metadata},
        "outputs": [],
    }
    return json.dumps(row).encode() + b"\n"


def _append(path: Path, data: bytes) -> None:
    with path.open("ab") as stream:
        stream.write(data)


def _ids(file: Any) -> list[str]:
    return [row["run_id"] for row in file.rows]


@pytest.fixture
def path(tmp_path: Path) -> Path:
    found = tmp_path / "learning_records.jsonl"
    found.write_bytes(b"".join(_line(number) for number in range(5)))
    return found


@pytest.fixture
def parsed(monkeypatch) -> list[bytes]:
    """Every line that is parsed."""

    lines: list[bytes] = []
    real = record_store._Parser.line

    def counting(self: Any, number: int, raw: bytes) -> None:
        lines.append(raw)
        real(self, number, raw)

    monkeypatch.setattr(record_store._Parser, "line", counting)
    return lines


def _same_as_a_whole_read(store: RecordStore, path: Path) -> None:
    kept, whole = store.read(path), RecordStore().read(path)
    assert kept.rows == whole.rows
    assert kept.damaged == whole.damaged
    assert kept.undecodable == whole.undecodable


def test_an_unchanged_file_is_parsed_once(path, parsed):
    store = RecordStore()

    assert store.read(path) is store.read(path)
    assert len(parsed) == 5


def test_only_the_new_lines_are_parsed(path, parsed):
    store = RecordStore()
    before = store.read(path)
    parsed.clear()

    _append(path, _line(5) + b"{broken\n" + _line(6))
    after = store.read(path)

    assert len(parsed) == 3
    assert _ids(after) == [f"run-{number}" for number in range(7)]
    assert [number for number, _why in after.damaged] == [7]
    assert after.rows[0] is before.rows[0]
    assert len(before.rows) == 5  # what an earlier reader holds does not grow
    _same_as_a_whole_read(store, path)


def test_a_shorter_file_is_read_whole_again(path):
    store = RecordStore()
    store.read(path)

    with path.open("r+b") as stream:
        stream.truncate(len(_line(0)) * 2)

    assert _ids(store.read(path)) == ["run-0", "run-1"]


def test_a_replaced_longer_file_is_read_whole_again(path):
    store = RecordStore()
    store.read(path)

    other = path.with_name("other.tmp")
    other.write_bytes(b"".join(_line(number) for number in range(10, 20)))
    os.replace(other, path)

    assert _ids(store.read(path)) == [f"run-{number}" for number in range(10, 20)]


def test_a_file_whose_start_changed_is_read_whole_again(path):
    store = RecordStore()
    store.read(path)

    with path.open("r+b") as stream:
        stream.write(_line(9))
    _append(path, _line(5))

    assert _ids(store.read(path)) == ["run-9", "run-1", "run-2", "run-3", "run-4", "run-5"]


def test_a_file_changed_at_the_same_size_is_read_whole_again(path):
    store = RecordStore()
    stat = path.stat()
    store.read(path)

    with path.open("r+b") as stream:
        stream.write(_line(9))
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))

    assert _ids(store.read(path))[0] == "run-9"


def test_a_half_written_line_is_read_when_it_is_whole(path):
    store = RecordStore()
    store.read(path)
    line = _line(5)

    _append(path, line[:20])
    half = store.read(path)
    assert len(half.rows) == 5
    assert [number for number, _why in half.damaged] == [6]
    _same_as_a_whole_read(store, path)

    _append(path, line[20:] + _line(6))
    whole = store.read(path)
    assert _ids(whole)[5:] == ["run-5", "run-6"]
    assert whole.damaged == ()
    _same_as_a_whole_read(store, path)


def test_a_last_line_without_its_end_counts_once(path):
    store = RecordStore()
    _append(path, _line(5).rstrip(b"\n"))
    assert len(store.read(path).rows) == 6

    _append(path, b"\n" + _line(6))

    assert _ids(store.read(path)) == [f"run-{number}" for number in range(7)]


def test_two_readers_at_once_share_one_read(path, parsed):
    store = RecordStore()
    start = threading.Barrier(4)
    found: list[Any] = []

    def read() -> None:
        start.wait(10)
        found.append(store.read(path))

    threads = [threading.Thread(target=read) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)

    assert len(found) == 4
    assert all(file is found[0] for file in found)
    assert len(parsed) == 5


@pytest.mark.parametrize(
    "change",
    [
        lambda row: row.update(run_id="x"),
        lambda row: row.__setitem__("run_id", "x"),
        lambda row: row.pop("run_id"),
        lambda row: row.setdefault("new", 1),
        lambda row: row["metadata"].clear(),
        lambda row: row["metadata"]["tags"].append("c"),
        lambda row: row["metadata"]["tags"][1].sort(),
        lambda row: row["outputs"].append("c"),
    ],
)
def test_a_reader_cannot_change_a_row(path, change):
    row = RecordStore().read(path).rows[0]

    with pytest.raises(TypeError, match="read-only"):
        change(row)

    assert row == json.loads(_line(0))


@pytest.mark.parametrize("copied", [copy.deepcopy, lambda row: pickle.loads(pickle.dumps(row))])
def test_a_copy_of_a_row_can_be_changed(path, copied):
    row = RecordStore().read(path).rows[0]

    mine = copied(row)
    mine["metadata"]["tags"].append("c")

    assert type(mine) is dict
    assert row["metadata"]["tags"] == ["a", ["b"]]
    assert json.dumps(row).encode() + b"\n" == _line(0)


def test_a_missing_file_raises_and_is_forgotten(path):
    store = RecordStore()
    store.read(path)
    path.unlink()

    with pytest.raises(FileNotFoundError):
        store.read(path)


def test_bytes_that_are_not_text_are_told_to_a_strict_reader(path):
    _append(path, b'{"run_id": "\xff"}\n' + _line(5))

    file = RecordStore().read(path)

    assert len(file.rows) == 7
    with pytest.raises(UnicodeDecodeError):
        file.check_text()
    assert read_rating_log(path, None).problems == (
        "Learning rating log could not be read (UnicodeDecodeError).",
    )


def test_a_file_over_the_limit_is_read_but_not_kept(path, parsed, caplog):
    store = RecordStore(limit=1)

    with caplog.at_level("WARNING"):
        assert len(store.read(path).rows) == 5
        assert len(store.read(path).rows) == 5

    assert len(parsed) == 10
    assert len([r for r in caplog.records if "not kept" in r.getMessage()]) == 1


def test_the_readers_share_one_parse(path, parsed):
    _append(path, _line(5, artifact_sha256="a" * 64, review_disposition="retain"))

    assert len(read_current_decisions(path)) == 1
    read_rating_log(path, None)
    assert len(list(rows_of_kind(path, ("review_disposition",)))) == 6
    assert list(rows_of_kind(path, ("ai_look",))) == []
    assert len(read_records(path).rows) == 6

    assert len(parsed) == 6


def test_the_parse_time_is_a_named_part(path):
    with part_times.collect() as parts, part_times.part("planner"):
        RecordStore().read(path)

    assert set(parts) == {"records", "planner"}
