"""REVIEW-LANES (LANES-F): the RG-170 result adapter ``review_scores``, a Rate-lane sitting's answers as review ratings.

A Rate-lane sitting (``src/app/phone_control/lane_ops.py``) is an ordinary RG-170 ``scores`` registration whose
``result`` names this adapter, the Learning records file and a small item index beside the registration. The index
says which bytes each item is (its SHA-256 and library id) and where the lane index lives; like the registration it
never leaves the PC.

Applying a submission writes one ``review_tab_feedback`` rating per item through ``revise_image_rating``, which builds
it with ``build_review_rating_record``, so phone scores and desktop ratings stay one authority. It is all or nothing:
a file whose bytes changed, or a rating this sitting already wrote with other scores, refuses the whole submission
before anything is written. Writing the same answers again changes nothing. The sitting is then finished in the lane
index, so its items leave the Rate lane (design D5).

A ``partial`` sitting (LEARNING-DAILY-TEN) takes what is answered: items may be left out, one already rated on the PC
(``rate_item``) keeps that rating, and a picture moved to the archive is still found. Its index is then ``closed``.

No image file is rewritten, nothing is queued, and nothing here uses Tk, the network or a GPU. The registration file
format is unchanged; this module adds only an adapter.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.learning.learning_record import LearningRecordWriter, evidence_file_lock
from src.review.archive import archived_location
from src.review.review_evidence import (
    RATING_KIND,
    file_sha256,
    normalize_digest,
    revise_image_rating,
)
from src.review.review_lanes import IMAGE_SUFFIXES, LaneIndex
from src.utils.atomic_io import atomic_write_bytes
from src.video.video_eval_rating_task import RatingConflict, RatingSpec, RatingSpecError

log = logging.getLogger(__name__)

ADAPTER = "review_scores"
#: The ``result`` paths the adapter needs: the Learning records file and the item index.
RESULT_PATHS = ("records", "index")
INDEX_SCHEMA = "stablenew.review-scores-index.v1"
#: Written on each rating row, so the sitting can tell its own rows (idempotence, ``is_rated``).
SCORES_TASK = "review_scores_task"
SCORES_ITEM = "review_scores_item"
SCORES = "review_scores"
#: On the rows of a sitting the application made by itself: which one, and that the owner gave the stars.
RATING_ORIGIN = "rating_origin"
RATED_BY = "rated_by"
#: The overall score is the rating; the rest are its subscores.
OVERALL = "overall"
#: Subscore -> the criteria it is made from. Anatomy is the worse of face and hands: a defect in either is one.
_SUBSCORES: Mapping[str, tuple[str, ...]] = {
    "anatomy": ("face", "hands"),
    "composition": ("composition",),
    "prompt_adherence": ("prompt_match",),
}
_INDEX_LIMIT = 256 * 1024


@dataclass(frozen=True)
class SittingItem:
    """One item of a sitting: its unit ids, the PC file, its SHA-256 and library id."""

    item_id: str
    clip_id: str
    path: Path
    sha256: str
    library_id: str
    #: Where the archive is, for a partial sitting: its picture may be deleted before it is rated.
    output_root: str = ""


def _index_document(spec: RatingSpec) -> dict[str, Any]:
    try:
        raw = spec.result_path("index").read_bytes()
        if len(raw) > _INDEX_LIMIT:
            raise ValueError("too large")
        document = json.loads(raw)
    except (OSError, ValueError, RecursionError) as error:
        # Type only: a message may carry a path.
        raise RatingConflict(
            "write_failed", f"the item index cannot be read ({type(error).__name__})"
        ) from error
    if not isinstance(document, dict) or document.get("schema") != INDEX_SCHEMA:
        raise RatingConflict("write_failed", "the item index is not a review scores index")
    if document.get("task_id") != spec.task_id or not isinstance(document.get("items"), dict):
        raise RatingConflict("write_failed", "the item index is for another sitting")
    return document


def sitting_items(spec: RatingSpec) -> list[SittingItem]:
    """Every unit of the sitting with the bytes it was registered for. Raises ``RatingConflict``."""

    document = _index_document(spec)
    entries = document["items"]
    found: list[SittingItem] = []
    for item in spec.items:
        entry = entries.get(item["item_id"])
        digest = normalize_digest(entry.get("sha256")) if isinstance(entry, dict) else ""
        if not digest or len(item["clips"]) != 1:
            raise RatingConflict(
                "write_failed", f"the item index has no picture for {item['item_id']}"
            )
        clip = item["clips"][0]
        found.append(
            SittingItem(
                item["item_id"],
                clip["clip_id"],
                spec.path(clip["path"]),
                digest,
                str(entry.get("library_id") or ""),
                str(document.get("output_root") or ""),
            )
        )
    return found


def locate(item: SittingItem) -> Path | None:
    """The item's file, or its archived copy; ``None`` when neither is there."""

    if item.path.is_file():
        return item.path
    return archived_location(item.path, output_root=item.output_root or None, digest=item.sha256)


