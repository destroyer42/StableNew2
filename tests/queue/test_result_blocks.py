"""KEEP-SPACE: a job result's repeated records are stored once by hash; callers see no difference."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from src.queue import result_blocks
from src.queue.job_hygiene_report import (
    _RESULT_BLOCK_MARKER,
    build_report,
    format_report,
    open_read_only,
)
from src.queue.job_model import JobStatus
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository, recent_integrity_errors
from tests.queue.test_job_repository_sqlite import _job
from tools.acceptance import inbox_batch
from tools.qualification.vl240.sources import job_with_paths


def _record(prompt: str = "a lighthouse") -> dict[str, Any]:
    return {"inputs": {"positive_original": prompt}, "policy": {"rationale": ["keep"] * 80}}


def _result(prompt: str = "a lighthouse") -> dict[str, Any]:
    """The shape a pipeline result has: the same record in four places."""

    return {
        "variants": [{"path": "output/a.png", "prompt_optimizer_v3": _record(prompt)}],
        "metadata": {
            "replay_descriptor": {"prompt_optimizer_v3": _record(prompt)},
            "diagnostics_descriptor": {
                "prompt_optimizer_v3": _record(prompt),
                "replay_descriptor": {"prompt_optimizer_v3": _record(prompt)},
            },
        },
    }


def _complete(queue: JobQueue, job_id: str, result: dict[str, Any]) -> None:
    queue.submit(_job(job_id))
    queue.mark_running(job_id)
    queue.mark_completed(job_id, result)


def _rows(path: Path, sql: str) -> list[tuple[Any, ...]]:
    connection = sqlite3.connect(path)
    try:
        return connection.execute(sql).fetchall()
    finally:
        connection.close()


def test_each_record_is_stored_once_and_every_reader_gets_it_back(tmp_path: Path) -> None:
    path = tmp_path / "jobs.sqlite3"
    repository = JobRepository(path)
    queue = JobQueue(repository=repository)
    _complete(queue, "one", _result())
    _complete(queue, "two", _result())
    repository.close()

    stored = [text for (text,) in _rows(path, "SELECT result_json FROM jobs")]
    blocks = _rows(path, "SELECT sha256, block_json FROM result_blocks")
    assert len(blocks) == 1 and json.loads(blocks[0][1]) == _record()
    assert all("positive_original" not in text and blocks[0][0] in text for text in stored)
    with JobRepository(path) as restarted:
        assert restarted.get_job_model("one").result == _result()  # type: ignore[union-attr]
        assert restarted.get_job("two").result == _result()  # type: ignore[union-attr]
        assert [entry.result for entry in restarted.list_jobs(JobStatus.COMPLETED)] == [
            _result()
        ] * 2
        candidates = restarted.read_review_child_rows(parent_job_ids=["nothing"])
        assert candidates == ()
        assert restarted.get_artifact_references("one") == ["output/a.png"]


def test_the_returned_job_and_its_copies_are_independent_full_objects(tmp_path: Path) -> None:
    repository = JobRepository(tmp_path / "jobs.sqlite3")
    queue = JobQueue(repository=repository)
    _complete(queue, "one", _result())

    result = repository.get_job("one").result  # type: ignore[union-attr]
    result["variants"][0]["prompt_optimizer_v3"]["inputs"]["positive_original"] = "changed"

    assert result["metadata"]["replay_descriptor"]["prompt_optimizer_v3"] == _record()


def test_a_row_written_before_keeps_its_bytes_and_reads_as_stored(tmp_path: Path) -> None:
    """The migration only adds a table: an existing repository keeps every row byte for byte."""

    path = tmp_path / "jobs.sqlite3"
    repository = JobRepository(path)
    _complete(JobQueue(repository=repository), "old", {"variants": []})
    repository.close()
    legacy = json.dumps(_result(), sort_keys=True, separators=(",", ":"))
    connection = sqlite3.connect(path)
    with connection:
        connection.execute("DROP TABLE result_blocks")
        connection.execute("UPDATE jobs SET result_json = ?", (legacy,))
    connection.close()

    with JobRepository(path) as upgraded:
        assert upgraded.get_job("old").result == _result()  # type: ignore[union-attr]
        assert upgraded.schema_version == 1

    assert _rows(path, "SELECT result_json FROM jobs") == [(legacy,)]
    assert _rows(path, "SELECT COUNT(*) FROM result_blocks") == [(0,)]


def test_a_failed_transition_stores_neither_the_row_nor_its_blocks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repository = JobRepository(tmp_path / "jobs.sqlite3")
    queue = JobQueue(repository=repository)
    queue.submit(_job("one"))
    queue.mark_running("one")

    def fail(_row: Any) -> Any:
        raise RuntimeError("after the update")

    monkeypatch.setattr(repository, "_row_to_job", fail)
    job = queue.get_job("one")
    assert job is not None
    with pytest.raises(RuntimeError):
        repository.transition_job(job, JobStatus.COMPLETED, result=_result())

    assert _rows(tmp_path / "jobs.sqlite3", "SELECT COUNT(*) FROM result_blocks") == [(0,)]


@pytest.mark.parametrize(
    ("damage", "reason"),
    [
        ("UPDATE result_blocks SET block_json = '{}'", "does not match"),
        ("DELETE FROM result_blocks", "is not stored"),
    ],
)
def test_a_damaged_or_missing_block_is_reported_and_never_stands_in(
    tmp_path: Path, damage: str, reason: str
) -> None:
    path = tmp_path / "jobs.sqlite3"
    repository = JobRepository(path)
    _complete(JobQueue(repository=repository), "one", _result())
    repository.close()
    connection = sqlite3.connect(path)
    with connection:
        connection.execute(damage)
    connection.close()

    with JobRepository(path) as restarted:
        entry = restarted.get_job("one")

    assert entry is not None and entry.status == JobStatus.COMPLETED
    block = entry.result["variants"][0]["prompt_optimizer_v3"]  # type: ignore[index]
    assert set(block) == {result_blocks.REFERENCE_KEY}
    assert any(reason in item["error"] for item in recent_integrity_errors())


def test_a_short_record_and_other_keys_stay_in_the_row() -> None:
    value = {"prompt_optimizer_v3": {"a": 1}, "other": _record()}

    compact, bodies = result_blocks.externalize(value)

    assert compact == value and bodies == {}


def _descriptor() -> dict[str, Any]:
    """A replay descriptor that is still long enough to store once its optimizer record is a reference."""

    return {
        "stage_types": ["txt2img"],
        "curation": {"source": "output/source.png", "note": "n" * 300},
        "prompt_optimizer_v3": _record(),
    }


def _analysis() -> dict[str, Any]:
    return {"version": "3", "warnings": ["long prompt"] * 40}


def _full_result() -> dict[str, Any]:
    """Both newer block keys twice each, the descriptor holding the optimizer record."""

    return {
        "variants": [{"path": "output/a.png", "prompt_optimizer_analysis": _analysis()}],
        "metadata": {
            "resource_peaks": {"vram_mib": 9000},
            "replay_descriptor": _descriptor(),
            "prompt_optimizer_analysis": _analysis(),
            "diagnostics_descriptor": {"replay_descriptor": _descriptor()},
        },
    }


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _set_row(path: Path, job_id: str, text: str, blocks: dict[str, str]) -> None:
    connection = sqlite3.connect(path)
    with connection:
        connection.execute("UPDATE jobs SET result_json = ? WHERE job_id = ?", (text, job_id))
        connection.executemany(
            "INSERT OR IGNORE INTO result_blocks VALUES (?, ?, 'then')", list(blocks.items())
        )
    connection.close()


def _database(path: Path, shape: str) -> None:
    """One completed job whose row is ``new``, ``embedded`` (no references) or ``v3_only`` (the build before this)."""

    repository = JobRepository(path)
    _complete(JobQueue(repository=repository), "one", _full_result())
    repository.close()
    if shape == "new":
        return
    connection = sqlite3.connect(path)
    with connection:
        connection.execute("DELETE FROM result_blocks")
    connection.close()
    text, blocks = _canonical(_full_result()), {}
    if shape == "v3_only":
        reference = _canonical({result_blocks.REFERENCE_KEY: _digest(_record())})
        text = text.replace(_canonical(_record()), reference)
        blocks = {_digest(_record()): _canonical(_record())}
    _set_row(path, "one", text, blocks)


def test_the_descriptor_and_analysis_are_each_stored_once_with_nested_references(
    tmp_path: Path,
) -> None:
    path = tmp_path / "jobs.sqlite3"
    _database(path, "new")

    ((text,),) = _rows(path, "SELECT result_json FROM jobs")
    bodies = [json.loads(body) for (body,) in _rows(path, "SELECT block_json FROM result_blocks")]
    assert len(bodies) == 3 and _record() in bodies and _analysis() in bodies
    (descriptor,) = [body for body in bodies if "stage_types" in body]
    assert descriptor["prompt_optimizer_v3"] == {result_blocks.REFERENCE_KEY: _digest(_record())}
    assert "stage_types" not in text and "long prompt" not in text


@pytest.mark.parametrize("shape", ["embedded", "v3_only", "new"])
def test_every_reader_gets_the_same_result_from_every_row_shape(tmp_path: Path, shape: str) -> None:
    path = tmp_path / "jobs.sqlite3"
    _database(path, shape)
    expected = _full_result()
    before = _rows(path, "SELECT result_json FROM jobs")

    with JobRepository(path) as repository:
        assert repository.get_job("one").result == expected  # type: ignore[union-attr]
        assert repository.get_job_model("one").result == expected  # type: ignore[union-attr]
        assert [entry.result for entry in repository.list_jobs(JobStatus.COMPLETED)] == [expected]
    assert list(JobRepository.iter_results_for_jobs(path, ["one"])) == [("one", expected)]

    (row,) = inbox_batch.read_results(path, ["one"])
    assert row["result"] == expected and row["peaks"] == {"vram_mib": 9000}

    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        found = job_with_paths(connection, "one", include_snapshot=False)
    finally:
        connection.close()
    assert found is not None and found[1] == [
        "output/source.png",
        "output/a.png",
    ]  # stored key order
    assert _rows(path, "SELECT result_json FROM jobs") == before


def test_a_damaged_block_inside_a_stored_descriptor_leaves_only_its_reference(
    tmp_path: Path,
) -> None:
    path = tmp_path / "jobs.sqlite3"
    _database(path, "new")
    connection = sqlite3.connect(path)
    with connection:
        connection.execute(
            "UPDATE result_blocks SET block_json = '{}' WHERE sha256 = ?", (_digest(_record()),)
        )
    connection.close()

    with JobRepository(path) as repository:
        result = repository.get_job("one").result  # type: ignore[union-attr]

    descriptor = result["metadata"]["replay_descriptor"]  # type: ignore[index]
    assert descriptor["stage_types"] == ["txt2img"]
    assert set(descriptor["prompt_optimizer_v3"]) == {result_blocks.REFERENCE_KEY}
    assert any("does not match" in item["error"] for item in recent_integrity_errors())


def test_the_hygiene_report_adds_up_over_old_and_new_rows(tmp_path: Path) -> None:
    path = tmp_path / "jobs.sqlite3"
    repository = JobRepository(path)
    queue = JobQueue(repository=repository)
    _complete(queue, "old", {"variants": []})
    _complete(queue, "new", _full_result())
    repository.close()
    _set_row(path, "old", _canonical(_full_result()), {})

    connection = open_read_only(path)
    try:
        report = build_report(connection)
    finally:
        connection.close()

    ((row_bytes,),) = _rows(path, "SELECT SUM(LENGTH(result_json)) FROM jobs")
    ((blocks, block_bytes),) = _rows(
        path, "SELECT COUNT(*), SUM(LENGTH(block_json)) FROM result_blocks"
    )
    assert report["column_bytes"]["result_json"] == row_bytes
    assert report["result_blocks"] == {
        "rows": blocks,
        "bytes": block_bytes,
        "jobs_by_reference": 1,
    }
    assert "stored once by hash, outside those columns: 3," in format_report(report)
    assert _RESULT_BLOCK_MARKER == result_blocks.REFERENCE_MARKER


def test_the_hygiene_report_reads_a_file_without_the_block_table(tmp_path: Path) -> None:
    path = tmp_path / "jobs.sqlite3"
    repository = JobRepository(path)
    _complete(JobQueue(repository=repository), "old", {"variants": []})
    repository.close()
    connection = sqlite3.connect(path)
    with connection:
        connection.execute("DROP TABLE result_blocks")
    connection.close()

    connection = open_read_only(path)
    try:
        report = build_report(connection)
    finally:
        connection.close()

    assert report["result_blocks"] == {"rows": 0, "bytes": 0, "jobs_by_reference": 0}
