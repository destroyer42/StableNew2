"""REVIEW-LANES F in LEARN-JOIN: reason, keep-reason and lane shares, the clip count table, and that reading writes nothing."""

from __future__ import annotations

import json
from pathlib import Path

from src.app.review_gateway_store import SyncLedger
from src.gui.controllers.keep_rates_loader import load_keep_rates
from src.learning.decision_rates import (
    FACTOR_STEPS,
    NEEDED_FIXING,
    NOT_ENOUGH,
    UNKNOWN_ENGINE,
    Decision,
    JobFacts,
    build_report,
    current_decisions,
    job_facts,
    read_current_decisions,
    reason_labels,
    summary_lines,
)
from src.queue.job_model import Job
from src.queue.job_repository import JobRepository
from src.review.review_lists import REWORK_LANE, default_lists
from tests.helpers.batch_ops_201 import video_njr

LABELS = reason_labels(default_lists())


def _row(digest: str, disposition: str, **metadata) -> dict:
    return {
        "metadata": {
            "record_kind": "review_disposition",
            "artifact_sha256": digest,
            "review_disposition": disposition,
            "image_path": f"C:/out/{digest}.png",
            "source_job_id": "job-1",
            **metadata,
        }
    }


def test_reasons_are_read_from_the_row_with_an_older_phones_tags_as_the_fallback() -> None:
    rows = [
        _row("a", "discard", review_reasons=["hands", "face", "hands", "NOT AN ID"]),
        _row("b", "discard", review_tags=["face", "artifact", "needs_fix"]),
        _row(
            "c",
            "retain",
            review_reasons=["great_face"],
            review_lane={"id": "rework", "action": "fix_hands"},
        ),
        _row("d", "retain", review_tags=["needs_fix"]),
        _row("e", "retain", review_lane={"id": "gallery"}),
    ]

    found = {decision.digest: decision for decision in current_decisions(rows)}

    assert found["a"].reasons == ("hands", "face")
    assert found["b"].reasons == (
        "face",
        "artifacts",
    )  # the 4.2 mapping; needs_fix is a lane, not a reason
    assert (found["c"].reasons, found["c"].lane) == (("great_face",), REWORK_LANE)
    assert found["d"].lane == REWORK_LANE
    assert found["e"].lane == "gallery"
    assert found["b"].lane == "", "a delete has no lane"


def _decisions(
    prefix: str, job_id: str, deletes: int, hands: int, keeps: int = 0, fixing: int = 0
) -> list[Decision]:
    made = [
        Decision(
            f"{prefix}d{index}",
            "discard",
            job_id=job_id,
            reasons=("hands",) if index < hands else ("face",),
        )
        for index in range(deletes)
    ]
    made += [
        Decision(
            f"{prefix}k{index}",
            "retain",
            job_id=job_id,
            reasons=("great_face",),
            lane=REWORK_LANE if index < fixing else "gallery",
        )
        for index in range(keeps)
    ]
    return made


def _facts(steps: str) -> JobFacts:
    return JobFacts(model="alpha", model_name="Alpha", factors={FACTOR_STEPS: (steps,)})


FACTS = {"low": _facts("20"), "high": _facts("30")}


def test_a_reason_share_that_differs_is_shown_under_its_label() -> None:
    report = build_report(
        _decisions("a", "low", 60, 50) + _decisions("b", "high", 60, 10), FACTS, labels=LABELS
    )

    rows = {row.option: row for row in report.by_model["Alpha"][FACTOR_STEPS]}
    assert rows["20"].counts.reasoned_deletes == 60
    assert dict(rows["20"].counts.delete_reasons) == {"hands": 50, "face": 10}
    assert "Hands +67 pts" in rows["20"].reasons
    assert "Face -67 pts" in rows["20"].reasons
    assert "Hands -67 pts" in rows["30"].reasons


def test_below_thirty_reasoned_deletes_a_side_says_not_enough_yet() -> None:
    report = build_report(
        _decisions("a", "low", 29, 29) + _decisions("b", "high", 60, 0), FACTS, labels=LABELS
    )

    assert {row.reasons for row in report.by_model["Alpha"][FACTOR_STEPS]} == {NOT_ENOUGH}
    # Deletes without a reason are not counted in a share, so they never make one significant.
    unnamed = [Decision(f"u{index}", "discard", job_id="low") for index in range(100)]
    report = build_report(unnamed + _decisions("b", "high", 60, 0), FACTS, labels=LABELS)
    assert {row.reasons for row in report.by_model["Alpha"][FACTOR_STEPS]} == {NOT_ENOUGH}


def test_a_close_share_is_not_enough_yet() -> None:
    report = build_report(
        _decisions("a", "low", 40, 22) + _decisions("b", "high", 40, 18), FACTS, labels=LABELS
    )

    assert {row.reasons for row in report.by_model["Alpha"][FACTOR_STEPS]} == {NOT_ENOUGH}


def test_a_keep_into_rework_counts_as_a_keep_and_the_needed_fixing_share_tells_them_apart() -> None:
    report = build_report(
        _decisions("a", "low", 0, 0, keeps=50, fixing=40)
        + _decisions("b", "high", 0, 0, keeps=50, fixing=5),
        FACTS,
        labels=LABELS,
    )

    rows = {row.option: row for row in report.by_model["Alpha"][FACTOR_STEPS]}
    assert (rows["20"].counts.kept, rows["20"].counts.needed_fixing) == (50, 40)
    assert rows["20"].difference == NOT_ENOUGH, (
        "every image is a keep, so the keep rate does not differ"
    )
    assert f"{NEEDED_FIXING} +70 pts" in rows["20"].reasons
    assert "Great face (keep)" not in rows["20"].reasons  # both sides named it every time
    lines = " ".join(summary_lines(report))
    assert "Kept into Rework (needed fixing): 45 of 100 keeps (45%)" in lines
    assert "Keep reasons (100 keeps named one): Great face 100 (100%)" in lines


