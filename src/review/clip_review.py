"""CLIP-REVIEW (CR-1): what the owner rated about one finished clip, and the Learning rows that keep it.

Design: ``docs/work_packages/CLIP-REVIEW_design.md`` section 5. The ratings arrive inside an ordinary Keep or Delete as
``decision.clip_review``. The PC checks them against closed sets and appends a ``video_clip_review`` row beside the
unchanged ``review_disposition`` row, through ``LearningRecordWriter``, to the one ``learning_records.jsonl``.

The rows are isolated from image Learning the way ``src/learning/video_quality_review.py`` rows are: a kind
``RecommendationEngine`` ignores, everything under ``metadata.clip_review``, and none of the keys image readers use
(``user_rating``, ``image_path``, a top-level ``artifact_sha256``, ``source_job_id``). They are observational (rated
while seeing the model, ``blind`` is false) and set no default.

A row is keyed by ``(job_id, artifact_sha256)``. A later decision appends a higher ``revision``; reading takes the
latest valid one and older lines stay. Unset categories are absent, never "good". ``decision_record_id`` is the outbox
record the ratings came in, which is also what the disposition row's ``review_gateway_receipt`` names; a record already
written appends nothing again.

``rated_at`` says when the owner gave the answers (a decision may be applied hours later), so the later of the PC's and
the phone's answers stands whichever is written last. A row with no categories takes an earlier rating away.
"""

from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.learning.learning_record import LearningRecord, LearningRecordWriter, evidence_file_lock
from src.learning.record_store import rows_of_kind
from src.utils import review_gateway_flags as gateway_flags

log = logging.getLogger(__name__)

RECORD_KIND = "video_clip_review"
REVIEW_KEY = "clip_review"
#: The gateway feature that takes ``decision.clip_review``; also the member of the ``review_lists`` section by which
#: this PC tells a phone that it takes them (an older PC refuses a decision carrying a member it does not know).
FEATURE = gateway_flags.CLIP_RATINGS
WIRE_VERSION = 1
MAX_GROUP_SIZE = 6

GOOD_BAD = frozenset({"good", "bad"})
#: The wire's Action answers in the existing video vocabulary (``video_quality_review.ACTION_OUTCOMES``).
ACTION_OUTCOME_OF: Mapping[str, str] = {
    "yes": "achieved",
    "partly": "partially_achieved",
    "no": "not_achieved",
}
#: The closed value set of each category on the wire.
CATEGORY_VALUES: Mapping[str, frozenset[str]] = {
    "motion": GOOD_BAD,
    "action": frozenset(ACTION_OUTCOME_OF),
    "prompt": GOOD_BAD,
    "identity": GOOD_BAD,
}
#: Design 5.3: the Delete reason a category marked bad stands for. Action has none.
REASON_OF_BAD: Mapping[str, str] = {
    "motion": "bad_motion",
    "prompt": "prompt",
    "identity": "identity_drift",
}

_MEMBERS = frozenset({"v", "group", "best", "group_size", *CATEGORY_VALUES})
_GROUP = re.compile(r"[0-9a-f]{16}")
_SHA256 = re.compile(r"[0-9a-f]{64}")

#: ``job_id -> (engine, workflow_id)``.
VideoOfJob = Callable[[str], tuple[str, str]]


@dataclass(frozen=True)
class ClipReview:
    """A checked ``decision.clip_review``. Anything the owner did not set is empty or ``None``."""

    #: ``(category, wire value)`` of the categories that were set, in the order of ``CATEGORY_VALUES``.
    ratings: tuple[tuple[str, str], ...] = ()
    group: str = ""
    best: bool | None = None
    group_size: int | None = None

    @property
    def says_something(self) -> bool:
        """Whether there is anything to record besides the version."""

        return bool(self.ratings or self.group) or (self.best, self.group_size) != (None, None)

    def categories(self) -> dict[str, str]:
        """The set categories as stored: Action in the video vocabulary, the others ``good`` or ``bad``."""

        return {
            name: ACTION_OUTCOME_OF[value] if name == "action" else value
            for name, value in self.ratings
        }

    def delete_reasons(self) -> tuple[str, ...]:
        return tuple(
            REASON_OF_BAD[name]
            for name, value in self.ratings
            if value == "bad" and name in REASON_OF_BAD
        )


