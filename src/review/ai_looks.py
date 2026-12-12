"""What the worker's vision model said about a picture, and who may read it when (SMART-REVIEW-200, slice SR200-5).

Design: ``docs/work_packages/SMART-REVIEW-200_vision_review_preview.md`` sections 5.3 and 9. One ``ai_look`` row is
appended to the evidence file per answer: the picture's SHA-256 (of the file on this PC, the digest the owner's decision
rows carry), the arm, the model's name and digest, a closed outcome, the verdict with its categories and regions, the
latency, and whether it is held back. No prompt, picture, path, file name, job id or free text, and none of the keys a
rating reader looks for, so no reader counts the row as a rating, a decision or Learning evidence.

**Held back (owner decision OD-4).** A fixed 25% of pictures, decided only by the picture's own digest, keep their answer
hidden until the owner has rated that picture. Only those answers can measure how right the model is; an answer the owner
saw first could have led the rating.

:func:`look_for` is the one read API for the phone and the desktop. It never gives the content of a held-back answer
before the rating exists, and a refusal or an error is never reported as clean. The answer is advice: nothing here
reorders, hides, tags, moves or rates a picture.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.ai_assist.image_review import (
    CATEGORIES,
    MAX_ANSWER_FINDINGS,
    REGIONS,
    SUBJECT_COUNTS,
    VERDICT_CLEAN,
    VERDICT_DEFECTIVE,
    VERDICTS,
)
from src.learning.learning_paths import get_learning_records_path
from src.learning.learning_record import (
    AI_LOOK_KIND,
    LearningRecord,
    LearningRecordWriter,
    evidence_file_lock,
)
from src.review.review_evidence import IDENTITY_DIGEST, EvidenceIndex, normalize_digest

LOOK_KEY = "ai_look"
LOOK_VERSION = 1

#: Which model answered: the default vision model on the worker, or the uncensored one after the default declined (OD-6).
ARM_DEFAULT = "worker_default"
ARM_UNCENSORED = "worker_uncensored"
ARMS = (ARM_DEFAULT, ARM_UNCENSORED)

#: The one outcome that carries an answer. Every other outcome is "no suggestion" and says why; none of them is "clean".
OUTCOME_SUGGESTION = "suggestion"
OUTCOME_DECLINED = "declined"
OUTCOME_IMAGE_UNREADABLE = "image_unreadable"
OUTCOME_MALFORMED = "malformed"
OUTCOME_TIMEOUT = "timeout"
OUTCOME_FAILED = "failed"
OUTCOMES = (
    OUTCOME_SUGGESTION,
    OUTCOME_DECLINED,
    OUTCOME_IMAGE_UNREADABLE,
    OUTCOME_MALFORMED,
    OUTCOME_TIMEOUT,
    OUTCOME_FAILED,
)

HELD_BACK_PERCENT = 25

#: What :func:`look_for` can answer.
NOT_LOOKED = "not_looked"
HELD_BACK = "held_back"
SUGGESTION = "suggestion"
NO_SUGGESTION = "no_suggestion"

_MAX_MODEL_NAME = 80
_MODEL_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._:/-")


def is_held_back(file_sha256: str) -> bool:
    """Whether this picture's answer stays hidden until it is rated: a fixed share, decided only by the digest."""

    digest = normalize_digest(file_sha256)
    if not digest:
        raise ValueError("a picture's SHA-256 is required")
    return int(digest[:8], 16) % 100 < HELD_BACK_PERCENT


def utc_now() -> str:
    """Sub-second UTC time, in the form of a decision row's ``decided_at`` so the two can be ordered."""

    return datetime.now(UTC).replace(tzinfo=None).isoformat(timespec="microseconds")


