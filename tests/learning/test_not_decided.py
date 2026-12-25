"""Old undecided picture jobs: what is listed, the dry run, one mark and its undo. All made up."""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from pathlib import Path

from src.learning import not_decided as nd
from tools import learning_mark_not_decided as tool


def _history(path: Path) -> Path:
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE jobs (job_id TEXT, status TEXT, created_at TEXT, njr_snapshot TEXT)"
    )
    picture = json.dumps({"stages": [{"stage_type": "txt2img"}]})
    clip = json.dumps({"stages": [{"stage_type": "video_workflow"}]})
    connection.executemany(
        "INSERT INTO jobs VALUES (?, ?, ?, ?)",
        [
            ("old", "completed", "2026-11-01T10:00:00", picture),
            ("clip", "completed", "2026-11-01T10:00:00", clip),
            ("failed", "failed", "2026-11-01T10:00:00", picture),
            ("new", "completed", "2026-12-05T10:00:00", picture),
        ],
    )
    connection.commit()
    connection.close()
    return path


def test_only_old_completed_picture_jobs_are_listed_and_a_mark_can_be_undone(
    tmp_path: Path, capsys
) -> None:
    database = _history(tmp_path / "jobs.sqlite3")
    records = tmp_path / "learning_records.jsonl"
    args = ["--before", "2026-12-01", "--records", str(records), "--jobs-db", str(database)]

    assert tool.main(args) == 0
    assert "1 picture job(s)" in capsys.readouterr().out
    assert not nd.marks_path(records).exists()

    assert tool.main([*args, "--apply"]) == 0
    ((identity, jobs),) = nd.marks(nd.marks_path(records)).items()
    assert jobs == ["old"]
    assert nd.undecided_jobs(database, records, date(2026, 12, 1)) == []

    assert nd.undo(records, identity) == 1
    assert nd.undecided_jobs(database, records, date(2026, 12, 1)) == ["old"]
    assert nd.undo(records, identity) == 0
