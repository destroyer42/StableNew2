"""LEARNED-READERS: every reader of the learning records takes its rows from the shared store and answers as before."""

from __future__ import annotations

import copy
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from src.learning import daily_ten, fix_strength_outcome, learning_rating, record_store
from src.learning.learning_record import LearningRecordWriter
from src.learning.video_quality_review import VideoReviewStore
from src.review import ai_looks, rework_results

DIGEST = "a" * 64
OTHER = "b" * 64


def _row(number: int, **metadata: Any) -> dict[str, Any]:
    return {
        "run_id": f"run-{number}",
        "timestamp": f"2026-01-0{number}T00:00:00",
        "primary_model": "model.safetensors",
        "primary_sampler": "euler",
        "primary_scheduler": "normal",
        "metadata": metadata,
    }


def _rating(number: int, image: str, rating: int) -> dict[str, Any]:
    return _row(
        number,
        record_kind="learning_experiment_rating",
        experiment_id="exp",
        image_path=image,
        user_rating=rating,
        user_rating_raw=rating,
        user_notes="note",
        variant_value=["x", 1],
        rating_context={"tags": ["a"], "nested": {"k": 1}},
    )


def _look() -> ai_looks.AiLook:
    return ai_looks.AiLook(
        file_sha256=DIGEST,
        arm=ai_looks.ARMS[0],
        model_name="model:1",
        model_digest=OTHER,
        outcome=ai_looks.OUTCOME_DECLINED,
        latency_ms=5,
        looked_at="2026-01-05T00:00:00",
    )


def _rows() -> list[Any]:
    fix = {"answers": {"fixed": "fixed", "same": "yes"}}
    review = {
        "schema": "stablenew.video-quality-review.v1",
        "schema_version": 1,
        "experiment_id": "exp",
        "revision": 1,
        "entry_type": "clip_review",
        "job_id": "job-1",
        "artifact": {"sha256": DIGEST, "path": "clip.mp4"},
        "overall_rating": 4,
        "action_outcome": "achieved",
        "dimensions": {"temporal_continuity": 3},
        "notes": "ok",
    }
    return [
        _rating(1, "a.png", 2),
        _rating(2, "a.png", 5),
        _row(
            3,
            record_kind="learning_fix_strength_rating",
            experiment_id="exp",
            image_path="f.png",
            fix_strength=fix,
        ),
        _row(4, record_kind="video_workflow_quality_rating", video_quality_review=review),
        _row(5, record_kind="ai_look", ai_look=_look().payload()),
        _row(
            6,
            source="review_tab_disposition",
            record_kind="review_disposition",
            artifact_sha256=DIGEST,
            image_path="d.png",
            review_disposition="retain",
            decided_at="2026-01-06T00:00:00",
        ),
        _row(7, record_kind="review_rework_result", rework_job_id="job-9"),
    ]


#: After the rows above: a damaged line, an empty one, a line that is no object, and a last rating without a line end.
_TAIL_ROW = _rating(8, "b.png", 3)


def _write(path: Path, extra: bytes = b"") -> Path:
    lines = [json.dumps(row).encode() for row in _rows()]
    lines += [b'{"review_ exp ai_look" broken', b"", b'["exp", "review_", "ai_look"]', extra]
    lines.append(json.dumps(_TAIL_ROW).encode())
    path.write_bytes(b"\n".join(lines))
    return path


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return _write(tmp_path / "learning_records.jsonl")


@pytest.fixture
def parsed(monkeypatch) -> list[bytes]:
    lines: list[bytes] = []
    real = record_store._Parser.line

    def counting(self: Any, number: int, raw: bytes) -> None:
        lines.append(raw)
        real(self, number, raw)

    monkeypatch.setattr(record_store._Parser, "line", counting)
    return lines


def _ids(rows: Any) -> list[str]:
    return [row["run_id"] for row in rows]


def test_daily_ten_rows(path):
    rows = daily_ten._rows(path)
    assert _ids(rows) == [f"run-{number}" for number in range(1, 9)]

    found = daily_ten._evidence(path, datetime(2025, 1, 1, tzinfo=UTC))
    assert sum(found.rated.values()) == 2  # the two ratings of a.png count once
    assert found.rated_paths == {"a.png", "b.png"}
    assert [(item.group, item.digest) for item in found.decided] == [(daily_ten.KEEP, DIGEST)]


def test_learning_rating_current_ratings(path):
    assert learning_rating.current_ratings(path, "exp") == {"a.png": 5, "b.png": 3}


