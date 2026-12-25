"""Tolerant, read-only loaders for the evidence intelligence projection.

Corrupt, missing or oversized input degrades to explicit problems; it is never silently skipped and never
repaired. Nothing here writes, locks for write, or reconstructs historical evidence.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from dataclasses import field as made_field
from pathlib import Path
from typing import Any

from src.learning import study_catalog
from src.learning.experiment_execution import thaw_snapshot
from src.learning.experiment_store import LearningExperimentStore
from src.learning.intelligence_contracts import digest
from src.learning.learning_record import evidence_file_lock
from src.learning.model_capabilities import variable_name
from src.learning.rating_facts import RatingFacts
from src.learning.record_store import read_records
from src.utils.experiment_snapshot_ref import SnapshotLookup, resolve_rows

RATING_KIND = "learning_experiment_rating"
MAX_LOG_BYTES = 256 * 1024 * 1024
MAX_EXPERIMENTS = 300

STATE_DRAFT = "draft"  # saved, never frozen at Preview
STATE_PREPARED = "prepared"  # frozen, nothing finished
STATE_RUNNING = "running"
STATE_COMPLETED = "completed"
STATE_FAILED = "failed"


@dataclass(frozen=True)
class RatingLog:
    rows: tuple[Mapping[str, Any], ...] = ()
    problems: tuple[str, ...] = ()
    revision: str = ""
    #: Latest saved rating per image of the other cataloged studies (Model Comparison, grid, matrix). They only say which
    #: images are rated; publication and preference evidence read ``rows`` alone.
    study_rows: tuple[Mapping[str, Any], ...] = ()
    #: What each of ``rows`` says about itself, shared by every model that is assessed over this log.
    facts: RatingFacts = made_field(default_factory=RatingFacts, compare=False, repr=False)


def rating_identity(row: Mapping[str, Any]) -> tuple[str, str, str] | None:
    meta = row.get("metadata") or {}
    ident = (meta.get("experiment_id"), meta.get("job_id"), meta.get("image_path"))
    if all(isinstance(item, str) and item for item in ident):
        return (str(ident[0]), str(ident[1]), str(ident[2]))
    return None


def valid_rating(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if number == number and 1.0 <= number <= 5.0 else None


def read_rating_log(path: Path | None, snapshot_lookup: SnapshotLookup | None = None) -> RatingLog:
    """Latest saved controlled-experiment rating per image. Other record kinds are not this projection's.

    Ratings that carry their frozen experiment by hash are resolved through ``snapshot_lookup`` (LEARN-SNAPSHOT-914);
    one that cannot be resolved or verified stays readable and is not evidence.
    """
    if path is None or not path.exists():
        return RatingLog(revision=digest(["no-rating-log"]))
    problems: list[str] = []
    latest: dict[tuple[str, str, str], Mapping[str, Any]] = {}
    study_latest: dict[tuple[str, str, str], Mapping[str, Any]] = {}
    study_kinds = study_catalog.rating_record_kinds() - {RATING_KIND}
    unidentified = damaged = 0
    try:
        if path.stat().st_size > MAX_LOG_BYTES:
            return RatingLog(
                problems=(
                    "Learning rating log is larger than the safe read limit; ratings were not read.",
                ),
                revision=digest(["oversized"]),
            )
        with evidence_file_lock(path):
            log = read_records(path)
        log.check_text()
        damaged = len(log.damaged)
        for row in log.rows:
            if not isinstance(row, dict) or not isinstance(row.get("metadata"), dict):
                damaged += 1
                continue
            kind = row["metadata"].get("record_kind")
            if kind != RATING_KIND and kind not in study_kinds:
                continue
            identity = rating_identity(row)
            if identity is None:
                unidentified += 1
                continue
            # append order is the durable rating-replacement rule
            (latest if kind == RATING_KIND else study_latest)[identity] = row
    except (OSError, UnicodeDecodeError) as exc:
        return RatingLog(
            problems=(f"Learning rating log could not be read ({type(exc).__name__}).",),
            revision=digest(["unreadable"]),
        )
    if damaged:
        problems.append(f"{damaged} damaged rating log line(s) were ignored and are not evidence.")
    if unidentified:
        problems.append(
            f"{unidentified} saved rating(s) lack a durable image identity and were not used."
        )
    rows, unavailable, altered = resolve_rows(latest.values(), snapshot_lookup)
    if altered:
        problems.append(
            f"{altered} saved rating(s) refer to a stored experiment snapshot that fails hash verification "
            "and are not evidence."
        )
    if unavailable:
        problems.append(
            f"{unavailable} saved rating(s) refer to an experiment snapshot the job repository does not hold "
            "and are not evidence."
        )
    revision_input: dict[str, Any] = {
        "ratings": sorted(
            [*ident, (row.get("metadata") or {}).get("user_rating")]
            for ident, row in latest.items()
        ),
        "damaged": damaged,
        "unidentified": unidentified,
    }
    if study_latest:  # absent when no such rating exists, so earlier revisions are unchanged
        revision_input["study_ratings"] = sorted(
            [*ident, (row.get("metadata") or {}).get("user_rating")]
            for ident, row in study_latest.items()
        )
    return RatingLog(
        tuple(rows),
        tuple(problems),
        digest(revision_input),
        tuple(study_latest.values()),
    )


@dataclass(frozen=True)
class VariantView:
    variant_id: str
    value: Any
    status: str
    image_refs: tuple[str, ...]
    controlled: bool | None  # None: no readback has been recorded
    reason: str
    seeds: tuple[int, ...] = ()


@dataclass(frozen=True)
class ExperimentView:
    experiment_id: str
    state: str
    study_type: str
    stage: str
    variable: str
    values: tuple[Any, ...]
    model_sha: str
    model_family: str
    proposal_id: str
    fixed_digest: str
    prompt_context: str  # opaque; "" when the frozen snapshot carries no prompt
    variants: tuple[VariantView, ...]
    #: (sha256, family) of every frozen model of a multi-model study (Model Comparison, Prompt x Model Matrix).
    model_pairs: tuple[tuple[str, str], ...] = ()
    #: The operator's closure block, when the saved session carries one.
    closure: Mapping[str, Any] | None = None

    @property
    def images(self) -> tuple[tuple[str, str], ...]:
        """(variant_id, image path) for every completed variant's saved image."""
        return tuple(
            (v.variant_id, ref)
            for v in self.variants
            if v.status == "completed"
            for ref in v.image_refs
        )


