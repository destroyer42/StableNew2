"""FARM-1A: the frozen worker of one job. A job that names none is this PC's, exactly as before."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from src.app.phone_control.sections_queue import describe
from src.controller.app_controller_services.dispatch_hold_status import format_dispatch_hold
from src.pipeline.execution_admission import require_execution_admission
from src.pipeline.policy_warnings import with_provenance_metadata
from src.queue.job_model import Job
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from src.queue.serial_attempt import (
    CHOICE_KEY,
    CONSENT_KEY,
    UNREADABLE,
    AttemptConflict,
    chosen_worker,
    read_choice,
    worker_choice,
    worker_words,
)
from src.utils.njr_identity import snapshot_envelope, snapshot_fingerprint
from src.utils.snapshot_builder_v2 import normalized_job_from_snapshot
from tests.services.test_mac_image_request import JOB, _record

SNAPSHOTS = Path("tests/data/snapshots")
CONSENT = {"target": "mac_image", "job_id": JOB}

# Measured on main before the choice existed.
STORED = {
    "pack_randomized_batch": "11ab447f008e1df5ed7bad03ed18f4d1a592612da39a6e568cd8a7417257e741",
    "simple_txt2img": "d8a236a40e6729728b33aa407cc76390ddccd8f990ab7757c852862474151bf0",
    "txt2img_adetailer_upscale": "56ce2e574f5c7184004436d4cf2fd25eb4bbb862c23032c0d604191222224ffe",
}


def _chosen(target="mac_image", job_id=JOB, **changes):
    metadata = {
        CONSENT_KEY: {"target": target, "job_id": job_id},
        CHOICE_KEY: {**worker_choice("mac_image", job_id), "target": target, **changes},
    }
    record = _record()
    return with_provenance_metadata(record, {**record.extra_metadata, **metadata})


@pytest.mark.parametrize("name", STORED)
def test_an_old_stored_job_is_local_with_the_same_fingerprint_and_claim(tmp_path, name) -> None:
    stored = json.loads((SNAPSHOTS / f"job_snapshot_{name}.json").read_text(encoding="utf-8"))
    record = normalized_job_from_snapshot(stored)
    assert record is not None and chosen_worker(record) == ""
    snapshot = snapshot_envelope(record.job_id, record.to_dict())
    assert snapshot_fingerprint(snapshot) == STORED[name]
    repository = JobRepository(tmp_path / "jobs.sqlite")
    queue = JobQueue(repository=repository)
    queue.submit(Job(job_id=record.job_id, snapshot=snapshot, _normalized_record=record))
    assert not queue.is_job_held(record.job_id)
    assert queue.dispatch_summary()["held_worker"] == 0
    claimed = queue.claim_next_job()
    assert claimed is not None and claimed.job_id == record.job_id
    repository.close()


def test_this_pc_writes_nothing_into_a_job() -> None:
    record = _record()
    assert CHOICE_KEY not in record.extra_metadata and chosen_worker(record) == ""
    assert worker_words("") == "" and "Mac" not in describe(record)[1]
    require_execution_admission(record)


def test_the_choice_names_one_target_and_an_older_mac_job_still_counts() -> None:
    assert chosen_worker(_chosen()) == "mac_image"
    assert read_choice({CONSENT_KEY: CONSENT}, JOB) == "mac_image"  # before the choice existed
    assert describe(_chosen())[1].startswith("on the Mac")
    with pytest.raises(AttemptConflict, match="Unknown worker"):
        worker_choice("somewhere", JOB)


@pytest.mark.parametrize(
    "metadata",
    [
        {CHOICE_KEY: worker_choice("mac_image", JOB)},  # no consent
        {CONSENT_KEY: CONSENT, CHOICE_KEY: worker_choice("mac_pilot", JOB)},  # they disagree
        {CONSENT_KEY: CONSENT, CHOICE_KEY: {**worker_choice("mac_image", JOB), "version": 2}},
        {CONSENT_KEY: CONSENT, CHOICE_KEY: {**worker_choice("mac_image", JOB), "version": True}},
        {CONSENT_KEY: CONSENT, CHOICE_KEY: {**worker_choice("mac_image", JOB), "extra": 1}},
        {CONSENT_KEY: CONSENT, CHOICE_KEY: None},
        {CONSENT_KEY: {**CONSENT, "job_id": "other"}},
        {CONSENT_KEY: {**CONSENT, "target": "somewhere"}},
        {CONSENT_KEY: {**CONSENT, "target": ["mac_image"]}},
        {CONSENT_KEY: "mac_image"},
    ],
)
def test_an_unreadable_choice_is_never_this_pc(metadata) -> None:
    assert read_choice(metadata, JOB) == UNREADABLE
    record = _record()
    record = with_provenance_metadata(record, {**record.extra_metadata, **metadata})
    with pytest.raises(ValueError, match="does not keep that choice"):
        require_execution_admission(record)


def test_a_copy_does_not_inherit_the_worker() -> None:
    copy = replace(_chosen(), job_id="copy")
    assert chosen_worker(copy) == UNREADABLE
    for record in (copy, _chosen()):  # a replay under the same id is refused just the same
        with pytest.raises(ValueError, match="does not keep that choice"):
            require_execution_admission(record)


@pytest.mark.parametrize("record", [_chosen(), _chosen("somewhere"), _chosen(version=9)])
def test_a_job_whose_worker_is_missing_waits_and_the_next_local_job_runs(tmp_path, record) -> None:
    repository = JobRepository(tmp_path / "jobs.sqlite")
    queue = JobQueue(repository=repository)
    for item in (record, _record(job_id="local")):
        snapshot = snapshot_envelope(item.job_id, item.to_dict())
        queue.submit(Job(job_id=item.job_id, snapshot=snapshot, _normalized_record=item))
    assert queue.is_job_held(JOB) and not queue.is_job_held("local")
    summary = queue.dispatch_summary()
    assert (summary["held_worker"], summary["held_admission"]) == (1, 0)
    assert "never run on this PC" in format_dispatch_hold(summary)
    assert queue.claim_next_job().job_id == "local"
    assert queue.claim_next_job() is None
    repository.close()
