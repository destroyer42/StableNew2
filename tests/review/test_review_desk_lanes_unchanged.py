"""SYNC-SPEED-3 (1): the desktop lanes are read again only when the evidence or the lane index changed (hermetic)."""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from src.learning.learning_record import LearningRecordWriter
from src.review import review_desk_lanes
from src.review.review_desk_lanes import (
    SEEN_FOR_SECONDS,
    keep_metadata,
    read_desk_lanes_if_changed,
)
from src.review.review_evidence import file_sha256, save_disposition
from src.review.review_lists import default_lists


class Env:
    def __init__(self, tmp_path: Path) -> None:
        self.index = tmp_path / "ledger.sqlite3"
        self.writer = LearningRecordWriter(tmp_path / "learning")
        self.tmp = tmp_path
        self.now = 100.0

    def keep(self, name: str, lane: str = "rework") -> None:
        path = self.tmp / name
        Image.new("RGB", (8, 8), (ord(name[0]), 20, 40)).save(path)
        save_disposition(
            self.writer,
            image_path=path,
            disposition="retain",
            artifact_sha256=file_sha256(path),
            metadata=keep_metadata(default_lists(), path, lane_id=lane),
        )


def _read(env, seen):
    return read_desk_lanes_if_changed(
        env.writer.records_path, seen, index_path=env.index, timer=lambda: env.now
    )


def test_an_unchanged_read_gives_nothing_to_show(tmp_path, monkeypatch):
    calls: list[int] = []
    real = review_desk_lanes.read_desk_lanes
    monkeypatch.setattr(
        review_desk_lanes, "read_desk_lanes", lambda *a, **k: calls.append(1) or real(*a, **k)
    )
    env = Env(tmp_path)
    env.keep("a.png")

    lanes, seen = _read(env, None)
    assert lanes is not None and lanes.count("rework") == 1 and len(calls) == 1
    for _ in range(5):
        again, seen_again = _read(env, seen)
        assert again is None and seen_again is seen
    assert len(calls) == 1


def test_a_new_decision_is_read(tmp_path):
    env = Env(tmp_path)
    env.keep("a.png")
    _lanes, seen = _read(env, None)
    env.keep("b.png", lane="gallery")

    lanes, newer = _read(env, seen)

    assert lanes is not None and lanes.count("rework") == 1 and lanes.count("gallery") == 1
    assert newer != seen
    assert _read(env, newer)[0] is None


def test_a_job_noted_for_an_item_is_read(tmp_path):
    from datetime import UTC, datetime

    from src.review.review_lanes import LaneIndex

    env = Env(tmp_path)
    env.keep("a.png")
    lanes, seen = _read(env, None)
    [item] = lanes.items("rework")
    assert item.state == "waiting"
    index = LaneIndex(env.index)
    try:
        index.note_jobs(item.entry.digest, ["job-1"], datetime.now(UTC))
    finally:
        index.close()

    changed, _seen = _read(env, seen)

    assert changed is not None and changed.items("rework")[0].state == "started"


def test_the_lanes_are_read_again_after_a_while(tmp_path):
    env = Env(tmp_path)
    env.keep("a.png")
    _lanes, seen = _read(env, None)
    env.now += SEEN_FOR_SECONDS - 1
    assert _read(env, seen)[0] is None

    env.now += 2

    assert _read(env, seen)[0] is not None