@dataclass(frozen=True, slots=True)
class AiLook:
    """One answer about one picture. Digests, closed values and a model's public name only; anything else is refused."""

    file_sha256: str
    arm: str
    model_name: str
    model_digest: str
    outcome: str
    latency_ms: int
    looked_at: str
    verdict: str = ""
    #: ``(category, region)`` of each defect named.
    findings: tuple[tuple[str, str], ...] = ()
    subject_count: str = ""

    def __post_init__(self) -> None:
        if normalize_digest(self.file_sha256) != self.file_sha256 or not self.file_sha256:
            raise ValueError("invalid picture digest")
        if self.arm not in ARMS or self.outcome not in OUTCOMES:
            raise ValueError("invalid arm or outcome")
        name_ok = isinstance(self.model_name, str) and 0 < len(self.model_name) <= _MAX_MODEL_NAME
        if not name_ok or not set(self.model_name) <= _MODEL_CHARS:
            raise ValueError("invalid model name")
        if normalize_digest(self.model_digest) != self.model_digest or not self.model_digest:
            raise ValueError("invalid model digest")
        if type(self.latency_ms) is not int or self.latency_ms < 0:
            raise ValueError("invalid latency")
        datetime.fromisoformat(self.looked_at)
        if self.outcome != OUTCOME_SUGGESTION:
            if self.verdict or self.findings or self.subject_count:
                raise ValueError("only a suggestion has a verdict")
            return
        if self.verdict not in VERDICTS or self.subject_count not in ("", *SUBJECT_COUNTS):
            raise ValueError("invalid verdict or subject count")
        if len(self.findings) > MAX_ANSWER_FINDINGS or any(
            category not in CATEGORIES or region not in REGIONS
            for category, region in self.findings
        ):
            raise ValueError("invalid findings")
        if bool(self.findings) != (self.verdict == VERDICT_DEFECTIVE):
            raise ValueError("the findings do not match the verdict")

    @property
    def held_back(self) -> bool:
        return is_held_back(self.file_sha256)

    @property
    def key(self) -> tuple[str, str]:
        return self.file_sha256, self.arm

    def payload(self) -> dict[str, Any]:
        found: dict[str, Any] = {
            "v": LOOK_VERSION,
            "file_sha256": self.file_sha256,
            "arm": self.arm,
            "model_name": self.model_name,
            "model_digest": self.model_digest,
            "outcome": self.outcome,
            "latency_ms": self.latency_ms,
            "looked_at": self.looked_at,
            "held_back": self.held_back,
        }
        if self.outcome == OUTCOME_SUGGESTION:
            found["verdict"] = self.verdict
            found["findings"] = [list(finding) for finding in self.findings]
            found["subject_count"] = self.subject_count
        return found


def _parsed(payload: Any) -> AiLook | None:
    """The look a stored row holds, checked as strictly as a new one; ``None`` for anything else."""

    if not isinstance(payload, Mapping) or payload.get("v") != LOOK_VERSION:
        return None
    try:
        findings = payload.get("findings", [])
        look = AiLook(
            file_sha256=payload["file_sha256"],
            arm=payload["arm"],
            model_name=payload["model_name"],
            model_digest=payload["model_digest"],
            outcome=payload["outcome"],
            latency_ms=payload["latency_ms"],
            looked_at=payload["looked_at"],
            verdict=payload.get("verdict", ""),
            findings=tuple((category, region) for category, region in findings),
            subject_count=payload.get("subject_count", ""),
        )
    except (KeyError, TypeError, ValueError):
        return None
    # The share was fixed when the row was written; a row that disagrees was not written by this rule.
    return look if payload.get("held_back") is look.held_back else None


