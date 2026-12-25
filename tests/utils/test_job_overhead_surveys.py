"""JOB-OVERHEAD: how many graphics card readings and process surveys one job costs (counted, never timed)."""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.pipeline.runtime_admission import RuntimeAdmission
from src.utils import gpu_survivor_telemetry as module
from src.utils.gpu_survivor_telemetry import GpuSurvivorTelemetry
from src.utils.process_inspector_v2 import GpuQueryResult

_GOOD = GpuQueryResult({"devices": [{"index": 0}]}, "ok")
_LOST = GpuQueryResult(None, "gpu_lost", "GPU is lost.")


@pytest.fixture
def bench(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[SimpleNamespace]:
    """A recorder on a hand-moved clock whose timed samples never fire; counts what its records ask for."""

    state = SimpleNamespace(now=100.0, gpu=0, surveys=0, answer=_GOOD, status="normal")

    def query() -> GpuQueryResult:
        state.gpu += 1
        return state.answer

    def survey() -> dict[str, Any]:
        state.surveys += 1
        return {"status": state.status}

    monkeypatch.setattr(
        module,
        "time",
        SimpleNamespace(monotonic=lambda: state.now, monotonic_ns=time.monotonic_ns),
    )
    monkeypatch.setattr(module, "query_gpu_survivor_snapshot", query)
    recorder = GpuSurvivorTelemetry(
        job_id="job-o",
        run_id="run-o",
        workflow=["txt2img", "adetailer"],
        backend_id="forge_webui",
        output_dir=tmp_path,
        interval_s=600,
        presence_provider=survey,
    )
    state.recorder = recorder
    state.records = lambda: [
        json.loads(line) for line in recorder.path.read_text(encoding="utf-8").splitlines()
    ]
    yield state
    recorder.close(outcome="test_over")


def _stage(bench: SimpleNamespace, name: str) -> None:
    bench.recorder.enter_stage(name)
    bench.now += 0.1
    bench.recorder.record_event("generation_dispatched")
    bench.now += 20
    bench.recorder.record_event("publication_boundary")
    bench.now += 0.1
    bench.recorder.leave_stage(name)
    bench.now += 0.1


def test_a_two_stage_job_reads_the_card_four_times_and_surveys_twice(
    bench: SimpleNamespace,
) -> None:
    bench.recorder.start()
    bench.now += 0.1
    _stage(bench, "txt2img")
    _stage(bench, "adetailer")
    bench.recorder.close(outcome="runner_finished")

    records = bench.records()
    assert len(records) == 10 and all(record["gpu"] == _GOOD.snapshot for record in records)
    fresh = [record["event"] for record in records if "age_s" not in record["gpu_query"]]
    assert fresh == [
        "job_started",
        "publication_boundary",
        "publication_boundary",
        "job_finished",
    ]
    assert bench.gpu == 4  # one per boundary would be ten
    # The second stage starts 20 s after the first survey: too old to repeat.
    presence = [record["process_presence"] for record in records if "process_presence" in record]
    assert [survey.get("age_s") for survey in presence] == [None, 0.1, None]
    assert bench.surveys == 2


def test_a_reading_older_than_the_limit_is_not_repeated(bench: SimpleNamespace) -> None:
    bench.recorder.start()
    bench.now += module.GPU_REUSE_MAX_AGE_S + 0.1
    bench.recorder.record_event("generation_dispatched")
    assert bench.gpu == 2


def test_a_lost_card_is_seen_at_the_next_fresh_record_and_never_hidden_after_it(
    bench: SimpleNamespace,
) -> None:
    bench.recorder.start()
    bench.answer = _LOST
    bench.recorder.record_event("publication_boundary")
    bench.recorder.leave_stage("txt2img")

    assert [record["gpu_query"]["status"] for record in bench.records()] == [
        "ok",
        "gpu_lost",
        "gpu_lost",
    ]
    assert bench.gpu == 3


def test_a_survey_that_found_something_is_made_again(bench: SimpleNamespace) -> None:
    bench.status = "critical"
    bench.recorder.start()
    bench.recorder.enter_stage("txt2img")
    assert bench.surveys == 2


def test_the_admission_guard_surveys_afresh_every_time() -> None:
    surveys: list[str] = ["normal", "critical"]
    admission = RuntimeAdmission(
        client=lambda: SimpleNamespace(check_connection=lambda timeout: True),
        image_performance=lambda: None,
        job_id=lambda: None,
        remaining_stages=lambda: [],
        recover=lambda **_kwargs: False,
        process_manager=lambda: None,
        gpu_snapshot=lambda: None,
        process_risk=lambda: {"status": surveys.pop(0)},
    )

    first = admission.assess_runtime_state(stage_name="txt2img")
    second = admission.assess_runtime_state(stage_name="txt2img")

    assert "duplicate_process" not in admission.runtime_cause_codes(first)
    assert "duplicate_process" in admission.runtime_cause_codes(second)
    assert surveys == []
