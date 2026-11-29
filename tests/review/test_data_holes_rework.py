"""DATA-HOLES: a finished re-work records its result against the decision on its source picture.

Temporary SQLite, synthetic images and a FIFO driver in place of the runner; no backend, model or GPU.
"""

from __future__ import annotations

import json
from pathlib import Path

from src.learning.decision_rates import (
    ReworkCounts,
    build_report,
    load_report,
    read_current_decisions,
    summary_lines,
)
from src.learning.learning_analytics import LearningAnalytics
from src.learning.learning_record import REWORK_RESULT_KIND, LearningRecordWriter
from src.review.review_evidence import file_sha256, save_disposition
from src.review.rework_results import (
    attach_rework_recorder,
    record_missing_rework_results,
    record_rework_result,
)
from tests.helpers.batch_ops_201 import (
    admit,
    image_file,
    make_stack,
    review_njr,
    settle_fifo,
)


def _result(output: Path) -> dict:
    return {
        "success": True,
        "artifact": {
            "stage": "img2img",
            "artifact_type": "image",
            "primary_path": str(output),
            "output_paths": [str(output)],
        },
        "variants": [],
        "metadata": {},
    }


def _rows(records: Path) -> list[dict]:
    lines = records.read_text(encoding="utf-8").splitlines()
    return [
        row["metadata"]
        for row in map(json.loads, lines)
        if row["metadata"].get("record_kind") == REWORK_RESULT_KIND
    ]


def _decide(writer, path: Path, disposition: str):
    return save_disposition(
        writer, image_path=path, disposition=disposition, artifact_sha256=file_sha256(path)
    )


def _child(job_id: str, source: Path):
    return review_njr(
        job_id, "b", source=source, artifact_sha256=file_sha256(source), source_count=1
    )


def test_a_finished_rework_is_recorded_against_the_decision_and_its_outcome_is_counted(tmp_path):
    stack = make_stack(tmp_path)
    writer = LearningRecordWriter(tmp_path / "records.jsonl")
    attach_rework_recorder(stack.service, records_path=lambda: writer.records_path)
    source = image_file(tmp_path / "source.png", 1)
    other = image_file(tmp_path / "undecided.png", 3)
    made = image_file(tmp_path / "out" / "fixed.png", 2)
    decision = _decide(writer, source, "rework")

    admit(stack, [_child("fix-1", source), _child("fix-2", other)])
    settle_fifo(stack, {1: "failed"}, results={0: _result(made)})

    first, second = _rows(writer.records_path)
    assert first["rework_job_id"] == "fix-1" and first["rework_status"] == "completed"
    assert first["artifact_sha256"] == file_sha256(source)
    assert first["source_decision"]["run_id"] == decision.run_id
    assert first["source_decision"]["disposition"] == "rework"
    assert first["outputs"] == [{"image_path": str(made), "artifact_sha256": file_sha256(made)}]
    assert second["rework_status"] == "failed" and second["outputs"] == []
    assert second["source_decision"] is None  # no decision: none is guessed

    _decide(writer, made, "retain")
    report = load_report(writer.records_path, lambda _ids: {})
    assert report.reworks == ReworkCounts(
        sources=2, decided_sources=1, jobs=2, failed=1, kept=1, deleted=0, undecided=0
    )
    assert any(
        line.startswith("Re-works finished: 2 of 2 pictures") for line in summary_lines(report)
    )
    # A result row is not a rating.
    assert LearningAnalytics(writer)._read_all_records() == []
    assert build_report(read_current_decisions(writer.records_path), {}).reworks == ReworkCounts()


def test_a_job_that_is_not_a_rework_and_a_second_notice_record_nothing(tmp_path):
    stack = make_stack(tmp_path)
    records = tmp_path / "records.jsonl"
    source = image_file(tmp_path / "source.png", 1)
    admit(stack, [review_njr("plain", "b", source=source), _child("fix-1", source)])
    settle_fifo(stack)

    plain = stack.repository.get_job_model("plain")
    rework = stack.repository.get_job_model("fix-1")
    assert record_rework_result(records, plain) is False
    assert record_rework_result(records, rework) is True
    assert record_rework_result(records, rework) is False
    assert len(_rows(records)) == 1


def test_the_backfill_records_earlier_reworks_of_decided_pictures_once(tmp_path):
    stack = make_stack(tmp_path)
    writer = LearningRecordWriter(tmp_path / "records.jsonl")
    source = image_file(tmp_path / "source.png", 1)
    made = image_file(tmp_path / "out" / "fixed.png", 2)
    _decide(writer, source, "retain")
    admit(stack, [_child("old-1", source)])
    settle_fifo(stack, result=_result(made))

    assert record_missing_rework_results(writer.records_path, stack.repository, apply=False) == 1
    assert _rows(writer.records_path) == []
    assert record_missing_rework_results(writer.records_path, stack.repository) == 1
    assert record_missing_rework_results(writer.records_path, stack.repository) == 0
    (row,) = _rows(writer.records_path)
    assert row["source_decision"]["disposition"] == "retain" and row["outputs"]
