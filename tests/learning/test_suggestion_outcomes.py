"""PHONE-AI-RESULTS: were the pictures and clips made from an AI suggestion kept or deleted? Invented data only."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest

from src.ai_assist.paths import events_path
from src.app.review_gateway_store import SyncLedger, read_published_items
from src.gui.controllers.keep_rates_loader import load_keep_rates, load_suggestion_outcomes
from src.learning.decision_rates import NOT_ENOUGH, Decision, summary_lines
from src.learning.suggestion_outcomes import (
    NO_JOBS,
    UNRECORDED,
    PhoneJob,
    Picture,
    job_pictures,
    outcome_rows,
    phone_job,
    report_lines,
    suggestion_kinds,
    window_lines,
)
from src.pipeline.phone_settings_provenance import PHONE_CONTROL_KEY, phone_control_block
from src.pipeline.policy_warnings import with_provenance_metadata
from src.queue.job_model import Job, JobStatus
from src.queue.job_repository import JobRepository
from src.review.stage_groups import StageMember
from tests.helpers.njr_factory import make_pipeline_njr
from tools.ai_suggestion_report import outcome_lines


def _block(suggestion: str = "", name: str = "rework") -> dict:
    references = {"assist": {"suggestion_id": suggestion}} if suggestion else {}
    return phone_control_block(
        kind="action_request",
        name=name,
        settings={},
        settings_version=None,
        clamped=[],
        references=references,
    )


def _job(repository: JobRepository, job_id: str, block: dict | None, files: list[str]) -> None:
    record = replace(make_pipeline_njr(job_id=job_id), job_id=job_id)
    if block is not None:
        record = with_provenance_metadata(record, {PHONE_CONTROL_KEY: block})
    job = Job(job_id=job_id, snapshot={"normalized_job": record.to_dict()})
    job._normalized_record = record  # type: ignore[attr-defined]
    repository.record_job_submission(job)
    repository.transition_job(job, JobStatus.RUNNING)
    result = {"variants": [{"output_paths": [f"C:/invented/output/{name}"]} for name in files]}
    repository.transition_job(job, JobStatus.COMPLETED, result=result)


def _decision(digest: str, disposition: str, job_id: str) -> str:
    metadata = {
        "record_kind": "review_disposition",
        "artifact_sha256": digest,
        "review_disposition": disposition,
        "source_job_id": job_id,
        "image_path": f"C:/invented/output/{digest}.png",
    }
    return json.dumps({"primary_model": "alpha", "metadata": metadata})


@pytest.fixture
def evidence(tmp_path: Path) -> dict[str, Path]:
    """One job made from a suggestion and one without, with published files and decisions."""

    paths = {
        "records": tmp_path / "records.jsonl",
        "repository": tmp_path / "jobs.sqlite3",
        "ledger": tmp_path / "ledger.sqlite3",
        "ai_root": tmp_path / "ai",
    }
    repository = JobRepository(paths["repository"])
    # The made job: a kept picture, a deleted one, a stage pair nobody decided and a lone undecided one.
    _job(repository, "made", _block("s1"), ["a.png", "b.png", "c1.png", "c2.png", "d.png"])
    _job(repository, "plain", _block(), ["e.png", "f.png"])
    _job(repository, "desktop", None, ["g.png"])
    repository.close()
    ledger = SyncLedger(paths["ledger"])
    for name, digest in [
        ("a", "aa"),
        ("b", "bb"),
        ("c1", "c1"),
        ("c2", "c2"),
        ("d", "dd"),
        ("e", "ee"),
        ("f", "ff"),
        ("g", "99"),
    ]:
        ledger.mark_published(name, "v", f"{name}.png", digest, "image", "published", "now")
    for order, name in enumerate(("c1", "c2")):
        ledger.set_stage_member(name, StageMember("pair-1", order, 2, f"{name}.png", "txt2img"))
    ledger.close()
    paths["records"].write_text(
        "\n".join(
            [
                _decision("aa", "retain", "made"),
                _decision("bb", "discard", "made"),
                _decision("ee", "retain", "plain"),
                _decision("99", "discard", "desktop"),
            ]
        ),
        encoding="utf-8",
    )
    events = events_path(paths["ai_root"])
    events.parent.mkdir(parents=True)
    events.write_text(
        json.dumps({"request_id": "phone-s1", "outcome": "suggestion", "kind": "rework_advice"}),
        encoding="utf-8",
    )
    return paths


def _load(paths: dict[str, Path]):
    return load_suggestion_outcomes(
        paths["records"],
        paths["repository"],
        ledger_path=paths["ledger"],
        ai_root=paths["ai_root"],
    )


def test_a_job_from_a_suggestion_is_counted_beside_the_same_kind_without_one(evidence) -> None:
    before = {name: path.read_bytes() for name, path in evidence.items() if path.is_file()}

    (row,) = _load(evidence)

    assert (row.kind, row.name, row.suggestion, row.video) == (
        "action_request",
        "rework",
        "rework_advice",
        False,
    )
    # The undecided stage pair counts once, with the lone picture.
    assert (row.made.jobs, row.made.counts.kept, row.made.counts.deleted, row.made.undecided) == (
        1,
        1,
        1,
        2,
    )
    assert (row.other.jobs, row.other.counts.kept, row.other.counts.deleted) == (1, 1, 0)
    assert row.other.undecided == 1
    assert row.difference == NOT_ENOUGH
    assert {name: path.read_bytes() for name, path in evidence.items() if path.is_file()} == before


def test_a_decided_stage_pair_is_one_picture_and_not_undecided(evidence) -> None:
    pair = json.loads(_decision("c2", "retain", "made"))
    pair["metadata"]["review_pair"] = {"group": "pair-1"}
    earlier = json.loads(_decision("c1", "retain", "made"))
    earlier["metadata"]["review_pair"] = {"group": "pair-1"}
    with evidence["records"].open("a", encoding="utf-8") as stream:
        stream.write("\n" + json.dumps(earlier) + "\n" + json.dumps(pair))

    (row,) = _load(evidence)

    assert (row.made.counts.kept, row.made.counts.deleted, row.made.undecided) == (2, 1, 1)


def test_a_suggestion_whose_event_is_gone_is_unrecorded(evidence) -> None:
    events_path(evidence["ai_root"]).unlink()

    (row,) = _load(evidence)

    assert row.suggestion == UNRECORDED


def test_without_a_publish_ledger_undecided_is_unknown(evidence, tmp_path: Path) -> None:
    missing = tmp_path / "no-ledger.sqlite3"

    (row,) = _load({**evidence, "ledger": missing})

    assert (row.made.counts.kept, row.made.undecided) == (1, None)
    assert "undecided unknown" in report_lines([row])[1]
    assert read_published_items(missing) is None and not missing.exists()


def test_no_suggestion_job_reads_nothing_else(tmp_path: Path) -> None:
    repository = JobRepository(tmp_path / "jobs.sqlite3")
    _job(repository, "plain", _block(), ["e.png"])
    repository.close()

    rows = load_suggestion_outcomes(
        tmp_path / "no-records.jsonl",
        tmp_path / "jobs.sqlite3",
        ledger_path=tmp_path / "no-ledger.sqlite3",
        ai_root=tmp_path / "no-ai",
    )

    assert rows == ()
    assert window_lines(rows) == (NO_JOBS,) and report_lines(rows) == [NO_JOBS]
    assert not (tmp_path / "no-ai").exists()


def test_a_job_older_than_the_first_recorded_suggestion_is_not_read(evidence) -> None:
    connection = sqlite3.connect(evidence["repository"])
    connection.execute("UPDATE jobs SET created_at = '2026-01-01T00:00:00' WHERE job_id = 'made'")
    connection.commit()
    connection.close()

    assert _load(evidence) == ()


def test_the_report_and_the_window_say_an_unreadable_repository(tmp_path: Path) -> None:
    broken = tmp_path / "jobs.sqlite3"
    broken.write_bytes(b"not a database, only invented bytes " * 20)

    report = load_keep_rates(
        tmp_path / "records.jsonl", broken, ledger_path=tmp_path / "ledger.sqlite3"
    )

    assert report.suggestions == ("Jobs made from an AI suggestion: could not be read.",)
    assert summary_lines(report)[-1] == report.suggestions[0]
    assert outcome_lines(tmp_path / "records.jsonl", broken, None, tmp_path / "ai") == [
        "Kept or deleted: a source could not be read."
    ]
    assert outcome_lines(None, tmp_path / "absent.sqlite3", None, None) == [
        "Kept or deleted: no job database found."
    ]


def test_the_phone_block_is_read_from_either_snapshot_shape() -> None:
    record = {"provenance": {"metadata": {PHONE_CONTROL_KEY: _block("s9")}}}

    assert phone_job("j", record) == PhoneJob("j", "action_request", "rework", "s9")
    assert phone_job("j", {"normalized_job": record}) == phone_job("j", record)
    assert phone_job("j", {"provenance": {"metadata": {}}}) is None
    assert phone_job("j", {}) is None


def test_only_the_phones_delivered_suggestions_name_a_kind() -> None:
    events = [
        {"request_id": "phone-s1", "outcome": "suggestion", "kind": "prompt_advice"},
        {"request_id": "phone-s1", "user_action": "applied", "kind": "other"},
        {"request_id": "phone-s2", "outcome": "refused", "kind": "rework_advice"},
        {"request_id": "desk-1", "outcome": "suggestion", "kind": "rework_advice"},
    ]

    assert suggestion_kinds(events) == {"s1": "prompt_advice"}


def test_a_file_is_a_jobs_only_when_the_whole_published_path_ends_it() -> None:
    published = [
        ("day/one.png", "aa", "image", ""),
        ("other/one.png", "bb", "image", ""),
        ("clip.mp4", "cc", "video", ""),
    ]

    found = job_pictures({"j": ["D:\\out\\DAY\\one.png", "D:/out/my_clip.mp4"]}, published)

    assert found == {"j": [Picture("aa")]}


def _many(job_id: str, kept: int, deleted: int, video: bool = False) -> list[Decision]:
    return [
        Decision(
            f"{job_id}-{n}",
            "retain" if n < kept else "discard",
            job_id=job_id,
            video=video,
        )
        for n in range(kept + deleted)
    ]


def test_a_difference_needs_the_keep_rate_rule_and_clips_get_counts_only() -> None:
    jobs = [PhoneJob("m", "action_request", "a", "s1"), PhoneJob("o", "action_request", "a")]
    decisions = _many("m", 55, 5) + _many("o", 30, 30)

    (row,) = outcome_rows(jobs, decisions, {"s1": "rework_advice"}, {})

    assert row.difference.startswith("kept +")
    line = window_lines([row])[0]
    assert "rework_advice" in line and row.difference in line

    (short,) = outcome_rows(jobs, _many("m", 20, 0) + _many("o", 0, 60), {}, {})
    assert short.difference == NOT_ENOUGH and short.suggestion == UNRECORDED
    assert window_lines([short])[0].endswith(f"Difference: {NOT_ENOUGH}.")

    clips = outcome_rows(jobs, _many("m", 40, 0, True) + _many("o", 0, 40, True), {}, {})
    assert [(r.video, r.difference) for r in clips] == [(True, "")]
    assert "difference" not in " ".join(report_lines(clips)[1:])
    assert "Difference" not in window_lines(clips)[0]


def test_a_suggestion_job_with_nothing_yet_is_still_shown_and_its_baseline_counted_once() -> None:
    jobs = [
        PhoneJob("m1", "action_request", "a", "s1"),
        PhoneJob("m2", "action_request", "a", "s2"),
        PhoneJob("o", "action_request", "a"),
    ]
    kinds = {"s1": "prompt_advice", "s2": "rework_advice"}

    rows = outcome_rows(jobs, _many("o", 3, 0), kinds, {})

    assert [(r.suggestion, r.made.jobs, r.made.counts.decided) for r in rows] == [
        ("prompt_advice", 1, 0),
        ("rework_advice", 1, 0),
    ]
    assert "Same kinds of phone job without one: kept 3," in window_lines(rows)[0]