def check_registration(spec: RatingSpec) -> None:
    """At registration: the index names every item. Raises ``RatingSpecError``."""

    try:
        sitting_items(spec)
    except RatingConflict as error:
        raise RatingSpecError(str(error)) from None


def check_identity(spec: RatingSpec) -> None:
    """Every item is still the bytes it was registered for, so a score never lands on other bytes."""

    for item in sitting_items(spec):
        path = (locate(item) if spec.partial else None) or item.path
        if file_sha256(path) != item.sha256:
            raise RatingConflict("clip_changed")


def _own_rows(records: Path, task_id: str) -> dict[str, Mapping[str, Any]]:
    """``item_id -> scores`` of the ratings this sitting already wrote (read-only)."""

    found: dict[str, Mapping[str, Any]] = {}
    if not records.is_file():
        return found
    needle = json.dumps(task_id)
    with records.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            if needle not in line or SCORES_TASK not in line:
                continue
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                continue
            metadata = row.get("metadata") if isinstance(row, dict) else None
            if not isinstance(metadata, dict) or metadata.get(SCORES_TASK) != task_id:
                continue
            if metadata.get("record_kind") != RATING_KIND:
                continue
            found[str(metadata.get(SCORES_ITEM) or "")] = {
                "scores": metadata.get(SCORES),
                "notes": metadata.get("user_notes", ""),
            }
    return found


def is_rated(spec: RatingSpec) -> bool:
    """Every item has a rating written by this sitting (applied before, or a restart after writing), or a partial
    sitting was closed with what it had."""

    try:
        if spec.partial and _index_document(spec).get("closed") is True:
            return True
        written = _own_rows(spec.result_path("records"), spec.task_id)
        return all(item.item_id in written for item in sitting_items(spec))
    except (OSError, RatingConflict):
        return False


def rated_items(spec: RatingSpec) -> frozenset[str]:
    """The items this sitting has already rated (read-only)."""

    return frozenset(_own_rows(spec.result_path("records"), spec.task_id))


def _scores(values: Mapping[str, Any]) -> dict[str, int]:
    return {name: int(value) for name, value in values.items()}


def subscores(scores: Mapping[str, int]) -> dict[str, int]:
    """The rating's subscores from the answered criteria; one with no answered criterion is left out."""

    found: dict[str, int] = {}
    for name, criteria in _SUBSCORES.items():
        answered = [scores[criterion] for criterion in criteria if criterion in scores]
        if answered:
            found[name] = min(answered)
    return found


def build_rating(item: SittingItem, task_id: str, scores: Mapping[str, int], notes: str) -> Any:
    """The ``review_tab_feedback`` record for one item (nothing is written).

    ``revise_image_rating`` reads the prompt and settings from the picture's own metadata, as a desktop rating does.
    A sitting answered with the overall score only is a basic rating.
    """

    if item.path.suffix.lower() not in IMAGE_SUFFIXES:
        # A sitting registered before clips were refused: never write a picture rating for video bytes.
        raise RatingConflict("write_failed", "a Rate sitting can only rate pictures")
    record = revise_image_rating(
        item.path,
        item.sha256,
        scores[OVERALL],
        notes,
        {"metadata": {"subscores": subscores(scores)}},
    )
    record.metadata[SCORES] = dict(scores)
    record.metadata[SCORES_TASK] = task_id
    record.metadata[SCORES_ITEM] = item.item_id
    return record


def _marked(record: Any, document: Mapping[str, Any]) -> Any:
    if document.get("origin"):
        record.metadata[RATING_ORIGIN] = str(document["origin"])
        record.metadata[RATED_BY] = "owner"
    return record


def _update_index(spec: RatingSpec, **changes: Any) -> None:
    write_index(spec.result_path("index"), {**_index_document(spec), **changes})


def close(spec: RatingSpec) -> None:
    """End a partial sitting with what is rated."""

    with evidence_file_lock(spec.result_path("records")):
        _update_index(spec, closed=True)


def _here(item: SittingItem) -> SittingItem | None:
    """The item at the place its bytes are now, or ``None`` when they are gone or changed."""

    path = locate(item)
    if path is None or file_sha256(path) != item.sha256:
        return None
    return replace(item, path=path)


