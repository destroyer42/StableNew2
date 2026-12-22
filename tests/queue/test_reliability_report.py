"""The reliability report: counts over mixed outcomes, unknown fields, malformed rows, and that it never writes."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

from src.pipeline.cli_njr_builder import build_cli_njr
from src.queue.job_model import Job
from src.queue.job_repository import JobRepository
from src.queue.reliability_report import build_report, format_markdown, open_read_only
from tests.helpers.batch_ops_201 import video_njr

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
SINCE = date(2026, 12, 1)


def _job(job_id: str) -> Job:
    record = build_cli_njr(
        prompt=f"prompt {job_id}",
        batch_size=1,
        run_name=job_id,
        config={
            "txt2img": {
                "model": "m.safetensors",
                "steps": 4,
                "cfg_scale": 5.0,
                "width": 64,
                "height": 64,
            }
        },
    )
    record = replace(record, job_id=job_id)
    job = Job(job_id=job_id, snapshot={"normalized_job": record.to_dict()})
    job._normalized_record = record  # type: ignore[attr-defined]
    return job


def _video_job(job_id: str) -> Job:
    record = video_njr(job_id, batch_id="b1", index=0, count=1)
    job = Job(job_id=job_id, snapshot={"normalized_job": record.to_dict()})
    job._normalized_record = record  # type: ignore[attr-defined]
    return job


def _set(repo: JobRepository, job_id: str, **columns: Any) -> None:
    with repo.transaction() as connection:
        for name, value in columns.items():
            if isinstance(value, dict):
                value = json.dumps(value)
            connection.execute(f"UPDATE jobs SET {name} = ? WHERE job_id = ?", (value, job_id))


def _finish(repo: JobRepository, job_id: str, status: str, seconds: int, **columns: Any) -> None:
    _set(
        repo,
        job_id,
        status=status,
        created_at="2026-12-02T10:00:00",
        started_at="2026-12-02T10:00:00",
        completed_at=f"2026-12-02T10:00:{seconds:02d}",
        **columns,
    )


def _database(tmp_path: Path) -> Path:
    path = tmp_path / "jobs.sqlite3"
    repo = JobRepository(path)
    for job_id in ("ok", "ok2", "boom", "stopped", "waiting", "broken", "old"):
        repo.record_job_submission(_job(job_id))
    repo.record_job_submission(_video_job("video"))

    result = {
        "metadata": {
            "image_backend_id": "forge",
            "resource_peaks": {"peak_ram_mib": 30000, "peak_vram_mib": 9000},
        }
    }
    _finish(repo, "ok", "completed", 10, result_json=result)
    # No peaks and no recorded backend: unknown, not zero.
    _finish(repo, "ok2", "completed", 30, result_json={"metadata": {}})
    _finish(
        repo,
        "boom",
        "failed",
        5,
        error_envelope={"error_type": "OutOfMemory", "subsystem": "pipeline"},
        execution_metadata={"return_to_queue_count": 2, "last_control_action": "return_to_queue"},
    )
    _finish(repo, "stopped", "cancelled", 1)
    _finish(repo, "video", "failed", 7)
    _set(repo, "waiting", created_at="2026-12-09T10:00:00")
    _finish(repo, "broken", "failed", 2, result_json="{not json")
    _set(repo, "old", created_at="2026-11-01T10:00:00")
    repo.close()
    return path


def _report(path: Path) -> dict[str, Any]:
    connection = open_read_only(path)
    try:
        return build_report(connection, SINCE)
    finally:
        connection.close()


def test_mixed_outcomes_give_the_expected_counts(tmp_path: Path) -> None:
    report = _report(_database(tmp_path))

    totals = report["totals"]
    assert (totals["jobs"], totals["completed"], totals["failed"], totals["cancelled"]) == (
        6,
        2,
        2,
        1,
    )
    assert totals["queued"] == 1
    assert totals["failed_rate"] == 0.4  # of the five finished jobs
    assert [(week["week"], week["jobs"]) for week in report["weeks"]] == [
        ("2026-11-30", 5),
        ("2026-12-07", 1),
    ]

    backends = {item["name"]: item["jobs"] for item in report["by_backend"]}
    # What the run recorded ("forge") wins over what was asked for.
    assert backends == {"forge_webui": 4, "forge": 1, "comfy": 1}
    workflows = {item["name"]: item["failed"] for item in report["by_workflow"]}
    assert workflows["wan22_ti2v_5b_i2v_v1"] == 1
    models = {item["name"]: item["jobs"] for item in report["by_model"]}
    assert models == {"m.safetensors": 5, "sdxl": 1}

    assert report["error_codes"] == [
        {"code": "OutOfMemory", "subsystem": "pipeline", "message": "", "jobs": 1},
        {"code": "unknown", "subsystem": "unknown", "message": "(no message)", "jobs": 1},
    ]
    returned = report["returned_to_queue"]
    assert (returned["jobs"], returned["returns"], returned["unknown"]) == (1, 2, 0)

    completed = report["duration_seconds"]["completed"]
    assert (completed["p50"], completed["max"], completed["unknown"]) == (10.0, 30.0, 0)
    ram = report["peak_mib"]["ram"]
    assert (ram["recorded"], ram["unknown"], ram["max"]) == (1, 4, 30000.0)


def test_a_row_with_malformed_json_is_counted_and_skipped(tmp_path: Path) -> None:
    report = _report(_database(tmp_path))

    assert report["malformed_rows"] == {
        "rows": 1,
        "by_status": {"failed": 1},
        "by_column": {"result_json": 1},
    }
    assert report["totals"]["failed"] == 2  # "broken" is not among them
    assert "left out of every figure: 1 (failed 1)" in format_markdown(report)


def test_an_empty_window_reports_no_numbers_rather_than_zeros(tmp_path: Path) -> None:
    connection = open_read_only(_database(tmp_path))
    try:
        report = build_report(connection, date(2030, 1, 1))
    finally:
        connection.close()

    assert report["totals"]["failed_rate"] is None
    assert report["peak_mib"]["vram"]["max"] is None
    assert "None." in format_markdown(report)


def test_the_tool_prints_markdown_writes_json_and_leaves_the_database_alone(tmp_path: Path) -> None:
    path = _database(tmp_path)
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    output = tmp_path / "report.json"

    completed = subprocess.run(
        [
            sys.executable,
            "-I",
            str(REPOSITORY_ROOT / "tools" / "reliability_report.py"),
            "--database",
            str(path),
            "--since",
            "2026-12-01",
            "--json",
            str(output),
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.startswith("# Reliability report")
    assert json.loads(output.read_text(encoding="utf-8"))["totals"]["jobs"] == 6
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


def test_jobs_without_a_workflow_id_are_named_by_their_enabled_stages(tmp_path: Path) -> None:
    report = _report(_database(tmp_path))

    workflows = {item["name"]: item["jobs"] for item in report["by_workflow"]}
    assert workflows == {"stages: txt2img": 5, "wan22_ti2v_5b_i2v_v1": 1}


def test_failures_without_a_code_are_grouped_by_message_without_private_text(
    tmp_path: Path,
) -> None:
    path = tmp_path / "jobs.sqlite3"
    repo = JobRepository(path)
    messages = {
        "a": "Managed ComfyUI did not become ready within 120s. See C:\\Users\\someone\\zebra.log",
        "b": "Managed ComfyUI did not become ready within 300s. See /tmp/walrus/run.log",
        "c": 'Model 0a38431a88ed4036 failed: \'a purple giraffe\' {"prompt": "a purple giraffe"}\ngiraffe',
        "d": "Invalid prompt: purple giraffe, wearing sunglasses (seed=12345)",
    }
    for job_id, message in messages.items():
        repo.record_job_submission(_job(job_id))
        _finish(repo, job_id, "failed", 1, error_message=message)
    repo.close()

    report = _report(path)

    grouped = {item["message"]: item["jobs"] for item in report["error_codes"]}
    assert grouped == {
        "managed comfyui did not become ready within N ... <path>": 2,
        "model <id> failed ...": 1,
        "invalid prompt ... N": 1,
    }
    printed = json.dumps(report) + format_markdown(report)
    for private in ("giraffe", "purple", "sunglasses", "someone", "zebra", "walrus", "12345"):
        assert private not in printed


def test_runtime_errors_are_split_by_message_and_the_total_stays(tmp_path: Path) -> None:
    path = tmp_path / "jobs.sqlite3"
    repo = JobRepository(path)
    messages = {
        "a": "Request timed out after 120s for job 0a38431a88ed4036 at 2026-12-02T10:00:00",
        "b": "Request timed out after 300s for job 9f1200aa77bc1234 at 2026-12-09T23:59:59",
        "c": "CUDA out of memory while loading C:/Users/someone/zebra.safetensors",
        "d": "giraffe in a purple hat",
    }
    for job_id, message in messages.items():
        repo.record_job_submission(_job(job_id))
        envelope = {"error_type": "RuntimeError", "subsystem": "pipeline"}
        _finish(repo, job_id, "failed", 1, error_message=message, error_envelope=envelope)
    repo.close()

    report = _report(path)

    split = {item["message"]: item["jobs"] for item in report["runtime_errors"]}
    assert len(split) == 3 and sorted(split.values()) == [1, 1, 2]
    assert sum(split.values()) == report["error_codes"][0]["jobs"] == report["totals"]["failed"]
    printed = json.dumps(report) + format_markdown(report)
    assert "## RuntimeError failures by message" in printed
    for private in ("giraffe", "purple", "someone", "zebra"):
        assert private not in printed

    # Past the table's length the rest becomes one row, so the printed rows still add up.
    group = {"subsystem": "pipeline", "message": "x", "jobs": 2}
    report["runtime_errors"] = [group] * 18
    assert "| - | 3 smaller groups (in the JSON) | 6 |" in format_markdown(report)
