"""Experiment Library status from exact recorded job IDs; a read-only projection.

A saved session records each variant's status as it was when the session was saved. A variant saved while
queued or running keeps that status on disk even after its job finished, so the Library would keep showing
"Queued" for work that is long done. This projection reads each such variant's job by its exact recorded
ID through the existing reconciliation lookup (``read_job_evidence``) and reports the repository's status.

It never saves the session, binds or tracks jobs, replays completions, retries, or changes any lifecycle.
Opening the experiment still runs the full reconciliation. An identity that cannot be resolved is shown as
requiring attention rather than hidden.
"""

from __future__ import annotations

import copy
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.learning.experiment_lifecycle import classify_experiment_lifecycle
from src.learning.experiment_outcome import ExperimentOutcome, derive_outcome
from src.learning.experiment_reconciliation import read_job_evidence
from src.learning.intelligence_sources import (
    RatingLog,
    rating_identity,
    read_rating_log,
    valid_rating,
)
from src.utils.file_cache import FileCache

#: Saved variant statuses whose job may have moved on since the session was saved.
OPEN_STATUSES = frozenset({"pending", "queued", "running"})

_RATINGS = FileCache()


@dataclass(frozen=True)
class LibraryStatus:
    lifecycle: str
    note: str = ""


def has_open_jobs(payload: Mapping[str, Any] | None) -> bool:
    """Whether any saved variant with a recorded job is still queued, pending or running on disk."""
    return any(
        isinstance(item, Mapping)
        and str(item.get("job_id") or "").strip()
        and str(item.get("status") or "").strip().lower() in OPEN_STATUSES
        for item in list((payload or {}).get("plan") or [])
    )


def library_status(
    payload: Mapping[str, Any] | None, repository: Any, *, saved_rating_count: int = 0
) -> LibraryStatus:
    """The lifecycle to show for a saved experiment, with saved open jobs read from job history."""
    saved = classify_experiment_lifecycle(payload, saved_rating_count=saved_rating_count)
    if not has_open_jobs(payload):
        return LibraryStatus(saved)
    if not callable(getattr(repository, "get_job_model", None)):
        return LibraryStatus(
            saved, "Job history unavailable; showing the status saved with the session."
        )
    from src.gui.learning_state import LearningExperiment, LearningVariant

    projected = copy.deepcopy(dict(payload or {}))
    try:
        experiment = LearningExperiment.from_dict(dict(projected.get("current_experiment") or {}))
    except (TypeError, ValueError, AttributeError):
        return LibraryStatus(saved, "Saved session could not be read; open it to reconcile.")
    observed: Counter[str] = Counter()
    unresolved = 0
    for item in projected.get("plan") or []:
        if (
            not isinstance(item, dict)
            or str(item.get("status") or "").strip().lower() not in OPEN_STATUSES
        ):
            continue
        if not str(item.get("job_id") or "").strip():
            continue
        try:
            variant = LearningVariant.from_dict(item)
        except (TypeError, ValueError):
            variant = None
        evidence = (
            read_job_evidence(repository, experiment, variant) if variant is not None else None
        )
        if evidence is None or evidence.error or evidence.job is None:
            unresolved += 1
            item["status"] = "requires_attention"
            continue
        status = str(getattr(evidence.job.status, "value", evidence.job.status) or "").lower()
        if status:
            item["status"] = status
            observed[status] += 1
    lifecycle = classify_experiment_lifecycle(projected, saved_rating_count=saved_rating_count)
    parts = [f"{count} {status}" for status, count in sorted(observed.items())]
    if unresolved:
        parts.append(f"{unresolved} could not be matched to a recorded job")
    note = f"Job history: {', '.join(parts)}." if parts else ""
    if lifecycle != saved:
        note = f"{note} Saved as {saved}; open it to load results.".strip()
    return LibraryStatus(lifecycle, note)


def ratings_by_experiment(records_path: Path | None) -> dict[str, dict[str, Any]]:
    """``experiment id -> {image path: saved rating}`` from one read of the rating log (read-only).

    The log is read again only when it changed.
    """
    if records_path is None:
        return {}

    def load() -> dict[str, dict[str, Any]] | None:
        log = read_rating_log(records_path)
        found = _ratings_of(log)
        # No ratings and a problem may be a failed read: it is not kept, so it is tried again.
        return None if log.problems and not found else found

    ratings = _RATINGS.read(records_path, load)
    return copy.deepcopy(ratings or {})


def _ratings_of(log: RatingLog) -> dict[str, dict[str, Any]]:
    ratings: dict[str, dict[str, Any]] = {}
    for row in (*log.rows, *log.study_rows):
        identity = rating_identity(row)
        if identity is None:
            continue
        meta = row["metadata"]
        if meta.get("record_kind") == "learning_fix_strength_rating":
            # ADS-2: two raw answers, no 1-5 score; the study's own outcome rule reads them.
            facts = meta.get("fix_strength")
            answers = facts.get("answers") if isinstance(facts, Mapping) else None
            if isinstance(answers, Mapping):
                ratings.setdefault(identity[0], {})[identity[2]] = {"fix_strength": dict(answers)}
            continue
        overall = valid_rating(meta.get("user_rating_raw"))
        if overall is None:
            overall = valid_rating(meta.get("user_rating"))
        if overall is not None:
            ratings.setdefault(identity[0], {})[identity[2]] = overall
    return ratings


def library_outcomes(
    payloads: Mapping[str, Mapping[str, Any]], records_path: Path | None
) -> dict[str, ExperimentOutcome]:
    """The derived outcome of each saved experiment, from one read of the rating log (worker thread; read-only).

    Ratings come from the same latest-per-image rule the evidence intelligence uses; closure comes from each session.
    One unreadable session reports "needs execution review" and never hides the others.
    """
    ratings = ratings_by_experiment(records_path)
    outcomes: dict[str, ExperimentOutcome] = {}
    for experiment_id, payload in payloads.items():
        outcomes[experiment_id] = derive_outcome(payload, ratings.get(experiment_id, {}))
    return outcomes
