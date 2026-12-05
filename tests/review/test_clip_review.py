"""CLIP-REVIEW (CR-1): the ``video_clip_review`` rows on their own, and their isolation from image Learning."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

from src.learning.learning_record import LearningRecordWriter
from src.learning.recommendation_engine import RecommendationEngine
from src.learning.video_quality_review import ACTION_OUTCOME_VALUES
from src.review.clip_review import (
    ACTION_OUTCOME_OF,
    REASON_OF_BAD,
    RECORD_KIND,
    ClipReview,
    parse_clip_review,
    read_clip_reviews,
    save_clip_review,
    video_of_job_reader,
)
from src.review.review_lists import CLIP, DELETE, default_lists

SHA = "a" * 64
RATED = ClipReview(ratings=(("motion", "bad"), ("action", "no")), group="0" * 16, best=True)
#: The same ratings without a group: three clips of no group are never one group's Best (CR-3 keeps one per group).
UNGROUPED = ClipReview(ratings=RATED.ratings)


def _save(path: Path, review: ClipReview = RATED, record: str = "record-1", **members):
    return save_clip_review(
        LearningRecordWriter(path),
        review,
        job_id=members.pop("job_id", "job-1"),
        artifact_sha256=members.pop("sha", SHA),
        decision_record_id=record,
        **members,
    )


def test_the_vocabularies_are_the_existing_ones():
    assert set(ACTION_OUTCOME_OF.values()) <= ACTION_OUTCOME_VALUES
    lists = default_lists()
    for entry in REASON_OF_BAD.values():
        reason = lists.reason(entry)
        assert reason is not None and reason.verdict == DELETE and CLIP in reason.media


def test_what_was_not_set_is_not_read_as_good():
    review = parse_clip_review({"v": 1, "identity": "bad"})

    assert review.categories() == {"identity": "bad"}
    assert (review.best, review.group, review.group_size) == (None, "", None)
    assert review.says_something and not parse_clip_review({"v": 1}).says_something
    assert parse_clip_review({"v": 1, "best": False}).says_something


def test_a_saved_record_id_appends_nothing_again(tmp_path):
    records = tmp_path / "learning_records.jsonl"
    assert _save(records) is not None
    written = records.read_bytes()

    assert _save(records) is None
    assert _save(records, ClipReview()) is None
    assert records.read_bytes() == written


def test_reading_takes_the_latest_valid_revision_and_keeps_the_older_lines(tmp_path):
    records = tmp_path / "learning_records.jsonl"
    _save(records, ClipReview(ratings=(("motion", "good"),)), "record-1")
    _save(records, ClipReview(ratings=(("motion", "bad"),)), "record-2")
    broken = json.loads(records.read_text(encoding="utf-8").splitlines()[-1])
    for change in ({"categories": {"motion": "great"}}, {"blind": True}, {"revision": "4"}):
        row = json.loads(json.dumps(broken))
        row["metadata"]["clip_review"].update({"revision": 9, **change})
        with open(records, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(row) + "\n")
    with open(records, "a", encoding="utf-8") as handle:
        handle.write(
            f'not json {RECORD_KIND}\n{{"metadata": {{"record_kind": "{RECORD_KIND}"}}}}\n'
        )

    [found] = read_clip_reviews(records).values()

    assert (found.revision, found.categories) == (2, {"motion": "bad"})
    assert len(records.read_text(encoding="utf-8").splitlines()) == 7


def test_clips_are_kept_apart_by_job_and_bytes(tmp_path):
    records = tmp_path / "learning_records.jsonl"
    _save(records, UNGROUPED, record="record-1")
    _save(records, UNGROUPED, record="record-2", sha="b" * 64)
    _save(records, UNGROUPED, record="record-3", job_id="job-2", sha="c" * 64)

    found = read_clip_reviews(records)

    assert set(found) == {("job-1", SHA), ("job-1", "b" * 64), ("job-2", "c" * 64)}
    assert {row.revision for row in found.values()} == {1}


def test_no_records_file_means_no_ratings(tmp_path):
    assert read_clip_reviews(tmp_path / "none.jsonl") == {}


def test_recommendations_do_not_change_with_clip_ratings_present(tmp_path):
    records = tmp_path / "learning_records.jsonl"
    rows = [
        {
            "timestamp": f"2026-03-10T21:0{index}:00",
            "primary_sampler": "Euler a",
            "primary_scheduler": "normal",
            "primary_steps": 20 + index,
            "primary_cfg_scale": 7.0,
            "base_config": {"prompt": "portrait", "stage": "txt2img"},
            "metadata": {"record_kind": kind, "user_rating": rating},
        }
        for index, (kind, rating) in enumerate(
            [("learning_experiment_rating", 4), ("review_tab_feedback", 5)]
        )
    ]
    records.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

    def output():
        engine = RecommendationEngine(records)
        result = engine.recommend("portrait", "txt2img")
        return (
            engine._score_records(engine._load_records()),
            [(item.parameter_name, item.recommended_value) for item in result.recommendations],
            result.evidence_tier,
            result.automation_eligible,
        )

    before = output()
    assert before[1]
    _save(records, record="record-1")
    _save(records, record="record-2", sha="b" * 64)

    assert output() == before


def test_a_jobs_engine_and_workflow_are_read_by_id(tmp_path):
    database = tmp_path / "jobs.sqlite3"
    snapshot = {
        "normalized_job": {
            "stages": [{"stage_type": "video_workflow"}],
            "workload": {
                "config": {"video_workflow": {"backend_id": "comfy", "workflow_id": "wan22"}}
            },
        }
    }
    with sqlite3.connect(database) as db:
        db.execute("CREATE TABLE jobs (job_id TEXT PRIMARY KEY, njr_snapshot TEXT)")
        db.execute("INSERT INTO jobs VALUES (?, ?)", ("job-1", json.dumps(snapshot)))
    db.close()

    read = video_of_job_reader(lambda: SimpleNamespace(path=database))

    assert read("job-1") == ("video_workflow / comfy", "wan22")
    assert read("job-2") == ("", "")
    assert video_of_job_reader(lambda: None)("job-1") == ("", "")
