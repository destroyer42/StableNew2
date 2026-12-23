"""IG-3 queue side: the ``inbox`` batch kind, and peak VRAM/RAM observed on a job's result (never acted on)."""

from __future__ import annotations

import time
from itertools import count
from typing import Any

from src.queue.batch_membership import (
    BATCH_SCHEMA,
    KIND_LABELS,
    BatchKey,
    BatchKind,
    MembershipState,
    build_inbox_descriptor,
    resolve_batch_membership,
)
from src.queue.job_model import Job, JobStatus
from src.queue.job_queue import JobQueue
from src.queue.resource_peaks import RESULT_KEY, ResourcePeakObserver, ResourcePeaks
from src.queue.single_node_runner import SingleNodeJobRunner
from tests.helpers.njr_factory import make_queue_job

# -- the inbox batch kind ---------------------------------------------------------------------------------------------


def test_an_inbox_descriptor_resolves_to_one_batch() -> None:
    descriptor = build_inbox_descriptor("lim-video", source_index=1, source_count=3)

    resolution = resolve_batch_membership({"batch": descriptor})

    assert resolution.state is MembershipState.MEMBER
    assert resolution.membership.key == BatchKey(BatchKind.INBOX, "lim-video")
    assert resolution.membership.key.to_token() == "inbox:lim-video"
    assert descriptor["schema"] == BATCH_SCHEMA
    assert KIND_LABELS[BatchKind.INBOX] == "Batch"


def test_the_header_is_kept_but_never_replaces_the_identity() -> None:
    descriptor = build_inbox_descriptor(
        "b1",
        source_index=0,
        source_count=1,
        header={"label": "LIM", "batch_id": "other", "batch_kind": "review", "source_count": 9},
    )

    assert descriptor["label"] == "LIM"
    assert (descriptor["batch_id"], descriptor["batch_kind"], descriptor["source_count"]) == (
        "b1",
        "inbox",
        1,
    )


def test_an_inbox_descriptor_out_of_range_is_not_a_member() -> None:
    descriptor = build_inbox_descriptor("b1", source_index=3, source_count=3)
    assert resolve_batch_membership({"batch": descriptor}).state is not MembershipState.MEMBER


def test_inbox_batches_never_infer_missing_members_from_the_intent_count() -> None:
    from src.queue import batch_projection

    # One intent may plan several jobs (an eval suite), so source_count is not a job count.
    assert BatchKind.INBOX not in batch_projection._ONE_JOB_PER_SOURCE


# -- resource peaks -------------------------------------------------------------------------------------------------


def test_peaks_keep_the_highest_reading_and_skip_missing_ones() -> None:
    peaks = ResourcePeaks()
    peaks.record(1000.0, None)
    peaks.record(None, 4096.4)
    peaks.record(800.0, 2000.0)

    assert peaks.to_dict() == {
        "peak_vram_mib": 1000,
        "peak_ram_mib": 4096,
        "samples": 3,
        "scope": "machine",
        "observation_only": True,
    }


def test_the_observer_samples_at_start_and_end_and_survives_a_broken_reader() -> None:
    readings = count(100, 100)

    def broken() -> float | None:
        raise OSError("nvidia-smi went away")

    observer = ResourcePeakObserver(
        read_vram_mib=lambda: float(next(readings)), read_ram_mib=broken, interval_s=60.0
    )
    with observer.watch() as peaks:
        pass

    result = peaks.to_dict()
    assert result["samples"] == 2
    assert result["peak_vram_mib"] == 200
    assert result["peak_ram_mib"] is None


def _wait(job_queue: JobQueue, job_id: str, status: JobStatus) -> Job | None:
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        job = job_queue.get_job(job_id)
        if job is not None and job.status == status:
            return job
        time.sleep(0.01)
    return None


def _run(observer: Any | None, job_id: str) -> Job | None:
    job_queue = JobQueue()

    def run_callable(job: Job) -> dict[str, Any]:
        return {"success": True}

    runner = SingleNodeJobRunner(job_queue=job_queue, run_callable=run_callable, poll_interval=0.01)
    runner.set_resource_observer(observer)
    runner.start()
    try:
        job_queue.submit(make_queue_job(job_id))
        return _wait(job_queue, job_id, JobStatus.COMPLETED)
    finally:
        runner.stop()


def test_a_bound_observer_records_peaks_on_the_job_result() -> None:
    observer = ResourcePeakObserver(
        read_vram_mib=lambda: 12000.0, read_ram_mib=lambda: 30000.0, interval_s=60.0
    )

    job = _run(observer, "peaks-1")

    assert job is not None
    peaks = job.result["metadata"][RESULT_KEY]
    assert (peaks["peak_vram_mib"], peaks["peak_ram_mib"]) == (12000, 30000)
    assert peaks["observation_only"] is True


def test_without_an_observer_the_result_is_unchanged() -> None:
    job = _run(None, "peaks-2")

    assert job is not None
    assert RESULT_KEY not in (job.result.get("metadata") or {})


def test_a_bound_commit_is_recorded_on_the_job_result() -> None:
    job_queue = JobQueue()
    runner = SingleNodeJobRunner(
        job_queue=job_queue, run_callable=lambda job: {"success": True}, poll_interval=0.01
    )
    runner.set_app_commit("a1b2c3d4e5")
    runner.start()
    try:
        job_queue.submit(make_queue_job("commit-1"))
        job = _wait(job_queue, "commit-1", JobStatus.COMPLETED)
    finally:
        runner.stop()

    assert job is not None and job.result["metadata"]["app_commit"] == "a1b2c3d4e5"
