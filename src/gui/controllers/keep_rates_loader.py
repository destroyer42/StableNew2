"""LEARN-JOIN: compose the read-only sources of the keep-rates report. Blocking; run it on a worker."""

from __future__ import annotations

import sqlite3
import sys
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

from src.ai_assist.events import EventLog
from src.ai_assist.paths import events_path, resolve_ai_root
from src.app.review_gateway_store import read_published_image_digests, read_published_items
from src.learning.decision_rates import (
    Report,
    load_report,
    read_current_decisions,
    reason_labels,
)
from src.learning.suggestion_outcomes import (
    RECORDED_SINCE,
    OutcomeRow,
    job_pictures,
    outcome_rows,
    phone_job,
    suggestion_kinds,
    window_lines,
)
from src.pipeline.artifact_contract import extract_artifact_paths
from src.queue.job_repository import JobRepository
from src.review.review_lists import load_review_lists


def load_keep_rates(
    records_path: Path, repository_path: Path | None, *, ledger_path: Path | None = None
) -> Report:
    """The report from the evidence file, the job repository (``mode=ro``) and the phone publish ledger.

    Without a repository nothing joins, and the report says so; it never creates or changes any file. Reason ids
    are labelled from the review lists (REVIEW-LANES), retired ones included.
    """

    def snapshots(job_ids):  # type: ignore[no-untyped-def]
        if repository_path is None or not repository_path.is_file():
            return {}
        return JobRepository.read_snapshots_for_jobs(repository_path, job_ids)

    report = load_report(
        records_path,
        snapshots,
        published=read_published_image_digests(ledger_path),
        labels=reason_labels(load_review_lists()),
    )
    try:
        suggestions = window_lines(
            load_suggestion_outcomes(records_path, repository_path, ledger_path=ledger_path)
        )
    except (OSError, ValueError, sqlite3.Error):
        suggestions = ("Jobs made from an AI suggestion: could not be read.",)
    return replace(report, suggestions=suggestions)


def load_suggestion_outcomes(
    records_path: Path,
    repository_path: Path | None,
    *,
    ledger_path: Path | None = None,
    ai_root: Path | None = None,
) -> tuple[OutcomeRow, ...]:
    """PHONE-AI-RESULTS: kept or deleted for jobs made from an AI suggestion; empty when there is none.

    Reads the jobs since suggestion ids were first recorded; results, the publish ledger and the AI event log only
    when one of them carries a suggestion. A source that cannot be read raises.
    """

    if repository_path is None or not repository_path.is_file():
        return ()
    jobs = [
        job
        for job_id, snapshot in JobRepository.iter_phone_control_snapshots(
            repository_path, RECORDED_SINCE
        )
        if (job := phone_job(job_id, snapshot)) is not None
    ]
    suggested = {(job.kind, job.name) for job in jobs if job.suggestion_id}
    if not suggested:
        return ()
    jobs = [job for job in jobs if (job.kind, job.name) in suggested]
    outputs = {
        job_id: _output_paths(result)
        for job_id, result in JobRepository.iter_results_for_jobs(
            repository_path, [job.job_id for job in jobs]
        )
    }
    published = read_published_items(ledger_path)
    events = EventLog(events_path(resolve_ai_root(ai_root))).tail(sys.maxsize)
    return outcome_rows(
        jobs,
        read_current_decisions(records_path),
        suggestion_kinds(events),
        None if published is None else job_pictures(outputs, published),
    )


def _output_paths(result: object) -> list[str]:
    """The files the job's variants made. Input pictures sit elsewhere in a result and are not counted."""

    variants = result.get("variants") if isinstance(result, Mapping) else None
    return [
        path
        for entry in variants or ()
        if isinstance(entry, Mapping)
        for path in extract_artifact_paths(entry)
    ]
