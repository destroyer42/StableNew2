"""CLIP-REVIEW CR-3: the PC keeps at most one Best per clip group when it applies phone decisions.

The phone enforces it for one phone; two phones deciding at the same moment can each send a Best. The PC then lets the
later applied Best win and clears the earlier one with a new revision, so ``read_clip_reviews`` shows one.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

from src.learning.learning_record import LearningRecordWriter
from src.review.clip_review import (
    RECORD_KIND,
    ClipReview,
    read_clip_reviews,
    save_clip_review,
)

GROUP = "0123456789abcdef"
OTHER_GROUP = "fedcba9876543210"


def _sha(number: int) -> str:
    return f"{number:064x}"


def _save(path: Path, number: int, *, best: bool | None = True, group: str = GROUP, **extra):
    review = ClipReview(
        ratings=extra.pop("ratings", (("motion", "good"),)),
        group=group,
        best=best,
        group_size=3,
    )
    return save_clip_review(
        LearningRecordWriter(path),
        review,
        job_id=f"job-{number}",
        artifact_sha256=_sha(number),
        decision_record_id=f"record-{number}",
        **extra,
    )


def _bests(path: Path, group: str = GROUP) -> list[str]:
    return sorted(
        row.job_id for row in read_clip_reviews(path).values() if row.group == group and row.best
    )


def test_the_later_best_wins_and_the_earlier_one_is_cleared_and_recorded(tmp_path) -> None:
    records = tmp_path / "learning_records.jsonl"
    _save(records, 1)
    _save(records, 2)

    assert _bests(records) == ["job-2"]
    current = read_clip_reviews(records)
    first = current[("job-1", _sha(1))]
    # The earlier clip got a new revision: best off, its own ratings and group kept, the cause recorded.
    assert (first.revision, first.best, first.group, first.group_size) == (2, False, GROUP, 3)
    assert first.categories == {"motion": "good"}
    rows = [json.loads(line) for line in records.read_text(encoding="utf-8").splitlines()]
    cleared = rows[1]["metadata"]["clip_review"]
    assert cleared["best_cleared_by"] == {"artifact_sha256": _sha(2), "job_id": "job-2"}
    assert cleared["decision_record_id"].startswith("record-2#best-moved:")
    # Nothing was rewritten: the original Best row is still the first line, then the clear, then the new Best.
    assert [row["metadata"]["clip_review"]["job_id"] for row in rows] == ["job-1", "job-1", "job-2"]
    assert rows[0]["metadata"]["clip_review"]["best"] is True
    assert current[("job-2", _sha(2))].best is True


def test_a_third_best_moves_it_again_and_only_the_group_is_touched(tmp_path) -> None:
    records = tmp_path / "learning_records.jsonl"
    _save(records, 1)
    _save(records, 4, group=OTHER_GROUP)
    _save(records, 2)
    _save(records, 3)

    assert _bests(records) == ["job-3"]
    assert _bests(records, OTHER_GROUP) == ["job-4"]  # another group keeps its own Best
    assert read_clip_reviews(records)[("job-4", _sha(4))].revision == 1


def test_a_decision_that_is_not_a_best_clears_nothing(tmp_path) -> None:
    records = tmp_path / "learning_records.jsonl"
    _save(records, 1)
    _save(records, 2, best=False)
    _save(records, 3, best=None)
    _save(records, 5, group="")  # not in a group

    assert _bests(records) == ["job-1"]
    assert len(records.read_text(encoding="utf-8").splitlines()) == 4


def test_the_same_clip_decided_best_again_keeps_its_mark_and_clears_nobody(tmp_path) -> None:
    records = tmp_path / "learning_records.jsonl"
    _save(records, 1)
    save_clip_review(
        LearningRecordWriter(records),
        ClipReview(group=GROUP, best=True, group_size=3),
        job_id="job-1",
        artifact_sha256=_sha(1),
        decision_record_id="record-1b",
    )

    assert _bests(records) == ["job-1"]
    assert read_clip_reviews(records)[("job-1", _sha(1))].revision == 2


def test_a_record_applied_twice_clears_once(tmp_path) -> None:
    records = tmp_path / "learning_records.jsonl"
    _save(records, 1)
    _save(records, 2)
    written = records.read_bytes()

    assert _save(records, 2) is None  # the outbox record is already saved
    assert records.read_bytes() == written


def test_a_failed_append_is_retried_and_still_ends_with_one_best(tmp_path, monkeypatch) -> None:
    records = tmp_path / "learning_records.jsonl"
    _save(records, 1)
    real = LearningRecordWriter.append_record
    calls = {"count": 0}

    def flaky(self, record):
        calls["count"] += 1
        return False if calls["count"] == 2 else real(self, record)  # the winner's own row

    monkeypatch.setattr(LearningRecordWriter, "append_record", flaky)
    try:
        _save(records, 2)
    except OSError:
        pass
    else:  # pragma: no cover
        raise AssertionError("the unconfirmed save must raise so the record stays pending")
    assert _bests(records) == []  # the old Best is cleared, the new one is not yet saved
    monkeypatch.undo()

    assert _save(records, 2) is not None  # the retry on a later cycle
    assert _bests(records) == ["job-2"]


def test_two_phones_deciding_at_once_leave_one_best(tmp_path) -> None:
    records = tmp_path / "learning_records.jsonl"
    gate = threading.Barrier(6)
    errors: list[BaseException] = []

    def decide(number: int) -> None:
        try:
            gate.wait()
            _save(records, number)
        except BaseException as error:  # noqa: BLE001 - reported below
            errors.append(error)

    threads = [threading.Thread(target=decide, args=(number,)) for number in range(1, 7)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert not errors
    assert len(_bests(records)) == 1
    # Every clip kept a row and the file holds only this kind's rows.
    lines = [json.loads(line) for line in records.read_text(encoding="utf-8").splitlines()]
    assert {line["metadata"]["record_kind"] for line in lines} == {RECORD_KIND}
    assert {key[0] for key in read_clip_reviews(records)} == {f"job-{n}" for n in range(1, 7)}
    # The last Best written is the one that stands: the one whose own row comes last.
    last_writer = [
        line["metadata"]["clip_review"]
        for line in lines
        if line["metadata"]["clip_review"].get("best")
    ][-1]
    assert _bests(records) == [last_writer["job_id"]]
