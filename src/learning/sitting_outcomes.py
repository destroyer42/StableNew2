"""LEARN-LOOP LOOP-4: what a blind sitting showed, recorded once as durable evidence.

Design: ``docs/work_packages/LEARN-LOOP_closing_the_loop_design.md`` section 6.4 (owner decision OD-L3, 2026-11-30).
``tools/review_gateway_rating.py record-outcome`` reads a registered sitting that has been fully rated, builds its
outcome with ``video_eval_rating_task.sitting_outcome`` and appends one ``blind_sitting_outcome`` row to the Learning
records file through ``LearningRecordWriter.append_record``. The row feeds no recommendation: the recommendation
engine, analytics and profile publication skip the kind, and only the digest's findings read it
(``learning_digest``).

* One row per sitting. Recording the same sitting again with the same result writes nothing; a sitting whose result
  has since changed is refused, because the evidence file is append-only.
* A sitting that is unrated, partly rated, has no key, or whose key does not match is refused with nothing written.
* A video sitting keeps its result under ``metadata.video_blind_sitting``, never ``blind_sitting`` (invariant 8a).

This module reads the sitting's files and appends one row. It queues nothing, calls no backend, GPU or gateway, and
changes no setting.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.learning.learning_record import (
    SITTING_OUTCOME_KIND,
    LearningRecord,
    LearningRecordWriter,
    evidence_file_lock,
)
from src.video.video_eval_rating_task import RatingSpec, sitting_outcome

log = logging.getLogger(__name__)

IMAGE_KEY = "blind_sitting"
VIDEO_KEY = "video_blind_sitting"
_SUPPORTS = re.compile(r"(?:profile|workflow):[A-Za-z0-9_.@:/+-]{1,100}")

RECORDED = "recorded"
UNCHANGED = "unchanged"
WOULD_RECORD = "would_record"


class OutcomeNotRecorded(RuntimeError):
    """The row could not be written or was refused; the message says why. Nothing is half-written."""


@dataclass(frozen=True)
class SittingOutcome:
    """One recorded outcome, as the digest reads it."""

    task_id: str
    #: UTC, the evidence file's format.
    timestamp: str
    #: ``video`` or ``image``; decides which key the row carries.
    media: str
    document: Mapping[str, Any]
    #: The profile or workflow default the sitting backs, when the owner named one.
    supports: str = ""

    @property
    def fingerprint(self) -> str:
        return str(self.document.get("result_sha256") or "")


@dataclass(frozen=True)
class RecordResult:
    status: str
    outcome: SittingOutcome
    message: str


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())


def key_for(media: str) -> str:
    return VIDEO_KEY if media == "video" else IMAGE_KEY


def describe(document: Mapping[str, Any]) -> str:
    """The result in one plain sentence. Counts only; no significance is claimed."""

    verdict = document.get("verdict") or {}
    code = str(verdict.get("code") or "")
    items = int(document.get("items") or 0)
    if code == "picked":
        criterion = (document.get("criteria") or [{}])[0]
        return f"{items} question answered: {criterion.get('picked_label') or criterion.get('picked')}."
    arms = ", ".join(str(a.get("arm")) for a in document.get("arms") or ())
    measured, led = int(verdict.get("measured") or 0), int(verdict.get("led") or 0)
    if code == "ahead":
        text = f"{verdict.get('leader')} ahead on all {measured} measured point(s)"
    elif code == "mixed":
        text = f"mixed: one arm led {led} of {measured} measured point(s), none led all"
    elif code == "level":
        text = f"level on all {measured} measured point(s)"
    else:
        text = "no measured point"
    return f"{items} item(s), arms {arms}: {text}."


# -- the row ------------------------------------------------------------------------------------------------------


def _metadata(outcome: SittingOutcome) -> dict[str, Any]:
    metadata: dict[str, Any] = {
        "record_kind": SITTING_OUTCOME_KIND,
        key_for(outcome.media): dict(outcome.document),
    }
    if outcome.supports:
        metadata["supports"] = outcome.supports
    return metadata


def _append(writer: LearningRecordWriter, outcome: SittingOutcome) -> bool:
    # No primary model or settings and no image_path/experiment_id of its own: the row is not evidence about a
    # picture, and no reader may count it as one.
    return writer.append_record(
        LearningRecord(
            run_id=f"sitting-{outcome.task_id}-{uuid.uuid4().hex[:8]}",
            timestamp=outcome.timestamp,
            base_config={},
            variant_configs=[],
            randomizer_mode="",
            randomizer_plan_size=0,
            primary_model="",
            primary_sampler="",
            primary_scheduler="",
            primary_steps=0,
            primary_cfg_scale=0.0,
            metadata=_metadata(outcome),
        )
    )


def _parse(row: Mapping[str, Any]) -> SittingOutcome | None:
    metadata = row.get("metadata")
    if not isinstance(metadata, Mapping) or metadata.get("record_kind") != SITTING_OUTCOME_KIND:
        return None
    for media in ("video", "image"):
        document = metadata.get(key_for(media))
        if isinstance(document, Mapping) and document.get("task_id"):
            return SittingOutcome(
                task_id=str(document["task_id"]),
                timestamp=str(row.get("timestamp") or ""),
                media=media,
                document=document,
                supports=str(metadata.get("supports") or ""),
            )
    return None


def read_outcomes(records_path: str | os.PathLike[str]) -> tuple[SittingOutcome, ...]:
    """Every recorded outcome, in append order (read-only; unreadable lines are skipped)."""

    path = Path(records_path)
    if not path.is_file():
        return ()
    found = []
    with evidence_file_lock(path), open(path, encoding="utf-8", errors="replace") as stream:
        for line in stream:
            if SITTING_OUTCOME_KIND not in line:
                continue
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if isinstance(row, Mapping) and (parsed := _parse(row)) is not None:
                found.append(parsed)
    return tuple(found)


# -- the act ------------------------------------------------------------------------------------------------------


def check_supports(supports: str) -> str:
    """``profile:NAME@REV`` or ``workflow:ID@VERSION``, or empty. Anything else is refused."""

    if supports and not _SUPPORTS.fullmatch(supports):
        raise OutcomeNotRecorded(
            "--supports names a default as profile:NAME@REV or workflow:ID@VERSION (no spaces or paths)"
        )
    return supports


def record_outcome(
    spec: RatingSpec,
    records_path: str | os.PathLike[str],
    *,
    supports: str = "",
    dry_run: bool = False,
) -> RecordResult:
    """Record ``spec``'s outcome once. Raises ``OutcomeRefused`` (unrated, unkeyed, mismatched ...) or
    :class:`OutcomeNotRecorded` (a different result already recorded, or the append failed); nothing is written then.

    The check for an earlier row and the append happen under the evidence file's lock, so two runs cannot both write.
    """

    supports = check_supports(supports)
    document = sitting_outcome(spec)
    outcome = SittingOutcome(spec.task_id, _now(), str(document["media"]), document, supports)
    path = Path(records_path)
    writer = LearningRecordWriter(path)
    with evidence_file_lock(path):
        earlier = [row for row in read_outcomes(path) if row.task_id == spec.task_id]
        if earlier:
            same = all(row.fingerprint == outcome.fingerprint for row in earlier)
            if not same:
                raise OutcomeNotRecorded(
                    "an outcome for this sitting is already recorded with a different result; the evidence "
                    "file is append-only, so nothing was written"
                )
            note = (
                " (--supports was not applied: the row is already written)"
                if supports and supports != earlier[0].supports
                else ""
            )
            return RecordResult(
                UNCHANGED,
                earlier[0],
                f"already recorded, nothing written{note}: {describe(earlier[0].document)}",
            )
        if dry_run:
            return RecordResult(
                WOULD_RECORD, outcome, f"would record, nothing written: {describe(document)}"
            )
        if not _append(writer, outcome):
            raise OutcomeNotRecorded(
                "the Learning records file could not be written; nothing was recorded"
            )
    return RecordResult(RECORDED, outcome, f"recorded: {describe(document)}")
