# Subsystem: Learning
# Role: Defines learning record schemas and persistence helpers.

"""Learning record models and persistence helpers."""

from __future__ import annotations

import json
import logging
import os
import shutil
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from src.utils.atomic_io import atomic_write_text
from src.utils.checkpoint_identity import checkpoint_key

_EVIDENCE_LOCKS: dict[str, threading.RLock] = {}
_EVIDENCE_LOCKS_GUARD = threading.Lock()
SITE_REVIEW_RECEIPT = "site_review_receipt"


def evidence_file_lock(path: str | os.PathLike[str]) -> threading.RLock:
    """The process-wide lock for one evidence file, shared by every writer/store of that path.

    Appends take it so two writers never interleave bytes, and read-modify-append callers (the video
    review store resolving a revision) hold it across the whole sequence.  It is re-entrant, so a caller
    holding it may still call ``append_record``.  Process-local by design: a second StableNew process is
    out of scope and not made worse.
    """

    key = os.path.normcase(os.path.abspath(path))
    with _EVIDENCE_LOCKS_GUARD:
        return _EVIDENCE_LOCKS.setdefault(key, threading.RLock())


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


#: Soft ``user_rating`` a Review Retain / Discard contributes as observational Learning evidence (owner decision,
#: 2026-11-17). The writer stores it and the recommendation engine applies it from this table, ignoring a stored number.
#: Re-work and the clearing row are not scored.
DISPOSITION_SOFT_SCORES: dict[str, float] = {"retain": 4.0, "discard": 2.0}
#: REVIEW-LANES: the disposition-row member naming a stage pair (``{group, role, ...}``).
REVIEW_PAIR_KEY = "review_pair"
#: DATA-HOLES: an appended row that names the job of already-decided bytes (``src/review/clip_job.py``). It is not a
#: decision or a rating; only the keep-rates join reads it.
JOB_LINK_KIND = "review_job_link"
#: DATA-HOLES: what a finished re-work gave, bound to its source picture's bytes (``src/review/rework_results.py``).
#: Not a decision or a rating.
REWORK_RESULT_KIND = "review_rework_result"
#: LEARN-LOOP LOOP-2: the owner's act on a digest proposal (``src/learning/proposal_decisions.py``). Not a rating and not
#: evidence about any picture; the recommendation engine and analytics skip it.
PROPOSAL_DECISION_KIND = "learning_proposal_decision"
#: LEARN-LOOP LOOP-4: what an unblinded, fully rated sitting showed (``src/learning/sitting_outcomes.py``). One row per
#: sitting. Not a rating and not evidence about any picture; the recommendation engine and analytics skip it, and only
#: the digest's findings read it. A video sitting's result sits under its own key (invariant 8a).
SITTING_OUTCOME_KIND = "blind_sitting_outcome"
#: LEARN-PAIR P1b: which picture a finished clip was made from (``src/learning/clip_pair_links.py``): ids and digests
#: under ``metadata.clip_pair``, no prompt text and none of the image rating keys. Not a rating and not a decision; the
#: recommendation engine and analytics skip it (invariant 8a).
CLIP_PAIR_LINK_KIND = "clip_pair_link"
#: SMART-REVIEW-200: what the worker's vision model said about one picture (``src/review/ai_looks.py``): digests and
#: closed values under ``metadata.ai_look``. An unverified AI answer, never a rating, a decision or Learning evidence;
#: every reader of ratings skips it.
AI_LOOK_KIND = "ai_look"


def is_set_aside(metadata: Any) -> bool:
    """REVIEW-LANES: a Discard of an earlier (or later) stage version set aside when another version of the same
    picture was kept (``review_pair.role`` ``superseded``). It is a stage pick, never a dislike: the Learning readers
    skip it (design section 7)."""

    if not isinstance(metadata, Mapping) or metadata.get("review_disposition") != "discard":
        return False
    pair = metadata.get(REVIEW_PAIR_KEY)
    return isinstance(pair, Mapping) and pair.get("role") == "superseded"


