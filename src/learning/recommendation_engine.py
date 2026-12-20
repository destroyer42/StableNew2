# Subsystem: Learning
# Role: Explores parameter space to recommend improved configurations.

"""Automated Parameter Recommendation Engine (APRE).

Analyzes historical LearningRecordWriter data to provide parameter recommendations
for optimal Stable Diffusion settings based on user ratings.
"""

from __future__ import annotations

import json
import logging
import os
import statistics
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypedDict

from src.learning.evidence_revision import evidence_revision
from src.learning.learning_record import (
    DISPOSITION_SOFT_SCORES,
    current_rating_revisions,
    is_set_aside,
)
from src.learning.value_identity import VariantValueError, canonical_value_key, plain_value
from src.utils.checkpoint_identity import checkpoint_key
from src.utils.experiment_snapshot_ref import (
    ExperimentSnapshotError,
    SnapshotLookup,
    resolve_experiment_snapshot,
    resolve_rows,
)

logger = logging.getLogger(__name__)

# PR-REVIEW-LEARN-622: a Review Retain / Discard is observational evidence (never controlled), scored softly by
# by ``DISPOSITION_SOFT_SCORES``, which the engine applies itself; Re-work and the clearing row are not scored.
REVIEW_DISPOSITION_KIND = "review_disposition"
REVIEW_DISPOSITION_SCORED = frozenset(DISPOSITION_SOFT_SCORES)
_VIDEO_SUFFIXES = frozenset({".mp4", ".webm", ".mov", ".mkv", ".gif"})

# PR-046: keywords used to infer people-presence from a prompt text
_PEOPLE_KEYWORDS: frozenset[str] = frozenset(
    {
        "woman",
        "man",
        "girl",
        "boy",
        "person",
        "people",
        "portrait",
        "face",
        "couple",
        "model",
        "male",
        "female",
        "lady",
        "gentleman",
        "child",
        "teen",
        "adult",
    }
)


@dataclass
class ParameterRecommendation:
    """A single parameter recommendation with confidence."""

    parameter_name: str
    recommended_value: Any
    confidence_score: float  # 0.0 to 1.0
    sample_count: int
    mean_rating: float
    rating_stddev: float
    confidence_rationale: str = ""
    context_key: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary for UI display."""
        return {
            "parameter": self.parameter_name,
            "value": self.recommended_value,
            "confidence": self.confidence_score,
            "samples": self.sample_count,
            "mean_rating": self.mean_rating,
            "stddev": self.rating_stddev,
            "rationale": self.confidence_rationale,
            "context": self.context_key,
        }


# Evidence tier constants (PR-044)
EVIDENCE_TIER_EXPERIMENT_STRONG = "experiment_strong"
EVIDENCE_TIER_SPARSE_PLUS_REVIEW = "experiment_sparse_plus_review"
EVIDENCE_TIER_REVIEW_ONLY = "review_only"
EVIDENCE_TIER_NO_EVIDENCE = "no_evidence"
MIN_CONTROLLED_VARIANTS = 2
MIN_CONTROLLED_RATINGS = 3


def recommendation_confidence(count: int, stddev: float, context_confidence: float) -> float:
    """Existing recommendation score, shared with isolated controlled-evidence projections."""
    sample_confidence = min(1.0, count / 6.0)
    consistency_confidence = 1.0 - min(1.0, stddev / 2.5)
    return max(
        0.0,
        min(
            1.0,
            (sample_confidence * 0.45)
            + (consistency_confidence * 0.25)
            + (context_confidence * 0.30),
        ),
    )


class _Provenance(TypedDict):
    controlled_rating_count: int
    controlled_experiment_count: int
    qualifying_experiment_count: int
    evidence_source: str
    evidence_revision: tuple[int, int, int] | None


@dataclass
class RecommendationSet:
    """Complete set of recommendations for a prompt/stage combination."""

    prompt_text: str
    stage: str
    timestamp: float
    recommendations: list[ParameterRecommendation] = field(default_factory=list)
    # PR-044: evidence provenance
    evidence_tier: str = EVIDENCE_TIER_NO_EVIDENCE
    automation_eligible: bool = False
    model_policy_context: dict[str, Any] = field(default_factory=dict)
    controlled_rating_count: int = 0
    controlled_experiment_count: int = 0
    qualifying_experiment_count: int = 0
    evidence_source: str = ""
    evidence_revision: tuple[int, int, int] | None = None

    def get_best_for_parameter(self, param_name: str) -> ParameterRecommendation | None:
        """Get the best recommendation for a specific parameter."""
        matches = [r for r in self.recommendations if r.parameter_name == param_name]
        return max(matches, key=lambda r: r.confidence_score) if matches else None

    def to_ui_format(self) -> list[dict[str, Any]]:
        """Convert to format suitable for UI display."""
        return [rec.to_dict() for rec in self.recommendations]


def _resolved_snapshot(metadata: dict[str, Any]) -> dict[str, Any] | None:
    """The record's frozen experiment through the one resolver; an unresolvable one is no snapshot (not evidence)."""
    try:
        return resolve_experiment_snapshot(metadata)
    except ExperimentSnapshotError:
        return None