def iter_looks(records_path: str | os.PathLike[str]) -> Iterator[AiLook]:
    """Every valid look row, oldest first. Read-only; a missing file holds none. Raises ``OSError`` when unreadable."""

    marker = f'"{AI_LOOK_KIND}"'
    try:
        stream = open(records_path, encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return
    with stream:
        for line in stream:
            if marker not in line:
                continue  # cheap prefilter: most lines are large image records that are never parsed
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                continue
            metadata = row.get("metadata") if isinstance(row, dict) else None
            if not isinstance(metadata, dict) or metadata.get("record_kind") != AI_LOOK_KIND:
                continue
            look = _parsed(metadata.get(LOOK_KEY))
            if look is not None:
                yield look


def read_looks(records_path: str | os.PathLike[str]) -> dict[tuple[str, str], AiLook]:
    """The look of each ``(picture digest, arm)``; the first row for a key stands."""

    found: dict[tuple[str, str], AiLook] = {}
    for look in iter_looks(records_path):
        found.setdefault(look.key, look)
    return found


def _record(look: AiLook) -> LearningRecord:
    # No primary model or settings, no source, image_path, artifact_sha256 or user_rating: not evidence about a recipe.
    return LearningRecord(
        run_id=f"ai-look-{uuid.uuid4().hex}",
        timestamp=look.looked_at[:19],
        base_config={},
        variant_configs=[],
        randomizer_mode="",
        randomizer_plan_size=0,
        primary_model="",
        primary_sampler="",
        primary_scheduler="",
        primary_steps=0,
        primary_cfg_scale=0.0,
        metadata={"record_kind": AI_LOOK_KIND, LOOK_KEY: look.payload()},
    )


def append_look(records_path: str | os.PathLike[str], look: AiLook) -> bool:
    """Append one answer; ``False`` when this picture already has one from that arm. Raises ``OSError`` when the row was
    not confirmed saved."""

    writer = LearningRecordWriter(records_path)
    with evidence_file_lock(writer.records_path):
        if look.key in read_looks(writer.records_path):
            return False
        if writer.append_record(_record(look)) is False:
            raise OSError("An AI look was not confirmed saved.")
    return True


def is_rated(evidence: EvidenceIndex, file_sha256: str) -> bool:
    """Whether the owner has rated these bytes: a Keep, Discard or Rework decision, or a star rating. A picture put off
    ("Later") or a decision taken back is not rated."""

    decision = evidence.disposition("", file_sha256)
    if decision.disposition and decision.identity == IDENTITY_DIGEST:
        return True
    rating = evidence.rating("", file_sha256)
    return rating.row is not None and rating.identity == IDENTITY_DIGEST


@dataclass(frozen=True, slots=True)
class LookView:
    """What a surface may show about one picture.

    ``status`` is ``not_looked``, ``held_back``, ``suggestion`` or ``no_suggestion``. Only ``suggestion`` fills
    ``verdict``, ``findings`` and ``subject_count``; only ``no_suggestion`` fills ``reason`` (one of ``OUTCOMES``). A
    ``held_back`` view says nothing about the answer, not even whether there was one."""

    status: str
    reason: str = ""
    verdict: str = ""
    findings: tuple[tuple[str, str], ...] = ()
    subject_count: str = ""
    arm: str = ""
    looked_at: str = ""

    @property
    def clean(self) -> bool:
        """The model answered and named no defect. Never true for a refusal, an error or a hidden answer."""

        return self.status == SUGGESTION and self.verdict == VERDICT_CLEAN


class LookIndex:
    """The looks and the owner's ratings, read once: use this for a list of pictures."""

    def __init__(self, looks: Iterable[AiLook], evidence: EvidenceIndex) -> None:
        self._evidence = evidence
        self._looks: dict[str, dict[str, AiLook]] = {}
        for look in looks:
            self._looks.setdefault(look.file_sha256, {}).setdefault(look.arm, look)

    @classmethod
    def read(cls, records_path: str | os.PathLike[str] | None = None) -> LookIndex:
        path = Path(records_path or get_learning_records_path(create_parent=False))
        # The ratings are read after the looks, so a rating made in between can only reveal more, never be missed.
        looks = list(iter_looks(path))
        return cls(looks, EvidenceIndex.read(path, strict_io=True))

    def look_for(self, file_sha256: str) -> LookView:
        digest = normalize_digest(file_sha256)
        looks = self._looks.get(digest) if digest else None
        if not looks:
            return LookView(NOT_LOOKED)
        if is_held_back(digest) and not is_rated(self._evidence, digest):
            return LookView(HELD_BACK)
        # The uncensored model is asked only after the default one declined, so its word is the later one.
        look = looks.get(ARM_UNCENSORED) or looks[ARM_DEFAULT]
        if look.outcome != OUTCOME_SUGGESTION:
            return LookView(
                NO_SUGGESTION, reason=look.outcome, arm=look.arm, looked_at=look.looked_at
            )
        return LookView(
            SUGGESTION,
            verdict=look.verdict,
            findings=look.findings,
            subject_count=look.subject_count,
            arm=look.arm,
            looked_at=look.looked_at,
        )


def look_for(file_sha256: str, records_path: str | os.PathLike[str] | None = None) -> LookView:
    """What may be shown about the picture whose file on this PC has this SHA-256 (``SyncLedger.file_digest`` gives it for
    a picture the phone knows by its sent bytes).

    Reads the records file, so call it off the GUI thread; for many pictures read one :class:`LookIndex`. Raises
    ``OSError`` when the records exist but cannot be read: unknown is never reported as an answer."""

    return LookIndex.read(records_path).look_for(file_sha256)


__all__ = [
    "ARMS",
    "ARM_DEFAULT",
    "ARM_UNCENSORED",
    "HELD_BACK",
    "HELD_BACK_PERCENT",
    "LOOK_KEY",
    "LOOK_VERSION",
    "NOT_LOOKED",
    "NO_SUGGESTION",
    "OUTCOMES",
    "OUTCOME_DECLINED",
    "OUTCOME_FAILED",
    "OUTCOME_IMAGE_UNREADABLE",
    "OUTCOME_MALFORMED",
    "OUTCOME_SUGGESTION",
    "OUTCOME_TIMEOUT",
    "SUGGESTION",
    "AiLook",
    "LookIndex",
    "LookView",
    "append_look",
    "is_held_back",
    "is_rated",
    "iter_looks",
    "look_for",
    "read_looks",
    "utc_now",
]
