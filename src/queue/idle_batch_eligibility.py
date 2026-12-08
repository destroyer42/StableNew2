# Subsystem: Queue
# Role: Pure helpers for the idle-batch eligibility rules the JobQueue applies (IDLE-GPU-100 slice IG-1).

"""Eligibility pieces for ``LOW`` idle-batch work; the queue's claim path stays the only decider.

* A **held batch** is a persisted set of batch tokens (``BatchKey.to_token()``, ``kind:batch_id``), stored in the
  repository settings beside ``queue_paused``. A QUEUED job whose snapshot names a held batch is held in place: no
  status, no reorder, no edit of the job.
* The **phone-confirm gate** keeps ``LOW`` jobs waiting while a confirmed phone request is compiled and admitted. Each
  gate expires on its own after at most ``PRIORITY_ADMISSION_BOUND_S``, so a stuck compile never stalls batches.

Nothing here locks, persists or claims: the queue calls these under its own projection lock.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from src.queue.batch_membership import resolve_batch_membership
from src.queue.job_model import Job, JobPriority

logger = logging.getLogger(__name__)

#: Repository setting holding the sorted list of held batch tokens.
HELD_BATCHES_SETTING = "held_batches"
#: The longest one phone confirm in flight keeps ``LOW`` work waiting (IDLE-GPU-100 section 3).
PRIORITY_ADMISSION_BOUND_S = 30.0
#: ``dispatch_summary()["deferred_low_reason"]`` values.
DEFER_PHONE_CONFIRM = "phone_confirm_in_flight"
DEFER_HELD_HIGHER = "higher_priority_job_waiting_for_webui"


def is_low(job: Job) -> bool:
    return int(job.priority) <= int(JobPriority.LOW)


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def batch_token_of(job: Job) -> str | None:
    """The job's batch token from its immutable snapshot, or ``None`` for an ordinary or ambiguous job."""

    snapshot = _mapping(job.snapshot)
    normalized = _mapping(snapshot.get("normalized_job")) or snapshot
    metadata = _mapping(_mapping(normalized.get("provenance")).get("metadata"))
    resolution = resolve_batch_membership(metadata)
    if not resolution.is_member or resolution.membership is None:
        return None
    return resolution.membership.key.to_token()


def held_batches_from_setting(stored: Any) -> frozenset[str]:
    """Fails open: a damaged setting holds nothing (or only its good tokens), and says so in the log."""

    if stored is None:
        return frozenset()
    if not isinstance(stored, list):
        logger.warning(
            "Setting %s is a %s, not a list; no batch is held from it",
            HELD_BATCHES_SETTING,
            type(stored).__name__,
        )
        return frozenset()
    bad = sorted(
        {type(token).__name__ for token in stored if not isinstance(token, str) or not token}
    )
    if bad:
        logger.warning(
            "Setting %s has entries that are not batch tokens (%s); they hold nothing",
            HELD_BATCHES_SETTING,
            ", ".join(bad),
        )
    return frozenset(token for token in stored if isinstance(token, str) and token)


def clean_token(token: Any) -> str:
    text = str(token or "").strip()
    if not text:
        raise ValueError("a batch hold or admission gate needs a non-empty token")
    return text


class PriorityAdmissionGate:
    """Live phone confirms by token, each with a monotonic deadline. Not thread-safe: the queue guards it."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self._deadlines: dict[str, float] = {}

    def begin(self, token: str, bound_s: float) -> None:
        bound = max(0.0, min(float(bound_s), PRIORITY_ADMISSION_BOUND_S))
        self._deadlines[token] = self.clock() + bound

    def end(self, token: str) -> bool:
        return self._deadlines.pop(token, None) is not None

    def live(self) -> bool:
        """Whether any gate is still in force; expired gates are dropped here."""

        if not self._deadlines:
            return False
        now = self.clock()
        for token in [token for token, deadline in self._deadlines.items() if deadline <= now]:
            del self._deadlines[token]
        return bool(self._deadlines)

    def info(self) -> dict[str, float]:
        """Seconds left per live token (expired ones dropped first)."""

        self.live()
        now = self.clock()
        return {
            token: round(deadline - now, 3) for token, deadline in sorted(self._deadlines.items())
        }


def sorted_tokens(tokens: Iterable[str]) -> list[str]:
    return sorted(set(tokens))