def _one_of(value: Any, allowed: frozenset[str]) -> bool:
    return isinstance(value, str) and value in allowed


def _group_size(value: Any) -> bool:
    return type(value) is int and 1 <= value <= MAX_GROUP_SIZE


def _group_id(value: Any) -> bool:
    return isinstance(value, str) and _GROUP.fullmatch(value) is not None


def parse_clip_review(value: Any) -> ClipReview:
    """The wire member, checked. Raises ``ValueError`` for anything outside the closed sets."""

    if not isinstance(value, dict) or not set(value) <= _MEMBERS:
        raise ValueError("clip_review")
    if type(value.get("v")) is not int or value["v"] != WIRE_VERSION:
        raise ValueError("clip_review version")
    ratings = []
    for name, allowed in CATEGORY_VALUES.items():
        if name in value:
            if not _one_of(value[name], allowed):
                raise ValueError(f"clip_review {name}")
            ratings.append((name, value[name]))
    if "group" in value and not _group_id(value["group"]):
        raise ValueError("clip_review group")
    if "best" in value and type(value["best"]) is not bool:
        raise ValueError("clip_review best")
    if "group_size" in value and not _group_size(value["group_size"]):
        raise ValueError("clip_review group_size")
    return ClipReview(
        tuple(ratings), value.get("group", ""), value.get("best"), value.get("group_size")
    )


@dataclass(frozen=True)
class SavedClipRating:
    """One valid stored row; ``categories`` is in the stored vocabulary."""

    job_id: str
    artifact_sha256: str
    revision: int
    decision_record_id: str
    categories: Mapping[str, str] = field(default_factory=dict)
    engine: str = ""
    workflow_id: str = ""
    group: str = ""
    best: bool | None = None
    group_size: int | None = None
    #: When the answers were given (UTC, ISO 8601); for a row from before this was kept, when it was written.
    rated_at: str = ""

    def said(self) -> tuple[Any, ...]:
        return (dict(self.categories), self.group, self.best, self.group_size)


_STORED_VALUES: Mapping[str, frozenset[str]] = {
    **CATEGORY_VALUES,
    "action": frozenset(ACTION_OUTCOME_OF.values()),
}


def moment(text: str) -> datetime | None:
    """A stored time; one without a zone is UTC."""

    try:
        found = datetime.fromisoformat(text)
    except ValueError:
        return None
    return found if found.tzinfo else found.replace(tzinfo=UTC)


def _saved(payload: Any, written_at: Any = "") -> SavedClipRating | None:
    """A stored payload, or ``None`` when it is not a valid one (an earlier valid revision then stands)."""

    if not isinstance(payload, dict):
        return None
    names = ("job_id", "artifact_sha256", "engine", "workflow_id", "decision_record_id")
    if not all(isinstance(payload.get(name), str) for name in names):
        return None
    texts: dict[str, str] = {name: payload[name] for name in names}
    categories = payload.get("categories")
    revision = payload.get("revision")
    if (
        not _SHA256.fullmatch(texts["artifact_sha256"])
        or type(revision) is not int
        or revision < 1
        or payload.get("blind") is not False
        or not isinstance(categories, dict)
        or not all(
            name in _STORED_VALUES and _one_of(value, _STORED_VALUES[name])
            for name, value in categories.items()
        )
        or ("group" in payload and not _group_id(payload["group"]))
        or ("best" in payload and type(payload["best"]) is not bool)
        or ("group_size" in payload and not _group_size(payload["group_size"]))
    ):
        return None
    return SavedClipRating(
        job_id=texts["job_id"],
        artifact_sha256=texts["artifact_sha256"],
        engine=texts["engine"],
        workflow_id=texts["workflow_id"],
        decision_record_id=texts["decision_record_id"],
        revision=revision,
        categories=dict(categories),
        group=payload.get("group", ""),
        best=payload.get("best"),
        group_size=payload.get("group_size"),
        rated_at=str(payload.get("rated_at") or written_at or ""),
    )


def _stored(records_path: Path) -> Iterator[SavedClipRating]:
    """Every valid row, in file order. An unreadable file raises ``OSError``; a missing one is empty."""

    try:
        for row in rows_of_kind(records_path, (RECORD_KIND,)):
            found = _saved(row["metadata"].get(REVIEW_KEY), row.get("timestamp"))
            if found is not None:
                yield found
    except FileNotFoundError:
        return