class RecommendationEngine:
    """Analyzes learning records to provide parameter recommendations.

    Uses statistical analysis of user ratings to identify optimal parameter settings
    for different prompts and pipeline stages.
    """

    def __init__(
        self,
        records_path: str | os.PathLike[str],
        *,
        policy_resolver=None,
        snapshot_lookup: SnapshotLookup | None = None,
    ) -> None:
        """Initialize with path to learning records JSONL file.

        ``snapshot_lookup`` resolves ratings that carry their frozen experiment by hash (LEARN-SNAPSHOT-914); without it
        such ratings are not evidence.
        """
        self.records_path = Path(records_path)
        self._policy_resolver = policy_resolver
        self._snapshot_lookup = snapshot_lookup
        self._cache: dict[str, Any] | None = None
        self._cache_timestamp: float = 0.0
        self._cache_mtime: float = 0.0
        self._cache_revision: tuple[int, int, int] | None = None

    def _should_reload_cache(self) -> bool:
        """Check if cache needs to be reloaded based on file modification time."""
        if not self.records_path.exists():
            return True
        return evidence_revision(self.records_path) != self._cache_revision

    @staticmethod
    def _prompt_tokens(text: str) -> set[str]:
        parts = [p.strip().lower() for p in str(text or "").replace("\n", " ").split(",")]
        return {p for p in parts if p}

    @staticmethod
    def _prompt_similarity_bucket(query_prompt: str, record_prompt: str) -> str:
        query_tokens = RecommendationEngine._prompt_tokens(query_prompt)
        record_tokens = RecommendationEngine._prompt_tokens(record_prompt)
        if not query_tokens or not record_tokens:
            return "unknown"
        overlap = len(query_tokens.intersection(record_tokens)) / max(1, len(query_tokens))
        if overlap >= 0.6:
            return "high"
        if overlap >= 0.3:
            return "medium"
        return "low"

    @staticmethod
    def _resolution_bucket(width: Any, height: Any) -> str:
        try:
            w = int(width or 0)
            h = int(height or 0)
        except Exception:
            return "unknown"
        pixels = w * h
        if pixels <= 0:
            return "unknown"
        if pixels <= 512 * 512:
            return "small"
        if pixels <= 1024 * 1024:
            return "medium"
        return "large"

    @staticmethod
    def _normalize_refinement_context(value: Any) -> dict[str, Any]:
        payload = dict(value or {}) if isinstance(value, dict) else {}
        raw_policy_ids = payload.get("policy_ids") or []
        policy_ids = (
            [str(item or "").strip() for item in raw_policy_ids if str(item or "").strip()]
            if isinstance(raw_policy_ids, list)
            else []
        )
        return {
            "mode": str(payload.get("mode") or ""),
            "policy_id": str(payload.get("policy_id") or ""),
            "policy_ids": policy_ids,
            "detector_id": str(payload.get("detector_id") or ""),
            "detector_algorithm_version": str(payload.get("detector_algorithm_version") or ""),
            "detection_status": str(payload.get("detection_status") or ""),
            "scale_band": str(payload.get("scale_band") or ""),
            "pose_band": str(payload.get("pose_band") or ""),
            "prompt_intent_band": str(payload.get("prompt_intent_band") or ""),
            "has_prompt_patch": bool(payload.get("has_prompt_patch")),
            "has_applied_overrides": bool(payload.get("has_applied_overrides")),
        }

    @staticmethod
    def _normalize_secondary_motion_context(value: Any) -> dict[str, Any]:
        payload = dict(value or {}) if isinstance(value, dict) else {}
        return {
            "enabled": bool(payload.get("enabled")),
            "status": str(payload.get("status") or ""),
            "backend_id": str(payload.get("backend_id") or ""),
            "policy_id": str(payload.get("policy_id") or ""),
            "application_path": str(payload.get("application_path") or ""),
            "backend_mode": str(payload.get("backend_mode") or ""),
            "intent_mode": str(payload.get("intent_mode") or ""),
            "intent_label": str(payload.get("intent_label") or ""),
            "skip_reason": str(payload.get("skip_reason") or ""),
            "applied_motion_strength": float(payload.get("applied_motion_strength") or 0.0),
            "frame_count_delta": int(payload.get("frame_count_delta") or 0),
            "quality_risk_score": float(payload.get("quality_risk_score") or 0.0),
        }

    def _build_query_context(
        self,
        prompt_text: str,
        stage: str,
        refinement_context: dict[str, Any] | None = None,
        secondary_motion_context: dict[str, Any] | None = None,
        *,
        model: str = "",
        width: int | None = None,
        height: int | None = None,
    ) -> dict[str, str]:
        # PR-046: detect people presence for context-aware subscore weighting
        lower_tokens = {
            t.strip().lower() for t in str(prompt_text or "").replace(",", " ").split() if t.strip()
        }
        has_people = bool(lower_tokens & _PEOPLE_KEYWORDS)
        refinement = self._normalize_refinement_context(refinement_context)
        secondary_motion = self._normalize_secondary_motion_context(secondary_motion_context)
        return {
            "stage": str(stage or "txt2img"),
            "style_bucket": "default",
            "prompt_similarity_bucket": "high",
            "resolution_bucket": self._resolution_bucket(width, height),
            "model": str(model or ""),
            "has_people": str(has_people),
            "refinement_mode": str(refinement.get("mode") or ""),
            "refinement_policy_id": str(refinement.get("policy_id") or ""),
            "refinement_scale_band": str(refinement.get("scale_band") or ""),
            "refinement_pose_band": str(refinement.get("pose_band") or ""),
            "refinement_detector_id": str(refinement.get("detector_id") or ""),
            "refinement_detector_algorithm_version": str(
                refinement.get("detector_algorithm_version") or ""
            ),
            "refinement_detection_status": str(refinement.get("detection_status") or ""),
            "refinement_prompt_intent_band": str(refinement.get("prompt_intent_band") or ""),
            "refinement_has_prompt_patch": str(bool(refinement.get("has_prompt_patch"))),
            "refinement_has_applied_overrides": str(bool(refinement.get("has_applied_overrides"))),
            "secondary_motion_backend_id": str(secondary_motion.get("backend_id") or ""),
            "secondary_motion_policy_id": str(secondary_motion.get("policy_id") or ""),
            "secondary_motion_application_path": str(
                secondary_motion.get("application_path") or ""
            ),
            "secondary_motion_backend_mode": str(secondary_motion.get("backend_mode") or ""),
            "secondary_motion_intent_mode": str(secondary_motion.get("intent_mode") or ""),
            "secondary_motion_status": str(secondary_motion.get("status") or ""),
        }

    def _exclude_diagnostic_only_motion_record(
        self,
        record: dict[str, Any],
        query_context: dict[str, str],
    ) -> bool:
        query_has_motion_context = any(
            str(query_context.get(key, "") or "").strip()
            for key in (
                "secondary_motion_backend_id",
                "secondary_motion_policy_id",
                "secondary_motion_application_path",
                "secondary_motion_status",
            )
        )
        if not query_has_motion_context:
            return False
        secondary_motion = self._normalize_secondary_motion_context(record.get("secondary_motion"))
        if str(secondary_motion.get("status") or "") != "applied":
            return True

        query_motion_backend = str(query_context.get("secondary_motion_backend_id", "") or "")
        if query_motion_backend and str(secondary_motion.get("backend_id") or ""):
            if query_motion_backend != str(secondary_motion.get("backend_id") or ""):
                return True

        query_motion_policy = str(query_context.get("secondary_motion_policy_id", "") or "")
        if query_motion_policy and str(secondary_motion.get("policy_id") or ""):
            if query_motion_policy != str(secondary_motion.get("policy_id") or ""):
                return True

        query_motion_path = str(query_context.get("secondary_motion_application_path", "") or "")
        if query_motion_path and str(secondary_motion.get("application_path") or ""):
            if query_motion_path != str(secondary_motion.get("application_path") or ""):
                return True

        return False

    def _load_records(self) -> list[dict[str, Any]]:
        """Load and parse all learning records from JSONL file."""
        if not self.records_path.exists():
            return []

        records = []
        try:
            with open(self.records_path, encoding="utf-8") as f:
                for line_num, line in enumerate(f, 1):
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        record = json.loads(line)
                        records.append(record)
                    except json.JSONDecodeError as e:
                        logger.warning(f"Skipping malformed JSON at line {line_num}: {e}")
                        continue
        except Exception as e:
            logger.error(f"Failed to load records from {self.records_path}: {e}")
            return []

        records, unavailable, altered = resolve_rows(records, self._snapshot_lookup)
        if altered:
            logger.error(
                "%d rating(s) refer to a stored experiment snapshot that fails hash verification; not evidence",
                altered,
            )
        if unavailable:
            logger.warning(
                "%d rating(s) refer to an experiment snapshot that is not stored; not evidence",
                unavailable,
            )
        return records

    @staticmethod
    def _image_digest(metadata: dict[str, Any]) -> str:
        text = str(metadata.get("artifact_sha256") or "").strip().lower().removeprefix("sha256:")
        return text if len(text) == 64 and all(char in "0123456789abcdef" for char in text) else ""

    @staticmethod
    def _image_path_key(metadata: dict[str, Any]) -> str:
        text = str(metadata.get("image_path") or "").strip()
        return os.path.normcase(str(Path(text))) if text else ""

    @classmethod
    def _current_dispositions(cls, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Keep only the Review decisions that may count, once per image (by its bytes), after the rating rule.

        An image counts once: by its current Review rating when it has one (matched by digest, or by path for an old
        rating that has no digest), otherwise by its latest decision. A later decision replaces an earlier one even
        when the later one is Re-work or a clearing row, which then contribute nothing. Nothing on disk is rewritten.
        """

        rated_digests: set[str] = set()
        rated_paths: set[str] = set()
        last: dict[str, int] = {}
        for index, row in enumerate(rows):
            metadata = row.get("metadata") if isinstance(row, dict) else None
            if not isinstance(metadata, dict):
                continue
            kind = str(metadata.get("record_kind") or "").strip()
            if kind == "review_tab_feedback":
                digest = cls._image_digest(metadata)
                if digest:
                    rated_digests.add(digest)
                elif cls._image_path_key(metadata):
                    rated_paths.add(cls._image_path_key(metadata))
            elif kind == REVIEW_DISPOSITION_KIND:
                digest = cls._image_digest(metadata)
                if digest:
                    last[digest] = index
        kept: list[dict[str, Any]] = []
        for index, row in enumerate(rows):
            metadata = row.get("metadata") if isinstance(row, dict) else None
            if (
                isinstance(metadata, dict)
                and str(metadata.get("record_kind") or "").strip() == REVIEW_DISPOSITION_KIND
            ):
                digest = cls._image_digest(metadata)
                if (
                    not digest
                    or last.get(digest) != index
                    or digest in rated_digests
                    or cls._image_path_key(metadata) in rated_paths
                ):
                    continue
            kept.append(row)
        return kept

    @staticmethod
    def _disposition_is_evidence(record: dict[str, Any]) -> bool:
        """A Retain or Discard whose settings were readable; Re-work, a clearing row and a bare record are not, and
        neither is a stage version set aside for another version of the same picture (REVIEW-LANES)."""

        metadata = record.get("metadata") or {}
        if str(metadata.get("review_disposition") or "") not in REVIEW_DISPOSITION_SCORED:
            return False
        if is_set_aside(metadata):
            return False
        return bool(
            str(record.get("primary_sampler") or "").strip()
            or str(record.get("primary_scheduler") or "").strip()
            or (record.get("primary_steps") or 0) > 0
            or (record.get("primary_cfg_scale") or 0) > 0
        )

    def _score_records(self, records: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Filter and score records that have user ratings.

        A revised rating replaces the earlier one for the same sample before any filtering, so a
        replaced rating never adds volume and an unusable latest revision removes the sample.
        """
        scored_records = []

        for record in self._current_dispositions(current_rating_revisions(records)):
            metadata = record.get("metadata", {})
            excluded_studies = (
                "model_comparison",
                "two_axis_grid",
                "prompt_slot",
                "lora_composition",
                "embedding_experiment",
                "prompt_model_matrix",
                "compatibility_probe",
                "fix_strength",
            )
            snapshot = _resolved_snapshot(metadata)
            if (
                metadata.get("study_type") in excluded_studies
                or (snapshot or {}).get("study_type") in excluded_studies
            ):
                continue
            record_kind = str(metadata.get("record_kind") or "").strip()
            if record_kind and record_kind not in {
                "learning_experiment_rating",
                "review_tab_feedback",
                REVIEW_DISPOSITION_KIND,
                "staged_curation_event",
            }:
                continue
            if record_kind == REVIEW_DISPOSITION_KIND and not self._disposition_is_evidence(record):
                continue
            if (
                record_kind == "review_tab_feedback"
                and Path(str(metadata.get("image_path") or "")).suffix.lower() in _VIDEO_SUFFIXES
            ):
                continue  # a picture rating of video bytes (an old Rate-these-N sitting) is not image evidence

            frozen = metadata.get("frozen_experiment")
            learning_context = metadata.get("learning_context")
            experiment_id = str(
                metadata.get("experiment_id") or (learning_context or {}).get("experiment_id") or ""
            )
            # Old rows remain readable, but cannot claim controlled causal
            # evidence without an immutable baseline and executed config.
            controlled_complete = bool(
                record_kind == "learning_experiment_rating"
                and experiment_id
                and isinstance(frozen, dict)
                and isinstance(snapshot, dict)
                and isinstance(frozen.get("executed_config"), dict)
                and frozen.get("controlled_evidence_valid", True) is True
                and str(metadata.get("variable_under_test") or "").strip()
                and metadata.get("variant_value") is not None
            )
            # A LoRA-strength variant is only evidence when executed-prompt
            # readback proved the requested weight; historical rows lack that
            # proof and stay readable but non-evidentiary.
            if (
                controlled_complete
                and isinstance(frozen["executed_config"].get("lora_override"), dict)
                and frozen.get("variable_validation_reason") != "valid"
            ):
                controlled_complete = False
            if record_kind == "learning_experiment_rating" and not controlled_complete:
                # Preserve the JSONL row for inspection, but do not infer a
                # parameter recommendation from an unverifiable experiment.
                continue

            # Only consider records with user ratings
            user_rating = metadata.get("user_rating")
            if record_kind == REVIEW_DISPOSITION_KIND:
                # The decision decides the score, never a number stored in the row.
                user_rating = DISPOSITION_SOFT_SCORES[str(metadata.get("review_disposition"))]
            if user_rating is None:
                continue

            try:
                rating = float(user_rating)
                if not (1 <= rating <= 5):
                    continue
            except (ValueError, TypeError):
                continue

            base_config = record.get("base_config", {}) or {}

            # Extract experiment context
            experiment_name = metadata.get("experiment_name", "")
            variable_under_test = metadata.get("variable_under_test", "")
            variant_value = metadata.get("variant_value")

            # Extract parameter values from the record
            primary_sampler = record.get("primary_sampler", "")
            primary_scheduler = record.get("primary_scheduler", "")
            primary_steps = record.get("primary_steps", 0)
            primary_cfg_scale = record.get("primary_cfg_scale", 0.0)

            # Get timestamp for recency weighting
            timestamp_str = record.get("timestamp", "")
            try:
                # Parse ISO timestamp
                timestamp = time.mktime(time.strptime(timestamp_str, "%Y-%m-%dT%H:%M:%S"))
            except (ValueError, TypeError):
                timestamp = time.time()  # Use current time if parsing fails

            effective_record_kind = (
                "legacy"
                if record_kind == "learning_experiment_rating" and not controlled_complete
                else record_kind or "legacy"
            )
            scored_record = {
                "rating": rating,
                "record_kind": effective_record_kind,
                "experiment_name": experiment_name,
                "experiment_id": experiment_id,
                "controlled_complete": controlled_complete,
                "variable_under_test": variable_under_test,
                "variant_value": variant_value,
                "primary_sampler": primary_sampler,
                "primary_scheduler": primary_scheduler,
                "primary_steps": primary_steps,
                "primary_cfg_scale": primary_cfg_scale,
                "timestamp": timestamp,
                "metadata": metadata,
                "base_prompt": str(base_config.get("prompt", "")),
                "stage": str(
                    metadata.get("stage")
                    or base_config.get("stage")
                    or metadata.get("stage_name")
                    or "txt2img"
                ),
                "model": str(
                    record.get("primary_model")
                    or metadata.get("model")
                    or base_config.get("model")
                    or ""
                ),
                "style_bucket": str(metadata.get("style_bucket") or "default"),
                "resolution_bucket": self._resolution_bucket(
                    base_config.get("width"),
                    base_config.get("height"),
                ),
                "adaptive_refinement": self._normalize_refinement_context(
                    metadata.get("adaptive_refinement")
                ),
                "secondary_motion": self._normalize_secondary_motion_context(
                    metadata.get("secondary_motion")
                ),
                # PR-046: normalized rating detail for context-aware weighting
                **self._normalize_metadata_detail(metadata),
            }
            scored_records.append(scored_record)

        return scored_records

    def _compute_context_weight(
        self,
        record: dict[str, Any],
        query_context: dict[str, str],
        query_prompt: str,
    ) -> tuple[float, str]:
        weight = 1.0
        rationale_bits = []
        if str(record.get("stage", "")) == str(query_context.get("stage", "")):
            weight += 0.6
            rationale_bits.append("stage-match")
        else:
            weight -= 0.35
            rationale_bits.append("stage-mismatch")

        # N12: one canonical checkpoint key, derived at read time, so every stored spelling joins.
        query_model = checkpoint_key(query_context.get("model", ""))
        record_model = checkpoint_key(record.get("model", ""))
        if query_model and record_model:
            if query_model == record_model:
                weight += 0.3
                rationale_bits.append("model-match")
            else:
                weight -= 0.1
                rationale_bits.append("model-mismatch")

        prompt_bucket = self._prompt_similarity_bucket(
            query_prompt,
            str(record.get("base_prompt", "")),
        )
        if prompt_bucket == "high":
            weight += 0.45
        elif prompt_bucket == "medium":
            weight += 0.2
        elif prompt_bucket == "low":
            weight -= 0.2
        rationale_bits.append(f"prompt-{prompt_bucket}")

        refinement = self._normalize_refinement_context(record.get("adaptive_refinement"))
        query_policy_id = str(query_context.get("refinement_policy_id", "") or "")
        record_policy_id = str(refinement.get("policy_id") or "")
        if query_policy_id and record_policy_id:
            if query_policy_id == record_policy_id or query_policy_id in refinement.get(
                "policy_ids", []
            ):
                weight += 0.35
                rationale_bits.append("refinement-policy-match")
            else:
                weight -= 0.12
                rationale_bits.append("refinement-policy-mismatch")

        query_scale_band = str(query_context.get("refinement_scale_band", "") or "")
        record_scale_band = str(refinement.get("scale_band") or "")
        if query_scale_band and record_scale_band:
            if query_scale_band == record_scale_band:
                weight += 0.20
                rationale_bits.append("refinement-scale-match")
            else:
                weight -= 0.08
                rationale_bits.append("refinement-scale-mismatch")

        query_intent_band = str(query_context.get("refinement_prompt_intent_band", "") or "")
        record_intent_band = str(refinement.get("prompt_intent_band") or "")
        if query_intent_band and record_intent_band and query_intent_band == record_intent_band:
            weight += 0.05
            rationale_bits.append("refinement-intent-match")

        secondary_motion = self._normalize_secondary_motion_context(record.get("secondary_motion"))
        query_motion_policy = str(query_context.get("secondary_motion_policy_id", "") or "")
        if query_motion_policy and secondary_motion.get("policy_id"):
            if query_motion_policy == secondary_motion.get("policy_id"):
                weight += 0.22
                rationale_bits.append("secondary-motion-policy-match")
            else:
                weight -= 0.08
                rationale_bits.append("secondary-motion-policy-mismatch")

        query_motion_path = str(query_context.get("secondary_motion_application_path", "") or "")
        if query_motion_path and secondary_motion.get("application_path"):
            if query_motion_path == secondary_motion.get("application_path"):
                weight += 0.12
                rationale_bits.append("secondary-motion-path-match")
            else:
                weight -= 0.05
                rationale_bits.append("secondary-motion-path-mismatch")

        query_motion_backend = str(query_context.get("secondary_motion_backend_id", "") or "")
        if query_motion_backend and secondary_motion.get("backend_id"):
            if query_motion_backend == secondary_motion.get("backend_id"):
                weight += 0.18
                rationale_bits.append("secondary-motion-backend-match")
            else:
                weight -= 0.08
                rationale_bits.append("secondary-motion-backend-mismatch")

        query_motion_status = str(query_context.get("secondary_motion_status", "") or "")
        record_motion_status = str(secondary_motion.get("status") or "")
        if query_motion_status and record_motion_status:
            if query_motion_status == record_motion_status:
                weight += 0.08
                rationale_bits.append("secondary-motion-status-match")
            else:
                weight -= 0.12
                rationale_bits.append("secondary-motion-status-mismatch")

        # PR-046: conservative rating-detail adjustment (bounded ±0.15)
        query_has_people = str(query_context.get("has_people", "")).lower() == "true"
        weight, detail_tag = self._apply_rating_detail_adjustment(weight, record, query_has_people)
        if detail_tag:
            rationale_bits.append(detail_tag)

        return max(0.05, weight), ",".join(rationale_bits)

    @staticmethod
    def _normalize_metadata_detail(metadata: dict[str, Any]) -> dict[str, Any]:
        """Inline metadata normalization for scored records (PR-046).

        Returns {'subscores': {...}, 'context_flags': {...}} using the same
        logic as ``LearningRecord.extract_rating_detail`` but without the import.
        """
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
        context_raw = metadata.get("rating_context") or metadata.get("review_context") or {}
        context_flags = dict(context_raw) if isinstance(context_raw, dict) else {}
        return {"subscores": subscores, "context_flags": context_flags}

    @staticmethod
    def _apply_rating_detail_adjustment(
        weight: float,
        scored_record: dict[str, Any],
        query_has_people: bool,
    ) -> tuple[float, str]:
        """Apply conservative bounded (±0.15) weight adjustment from rating detail.

        Two adjustments applied when detail is present:
        1. Subscore quality: avg subscore vs baseline 3.0 → ±0.05 max.
        2. Context-mismatch penalty: -0.10 when record has no people but query
           requires people AND anatomy subscore is poor (< 3.0).

        Returns (adjusted_weight, rationale_tag). ``rationale_tag`` is empty
        when no adjustment is made.
        """
        subscores = scored_record.get("subscores") or {}
        context_flags = scored_record.get("context_flags") or {}

        if not subscores:
            return weight, ""

        # 1. Subscore quality adjustment — maps avg [1,5] → [-0.05, +0.05]
        valid: list[float] = []
        for val in subscores.values():
            try:
                f = float(val)
                if 1.0 <= f <= 5.0:
                    valid.append(f)
            except (TypeError, ValueError):
                pass

        adjustment = 0.0
        tag_parts: list[str] = []
        if valid:
            avg_sub = sum(valid) / len(valid)
            quality_adj = (avg_sub - 3.0) * 0.025
            adjustment += quality_adj
            if quality_adj != 0.0:
                tag_parts.append(f"subscore-adj:{quality_adj:+.3f}")

        # 2. Context-mismatch penalty
        record_has_people = context_flags.get("has_people")
        if record_has_people is not None:
            record_has_people_bool = bool(record_has_people)
            if query_has_people and not record_has_people_bool:
                anatomy_score = subscores.get("anatomy")
                if anatomy_score is not None:
                    try:
                        if float(anatomy_score) < 3.0:
                            adjustment -= 0.10
                            tag_parts.append("ctx-mismatch:-0.10")
                    except (TypeError, ValueError):
                        pass

        new_weight = max(0.05, weight + adjustment)
        return new_weight, ",".join(tag_parts)

    def _compute_optimal_settings(
        self,
        records: list[dict[str, Any]],
        query_context: dict[str, str],
        query_prompt: str,
    ) -> dict[str, ParameterRecommendation]:
        """Compute optimal parameter settings from scored records."""
        recommendations = {}

        # Group records by parameter type and value.  Structured values (e.g. a
        # LoRA Strength ``{"name", "weight"}``) group by a canonical key while
        # the first-seen value stays the semantic value that is returned.
        param_groups: dict[str, dict[Any, list[float]]] = defaultdict(lambda: defaultdict(list))
        param_raw: dict[str, dict[Any, list[float]]] = defaultdict(lambda: defaultdict(list))
        param_reasons: dict[str, dict[Any, list[str]]] = defaultdict(lambda: defaultdict(list))
        param_context_weights: dict[str, dict[Any, list[float]]] = defaultdict(
            lambda: defaultdict(list)
        )
        param_values: dict[str, dict[Any, Any]] = defaultdict(dict)

        def track(
            parameter: str, value: Any, rating: float, raw: float, rationale: str, weight: float
        ) -> None:
            try:
                key = canonical_value_key(value)
            except VariantValueError as exc:
                logger.warning("Skipping %s recommendation value %r: %s", parameter, value, exc)
                return
            param_values[parameter].setdefault(key, value)
            param_groups[parameter][key].append(rating)
            param_raw[parameter][key].append(raw)
            param_reasons[parameter][key].append(rationale)
            param_context_weights[parameter][key].append(weight)

        for record in records:
            if self._exclude_diagnostic_only_motion_record(record, query_context):
                continue
            weight, rationale = self._compute_context_weight(record, query_context, query_prompt)
            rating = record["rating"] * weight

            if record["record_kind"] != "learning_experiment_rating":
                # Observational rows may inform manual suggestions only.  A
                # controlled experiment can prove just its tested variable.
                for parameter, value in (
                    ("sampler", record["primary_sampler"]),
                    ("scheduler", record["primary_scheduler"]),
                    ("steps", record["primary_steps"]),
                    ("cfg_scale", record["primary_cfg_scale"]),
                ):
                    if record["record_kind"] == REVIEW_DISPOSITION_KIND and not value:
                        continue  # a decision supports only the settings it recorded
                    track(parameter, value, rating, float(record["rating"]), rationale, weight)

            # If this record is from a variable test, also track that parameter
            if (
                record["record_kind"] == "learning_experiment_rating"
                and bool(record.get("controlled_complete"))
                and record["variable_under_test"]
                and record["variant_value"] is not None
            ):
                param_name = record["variable_under_test"].lower().replace(" ", "_")
                track(
                    param_name,
                    record["variant_value"],
                    rating,
                    float(record["rating"]),
                    rationale,
                    weight,
                )

        # Compute recommendations for each parameter
        for param_name, value_ratings in param_groups.items():
            if not value_ratings:
                continue

            # Find the value with the highest mean rating
            best_value = None
            best_weighted = 0.0
            best_confidence = 0.0
            best_mean = 0.0
            best_stddev = 0.0
            best_count = 0

            for value, ratings in value_ratings.items():
                if len(ratings) < 1:
                    continue

                mean_rating = statistics.mean(ratings)
                raw_ratings = param_raw[param_name][value]
                raw_mean = statistics.mean(raw_ratings) if raw_ratings else mean_rating
                try:
                    stddev = statistics.stdev(raw_ratings)
                except statistics.StatisticsError:
                    stddev = 0.0

                count = len(ratings)

                # Confidence with explicit sample-volume + variance terms.
                context_weights = param_context_weights[param_name][value]
                context_confidence = 0.0
                if context_weights:
                    context_mean = statistics.mean(context_weights)
                    context_confidence = max(
                        0.0,
                        min(1.0, (context_mean - 1.0) / 1.5),
                    )
                confidence = recommendation_confidence(count, stddev, context_confidence)

                # Quality first (owner decision, 2026-11-07): the highest mean rating wins, with each
                # rating weighted by how closely its context matches the query (equal contexts give
                # exactly the plain mean). Confidence only breaks ties, then sample count; it still
                # decides the evidence tier elsewhere.
                if best_value is None or (mean_rating, confidence, count) > (
                    best_weighted,
                    best_confidence,
                    best_count,
                ):
                    best_value = value
                    best_weighted = mean_rating
                    best_confidence = confidence
                    best_mean = raw_mean
                    best_stddev = stddev
                    best_count = count

            if best_value is not None:
                reasons = param_reasons[param_name][best_value]
                reason = reasons[-1] if reasons else ""
                recommendations[param_name] = ParameterRecommendation(
                    parameter_name=param_name,
                    recommended_value=plain_value(param_values[param_name][best_value]),
                    confidence_score=round(best_confidence, 3),
                    sample_count=best_count,
                    mean_rating=round(best_mean, 2),
                    rating_stddev=round(best_stddev, 2),
                    confidence_rationale=(
                        f"samples={best_count}; stddev={round(best_stddev, 3)}; "
                        f"context={reason or 'mixed'}"
                    ),
                    context_key=(
                        f"{query_context.get('stage', '')}|"
                        f"{query_context.get('model', '')}|"
                        f"{query_context.get('style_bucket', 'default')}|"
                        f"{query_context.get('resolution_bucket', 'unknown')}|"
                        f"{query_context.get('refinement_policy_id', '')}|"
                        f"{query_context.get('refinement_scale_band', '')}|"
                        f"{query_context.get('secondary_motion_backend_id', '')}|"
                        f"{query_context.get('secondary_motion_policy_id', '')}|"
                        f"{query_context.get('secondary_motion_application_path', '')}"
                    ),
                )

        return recommendations

    def _find_trends_across_variables(self, records: list[dict[str, Any]]) -> dict[str, Any]:
        """Find trends and correlations across different variables."""
        # This is a placeholder for future trend analysis
        # Could implement correlation analysis between parameters
        return {}

    def recommend(
        self,
        prompt_text: str,
        stage: str,
        refinement_context: dict[str, Any] | None = None,
        secondary_motion_context: dict[str, Any] | None = None,
        *,
        model: str = "",
        width: int | None = None,
        height: int | None = None,
        target_capabilities=None,
    ) -> RecommendationSet:
        """Get recommendations for a specific prompt and stage combination."""
        # Journeys import and may construct this engine before workspace activation.
        # Canonical policy dependencies belong to recommendation execution, not import.
        from src.learning.model_capabilities import (
            compatible_context,
            project_learning_capabilities,
        )
        from src.learning.model_policy_service import (
            evidence_context,
            recommendation_applicable,
            resolve_policy,
        )

        query_context = self._build_query_context(
            prompt_text,
            stage,
            refinement_context,
            secondary_motion_context,
            model=model,
            width=width,
            height=height,
        )
        if self._should_reload_cache():
            loaded_revision = evidence_revision(self.records_path)
            records = self._load_records()
            scored_records = self._score_records(records)
            self._cache = {
                "scored_records": scored_records,
                "timestamp": time.time(),
                "raw_record_count": len(records),
                "record_count": len(scored_records),
            }
            self._cache_timestamp = time.time()
            self._cache_mtime = (
                self.records_path.stat().st_mtime if self.records_path.exists() else 0.0
            )
            # A concurrent append leaves this snapshot stale, so Apply must ask for fresh findings.
            self._cache_revision = loaded_revision
        scored_records = self._cache.get("scored_records", []) if self._cache else []
        stage_name = str(stage or "txt2img")
        resolver = self._policy_resolver or resolve_policy
        capabilities = target_capabilities or project_learning_capabilities(
            resolver(model), model, stage_name
        )
        target_context = json.loads(capabilities.context_json)
        relevant_records = [
            record
            for record in scored_records
            if str(record.get("stage", "") or "txt2img") == stage_name
            and (
                not target_context["profile_ref"]
                or compatible_context(
                    target_context, evidence_context(record.get("metadata") or {})
                )
            )
            and (
                not target_context["profile_ref"]
                or recommendation_applicable(
                    capabilities, str(record.get("variable_under_test") or "")
                )
            )
        ]
        experiment_records = [
            record
            for record in relevant_records
            if str(record.get("record_kind", "")) == "learning_experiment_rating"
            and bool(record.get("controlled_complete"))
        ]
        review_records = [
            record
            for record in relevant_records
            if str(record.get("record_kind", ""))
            in {
                "review_tab_feedback",
                REVIEW_DISPOSITION_KIND,
                "staged_curation_event",
                "legacy",
            }
        ]
        # PR-044: deterministic evidence-tier policy — never suppress usable evidence
        controlled_by_experiment: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        for record in experiment_records:
            value_key = json.dumps(record.get("variant_value"), sort_keys=True)
            controlled_by_experiment[str(record.get("experiment_id") or "")][value_key] += 1
        strong_experiment = any(
            len(variants) >= MIN_CONTROLLED_VARIANTS
            and sum(variants.values()) >= MIN_CONTROLLED_RATINGS
            for variants in controlled_by_experiment.values()
        )
        provenance: _Provenance = {
            "controlled_rating_count": len(experiment_records),
            "controlled_experiment_count": len(controlled_by_experiment),
            "qualifying_experiment_count": sum(
                len(variants) >= MIN_CONTROLLED_VARIANTS
                and sum(variants.values()) >= MIN_CONTROLLED_RATINGS
                for variants in controlled_by_experiment.values()
            ),
            "evidence_source": str(self.records_path.resolve()),
            "evidence_revision": self._cache_revision,
        }
        if strong_experiment:
            evidence_records = experiment_records
            evidence_tier = EVIDENCE_TIER_EXPERIMENT_STRONG
            automation_eligible = True
        elif experiment_records:
            # Sparse experiment data: merge with any review feedback; flag manual-only
            evidence_records = experiment_records + review_records
            evidence_tier = EVIDENCE_TIER_SPARSE_PLUS_REVIEW
            automation_eligible = False
        elif review_records:
            evidence_records = review_records
            evidence_tier = EVIDENCE_TIER_REVIEW_ONLY
            automation_eligible = False
        else:
            evidence_records = []
            evidence_tier = EVIDENCE_TIER_NO_EVIDENCE
            automation_eligible = False

        if not evidence_records:
            return RecommendationSet(
                prompt_text=prompt_text,
                stage=stage,
                timestamp=time.time(),
                recommendations=[],
                evidence_tier=EVIDENCE_TIER_NO_EVIDENCE,
                automation_eligible=False,
                model_policy_context=target_context,
                **provenance,
            )

        optimal_settings = self._compute_optimal_settings(
            evidence_records, query_context, prompt_text
        )
        if stage_name in {"txt2img", "img2img", "adetailer", "upscale"}:
            optimal_settings = {
                name: rec
                for name, rec in optimal_settings.items()
                if recommendation_applicable(capabilities, name)
            }

        # Create recommendation set with PR-044 tier provenance
        rec_set = RecommendationSet(
            prompt_text=prompt_text,
            stage=stage,
            timestamp=time.time(),
            recommendations=list(optimal_settings.values()),
            evidence_tier=evidence_tier,
            automation_eligible=automation_eligible,
            model_policy_context=target_context,
            **provenance,
        )

        # Sort by confidence score (highest first)
        rec_set.recommendations.sort(key=lambda r: r.confidence_score, reverse=True)

        return rec_set

    def get_statistics(self) -> dict[str, Any]:
        """Get statistics about the recommendation engine's data."""
        if self._cache is None or self._should_reload_cache():
            records = self._load_records()
            scored_records = self._score_records(records)

            return {
                "total_records": len(records),
                "rated_records": len(scored_records),
                "cache_timestamp": self._cache_timestamp,
                "records_path": str(self.records_path),
            }
        else:
            return {
                "total_records": self._cache.get("raw_record_count", 0),
                "rated_records": self._cache.get("record_count", 0),
                "cache_timestamp": self._cache_timestamp,
                "records_path": str(self.records_path),
                "cached": True,
            }
