"""Duration statistics service for queue ETA estimation.

PR-PIPE-002: Aggregates job duration data from history to provide accurate
queue ETA estimates based on stage chain configurations.
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

from src.pipeline.job_facts import JobFacts, facts_of, job_facts
from src.queue.job_model import JobStatus
from src.queue.serial_attempt import worker_of_snapshot
from src.utils.snapshot_builder_v2 import normalized_job_from_snapshot
from src.video.length_times import MIN_SAMPLES

if TYPE_CHECKING:
    from src.queue.job_history_store import JobHistoryEntry, JobHistoryStore
    # QueueJobV2 removed - use UnifiedJobSummary or NormalizedJobRecord instead

# Fallback estimates per stage in seconds
STAGE_FALLBACK_SECONDS: dict[str, float] = {
    "txt2img": 30.0,
    "img2img": 20.0,
    "adetailer": 45.0,
    "upscale": 60.0,
    "refiner": 40.0,
}


def _clip_identity(record: Any) -> tuple[str, str]:
    """``(workflow id, version)`` of a video job's record, or empty strings."""

    config = getattr(record, "config", None)
    block = config.get("video_workflow") if isinstance(config, dict) else None
    if not isinstance(block, dict):
        return "", ""
    return str(block.get("workflow_id") or ""), str(block.get("workflow_version") or "")


def _units(facts: JobFacts) -> int:
    """Past durations are kept per image; a clip is one unit."""
    return max(1, facts.images) if facts.kind != "video" else 1


def _fact_keys(facts: JobFacts) -> tuple[tuple[Any, ...], ...]:
    """History buckets of a job, most specific first. Two computers never share one, nor image and video."""
    amount = facts.frames if facts.kind == "video" else facts.steps
    return (
        (facts.worker, facts.kind, facts.chain, facts.engine, facts.width, facts.height, amount),
        (facts.worker, facts.kind, facts.chain, facts.engine),
        (facts.worker, facts.kind, facts.chain),
    )


@dataclass
class StageChainStats:
    """Duration statistics for a specific stage chain configuration."""

    stage_chain: tuple[str, ...]  # e.g., ("txt2img", "adetailer", "upscale")
    sample_count: int  # Number of jobs in this bucket
    mean_duration_ms: float  # Average duration
    median_duration_ms: float  # Median duration (more robust)
    min_duration_ms: float  # Fastest run
    max_duration_ms: float  # Slowest run
    stddev_ms: float  # Standard deviation
    last_updated: datetime  # When stats were computed