# Rating kinds where a later row for the same sample replaces the earlier one (an operator revising a
# rating). Curation events are separate observations and are never collapsed.
REVISABLE_RATING_KINDS = frozenset({"learning_experiment_rating", "review_tab_feedback"})


def rating_revision_key(record: Any) -> tuple[str, str, str] | None:
    """The sample a rating row describes, or None when the row is not a revisable rating.

    The third element is the image path, except that a ``review_tab_feedback`` row with a recorded
    ``artifact_sha256`` is keyed by ``sha256:<digest>`` (legacy rows without one stay keyed by path).
    """
    metadata = record.get("metadata") if isinstance(record, dict) else None
    if not isinstance(metadata, dict):
        return None
    kind = str(metadata.get("record_kind") or "").strip()
    image_path = str(metadata.get("image_path") or "").strip()
    if kind == "review_tab_feedback":
        # A Review rating is bound to the image bytes when its digest was recorded; the path is only a locator.
        digest = str(metadata.get("artifact_sha256") or "").strip().lower()
        if len(digest) == 64:
            image_path = f"sha256:{digest}"
    if kind not in REVISABLE_RATING_KINDS or not image_path:
        return None
    context = metadata.get("learning_context")
    experiment_id = str(
        metadata.get("experiment_id")
        or (context.get("experiment_id") if isinstance(context, dict) else "")
        or ""
    )
    return kind, experiment_id, image_path