def _of_bytes(records_path: Path, artifact_sha256: str) -> list[SavedClipRating]:
    return [row for row in _stored(records_path) if row.artifact_sha256 == artifact_sha256]


def _latest(rows: list[SavedClipRating]) -> SavedClipRating | None:
    """The highest revision; of equal ones the later line."""

    return max(reversed(rows), key=lambda row: row.revision, default=None)


def read_clip_reviews(records_path: str | Path) -> dict[tuple[str, str], SavedClipRating]:
    """The current rating of each rated clip, by ``(job_id, artifact_sha256)``: its latest valid revision.

    A row saved while the clip's job was unknown is replaced by a later one that names it, so a clip counts once.
    """

    found: dict[tuple[str, str], SavedClipRating] = {}
    for row in _stored(Path(records_path)):
        key = (row.job_id, row.artifact_sha256)
        current = found.get(key)
        if current is None or row.revision >= current.revision:
            found[key] = row
    for job_id, digest in [key for key in found if key[0]]:
        unnamed = found.get(("", digest))
        if unnamed is not None and found[(job_id, digest)].revision > unnamed.revision:
            del found[("", digest)]
    return found


def says_what_is_current(
    records_path: str | Path, artifact_sha256: str, review: ClipReview
) -> bool:
    """Whether the current rating of these bytes already says exactly this; an empty one takes ratings away."""

    current = _latest(_of_bytes(Path(records_path), artifact_sha256))
    if not review.says_something:
        return current is None or not current.categories
    return current is not None and current.said() == (
        review.categories(),
        review.group,
        review.best,
        review.group_size,
    )


def _video(video_of_job: VideoOfJob | None, job_id: str) -> tuple[str, str]:
    """Best effort: ratings are never held back because the job could not be read."""

    if video_of_job is None or not job_id:
        return "", ""
    try:
        return video_of_job(job_id)
    except Exception as error:  # noqa: BLE001 - CR-5 shows such a row as an unknown engine
        log.debug("A rated clip's job could not be read (%s)", type(error).__name__)
        return "", ""


def _clear_other_bests(
    writer: LearningRecordWriter,
    group: str,
    winner_sha256: str,
    winner_job_id: str,
    decision_record_id: str,
) -> list[SavedClipRating]:
    """Append a revision with ``best: false`` for every other clip of ``group`` whose current rating is the Best.

    Called under the evidence file's lock. The clip's other ratings are copied unchanged; the row names the Best that
    replaced it (``best_cleared_by``) and takes its own record id, so reading shows when and why the mark moved and
    the original rows stay. Raises ``OSError`` when a row was not confirmed saved."""

    cleared: list[SavedClipRating] = []
    for key, row in read_clip_reviews(writer.records_path).items():
        if row.group != group or row.best is not True or row.artifact_sha256 == winner_sha256:
            continue
        payload: dict[str, Any] = {
            "job_id": row.job_id,
            "artifact_sha256": row.artifact_sha256,
            "engine": row.engine,
            "workflow_id": row.workflow_id,
            "categories": dict(row.categories),
            "blind": False,
            "decision_record_id": f"{decision_record_id}#best-moved:{row.artifact_sha256[:16]}",
            "revision": row.revision + 1,
            "group": group,
            "best": False,
            "best_cleared_by": {"artifact_sha256": winner_sha256, "job_id": winner_job_id},
            "rated_at": row.rated_at,
        }
        if row.group_size is not None:
            payload["group_size"] = row.group_size
        record = LearningRecord.from_pipeline_context(
            base_config={},
            variant_configs=[],
            randomizer_mode=RECORD_KIND,
            metadata={"record_kind": RECORD_KIND, REVIEW_KEY: payload},
        )
        record.run_id = f"clip-review-{uuid.uuid4().hex}"
        if not writer.append_record(record):
            raise OSError("The clip rating was not confirmed saved.")
        saved = _saved(payload)
        if saved is not None:
            cleared.append(saved)
        log.info("The Best of clip group %s moved from job %s", group, key[0] or "(unknown)")
    return cleared


@dataclass(frozen=True)
class _Next:
    """What the clip's next row says; ``categories`` is in the stored vocabulary."""

    categories: Mapping[str, str]
    group: str
    best: bool | None
    group_size: int | None
    rated_at: datetime