def test_fix_strength_rows(path):
    rows = fix_strength_outcome.read_rows(path, "exp")
    assert _ids(rows) == ["run-3"]
    assert fix_strength_outcome.answers_from_rows(rows) == {
        "f.png": {"fixed": "fixed", "same": "yes"}
    }
    assert fix_strength_outcome.read_rows(path, "other") == []


def test_video_review_load(path):
    stored = VideoReviewStore(path).load("exp")
    saved = stored.clips[("job-1", DIGEST)]
    assert len(stored.clips) == 1 and stored.preference is None
    assert (saved.revision, saved.draft.overall_rating, saved.artifact_path) == (1, 4, "clip.mp4")
    saved.draft.dimensions["temporal_continuity"] = 1
    assert VideoReviewStore(path).load("exp").clips[("job-1", DIGEST)].draft.dimensions == {
        "temporal_continuity": 3
    }


def test_ai_looks(path):
    assert ai_looks.read_looks(path) == {_look().key: _look()}


def test_rework_evidence(path):
    evidence = rework_results._Evidence(path)
    assert evidence.recorded == {"job-9"}
    assert {digest: _ids(rows) for digest, rows in evidence.decisions.items()} == {
        DIGEST: ["run-6"]
    }
    found = rework_results._decision_at(evidence.decisions[DIGEST], datetime(2026, 2, 1))
    assert found == {
        "run_id": "run-6",
        "disposition": "retain",
        "lane": "",
        "decided_at": "2026-01-06T00:00:00",
    }


def test_record_getters_stop_at_a_line_that_is_no_object(path):
    writer = LearningRecordWriter(path)

    # b.png comes after that line, so none of the three reaches it.
    assert writer.get_ratings_for_experiment("exp") == {"a.png": 5}
    assert writer.get_average_rating_for_variant("exp", ["x", 1]) == 3.5
    assert writer.is_image_rated("exp", "a.png") and not writer.is_image_rated("exp", "b.png")
    details = writer.get_rating_details_for_experiment("exp")
    assert sorted(details) == ["a.png", "f.png"]
    assert details["a.png"]["overall_rating"] == 5
    assert details["f.png"]["fix_strength"] == {"fixed": "fixed", "same": "yes"}


def test_rating_details_are_the_callers_own_copy(path):
    writer = LearningRecordWriter(path)
    before = copy.deepcopy(writer.get_rating_details_for_experiment("exp"))

    flags = writer.get_rating_details_for_experiment("exp")["a.png"]["context_flags"]
    flags["tags"].append("b")
    flags["nested"]["k"] = 2

    assert writer.get_rating_details_for_experiment("exp") == before


def _read_all(path: Path) -> list[Any]:
    writer = LearningRecordWriter(path)
    return [
        daily_ten._rows(path),
        learning_rating.current_ratings(path, "exp"),
        fix_strength_outcome.read_rows(path, "exp"),
        VideoReviewStore(path).load("exp").clips,
        ai_looks.read_looks(path),
        rework_results._Evidence(path).recorded,
        writer.get_ratings_for_experiment("exp"),
        writer.get_rating_details_for_experiment("exp"),
        writer.get_average_rating_for_variant("exp", ["x", 1]),
    ]


def test_all_readers_parse_the_file_once(path, parsed):
    _read_all(path)

    assert len(parsed) == len(path.read_bytes().split(b"\n"))


def test_a_missing_or_empty_file(tmp_path):
    missing, empty = tmp_path / "missing.jsonl", tmp_path / "empty.jsonl"
    empty.write_bytes(b"")

    for path in (missing, empty):
        assert _read_all(path) == [[], {}, [], {}, {}, set(), {}, {}, None]


def test_bytes_that_are_not_utf8(tmp_path):
    path = _write(tmp_path / "learning_records.jsonl", b'{"run_id": "\xff"}')
    writer = LearningRecordWriter(path)

    # The three getters read strictly and answer nothing; the others read with replacement characters.
    assert writer.get_ratings_for_experiment("exp") == {}
    assert writer.get_rating_details_for_experiment("exp") == {}
    assert writer.get_average_rating_for_variant("exp", ["x", 1]) is None
    assert len(daily_ten._rows(path)) == 8
    assert learning_rating.current_ratings(path, "exp") == {"a.png": 5, "b.png": 3}
    assert _ids(fix_strength_outcome.read_rows(path, "exp")) == ["run-3"]
    assert len(VideoReviewStore(path).load("exp").clips) == 1
    assert len(ai_looks.read_looks(path)) == 1
    assert rework_results._Evidence(path).recorded == {"job-9"}