def current_rating_revisions(records: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep only the latest rating per sample, in append order; history on disk is unchanged.

    The latest row wins even when it is incomplete or invalid, so a sample whose current rating cannot
    be used drops out rather than falling back to the rating the operator replaced.
    """
    rows = list(records)
    last: dict[tuple[str, str, str], int] = {}
    for index, record in enumerate(rows):
        key = rating_revision_key(record)
        if key is not None:
            last[key] = index
    return [
        record
        for index, record in enumerate(rows)
        if (key := rating_revision_key(record)) is None or last[key] == index
    ]


@dataclass
class LearningRecord:
    """Durable record describing an executed pipeline run."""

    run_id: str
    timestamp: str
    base_config: dict[str, Any]
    variant_configs: list[dict[str, Any]]
    randomizer_mode: str
    randomizer_plan_size: int
    primary_model: str
    primary_sampler: str
    primary_scheduler: str
    primary_steps: int
    primary_cfg_scale: float
    metadata: dict[str, Any] = field(default_factory=dict)
    stage_plan: list[str] = field(default_factory=list)
    stage_events: list[dict[str, Any]] = field(default_factory=list)
    outputs: list[dict[str, Any]] = field(default_factory=list)
    sidecar_priors: dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True)

    @property
    def checkpoint_key(self) -> str:
        """N12 canonical checkpoint key of ``primary_model``; derived on read, never serialised."""

        return checkpoint_key(self.primary_model)

    @staticmethod
    def extract_rating_detail(metadata: dict[str, Any]) -> dict[str, Any]:
        """Normalize rating-detail fields from both record shapes.

        Handles two on-disk shapes:
        - ``learning_experiment_rating``: subscores stored under ``rating_details``,
          context flags under ``rating_context``.
        - ``review_tab_feedback``: subscores stored directly under ``subscores``,
          context flags under ``review_context``.
        - Legacy flat-rating records: returns empty dicts.

        Returns a dict with:
          - ``subscores``: normalised {anatomy, composition, prompt_adherence} floats 1-5
          - ``context_flags``: normalised context dict (may be empty)
          - ``schema_version``: int from ``rating_schema_version``, 0 for old records
        """
        if not metadata:
            return {"subscores": {}, "context_flags": {}, "schema_version": 0}

        schema_version = int(metadata.get("rating_schema_version") or 0)

        # Subscores: review_tab stores under 'subscores'; experiments under 'rating_details'
        subscores_raw = metadata.get("subscores") or metadata.get("rating_details") or {}
        subscores: dict[str, float] = {}
        if isinstance(subscores_raw, dict):
            for key in ("anatomy", "composition", "prompt_adherence"):
                val = subscores_raw.get(key)
                if val is not None:
                    try:
                        f = float(val)
                        if 1.0 <= f <= 5.0:
                            subscores[key] = f
                    except (TypeError, ValueError):
                        pass

        # Context flags: experiments use 'rating_context'; review_tab uses 'review_context'
        context_raw = metadata.get("rating_context") or metadata.get("review_context") or {}
        context_flags = dict(context_raw) if isinstance(context_raw, dict) else {}

        return {
            "subscores": subscores,
            "context_flags": context_flags,
            "schema_version": schema_version,
        }

    @staticmethod
    def from_json(text: str) -> LearningRecord:
        payload = json.loads(text)
        return LearningRecord(
            run_id=payload["run_id"],
            timestamp=payload["timestamp"],
            base_config=payload.get("base_config", {}),
            variant_configs=payload.get("variant_configs", []),
            randomizer_mode=payload.get("randomizer_mode", ""),
            randomizer_plan_size=payload.get("randomizer_plan_size", 0),
            primary_model=payload.get("primary_model", ""),
            primary_sampler=payload.get("primary_sampler", ""),
            primary_scheduler=payload.get("primary_scheduler", ""),
            primary_steps=int(payload.get("primary_steps", 0)),
            primary_cfg_scale=float(payload.get("primary_cfg_scale", 0.0)),
            metadata=payload.get("metadata", {}),
            stage_plan=payload.get("stage_plan", []),
            stage_events=payload.get("stage_events", []),
            outputs=payload.get("outputs", []),
            sidecar_priors=payload.get("sidecar_priors", {}),
        )

    @staticmethod
    def from_pipeline_context(
        *,
        base_config: dict[str, Any],
        variant_configs: Iterable[dict[str, Any]] | None,
        randomizer_mode: str = "",
        randomizer_plan_size: int = 0,
        extract_primary: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> LearningRecord:
        run_id = str(uuid.uuid4())
        timestamp = _now_iso()
        variants = list(variant_configs or [])
        base_cfg = base_config or {}
        primary_cfg = variants[0] if variants else base_cfg

        knob_info = extract_primary(primary_cfg) if extract_primary else {}
        return LearningRecord(
            run_id=run_id,
            timestamp=timestamp,
            base_config=base_cfg,
            variant_configs=variants,
            randomizer_mode=randomizer_mode or "",
            randomizer_plan_size=randomizer_plan_size,
            primary_model=str(knob_info.get("model", "")),
            primary_sampler=str(knob_info.get("sampler", "")),
            primary_scheduler=str(knob_info.get("scheduler", "")),
            primary_steps=_safe_int(knob_info.get("steps"), 0),
            primary_cfg_scale=_safe_float(knob_info.get("cfg_scale"), 0.0),
            metadata=dict(metadata or {}),
            stage_plan=[],
            stage_events=[],
            outputs=[],
        )


def _latest_review_feedback_index(lines: list[str], run_id: str, image_path: str) -> int:
    """Index of the latest review-tab record matching the optional run and image filters, or ``-1``.

    Unparseable lines never match; the caller keeps them.
    """

    for index in range(len(lines) - 1, -1, -1):
        try:
            payload = json.loads(lines[index])
        except (ValueError, RecursionError):
            # RecursionError: ``json.loads`` raises it, not ``ValueError``, on absurdly nested input.
            continue
        if not isinstance(payload, dict):
            continue
        metadata = payload.get("metadata")
        if not isinstance(metadata, dict) or metadata.get("source") != "review_tab":
            continue
        if run_id and str(payload.get("run_id") or "") != run_id:
            continue
        if image_path and str(metadata.get("image_path") or "") != image_path:
            continue
        return index
    return -1


class LearningRecordWriter:
    """Writes learning records atomically to append-only JSONL."""

    def __init__(self, records_path: str | os.PathLike[str]) -> None:
        path_obj = Path(records_path)
        if path_obj.is_dir() or not path_obj.suffix:
            path_obj.mkdir(parents=True, exist_ok=True)
            path_obj = path_obj / "learning_records.jsonl"
        else:
            path_obj.parent.mkdir(parents=True, exist_ok=True)
        self.records_path = path_obj

    def append_record(self, record: LearningRecord) -> bool:
        """Append a record as a single JSON line with fsync for durability.

        Returns ``False`` (after logging a warning with the traceback) when the record could not be written, so a caller
        that reports a user-visible save can tell the difference instead of claiming a rating that was never stored.
        """
        # Each append stages through its own file, so concurrent writers can never share or truncate one.
        temp_path = self.records_path.with_name(f"{self.records_path.name}.{uuid.uuid4().hex}.tmp")
        try:
            line = record.to_json() + "\n"
            with open(temp_path, "w", encoding="utf-8") as temp_file:
                temp_file.write(line)
                temp_file.flush()
                os.fsync(temp_file.fileno())
            with evidence_file_lock(self.records_path):
                with open(self.records_path, "a", encoding="utf-8") as dest:
                    with open(temp_path, encoding="utf-8") as src:
                        data = src.read()
                    dest.write(data)
                    dest.flush()
                    os.fsync(dest.fileno())
            return True
        except Exception:
            logger.warning(
                "Failed to write learning record to %s", self.records_path, exc_info=True
            )
            return False
        finally:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                logger.debug("Could not remove staging file %s", temp_path)

    def write(self, record: LearningRecord) -> None:
        """Backward compatible alias for append_record."""

        self.append_record(record)

    def append_record_atomic(
        self, record: LearningRecord, *, before_replace: Callable[[], None]
    ) -> None:
        """Publish the receipt and judgment together, allowing a retry after process interruption."""
        line = (record.to_json() + "\n").encode("utf-8")
        path = self.records_path
        with evidence_file_lock(path):
            descriptor, temporary = tempfile.mkstemp(
                prefix=f"{path.name}.", suffix=".tmp", dir=path.parent
            )
            try:
                with os.fdopen(descriptor, "wb") as dest:
                    try:
                        source = path.open("rb")
                    except FileNotFoundError:
                        source = None
                    if source is not None:
                        with source:
                            shutil.copyfileobj(source, dest)
                            if source.tell():
                                source.seek(-1, os.SEEK_END)
                                if source.read(1) != b"\n":
                                    dest.write(b"\n")
                    dest.write(line)
                    dest.flush()
                    os.fsync(dest.fileno())
                before_replace()
                os.replace(temporary, path)
            finally:
                Path(temporary).unlink(missing_ok=True)

    def remove_latest_review_feedback(
        self, *, run_id: str | None = None, image_path: str | None = None
    ) -> bool:
        """Remove the latest review-tab record matching the optional ``run_id`` and ``image_path`` filters.

        A phone rating retains only its operation receipt so a late retry cannot restore the undone rating.
        The store holds its evidence lock across the
        read-select-replace sequence, so a concurrent ``append_record`` can neither interleave nor be lost, and it
        replaces the file atomically, so readers see the old or the new content and a failed write leaves the
        original untouched. Returns ``False`` when there is no match, the file is missing or empty, or the file
        could not be read or replaced.
        """

        target_run = str(run_id or "").strip()
        target_image = str(image_path or "").strip()
        try:
            with evidence_file_lock(self.records_path):
                if not self.records_path.exists():
                    return False
                lines = [
                    line
                    for line in self.records_path.read_text(encoding="utf-8").splitlines()
                    if line.strip()
                ]
                index = _latest_review_feedback_index(lines, target_run, target_image)
                if index < 0:
                    return False
                selected = json.loads(lines[index])
                receipt = selected["metadata"].get(SITE_REVIEW_RECEIPT)
                if isinstance(receipt, dict):
                    lines[index] = json.dumps(
                        {
                            "run_id": selected["run_id"],
                            "timestamp": selected["timestamp"],
                            "metadata": {
                                "source": SITE_REVIEW_RECEIPT,
                                SITE_REVIEW_RECEIPT: receipt,
                            },
                        }
                    )
                else:
                    del lines[index]
                text = "\n".join(lines)
                if text:
                    text += "\n"
                atomic_write_text(self.records_path, text)
                return True
        except (OSError, ValueError):
            # OSError: the file could not be read or atomically replaced; ValueError: undecodable bytes.
            logger.warning(
                "Failed to remove review feedback from %s", self.records_path, exc_info=True
            )
            return False

    def get_ratings_for_experiment(self, experiment_id: str) -> dict[str, int]:
        """Get all ratings for an experiment as {image_path: rating} dict."""
        ratings: dict[str, int] = {}

        if not self.records_path.exists():
            return ratings

        try:
            with open(self.records_path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        record = json.loads(line)
                        metadata = record.get("metadata", {})

                        # Check if this record is for our experiment
                        record_experiment_id = str(
                            metadata.get("experiment_id")
                            or (metadata.get("learning_context") or {}).get("experiment_id")
                            or metadata.get("experiment_name")
                            or ""
                        )
                        if record_experiment_id != experiment_id:
                            continue

                        # Extract rating and image path
                        rating = metadata.get("user_rating")
                        image_path = metadata.get("image_path")

                        if rating is not None and image_path:
                            ratings[image_path] = int(rating)

                    except (json.JSONDecodeError, ValueError):
                        continue
        except Exception:
            pass

        return ratings

    def get_rating_details_for_experiment(self, experiment_id: str) -> dict[str, dict[str, Any]]:
        """Return the latest persisted controlled-rating detail by artifact path."""
        details: dict[str, dict[str, Any]] = {}
        if not self.records_path.exists():
            return details
        try:
            with open(self.records_path, encoding="utf-8") as records_file:
                for line in records_file:
                    try:
                        record = json.loads(line)
                        metadata = dict(record.get("metadata") or {})
                        record_experiment_id = str(
                            metadata.get("experiment_id")
                            or (metadata.get("learning_context") or {}).get("experiment_id")
                            or ""
                        )
                        image_path = str(metadata.get("image_path") or "")
                        if record_experiment_id != experiment_id or not image_path:
                            continue
                        normalized = LearningRecord.extract_rating_detail(metadata)
                        details[image_path] = {
                            "overall_rating": int(metadata.get("user_rating_raw") or 0),
                            "notes": str(metadata.get("user_notes") or ""),
                            "context_flags": dict(normalized.get("context_flags") or {}),
                            "subscores": dict(normalized.get("subscores") or {}),
                        }
                        if metadata.get("record_kind") == "learning_fix_strength_rating":
                            # ADS-2: the two raw answers; ``overall_rating`` stays 0 (no 1-5 score exists).
                            facts = metadata.get("fix_strength")
                            answers = facts.get("answers") if isinstance(facts, dict) else None
                            details[image_path]["fix_strength"] = (
                                dict(answers) if isinstance(answers, dict) else {}
                            )
                    except (json.JSONDecodeError, TypeError, ValueError):
                        continue
        except Exception:
            return details
        return details

    def get_average_rating_for_variant(
        self,
        experiment_id: str,
        variant_value: Any,
    ) -> float | None:
        """Get average rating for a specific variant."""
        ratings = []

        if not self.records_path.exists():
            return None

        try:
            with open(self.records_path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        record = json.loads(line)
                        metadata = record.get("metadata", {})

                        record_experiment_id = str(
                            metadata.get("experiment_id")
                            or (metadata.get("learning_context") or {}).get("experiment_id")
                            or metadata.get("experiment_name")
                            or ""
                        )
                        if (
                            record_experiment_id == experiment_id
                            and metadata.get("variant_value") == variant_value
                        ):
                            rating = metadata.get("user_rating")
                            if rating is not None:
                                ratings.append(int(rating))

                    except (json.JSONDecodeError, ValueError):
                        continue
        except Exception:
            pass

        if ratings:
            return sum(ratings) / len(ratings)
        return None

    def is_image_rated(self, experiment_id: str, image_path: str) -> bool:
        """Check if an image has already been rated."""
        ratings = self.get_ratings_for_experiment(experiment_id)
        return image_path in ratings


logger = logging.getLogger(__name__)