def _next_row(review: ClipReview, latest: SavedClipRating | None, given: datetime) -> _Next | None:
    """The next row, or ``None`` when nothing would change what stands."""

    said = _Next(review.categories(), review.group, review.best, review.group_size, given)
    if latest is None:
        return said if review.says_something else None
    before = moment(latest.rated_at)
    if before is not None and before > given:  # rated again since, on the other side: that stands
        if not review.group:
            return None
        return replace(said, categories=latest.categories, rated_at=before)
    if review.says_something:
        return said
    if not latest.categories:
        return None
    return _Next({}, latest.group, latest.best, latest.group_size, given)


def save_clip_review(
    writer: LearningRecordWriter,
    review: ClipReview,
    *,
    job_id: str,
    artifact_sha256: str,
    decision_record_id: str,
    video_of_job: VideoOfJob | None = None,
    given_at: datetime | None = None,
) -> SavedClipRating | None:
    """Append the clip's next revision. ``None`` when there is nothing to record or this record is already saved.

    ``given_at`` is when the owner answered (now, when not said). A review with nothing set takes the clip's ratings
    away and leaves its group. An answer older than the one that stands changes no rating.

    Raises ``OSError`` when the file cannot be read or the row was not confirmed saved.
    """

    given = given_at or datetime.now(UTC)
    if not _SHA256.fullmatch(artifact_sha256):
        raise ValueError("A clip rating needs the SHA-256 of the clip's bytes.")
    # Revision and append under the evidence file's lock, so two saves cannot take the same number.
    with evidence_file_lock(writer.records_path):
        rows = _of_bytes(writer.records_path, artifact_sha256)
        if any(row.decision_record_id == decision_record_id for row in rows):
            return None
        latest = _latest(rows)
        row = _next_row(review, latest, given)
        if row is None:
            return None
        if review.group and review.best is True:
            # CR-3: one Best per group. The later Best applied wins; the earlier ones are cleared first, so a
            # retry after a failed append still ends with one Best.
            _clear_other_bests(writer, review.group, artifact_sha256, job_id, decision_record_id)
        if not job_id and latest is not None:
            job_id = latest.job_id
        engine, workflow_id = _video(video_of_job, job_id)
        payload: dict[str, Any] = {
            "job_id": job_id,
            "artifact_sha256": artifact_sha256,
            "engine": engine,
            "workflow_id": workflow_id,
            "categories": dict(row.categories),
            "blind": False,
            "decision_record_id": decision_record_id,
            "revision": latest.revision + 1 if latest is not None else 1,
            "rated_at": row.rated_at.astimezone(UTC).isoformat(),
        }
        if row.group:
            payload["group"] = row.group
        if row.best is not None:
            payload["best"] = row.best
        if row.group_size is not None:
            payload["group_size"] = row.group_size
        record = LearningRecord.from_pipeline_context(
            base_config={},
            variant_configs=[],
            randomizer_mode=RECORD_KIND,
            metadata={"record_kind": RECORD_KIND, REVIEW_KEY: payload},
        )
        record.run_id = f"clip-review-{uuid.uuid4().hex}"
        if not writer.append_record(record):
            raise OSError("The clip rating was not confirmed saved.")
    return _saved(payload)


def video_of_job_reader(repository: Callable[[], Any]) -> VideoOfJob:
    """``(engine, workflow_id)`` of a job, looked up by id, as the keep-rates clip table names them."""

    def read(job_id: str) -> tuple[str, str]:
        from src.learning.decision_rates import job_facts
        from src.queue.job_repository import JobRepository

        path = getattr(repository(), "path", None)
        if path is None:
            return "", ""
        snapshot = JobRepository.read_snapshots_for_jobs(path, [job_id]).get(job_id)
        if snapshot is None:
            return "", ""
        facts = job_facts(snapshot)
        return facts.engine, facts.workflow

    return read


__all__ = [
    "ACTION_OUTCOME_OF",
    "CATEGORY_VALUES",
    "FEATURE",
    "MAX_GROUP_SIZE",
    "REASON_OF_BAD",
    "RECORD_KIND",
    "REVIEW_KEY",
    "WIRE_VERSION",
    "ClipReview",
    "SavedClipRating",
    "VideoOfJob",
    "moment",
    "parse_clip_review",
    "read_clip_reviews",
    "save_clip_review",
    "says_what_is_current",
    "video_of_job_reader",
]
