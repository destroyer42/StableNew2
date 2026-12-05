"""LEARN-PAIR P1a: the read-only report over a real (temporary) job repository, real picture files and an evidence file."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from src.learning import clip_pair_sources as sources_module
from src.learning.clip_pair_sources import RepositorySources, sha256_of_file
from src.learning.clip_pair_summary import ClipVerdicts, read_verdicts, render_report, summarize
from src.learning.clip_pairs import join_clip
from src.utils.image_metadata import build_contract_kv, write_image_metadata
from tests.learning.test_clip_pairs_p1a import (
    PROMPT,
    SECRET_WORDS,
    clip_job,
    picture_job,
)
from tools import learn_pair_report

MOTION_WORDS = "marmalade"


def make_picture(path: Path, job_id: str, color: str = "#224466") -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (32, 32), color).save(path)
    payload = {"job_id": job_id, "stage": "txt2img", "generation": {"model": "m"}}
    assert write_image_metadata(
        path, build_contract_kv(payload, job_id=job_id, run_id="run", stage="txt2img")
    )
    return sha256_of_file(path)


def make_database(path: Path, jobs: list[tuple[str, str, str, str, Any]]) -> None:
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE jobs (job_id TEXT PRIMARY KEY, status TEXT, source TEXT, prompt_source TEXT,"
        " created_at TEXT, njr_snapshot TEXT)"
    )
    for index, (job_id, status, source, prompt_source, snapshot) in enumerate(jobs):
        text = snapshot if isinstance(snapshot, str) else json.dumps(snapshot)
        connection.execute(
            "INSERT INTO jobs VALUES (?, ?, ?, ?, ?, ?)",
            (job_id, status, source, prompt_source, f"2026-12-0{index % 9 + 1}", text),
        )
    connection.commit()
    connection.close()


def evidence(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")


def decision(digest: str, disposition: str, *, image: str, job_id: str = "") -> dict[str, Any]:
    return {
        "metadata": {
            "record_kind": "review_disposition",
            "artifact_sha256": digest,
            "review_disposition": disposition,
            "image_path": image,
            **({"source_job_id": job_id} if job_id else {}),
        }
    }


def rating(job_id: str, digest: str, *, best: bool | None = None) -> dict[str, Any]:
    review: dict[str, Any] = {
        "job_id": job_id,
        "artifact_sha256": digest,
        "engine": "comfy",
        "workflow_id": "wan22",
        "decision_record_id": "rec",
        "revision": 1,
        "blind": False,
        "categories": {"motion": "good"},
    }
    if best is not None:
        review["best"] = best
    return {"metadata": {"record_kind": "video_clip_review", "clip_review": review}}


@pytest.fixture
def world(tmp_path: Path):
    app = tmp_path / "app"
    sha_kept = make_picture(app / "output" / "kept.png", "t2i-1")
    sha_other = make_picture(app / "output" / "other.png", "t2i-2", "#aa0000")
    make_picture(app / "output" / "pathonly.png", "t2i-1", "#00aa00")
    t2i_1 = picture_job("t2i-1", PROMPT, pack=True)
    t2i_2 = picture_job("t2i-2", "full body, one man, outdoors, street", size=(1216, 832))

    def clip(picture: str, sha: str = "", **more: Any) -> dict[str, Any]:
        return clip_job(picture=picture, identity={"original_sha256": sha} if sha else None, **more)

    rows = [
        ("t2i-1", "completed", "prompt_pack", "pack", t2i_1),
        ("t2i-2", "completed", "prompt_pack", "pack", t2i_2),
        (
            "c-batch",
            "completed",
            "video_workflow",
            "video_workflow",
            clip("output/kept.png", sha_kept, batch=True),
        ),
        (
            "c-hash",
            "completed",
            "video_workflow",
            "video_workflow",
            clip("output/other.png", reference_sha=sha_other),
        ),
        ("c-path", "completed", "reprocess", "video_workflow", clip("output/pathonly.png")),
        ("c-gone", "completed", "video_workflow", "video_workflow", clip("output/missing.png")),
        (
            "c-line",
            "completed",
            "video_workflow",
            "video_workflow",
            clip("output/elsewhere.png", sha_kept, workflow="ltx25_distilled_i2v_v1") | {},
        ),
        (
            "c-failed",
            "failed",
            "video_workflow",
            "video_workflow",
            clip("output/kept.png", sha_kept),
        ),
        ("c-damaged", "completed", "video_workflow", "video_workflow", "{not json"),
    ]
    # c-line names its picture's job outright (lineage), the file is not where the clip says it was.
    rows[6][4]["normalized_job"]["provenance"]["metadata"]["video_workflow"]["source_identity"][
        "source_job_id"
    ] = "t2i-2"
    database = app / "state" / "jobs.sqlite3"
    database.parent.mkdir(parents=True)
    make_database(database, rows)
    records = app / "data" / "learning" / "learning_records.jsonl"
    evidence(
        records,
        [
            decision("c1" * 32, "retain", image="clips/a.mp4", job_id="c-batch"),
            decision("c2" * 32, "discard", image="clips/b.mp4", job_id="c-hash"),
            decision("c3" * 32, "retain", image="clips/c.mp4"),  # names no job
            decision(
                sha_kept, "retain", image="output/kept.png", job_id="t2i-1"
            ),  # a picture decision
            rating("c-line", "c4" * 32, best=True),
        ],
    )
    return app, database, records


def build(world) -> str:
    app, database, records = world
    return learn_pair_report.build_report(database, records, app)


# -- the report ------------------------------------------------------------------------------------------------------------


def test_the_report_counts_each_method_reason_and_workflow(world) -> None:
    app, database, records = world
    with RepositorySources(
        database, app_root=app, decisions=sources_module_decisions(records)
    ) as sources:
        pairs = {
            job_id: join_clip(job_id, snapshot, sources)
            for job_id, snapshot in sources.clip_snapshots()
        }

    assert sorted(pairs) == ["c-batch", "c-damaged", "c-gone", "c-hash", "c-line", "c-path"]
    assert [pairs[job].method for job in ("c-batch", "c-hash", "c-line", "c-path")] == [
        "batch",
        "hash",
        "lineage",
        "path",
    ]
    assert pairs["c-path"].verified is False
    assert pairs["c-gone"].reason == "picture_missing"
    assert pairs["c-damaged"].reason == "snapshot_unreadable"
    summary = summarize(list(pairs.values()), read_verdicts(records))
    assert (summary.clips, summary.joined, summary.verified, summary.unverified_path) == (
        6,
        4,
        3,
        1,
    )
    assert summary.by_method == {"lineage": 1, "batch": 1, "hash": 1, "path": 1}
    assert summary.reasons["picture_missing"] == 1 and summary.reasons["snapshot_unreadable"] == 1
    rows = {row.workflow: row for row in summary.workflows}
    assert rows["ltx25_distilled_i2v_v1"].clips == 1 and rows["wan22_i2v_a14b_4step_v1"].clips == 4
    # Verdicts: two clips decided by job id, one decision names no job, one clip rated and picked Best.
    assert (summary.all_clips.kept, summary.all_clips.deleted, summary.all_clips.rated) == (1, 1, 1)
    assert summary.all_clips.with_verdict == 3 and summary.all_clips.best_of_group == 1
    assert (summary.verdicts.decisions, summary.verdicts.unnamed_decisions) == (3, 1)
    assert summary.evidence_clips.clips == 3 and summary.kept_pictures == 1
    assert {row.label for row in summary.kind_rows} == {
        "close_up / single / portrait",
        "full_body / single / landscape",
    }


def sources_module_decisions(records: Path):
    from src.learning.decision_rates import read_current_decisions

    return read_current_decisions(records)


def test_no_prompt_text_reaches_the_report(world) -> None:
    text = build(world)

    lowered = text.lower()
    assert "clips read" in lowered and "verdict coverage" in lowered
    for word in (*SECRET_WORDS, MOTION_WORDS, "woman", "bedroom", "one man", "street"):
        assert word not in lowered
    assert "c-damaged" in text  # ids are allowed; prompt text is not


def test_the_report_reads_without_writing_anything(world) -> None:
    app, database, records = world
    watched = [database, records, *(app / "output").glob("*.png")]
    before = {path: path.read_bytes() for path in watched}
    listing = sorted(str(path) for path in app.rglob("*"))

    build(world)

    assert {path: path.read_bytes() for path in watched} == before
    assert sorted(str(path) for path in app.rglob("*")) == listing


def test_the_database_cannot_be_written_through_the_reader(world) -> None:
    _app, database, _records = world
    connection = sources_module.open_read_only(database)
    try:
        with pytest.raises(sqlite3.OperationalError):
            connection.execute("UPDATE jobs SET status = 'failed'")
        with pytest.raises(sqlite3.OperationalError):
            connection.execute("CREATE TABLE extra (x)")
    finally:
        connection.close()


def test_an_empty_repository_and_a_missing_evidence_file(tmp_path: Path) -> None:
    database = tmp_path / "jobs.sqlite3"
    make_database(database, [])

    text = learn_pair_report.build_report(database, tmp_path / "nothing.jsonl", tmp_path)

    assert "Clips read (completed video jobs): 0" in text
    assert read_verdicts(tmp_path / "nothing.jsonl") == ClipVerdicts()


def test_a_busy_database_is_retried_with_backoff_and_other_errors_are_not() -> None:
    waits: list[float] = []
    calls = {"n": 0}

    def busy_twice() -> str:
        calls["n"] += 1
        if calls["n"] < 3:
            raise sqlite3.OperationalError("database is locked")
        return "read"

    assert sources_module._retrying(busy_twice, waits.append) == "read"
    assert waits == [0.5, 1.0]

    def broken() -> None:
        raise sqlite3.OperationalError("no such table: jobs")

    with pytest.raises(sqlite3.OperationalError):
        sources_module._retrying(broken, waits.append)

    def always_busy() -> None:
        raise sqlite3.OperationalError("database is busy")

    with pytest.raises(sqlite3.OperationalError):
        sources_module._retrying(always_busy, lambda _s: None)


# -- the command ---------------------------------------------------------------------------------------------------------------


def test_the_command_writes_only_its_report(world, tmp_path: Path, capsys) -> None:
    app, database, records = world
    out = tmp_path / "qual" / "report.txt"
    before = {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in (database, records)}

    code = learn_pair_report.main(["--app-root", str(app), "--out", str(out)])

    assert code == 0
    assert out.read_text(encoding="utf-8").startswith("LEARN-PAIR P1a report")
    assert "Report written to" in capsys.readouterr().out
    assert {
        path: hashlib.sha256(path.read_bytes()).hexdigest() for path in (database, records)
    } == before
    assert sorted(path.name for path in out.parent.iterdir()) == ["report.txt"]


@pytest.mark.parametrize(
    "relative",
    [
        "state/report.txt",
        "data/learning/report.txt",
        "output/report.txt",
        "state/jobs.sqlite3",
        "x.jsonl",
    ],
)
def test_the_command_refuses_to_write_into_the_apps_data(world, relative: str, capsys) -> None:
    app, database, _records = world
    before = database.read_bytes()

    code = learn_pair_report.main(["--app-root", str(app), "--out", str(app / relative)])

    assert code == 2 and "Refused" in capsys.readouterr().out
    assert not (app / relative).exists() or (app / relative) == database
    assert database.read_bytes() == before


def test_the_command_needs_a_repository(tmp_path: Path, capsys) -> None:
    code = learn_pair_report.main(["--app-root", str(tmp_path), "--out", str(tmp_path / "r.txt")])

    assert code == 1 and "No job repository" in capsys.readouterr().out


def test_render_report_has_no_prompt_fields_by_construction() -> None:
    summary = summarize([], ClipVerdicts())

    text = render_report(summary, header=("Run 1",))

    assert text.startswith("Run 1\n") and "Limitation:" in text
