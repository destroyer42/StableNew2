"""Rating a clip from the PC's Review tab: the phone's four questions, in the phone's one store.

There is no second table: a rating is the ``video_clip_review`` row a Keep or Delete on the phone writes
(``clip_review``). Everything here is blocking file work; run it off the Tk thread.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.learning.learning_record import LearningRecordWriter
from src.review.clip_job import clip_decision_job
from src.review.clip_review import (
    ACTION_OUTCOME_OF,
    WIRE_VERSION,
    SavedClipRating,
    parse_clip_review,
    read_clip_reviews,
    save_clip_review,
    says_what_is_current,
    video_of_job_reader,
)
from src.review.output_info import OutputDescriber
from src.review.review_evidence import file_sha256

#: ``(category, its name, its answers)`` in the phone's order and words (``core/clipratings.js``).
QUESTIONS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("motion", "Motion", ("good", "bad")),
    ("action", "Action", ("yes", "partly", "no")),
    ("prompt", "Prompt", ("good", "bad")),
    ("identity", "Same person", ("good", "bad")),
)
_ACTION_ANSWER = {stored: answer for answer, stored in ACTION_OUTCOME_OF.items()}

CLIP_CHANGED = "The clip is gone or was changed since it was shown. Open it again."


class ClipRatingError(Exception):
    """Nothing was written; the text can be shown as it is."""


@dataclass(frozen=True)
class ClipToRate:
    """What the rating window opens with: the clip's bytes, what was said before, and whether a picture started it."""

    path: Path
    digest: str
    answers: Mapping[str, str] = field(default_factory=dict)
    has_source: bool = False


def _digest(path: Path) -> str:
    digest = file_sha256(path)
    if digest is None:
        raise ClipRatingError(CLIP_CHANGED)
    return digest


def _current(records_path: Path, digest: str) -> SavedClipRating | None:
    rows = [
        row for row in read_clip_reviews(records_path).values() if row.artifact_sha256 == digest
    ]
    return max(rows, key=lambda row: row.revision, default=None)


def read_clip_to_rate(path: Path, records_path: Path, repository: Any) -> ClipToRate:
    digest = _digest(path)
    current = _current(records_path, digest)
    answers = {
        name: _ACTION_ANSWER[value] if name == "action" else value
        for name, value in (current.categories if current is not None else {}).items()
    }
    info = OutputDescriber(repository).describe(path, kind="video")
    return ClipToRate(path, digest, answers, info.get("source_image") is True)


def save_clip_rating(
    writer: LearningRecordWriter, clip: ClipToRate, answers: Mapping[str, str], repository: Any
) -> bool:
    """Append the clip's next rating; ``False`` when it already says this. No answer at all takes the rating away.
    The group a phone put it in stays."""

    if _digest(clip.path) != clip.digest:
        raise ClipRatingError(CLIP_CHANGED)
    wire: dict[str, Any] = {"v": WIRE_VERSION, **{k: v for k, v in answers.items() if v}}
    current = _current(writer.records_path, clip.digest)
    if current is not None:
        if current.group:
            wire["group"] = current.group
        if current.best is not None:
            wire["best"] = current.best
        if current.group_size is not None:
            wire["group_size"] = current.group_size
    review = parse_clip_review(wire)
    if not review.says_something and (current is None or not current.categories):
        raise ClipRatingError("Choose at least one answer.")
    if says_what_is_current(writer.records_path, clip.digest, review):
        return False
    save_clip_review(
        writer,
        review,
        job_id=clip_decision_job(clip.path, repository=repository),
        artifact_sha256=clip.digest,
        decision_record_id=f"desk-{uuid.uuid4().hex}",
        video_of_job=video_of_job_reader(lambda: repository),
    )
    return True


__all__ = [
    "CLIP_CHANGED",
    "QUESTIONS",
    "ClipRatingError",
    "ClipToRate",
    "read_clip_to_rate",
    "save_clip_rating",
]