def rate_item(spec: RatingSpec, item_id: str, scores: Mapping[str, int], notes: str) -> None:
    """One item of a partial sitting rated on the PC. Raises ``RatingConflict`` (nothing written) or ``OSError``."""

    known = {criterion["criterion_id"] for criterion in spec.criteria}
    if OVERALL not in scores or set(scores) - known or not set(scores.values()) <= {1, 2, 3, 4, 5}:
        raise RatingConflict("invalid_record")
    item = next((found for found in sitting_items(spec) if found.item_id == item_id), None)
    if item is None:
        raise RatingConflict("invalid_record")
    here = _here(item)
    if here is None:
        raise RatingConflict("clip_changed")
    records = spec.result_path("records")
    with evidence_file_lock(records):
        rated = rated_items(spec)
        if item_id in rated or is_rated(spec):
            raise RatingConflict("already_rated")
        note = " ".join(notes.split())[:1000]
        record = _marked(build_rating(here, spec.task_id, scores, note), _index_document(spec))
        if not LearningRecordWriter(records).append_record(record):
            raise OSError("the rating could not be written")
        # The publisher watches the index, so the phone soon shows the item as done.
        _update_index(spec, rated=sorted({*rated, item_id}))


def _apply_partial(spec: RatingSpec, answers: Mapping[tuple[str, str], Mapping[str, Any]]) -> None:
    records, document = spec.result_path("records"), _index_document(spec)
    with evidence_file_lock(records):
        rated = rated_items(spec)
        built = []
        for item in sitting_items(spec):
            answer = answers.get((item.item_id, item.clip_id))
            if answer is None or item.item_id in rated:
                continue
            here = _here(item)
            if here is None:
                log.warning("%s of %s is gone; its rating is left out", item.item_id, spec.task_id)
                continue
            scores, notes = _scores(answer["values"]), str(answer["notes"])
            built.append(_marked(build_rating(here, spec.task_id, scores, notes), document))
        writer = LearningRecordWriter(records)
        for record in built:
            if not writer.append_record(record):
                raise OSError(
                    "a rating could not be written"
                )  # the retry skips the rows already there
        close(spec)


def apply(spec: RatingSpec, answers: Mapping[tuple[str, str], Mapping[str, Any]]) -> None:
    """Write checked answers (``video_eval_rating_task._checked``) as review ratings, then finish the sitting.

    Raises ``RatingConflict`` with nothing written, or ``OSError`` for the caller to retry.
    """

    if spec.partial:
        _apply_partial(spec, answers)
        return
    items = sitting_items(spec)
    records = spec.result_path("records")
    lane_index = str(_index_document(spec).get("lane_index") or "")
    check_identity(spec)
    with evidence_file_lock(records):
        written = _own_rows(records, spec.task_id)
        pending = []
        for item in items:
            answer = answers[(item.item_id, item.clip_id)]
            scores = _scores(answer["values"])
            before = written.get(item.item_id)
            if before is not None:
                if before.get("scores") != scores:
                    raise RatingConflict("already_rated")
                continue
            pending.append((item, scores, str(answer["notes"])))
        # Built before the first write, so a picture that cannot be read refuses the whole submission.
        built = [build_rating(item, spec.task_id, scores, notes) for item, scores, notes in pending]
        writer = LearningRecordWriter(records)
        for record in built:
            if not writer.append_record(record):
                # A partial write is completed by the retry: rows already written are recognised and skipped.
                raise OSError("a rating could not be written")
    if lane_index:
        try:
            LaneIndex(Path(lane_index)).finish_sitting(spec.task_id, datetime.now(UTC))
        except sqlite3.Error as error:
            raise OSError("the lane index could not be updated") from error


def index_document(
    task_id: str, items: Sequence[SittingItem], lane_index: Path | None
) -> dict[str, Any]:
    return {
        "schema": INDEX_SCHEMA,
        "task_id": task_id,
        "lane_index": str(lane_index) if lane_index is not None else "",
        "items": {
            item.item_id: {"sha256": item.sha256, "library_id": item.library_id} for item in items
        },
    }


def write_index(path: Path, document: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(path, (json.dumps(dict(document), indent=1) + "\n").encode("utf-8"))


__all__ = [
    "ADAPTER",
    "INDEX_SCHEMA",
    "OVERALL",
    "RESULT_PATHS",
    "SCORES",
    "SCORES_ITEM",
    "SCORES_TASK",
    "SittingItem",
    "apply",
    "build_rating",
    "check_identity",
    "check_registration",
    "close",
    "index_document",
    "is_rated",
    "locate",
    "rate_item",
    "rated_items",
    "sitting_items",
    "subscores",
    "write_index",
]
