"""DATA-HOLES: a review decision about a clip records the job that made it, and the backfill proves or leaves it."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from PIL import Image

from src.learning.decision_rates import JobFacts, build_report, read_current_decisions
from src.learning.learning_analytics import LearningAnalytics
from src.learning.learning_record import JOB_LINK_KIND, LearningRecordWriter
from src.pipeline.cli_njr_builder import build_cli_njr
from src.queue.job_model import Job, JobStatus
from src.queue.job_repository import JobRepository
from src.review.clip_job import (
    CHANGED,
    JOB_UNPROVEN,
    MISSING_JOB_KEY,
    NO_JOB_NAMED,
    UNPROVEN,
    apply_job_links,
    clip_decision_job,
    clip_source_job,
    plan_job_links,
)
from src.review.review_desk_lanes import keep_metadata, read_desk_lanes, save_lane_move
from src.review.review_evidence import file_sha256, save_disposition
from src.review.review_lists import default_lists
from tools.backfill_review_video_jobs import main as backfill

JOB = "a1" * 16
OTHER = "b2" * 16


def _job(repository: JobRepository, job_id: str, outputs: list[Path]) -> None:
    record = replace(
        build_cli_njr(
            prompt="p",
            batch_size=1,
            run_name=job_id,
            config={"txt2img": {"model": "m.safetensors", "steps": 4, "cfg_scale": 5.0}},
        ),
        job_id=job_id,
    )
    job = Job(job_id=job_id, snapshot={"normalized_job": record.to_dict()})
    job._normalized_record = record  # type: ignore[attr-defined]
    repository.record_job_submission(job)
    result = {"metadata": {"video_workflow_artifact": {"output_paths": [str(p) for p in outputs]}}}
    for status, stored in ((JobStatus.RUNNING, None), (JobStatus.COMPLETED, result)):
        repository.record_status_change(job_id, status, datetime.now(UTC), result=stored)


def _clip(folder: Path, name: str, *, manifest_job: str = "") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    clip = folder / name
    clip.write_bytes(b"\x00\x00\x00\x18ftypmp42" + name.encode() * 64)
    if manifest_job:
        (folder / "manifests").mkdir(exist_ok=True)
        (folder / "manifests" / f"{clip.stem}.json").write_text(
            json.dumps({"job_id": manifest_job, "video_path": clip.name}), encoding="utf-8"
        )
    return clip


def _decide(writer: LearningRecordWriter, path: Path, disposition: str, **kwargs):
    return save_disposition(
        writer,
        image_path=path,
        disposition=disposition,
        artifact_sha256=file_sha256(path),
        **kwargs,
    )


def _repository(tmp_path: Path) -> JobRepository:
    return JobRepository(tmp_path / "jobs.sqlite3")


def test_the_job_is_the_one_that_recorded_the_file_else_the_run_manifest_names(tmp_path):
    repository = _repository(tmp_path)
    run = tmp_path / "run"
    recorded = _clip(run, f"wan_{JOB}.mp4")
    archived = _clip(tmp_path / "other", "smooth.mp4", manifest_job=OTHER)
    _job(repository, JOB, [recorded])
    _job(repository, OTHER, [tmp_path / "gone.mp4"])
    orphan = _clip(run, "orphan.mp4", manifest_job="c3" * 16)

    assert clip_source_job(recorded, repository=repository) == JOB
    assert clip_source_job(archived, repository=repository) == OTHER  # the manifest, job in history
    archived.unlink()  # a Delete moved the clip to the archive; the manifest stays
    assert clip_source_job(archived, repository=repository) == OTHER
    assert clip_source_job(orphan, repository=repository) == ""  # a job the history never had
    assert clip_source_job(_clip(run, "foreign.mp4"), repository=repository) == ""


def test_two_jobs_recording_the_same_file_is_not_guessed(tmp_path):
    repository = _repository(tmp_path)
    first, second = "d4" * 16, "d4" * 15 + "e5"
    clip = _clip(tmp_path / "run", f"{first[:8]}.mp4", manifest_job=first)
    _job(repository, first, [clip])
    _job(repository, second, [clip])

    assert clip_source_job(clip, repository=repository) == ""


def test_a_clip_decision_and_a_lane_move_record_the_job_and_pictures_are_unchanged(tmp_path):
    repository = _repository(tmp_path)
    writer = LearningRecordWriter(tmp_path / "records.jsonl")
    clip = _clip(tmp_path / "run", f"wan_{JOB}.mp4")
    _job(repository, JOB, [clip])
    picture = tmp_path / "run" / "picture.png"
    Image.new("RGB", (8, 8), (1, 2, 3)).save(picture)

    manifest = _clip(tmp_path / "m", "plain.mp4", manifest_job=OTHER)
    assert _decide(writer, manifest, "discard").metadata["source_job_id"] == OTHER
    assert "source_job_id" not in _decide(writer, picture, "retain").metadata
    lists = default_lists()
    resolved = _decide(
        writer,
        clip,
        "retain",
        job_of_clip=lambda p: clip_source_job(p, repository=repository),
        metadata=keep_metadata(lists, clip, lane_id="storyboard"),
    )
    assert resolved.metadata["source_job_id"] == JOB

    lanes = read_desk_lanes(writer.records_path, index_path=tmp_path / "lanes.sqlite3")
    (item,) = [i for items in lanes.lanes.values() for i in items if i.path == clip]
    moved = save_lane_move(writer, item, lists, lane_id="done", repository=repository)
    assert moved.metadata["source_job_id"] == JOB


def test_backfill_links_what_is_provable_once_and_leaves_the_rest_unknown(tmp_path):
    repository = _repository(tmp_path)
    writer = LearningRecordWriter(tmp_path / "records.jsonl")
    run = tmp_path / "run"
    proven = _clip(run, f"wan_{JOB}.mp4")
    foreign = _clip(run, "foreign.mp4")
    changed = _clip(run, "changed.mp4", manifest_job=JOB)
    _job(repository, JOB, [proven])
    for path in (proven, foreign):
        _decide(writer, path, "retain", job_of_clip=lambda _p: "")
    _decide(writer, changed, "discard", job_of_clip=lambda _p: "")
    changed.write_bytes(b"other bytes")

    plan = plan_job_links(writer.records_path, repository=repository)
    assert [link.job_id for link in plan.links] == [JOB]
    assert (plan.clips, plan.joined) == (3, 0)
    assert plan.skipped == {UNPROVEN: 1, CHANGED: 1}

    before = writer.records_path.read_text(encoding="utf-8")
    assert apply_job_links(writer.records_path, plan) == 1
    after = writer.records_path.read_text(encoding="utf-8")
    assert after.startswith(before) and JOB_LINK_KIND in after  # appended, nothing rewritten
    assert plan_job_links(writer.records_path, repository=repository).links == ()

    decisions = read_current_decisions(writer.records_path)
    assert sorted(d.job_id for d in decisions) == ["", "", JOB]
    report = build_report(
        decisions, {JOB: JobFacts(engine="video_workflow / comfy", workflow="wan_x")}
    )
    assert [(row.workflow, row.counts.kept) for row in report.clips if row.workflow == "wan_x"] == [
        ("wan_x", 1)
    ]
    analytics = LearningAnalytics(writer)
    assert analytics._read_all_records() == []


def test_the_backfill_tool_reports_without_writing_and_then_appends(tmp_path, capsys):
    (tmp_path / "state").mkdir()
    (tmp_path / "data" / "learning").mkdir(parents=True)
    repository = JobRepository(tmp_path / "state" / "jobs.sqlite3")
    records = tmp_path / "data" / "learning" / "learning_records.jsonl"
    clip = _clip(tmp_path / "output", f"wan_{JOB}.mp4")
    _job(repository, JOB, [clip])
    repository.close()
    _decide(LearningRecordWriter(records), clip, "retain", job_of_clip=lambda _p: "")
    before = records.read_bytes()

    assert backfill(["--app-root", str(tmp_path)]) == 0
    assert records.read_bytes() == before and "Provable now: 1." in capsys.readouterr().out
    assert backfill(["--app-root", str(tmp_path), "--apply"]) == 0
    assert "Appended 1 link rows." in capsys.readouterr().out
    assert read_current_decisions(records)[0].job_id == JOB


# -- VIDEO-DECISION-NO-JOB ----------------------------------------------------------------------------------------


def _stopped_job(
    repository: JobRepository, job_id: str, folder: Path, status: JobStatus = JobStatus.FAILED
) -> None:
    """A job that left files in its run folder and then failed, so its result records none of them."""

    record = replace(
        build_cli_njr(
            prompt="p",
            batch_size=1,
            run_name=job_id,
            config={"txt2img": {"model": "m.safetensors", "steps": 4, "cfg_scale": 5.0}},
        ),
        job_id=job_id,
    )
    job = Job(job_id=job_id, snapshot={"normalized_job": record.to_dict()})
    job._normalized_record = record  # type: ignore[attr-defined]
    repository.record_job_submission(job)
    for state, stored in ((JobStatus.RUNNING, None), (status, {"output_dir": str(folder)})):
        repository.record_status_change(job_id, state, datetime.now(UTC), result=stored)


def test_a_clip_of_a_stopped_job_is_that_jobs_only_in_its_own_run_folder_and_by_its_name(tmp_path):
    repository = _repository(tmp_path)
    run = tmp_path / "run"
    _stopped_job(repository, JOB, run)
    _stopped_job(repository, OTHER, tmp_path / "second", JobStatus.CANCELLED)

    assert clip_decision_job(_clip(run, f"wan_{JOB}.mp4"), repository=repository) == JOB
    assert clip_decision_job(_clip(run, f"wan_{JOB[:8]}.mp4"), repository=repository) == JOB
    cancelled = _clip(tmp_path / "second", f"wan_{OTHER}.mp4")
    assert clip_decision_job(cancelled, repository=repository) == OTHER
    elsewhere = _clip(tmp_path / "copies", f"wan_{JOB}.mp4")
    assert clip_decision_job(elsewhere, repository=repository) == ""
    assert clip_decision_job(_clip(run, "unnamed.mp4"), repository=repository) == ""
    assert clip_source_job(run / f"wan_{JOB}.mp4", repository=repository) == ""


def test_the_backfill_links_a_stopped_jobs_clips_once(tmp_path, capsys):
    (tmp_path / "state").mkdir()
    repository = JobRepository(tmp_path / "state" / "jobs.sqlite3")
    records = tmp_path / "data" / "learning" / "learning_records.jsonl"
    records.parent.mkdir(parents=True)
    writer = LearningRecordWriter(records)
    _stopped_job(repository, JOB, tmp_path / "run")
    _stopped_job(repository, OTHER, tmp_path / "second", JobStatus.CANCELLED)
    repository.close()
    kept = _clip(tmp_path / "run", f"wan_{JOB}.mp4")
    archived = _clip(tmp_path / "second", f"wan_{OTHER}.mp4")
    elsewhere = _clip(tmp_path / "copies", f"copy_{JOB}.mp4")
    for path, verdict in ((kept, "retain"), (archived, "discard"), (elsewhere, "retain")):
        _decide(writer, path, verdict, job_of_clip=lambda _p: "")
    archived.unlink()  # the Delete moved it
    before = records.read_bytes()

    assert backfill(["--app-root", str(tmp_path)]) == 0
    said = capsys.readouterr().out
    assert "Provable now: 2." in said and f"Left unknown ({UNPROVEN}): 1." in said
    assert records.read_bytes() == before

    assert backfill(["--app-root", str(tmp_path), "--apply"]) == 0
    once = records.read_bytes()
    assert once.startswith(before) and "Appended 2 link rows." in capsys.readouterr().out
    assert sorted(d.job_id for d in read_current_decisions(records)) == ["", JOB, OTHER]

    assert backfill(["--app-root", str(tmp_path), "--apply"]) == 0
    assert records.read_bytes() == once


def test_the_pc_lane_move_records_a_stopped_jobs_id(tmp_path):
    repository = _repository(tmp_path)
    writer = LearningRecordWriter(tmp_path / "records.jsonl")
    _stopped_job(repository, JOB, tmp_path / "run")
    clip = _clip(tmp_path / "run", f"wan_{JOB}.mp4")
    lists = default_lists()
    _decide(
        writer,
        clip,
        "retain",
        job_of_clip=lambda _p: "",
        metadata=keep_metadata(lists, clip, lane_id="storyboard"),
    )

    lanes = read_desk_lanes(writer.records_path, index_path=tmp_path / "lanes.sqlite3")
    (item,) = [i for items in lanes.lanes.values() for i in items if i.path == clip]
    moved = save_lane_move(writer, item, lists, lane_id="done", repository=repository)

    assert moved.metadata["source_job_id"] == JOB
    assert MISSING_JOB_KEY not in moved.metadata


def test_a_clip_decision_without_a_job_is_saved_with_the_reason(tmp_path):
    writer = LearningRecordWriter(tmp_path / "records.jsonl")
    imported = _clip(tmp_path / "run", "holiday.mp4")
    unproven = _clip(tmp_path / "run", f"wan_{JOB}.mp4")

    assert _decide(writer, imported, "retain").metadata[MISSING_JOB_KEY] == NO_JOB_NAMED
    assert _decide(writer, unproven, "discard").metadata[MISSING_JOB_KEY] == JOB_UNPROVEN
    assert [d.job_id for d in read_current_decisions(writer.records_path)] == ["", ""]


def test_a_later_decision_on_the_same_bytes_keeps_the_job_an_earlier_row_named(tmp_path):
    writer = LearningRecordWriter(tmp_path / "records.jsonl")
    clip = _clip(tmp_path / "run", "copy.mp4")
    _decide(writer, clip, "discard", source_job_id=JOB)
    digest = file_sha256(clip)
    clip.unlink()  # the Delete moved it

    again = save_disposition(writer, image_path=clip, disposition="discard", artifact_sha256=digest)

    assert again.metadata["source_job_id"] == JOB
    assert MISSING_JOB_KEY not in again.metadata