@dataclass(frozen=True)
class ExperimentLoad:
    views: tuple[ExperimentView, ...] = ()
    problems: tuple[str, ...] = ()
    revision: str = ""


def _prompt_context(snapshot: Mapping[str, Any]) -> str:
    prompt = snapshot.get("prompt_text")
    if not isinstance(prompt, str) or not prompt.strip():
        return ""
    return "ctx-" + digest([prompt, snapshot.get("negative_prompt_text") or ""])[:12]


def _variant(raw: Mapping[str, Any]) -> VariantView:
    raw_meta = raw.get("execution_metadata")
    meta: Mapping[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
    controlled = meta.get("controlled_evidence_valid")
    seeds = meta.get("actual_all_seeds")
    return VariantView(
        str(raw.get("variant_id") or ""),
        raw.get("param_value"),
        str(raw.get("status") or "pending"),
        tuple(str(ref) for ref in (raw.get("image_refs") or []) if isinstance(ref, str)),
        controlled if isinstance(controlled, bool) else None,
        str(meta.get("variable_validation_reason") or ""),
        tuple(s for s in seeds if isinstance(s, int) and not isinstance(s, bool))
        if isinstance(seeds, list)
        else (),
    )


def _state(frozen: bool, variants: Iterable[VariantView]) -> str:
    states = [v.status for v in variants]
    if not frozen:
        return STATE_DRAFT
    if states and all(s == "completed" for s in states):
        return STATE_COMPLETED
    if any(s == "failed" for s in states):
        return STATE_FAILED
    if any(s in ("running", "completed") for s in states):
        return STATE_RUNNING
    return STATE_PREPARED


def _model_pairs(snapshot: Mapping[str, Any]) -> tuple[tuple[str, str], ...]:
    """Frozen (sha256, family) of each arm or model of a multi-model study; empty for single-model studies."""
    items: list[Any] = []
    for key, field in (("model_comparison", "arms"), ("prompt_model_matrix", "models")):
        section = snapshot.get(key)
        if isinstance(section, Mapping) and isinstance(section.get(field), list):
            items.extend(section[field])
    pairs = []
    for item in items:
        if not isinstance(item, Mapping):
            continue
        evidence = item.get("checkpoint_evidence")
        context = item.get("model_policy_context")
        sha = evidence.get("sha256") if isinstance(evidence, Mapping) else ""
        family = context.get("family") if isinstance(context, Mapping) else ""
        if isinstance(sha, str) and sha and isinstance(family, str):
            pairs.append((sha, family))
    return tuple(dict.fromkeys(pairs))


def project_experiment(experiment_id: str, payload: Mapping[str, Any]) -> ExperimentView:
    current = payload.get("current_experiment")
    if not isinstance(current, dict):
        raise ValueError("no experiment definition")
    snapshot_json = current.get("execution_snapshot_json") or ""
    snapshot = thaw_snapshot(snapshot_json) if snapshot_json else {}
    raw_meta = current.get("metadata")
    meta: Mapping[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
    proposal = snapshot.get("evidence_proposal") or meta.get("evidence_proposal") or {}
    identity = snapshot.get("model_identity") or proposal.get("identity") or {}
    variants = tuple(_variant(v) for v in (payload.get("plan") or []) if isinstance(v, dict))
    planning = proposal.get("planning_context") if isinstance(proposal, dict) else {}
    closure = payload.get("closure")
    return ExperimentView(
        experiment_id=experiment_id,
        state=_state(bool(snapshot_json), variants),
        study_type=str(snapshot.get("study_type") or meta.get("study_type") or "ordinary"),
        stage=str(snapshot.get("stage") or current.get("stage") or ""),
        variable=variable_name(
            str(snapshot.get("variable_under_test") or current.get("variable_under_test") or "")
        ),
        values=tuple(snapshot.get("variant_values") or current.get("values") or ()),
        model_sha=str(identity.get("sha256") or ""),
        model_family=str(identity.get("family") or ""),
        proposal_id=str(proposal.get("proposal_id") or "") if isinstance(proposal, dict) else "",
        fixed_digest=str((planning or {}).get("fixed_execution_digest") or ""),
        prompt_context=_prompt_context(snapshot),
        variants=variants,
        model_pairs=_model_pairs(snapshot),
        closure=closure if isinstance(closure, dict) and closure.get("closed_at") else None,
    )


def load_experiments(store: LearningExperimentStore | None) -> ExperimentLoad:
    if store is None:
        return ExperimentLoad(revision=digest(["no-store"]))
    problems: list[str] = []
    views: list[ExperimentView] = []
    try:
        handles = sorted(store.list_handles(), key=lambda h: h.experiment_id)
    except (OSError, ValueError, TypeError) as exc:
        return ExperimentLoad(
            problems=(f"Saved experiments could not be listed ({type(exc).__name__}).",),
            revision=digest(["unlistable"]),
        )
    if len(handles) > MAX_EXPERIMENTS:
        problems.append(
            f"Only the {MAX_EXPERIMENTS} most recently updated of {len(handles)} saved experiments were examined."
        )
        handles = sorted(handles, key=lambda h: (h.updated_at, h.experiment_id), reverse=True)[
            :MAX_EXPERIMENTS
        ]
        handles.sort(key=lambda h: h.experiment_id)
    unreadable = 0
    for handle in handles:
        payload = store.load_session(handle.experiment_id)
        if payload is None:
            unreadable += 1
            continue
        try:
            views.append(project_experiment(handle.experiment_id, payload))
        except (ValueError, TypeError, KeyError, AttributeError):
            unreadable += 1
    if unreadable:
        problems.append(f"{unreadable} saved experiment(s) were unreadable and are not evidence.")
    revision = digest(
        [
            [
                v.experiment_id,
                v.state,
                v.model_sha,
                [
                    [x.variant_id, x.status, x.controlled, x.reason, list(x.image_refs)]
                    for x in v.variants
                ],
                # appended only for a closed experiment, so a library without closures keeps its revision
                *([v.closure["closed_at"]] if v.closure else []),
            ]
            for v in views
        ]
    )
    return ExperimentLoad(tuple(views), tuple(problems), revision)
