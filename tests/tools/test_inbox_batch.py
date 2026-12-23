"""IG-8: the converted-harness side of the idle-GPU inbox writes what the app's own validator accepts, and reads by id."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from src.app.batch_inbox.planning import inbox_job_id
from src.app.batch_inbox.reasons import BatchRejected
from src.app.batch_inbox.validator import parse_batch_bytes
from tests.tools.test_eval_suite_acceptance import _suite
from tools.acceptance import eval_suite_acceptance as headless
from tools.acceptance import inbox_batch

pytestmark = pytest.mark.tool_nightly

DIGEST = "sha256:" + "b" * 64


def _batch(suite: Path, **changes: Any) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "batch_id": "unit-batch",
        "label": "unit",
        "reason": "unit test",
        "created_by": "tests",
        "intents": [{"kind": "eval_suite_run", "suite": str(suite), "suite_digest": DIGEST}],
    }
    fields.update(changes)
    return inbox_batch.build_batch(**fields)


def test_write_batch_hands_over_a_file_the_apps_validator_accepts(tmp_path) -> None:
    suite = tmp_path / "s" / "suite.json"
    suite.parent.mkdir()
    suite.write_text("{}", encoding="utf-8")
    inbox = tmp_path / "inbox"

    target, checked = inbox_batch.write_batch(
        _batch(suite), source_roots=[suite.parent], inbox_root=inbox
    )

    assert target == inbox / "incoming" / "unit-batch.batch.json"
    assert not list((inbox / "incoming").glob("*.tmp"))
    again = parse_batch_bytes(target.read_bytes(), source_roots=[suite.parent])
    assert again.digest == checked.digest
    assert inbox_batch.find_batch("unit-batch", inbox_root=inbox) == target


def test_write_batch_refuses_what_the_validator_refuses_and_writes_nothing(tmp_path) -> None:
    suite = tmp_path / "s" / "suite.json"
    suite.parent.mkdir()
    suite.write_text("{}", encoding="utf-8")
    inbox = tmp_path / "inbox"

    with pytest.raises(BatchRejected):  # the suite is outside every allowed root
        inbox_batch.write_batch(_batch(suite), source_roots=[tmp_path / "other"], inbox_root=inbox)
    with pytest.raises(BatchRejected):  # an unknown key
        bad = _batch(suite)
        bad["power"] = "high"
        inbox_batch.write_batch(bad, source_roots=[suite.parent], inbox_root=inbox)

    assert not (inbox / "incoming").exists() or not any((inbox / "incoming").iterdir())


def test_write_batch_does_not_replace_a_waiting_file(tmp_path) -> None:
    suite = tmp_path / "suite.json"
    suite.write_text("{}", encoding="utf-8")
    inbox_batch.write_batch(_batch(suite), source_roots=[tmp_path], inbox_root=tmp_path / "i")
    with pytest.raises(FileExistsError):
        inbox_batch.write_batch(_batch(suite), source_roots=[tmp_path], inbox_root=tmp_path / "i")


def test_results_are_read_by_the_apps_job_ids_not_newest_first(tmp_path) -> None:
    suite = tmp_path / "suite.json"
    suite.write_text("{}", encoding="utf-8")
    _target, checked = inbox_batch.write_batch(
        _batch(suite), source_roots=[tmp_path], inbox_root=tmp_path / "i"
    )
    ids = inbox_batch.job_ids_for(checked, [2, 1])
    assert ids[0] == inbox_job_id("unit-batch", checked.digest, 0, 0)
    assert ids[2] == inbox_job_id("unit-batch", checked.digest, 1, 0)

    db = tmp_path / "jobs.sqlite3"
    connection = sqlite3.connect(db)
    connection.execute(
        "CREATE TABLE jobs (job_id TEXT, status TEXT, started_at TEXT, completed_at TEXT, "
        "error_message TEXT, result_json TEXT)"
    )
    peaks = {"metadata": {"resource_peaks": {"vram_mib": 9000}}}
    connection.execute(
        "INSERT INTO jobs VALUES (?, 'completed', 'a', 'b', NULL, ?)", (ids[1], json.dumps(peaks))
    )
    connection.execute("INSERT INTO jobs VALUES ('someone-elses', 'failed', 'a', 'b', 'x', NULL)")
    connection.commit()
    connection.close()

    rows = inbox_batch.read_results(db, ids)

    assert [row["job_id"] for row in rows] == list(ids)
    assert [row["status"] for row in rows] == ["not_admitted", "completed", "not_admitted"]
    assert rows[1]["peaks"] == {"vram_mib": 9000}
    assert inbox_batch.summarize(rows) == {"not_admitted": 2, "completed": 1}


def test_eval_suite_to_inbox_writes_a_valid_batch_without_a_stack(
    tmp_path, monkeypatch, capsys
) -> None:
    suite_path = _suite(tmp_path)

    def forbidden(*_a, **_k):
        raise AssertionError("--to-inbox must not build a stack, preflight or probe the GPU")

    monkeypatch.setattr(headless.harness, "_build_stack", forbidden)
    monkeypatch.setattr(headless.harness, "preflight", forbidden)
    monkeypatch.setattr(headless, "gui_is_running", forbidden)
    inbox = tmp_path / "inbox"

    code = headless.main(
        [
            "--suite",
            str(suite_path),
            "--to-inbox",
            "--batch-id",
            "eval-unit",
            "--inbox-root",
            str(inbox),
        ]
    )

    assert code == headless.EXIT_OK, capsys.readouterr().out
    written = inbox / "incoming" / "eval-unit.batch.json"
    batch = parse_batch_bytes(written.read_bytes(), source_roots=[suite_path.parent])
    (intent,) = batch.intents
    assert intent.kind == "eval_suite_run"
    assert intent.suite_digest == "sha256:" + headless.validate_suite(
        suite_path
    ).sha256.removeprefix("sha256:")
    assert batch.authorization.kind == "standing_idle_gpu"


def test_eval_suite_read_results_finds_the_batch_jobs_by_id(tmp_path, capsys) -> None:
    suite_path = _suite(tmp_path)
    inbox = tmp_path / "inbox"
    assert (
        headless.main(
            [
                "--suite",
                str(suite_path),
                "--to-inbox",
                "--batch-id",
                "eval-unit",
                "--inbox-root",
                str(inbox),
            ]
        )
        == headless.EXIT_OK
    )
    capsys.readouterr()
    batch = parse_batch_bytes(
        (inbox / "incoming" / "eval-unit.batch.json").read_bytes(), source_roots=[suite_path.parent]
    )
    ids = inbox_batch.job_ids_for(batch, [2])
    db = tmp_path / "jobs.sqlite3"
    connection = sqlite3.connect(db)
    connection.execute(
        "CREATE TABLE jobs (job_id TEXT, status TEXT, started_at TEXT, completed_at TEXT, "
        "error_message TEXT, result_json TEXT)"
    )
    connection.executemany(
        "INSERT INTO jobs VALUES (?, 'completed', 'a', 'b', NULL, NULL)", [(i,) for i in ids]
    )
    connection.commit()
    connection.close()

    code = headless.main(
        [
            "--suite",
            str(suite_path),
            "--read-results",
            "eval-unit",
            "--inbox-root",
            str(inbox),
            "--jobs-db",
            str(db),
        ]
    )

    out = json.loads(capsys.readouterr().out)
    assert code == headless.EXIT_OK
    assert out["counts"] == {"completed": 2}
    assert [job["job_id"] for job in out["jobs"]] == list(ids)


def test_eval_suite_to_inbox_refuses_an_unqueueable_suite(tmp_path, capsys) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("{}", encoding="utf-8")
    code = headless.main(["--suite", str(bad), "--to-inbox", "--inbox-root", str(tmp_path / "i")])
    assert code == headless.EXIT_SUITE
    assert not (tmp_path / "i").exists()