class DurationStatsService:
    """Aggregates job duration statistics from history for ETA estimation."""

    def __init__(
        self,
        history_store: JobHistoryStore | None = None,
        *,
        max_samples_per_chain: int = 100,
        min_samples_for_stats: int = 3,
    ) -> None:
        """Initialize the duration stats service.

        Args:
            history_store: JobHistoryStore to read history from.
            max_samples_per_chain: Maximum number of recent samples to keep per chain.
            min_samples_for_stats: Minimum samples required for reliable statistics.
        """
        self._history_store = history_store
        self._max_samples = max_samples_per_chain
        self._min_samples = min_samples_for_stats
        #: By computer (``serial_attempt.worker_of``) and stage chain. A record without a worker is the PC's.
        self._stats_cache: dict[tuple[str, tuple[str, ...]], StageChainStats] = {}
        #: QUEUE-JOB-DETAILS: median seconds per unit (image, or clip) of similar past jobs, by ``_fact_keys``.
        self._fact_medians: dict[tuple[Any, ...], float] = {}
        #: CLIP-LENGTH-COST: finished clips per (computer, workflow id, version), newest first: (width, height, frames, seconds).
        self._clips: dict[tuple[str, str, str], list[tuple[int, int, int, float]]] = {}
        self._last_refresh: datetime | None = None

    def refresh(self) -> None:
        """Recompute statistics from history store."""
        if self._history_store is None:
            return

        # Group durations by computer and stage chain
        chain_durations: dict[tuple[str, tuple[str, ...]], list[int]] = defaultdict(list)

        try:
            entries = self._history_store.list_jobs(limit=1000)
        except Exception:
            # History read failure - log and keep existing cache
            return

        fact_durations: dict[tuple[Any, ...], list[float]] = defaultdict(list)
        clips: dict[tuple[str, str, str], list[tuple[int, int, int, float]]] = defaultdict(list)
        for entry in entries:  # newest first
            duration_ms = entry.duration_ms
            if duration_ms is None or duration_ms <= 0:
                continue

            # Extract stage chain from NJR snapshot
            chain = self._extract_stage_chain(entry)
            if chain:
                worker = worker_of_snapshot(entry.snapshot, entry.job_id)
                chain_durations[worker, chain].append(duration_ms)
            record = self._extract_record(entry)
            facts = job_facts(record) if record is not None else None
            if facts is not None:
                if (
                    getattr(entry, "status", None) == JobStatus.COMPLETED
                    and facts.kind == "video"
                    and facts.frames
                ):
                    identity = (facts.worker, *_clip_identity(record))
                    if identity[1] and len(clips[identity]) < self._max_samples:
                        clips[identity].append(
                            (facts.width, facts.height, facts.frames, duration_ms / 1000.0)
                        )
                per_unit = duration_ms / 1000.0 / _units(facts)
                for key in _fact_keys(facts):
                    fact_durations[key].append(per_unit)

        # Compute stats for each chain into a fresh dict and swap it in whole: refresh may run on a background
        # thread while the queue panel reads the cache, so readers must never see a cleared or half-filled one.
        new_cache: dict[tuple[str, tuple[str, ...]], StageChainStats] = {}
        now = datetime.utcnow()

        for (worker, chain), durations in chain_durations.items():
            # Keep only most recent samples
            recent = durations[-self._max_samples :]

            if len(recent) < self._min_samples:
                continue

            new_cache[worker, chain] = StageChainStats(
                stage_chain=chain,
                sample_count=len(recent),
                mean_duration_ms=statistics.mean(recent),
                median_duration_ms=statistics.median(recent),
                min_duration_ms=min(recent),
                max_duration_ms=max(recent),
                stddev_ms=statistics.stdev(recent) if len(recent) > 1 else 0.0,
                last_updated=now,
            )

        new_facts = {
            key: statistics.median(values[-self._max_samples :])
            for key, values in fact_durations.items()
            if len(values) >= self._min_samples
        }
        self._fact_medians = new_facts
        self._clips = dict(clips)
        self._stats_cache = new_cache
        self._last_refresh = now

    @staticmethod
    def _extract_record(entry: JobHistoryEntry) -> Any:
        """The finished job's record, or ``None`` when its snapshot cannot be read."""
        try:
            return normalized_job_from_snapshot(entry.snapshot or {})
        except (
            AttributeError,
            TypeError,
            ValueError,
            KeyError,
        ):  # an unreadable old snapshot leaves that job out
            return None

    def clip_samples(
        self,
        workflow_id: str,
        version: str,
        size: tuple[int, int] | None = None,
        worker: str = "local",
    ) -> tuple[list[tuple[int, float]], bool]:
        """``(frames, seconds)`` of the engine's finished clips on ``worker``, and whether other sizes had to be used.

        ``size`` keeps to clips of that output size when there are enough of them. Reads only what the last
        :meth:`refresh` held, so it is safe on the UI thread.
        """
        found = self._clips.get((worker, workflow_id, version), [])
        if size is not None:
            same = [(f, s) for w, h, f, s in found if (w, h) == size]
            if len(same) >= MIN_SAMPLES:
                return same, False
        return [(f, s) for _w, _h, f, s in found], size is not None and bool(found)

    def estimate_for_facts(self, facts: JobFacts) -> tuple[float, bool] | None:
        """``(seconds, rough)`` from similar past jobs, or ``None`` without enough history (never invented).

        Most specific first, always the job's own computer: same kind, stages, engine, size and frames (or steps) is exact; the same engine, or only
        the same kind and stages, is rough. History is per image (or per clip), scaled to this job's image count.
        """
        for index, key in enumerate(_fact_keys(facts)):
            median = self._fact_medians.get(key)
            if median is not None:
                return median * _units(facts), index > 0
        return None

    def _extract_stage_chain(self, entry: JobHistoryEntry) -> tuple[str, ...] | None:
        """Extract stage chain from history entry's NJR snapshot."""
        snapshot = entry.snapshot
        if not snapshot:
            return None

        njr = snapshot.get("normalized_job", {})
        stages = njr.get("stage_chain") or njr.get("stages") or []

        if isinstance(stages, list) and stages:
            return tuple(str(s) for s in stages)
        return None

    def get_estimate_for_chain(
        self, stage_chain: Sequence[str], worker: str = "local"
    ) -> float | None:
        """Get estimated duration in seconds for a stage chain.

        Returns median duration if enough samples, None otherwise.

        Args:
            stage_chain: Sequence of stage names.
            worker: The computer the job runs on; only its own past jobs count.

        Returns:
            Estimated duration in seconds, or None if insufficient data.
        """
        stats = self._stats_cache.get((worker, tuple(stage_chain)))

        if stats is not None:
            return stats.median_duration_ms / 1000.0

        return None

    def get_fallback_estimate(self, stage_chain: Sequence[str]) -> float:
        """Get conservative fallback estimate when no history available.

        Uses hardcoded per-stage estimates:
        - txt2img: 30s
        - img2img: 20s
        - adetailer: 45s
        - upscale: 60s
        - refiner: 40s

        Args:
            stage_chain: Sequence of stage names.

        Returns:
            Estimated duration in seconds based on stage sum.
        """
        total = 0.0
        for stage in stage_chain:
            total += STAGE_FALLBACK_SECONDS.get(stage.lower(), 30.0)
        return total

    def get_estimate_for_job(self, job: Any) -> float | None:
        """Get estimated duration for a specific job based on its stage chain.

        Extracts stage chain from job and calls get_estimate_for_chain.

        Args:
            job: QueueJobV2 or NormalizedJobRecord instance.

        Returns:
            Estimated duration in seconds, or None if no history available.
        """
        # Extract stage chain from job
        chain = None

        if hasattr(job, "stage_chain") and job.stage_chain:
            chain = job.stage_chain
        elif hasattr(job, "config_snapshot"):
            snapshot = job.config_snapshot or {}
            chain = snapshot.get("stages") or snapshot.get("stage_chain")
        elif hasattr(job, "to_unified_summary"):
            summary = job.to_unified_summary()
            chain = getattr(summary, "stage_chain", None)

        if chain:
            return self.get_estimate_for_chain(chain, facts_of(job).worker)
        return None

    def get_queue_total_estimate(
        self,
        jobs: Sequence[Any],
    ) -> tuple[float, int]:
        """Get total estimated duration for all jobs in queue.

        Args:
            jobs: Sequence of QueueJobV2 or NormalizedJobRecord instances.

        Returns:
            Tuple of (total_seconds, jobs_with_estimates) where jobs_with_estimates
            is the count of jobs that had historical data available.
        """
        total_seconds = 0.0
        jobs_with_estimates = 0

        for job in jobs:
            estimate = self.get_estimate_for_job(job)
            if estimate is not None:
                total_seconds += estimate
                jobs_with_estimates += 1
            else:
                # Use fallback
                chain = self._get_job_chain(job)
                total_seconds += self.get_fallback_estimate(chain)

        return (total_seconds, jobs_with_estimates)

    def _get_job_chain(self, job: Any) -> list[str]:
        """Extract stage chain from job, or return default."""
        if hasattr(job, "stage_chain"):
            return list(job.stage_chain or ["txt2img"])
        if hasattr(job, "config_snapshot"):
            snapshot = job.config_snapshot or {}
            return list(snapshot.get("stages") or ["txt2img"])
        return ["txt2img"]

    def get_stats(
        self, stage_chain: tuple[str, ...], worker: str = "local"
    ) -> StageChainStats | None:
        """Get full statistics for a stage chain, or None if insufficient data.

        Args:
            stage_chain: Tuple of stage names.
            worker: The computer the jobs ran on.

        Returns:
            StageChainStats if available, None otherwise.
        """
        return self._stats_cache.get((worker, stage_chain))