def test_a_retired_or_dropped_id_is_shown_under_its_last_label_or_as_it_is() -> None:
    labels = {**LABELS, "c_old": "Old custom"}
    decisions = [
        Decision("a", "discard", job_id="low", reasons=("c_old",)),
        Decision("b", "discard", job_id="low", reasons=("c_gone",)),
    ]

    lines = " ".join(summary_lines(build_report(decisions, FACTS, labels=labels)))

    assert "Old custom 1 (50%)" in lines and "c_gone 1 (50%)" in lines


def test_clips_are_counted_by_engine_and_workflow_from_their_njr() -> None:
    clip = job_facts({"normalized_job": video_njr("clip-1", "b-1", 0, 1).to_dict()})
    assert clip.engine == "video_workflow / comfy"
    assert clip.workflow == "wan22_ti2v_5b_i2v_v1"
    decisions = [
        Decision("v1", "discard", job_id="clip-1", video=True, reasons=("jitter",)),
        Decision("v2", "discard", job_id="clip-1", video=True, reasons=("jitter", "flicker")),
        Decision("v3", "retain", job_id="clip-1", video=True, reasons=("smooth_motion",)),
        Decision("v4", "retain", job_id="gone", video=True),
        Decision("p1", "retain", job_id="clip-1"),
    ]

    report = build_report(decisions, {"clip-1": clip}, labels=LABELS)

    first, second = report.clips
    assert (first.engine, first.workflow, first.counts.decided) == (
        "video_workflow / comfy",
        "wan22_ti2v_5b_i2v_v1",
        3,
    )
    assert dict(first.counts.delete_reasons) == {"jitter": 2, "flicker": 1}
    assert dict(first.counts.keep_reasons) == {"smooth_motion": 1}
    assert (second.engine, second.counts.decided) == (UNKNOWN_ENGINE, 1)
    assert report.videos == 4


def _snapshot_files(folder: Path) -> dict[str, bytes]:
    """Every data file; SQLite's ``-shm`` and ``-wal`` sidecars appear for any reader of a WAL database."""

    return {
        str(path): path.read_bytes()
        for path in sorted(folder.rglob("*"))
        if path.is_file() and not path.name.endswith(("-shm", "-wal"))
    }


def test_building_the_report_reads_only_and_writes_nothing(tmp_path: Path) -> None:
    records = tmp_path / "learning.jsonl"
    rows = [
        _row("a", "discard", review_reasons=["hands"]),
        _row("b", "retain", review_reasons=["great_face"], review_lane={"id": "rework"}),
    ]
    records.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    repository = JobRepository(tmp_path / "jobs.sqlite3")
    record = video_njr("job-1", "b-1", 0, 1)
    repository.record_job_submission(
        Job(job_id="job-1", snapshot={"normalized_job": record.to_dict()})
    )
    repository.close()
    SyncLedger(tmp_path / "ledger.sqlite3").close()
    before = _snapshot_files(tmp_path)

    report = load_keep_rates(
        records, tmp_path / "jobs.sqlite3", ledger_path=tmp_path / "ledger.sqlite3"
    )

    assert _snapshot_files(tmp_path) == before, (
        "the evidence, repository and ledger are only read (mode=ro)"
    )
    assert report.overall.reasoned_deletes == 1 and report.overall.needed_fixing == 1
    assert report.labels["hands"] == "Hands"


def test_batch_rows_name_their_reason_shares_by_label() -> None:
    def stamped(prefix: str, batch: str, hands: int) -> list[Decision]:
        return [
            Decision(
                f"{prefix}{index}",
                "discard",
                reasons=("hands",) if index < hands else ("face",),
                batch={"batch_id": batch, "name": batch.title()},
            )
            for index in range(60)
        ]

    report = build_report(stamped("a", "night", 50) + stamped("b", "day", 10), {}, labels=LABELS)

    rows = {row.option: row for row in report.batches}
    assert "Hands +67 pts" in rows["Night"].reasons


def test_a_delete_whose_reasons_and_note_change_later_counts_once(tmp_path: Path) -> None:
    """DELETE-OWN-LANE: each later change writes one more row for the same bytes; only the last one counts."""

    records = tmp_path / "learning_records.jsonl"
    rows = [
        _row("a", "discard"),
        _row("b", "discard", review_reasons=["face"]),
        _row("a", "discard", review_reasons=["hands"], review_reason_note="six fingers"),
        _row("a", "discard", review_reasons=["face", "hands"], review_reason_note="six fingers"),
    ]
    with records.open("w", encoding="utf-8") as stream:
        for row in rows:
            print(json.dumps(row), file=stream)

    decisions = read_current_decisions(records)
    report = build_report(decisions, {"job-1": _facts("20")}, labels=LABELS)

    assert {found.digest: found.reasons for found in decisions} == {
        "a": ("face", "hands"),
        "b": ("face",),
    }
    [row] = report.by_model["Alpha"][FACTOR_STEPS]
    assert (row.counts.deleted, row.counts.reasoned_deletes) == (2, 2)
    assert dict(row.counts.delete_reasons) == {"face": 2, "hands": 1}
