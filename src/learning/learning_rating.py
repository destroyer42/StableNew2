"""PHONE-CONTROL P6: the RG-170 result adapter ``learning_rating``, a phone test's blind scores as Learning ratings.

When a Learning test started from the phone has finished (``src/app/phone_control/learning.py``), the PC registers an
ordinary RG-170 ``scores`` sitting over its pictures, shuffled, with the value each was made with kept out of what the
phone is sent. Its ``result`` names this adapter, the Learning records file, a small item index and the reveal key.
The index says which experiment the sitting is about, where the Experiment Library is, and for each item its picture
(the path the experiment recorded and its SHA-256). Like the registration it never leaves the PC.

Applying a submission writes each Overall score through Learning's own ``LearningController.record_rating`` on the
saved experiment, so the record is the one a desktop Save Rating writes (frozen snapshot, executed configuration,
seed read-back) and the Learning tab, recommendations and LEARN-JOIN read it as any other. It is all or nothing: a
picture whose bytes changed, or one already rated with another score (at the desk, or by an earlier sitting),
refuses the whole submission before anything is written; the same score again is left as it is. The reveal (the
key) shows each value's mean.

No image file is rewritten, nothing is queued, and nothing here uses Tk, the network or a GPU. The registration file
format is unchanged; this module adds only an adapter.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from src.learning.learning_record import LearningRecordWriter, evidence_file_lock
from src.review.review_evidence import file_sha256, normalize_digest
from src.utils.atomic_io import atomic_write_bytes
from src.utils.file_cache import FileCache
from src.video.video_eval_rating_task import RatingConflict, RatingSpec, RatingSpecError

log = logging.getLogger(__name__)

ADAPTER = "learning_rating"
#: The ``result`` paths the adapter needs: the Learning records file and the item index (the key is RG-170's own).
RESULT_PATHS = ("records", "index")
INDEX_SCHEMA = "stablenew.learning-rating-index.v1"
OVERALL = "overall"
RATING_KIND = "learning_experiment_rating"
#: The record kinds a sitting writes and reads back (``model_comparison.RECORD_KIND`` is the second).
RATING_KINDS = frozenset({RATING_KIND, "learning_model_comparison_rating"})
_INDEX_LIMIT = 256 * 1024
_CURRENT = FileCache()


@dataclass(frozen=True)
class SittingItem:
    """One picture of a sitting: its unit ids, the picture the experiment recorded and its SHA-256."""

    item_id: str
    clip_id: str
    image_ref: str
    sha256: str


@dataclass(frozen=True)
class SittingIndex:
    experiment_id: str
    store_root: Path
    #: The SHA-256 of the experiment's frozen snapshot, when the job repository holds its body (LEARN-SNAPSHOT-914).
    stored_snapshot: str
    items: tuple[SittingItem, ...]


def _index(spec: RatingSpec) -> SittingIndex:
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
        raise RatingConflict("write_failed", "the item index is not a Learning rating index")
    entries = document.get("items")
    if document.get("task_id") != spec.task_id or not isinstance(entries, dict):
        raise RatingConflict("write_failed", "the item index is for another sitting")
    found = []
    for item in spec.items:
        entry = entries.get(item["item_id"])
        digest = normalize_digest(entry.get("sha256")) if isinstance(entry, dict) else ""
        image_ref = str(entry.get("image_ref") or "") if isinstance(entry, dict) else ""
        if not digest or not image_ref or len(item["clips"]) != 1:
            raise RatingConflict(
                "write_failed", f"the item index has no picture for {item['item_id']}"
            )
        found.append(SittingItem(item["item_id"], item["clips"][0]["clip_id"], image_ref, digest))
    return SittingIndex(
        str(document.get("experiment_id") or ""),
        Path(str(document.get("store_root") or "")),
        str(document.get("stored_snapshot") or ""),
        tuple(found),
    )


def check_registration(spec: RatingSpec) -> None:
    """At registration: the index names the experiment and every item. Raises ``RatingSpecError``."""

    try:
        index = _index(spec)
    except RatingConflict as error:
        raise RatingSpecError(str(error)) from None
    if not index.experiment_id:
        raise RatingSpecError("the item index names no experiment")


def check_identity(spec: RatingSpec) -> None:
    """Every picture is still the bytes it was registered for, so a score never lands on other bytes."""

    for item in _index(spec).items:
        if file_sha256(Path(item.image_ref)) != item.sha256:
            raise RatingConflict("clip_changed")


def current_ratings(records: Path, experiment_id: str) -> dict[str, int]:
    """``image_ref -> overall`` of this experiment's latest saved rating per picture (read-only, append order).

    The log is read again only when it changed.
    """

    if not records.is_file():
        return {}
    return dict(
        _CURRENT.read(records, lambda: _scan_ratings(records, experiment_id), experiment_id)
    )


def _scan_ratings(records: Path, experiment_id: str) -> dict[str, int]:
    found: dict[str, int] = {}
    needle = json.dumps(experiment_id)
    with records.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            if needle not in line:
                continue
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                continue
            metadata = row.get("metadata") if isinstance(row, dict) else None
            if not isinstance(metadata, dict) or metadata.get("experiment_id") != experiment_id:
                continue
            if metadata.get("record_kind", RATING_KIND) not in RATING_KINDS:
                continue
            image = metadata.get("image_path")
            value = metadata.get("user_rating_raw", metadata.get("user_rating"))
            if (
                isinstance(image, str)
                and isinstance(value, int | float)
                and not isinstance(value, bool)
            ):
                found[image] = int(value)
    return found


def is_rated(spec: RatingSpec) -> bool:
    """Every picture has a saved Learning rating (rated at the desk, or applied before)."""

    try:
        index = _index(spec)
        rated = current_ratings(spec.result_path("records"), index.experiment_id)
        return all(item.image_ref in rated for item in index.items)
    except (OSError, RatingConflict):
        return False


def experiment_id(spec: RatingSpec) -> str:
    """The experiment this sitting is about (LOOP-4 names it in the sitting's outcome row)."""

    return _index(spec).experiment_id


def read_answers(spec: RatingSpec) -> dict[tuple[str, str], dict[str, str]]:
    """``unit -> {overall: score}`` for each picture that has a saved Learning rating (read-only).

    A picture with no saved rating is absent, never filled in; the caller decides what that means.
    """

    index = _index(spec)
    rated = current_ratings(spec.result_path("records"), index.experiment_id)
    return {
        (item.item_id, item.clip_id): {OVERALL: str(rated[item.image_ref])}
        for item in index.items
        if item.image_ref in rated
    }


def _controller(index: SittingIndex, records: Path) -> Any:
    """Learning's own controller over the saved experiment: no execution binding, no widgets."""

    from src.gui.controllers.learning_controller import LearningController
    from src.gui.learning_state import LearningState
    from src.learning.experiment_store import LearningExperimentStore
    from src.utils.experiment_snapshot_ref import snapshot_sha256

    store = LearningExperimentStore(index.store_root)
    payload = store.load_session(index.experiment_id)
    if payload is None:
        raise RatingConflict("write_failed", "the experiment is not in the Experiment Library")
    state = LearningState.from_dict(payload)
    experiment = state.current_experiment
    if experiment is None or experiment.experiment_id != index.experiment_id:
        raise RatingConflict("write_failed", "the saved experiment is another one")
    controller = LearningController(
        state,
        app_controller=SimpleNamespace(),
        learning_record_writer=LearningRecordWriter(records),
    )
    if controller.execution_controller is not None:
        raise RatingConflict("write_failed", "a rating must not bind Learning execution")
    snapshot = str(experiment.execution_snapshot_json or "")

    def lookup(sha256: str) -> str | None:
        # The job repository held this body when the sitting was registered (checked there); the body is the
        # experiment's own, so its hash is checked again here.
        if snapshot and sha256 == index.stored_snapshot == snapshot_sha256(snapshot):
            return snapshot
        return None

    controller.lookup_experiment_snapshot = lookup  # type: ignore[method-assign]
    return controller


def apply(spec: RatingSpec, answers: Mapping[tuple[str, str], Mapping[str, Any]]) -> None:
    """Write checked answers (``video_eval_rating_task._checked``) as Learning ratings, all or nothing.

    Raises ``RatingConflict`` with nothing written, or ``OSError`` for the caller to retry.
    """

    index = _index(spec)
    records = spec.result_path("records")
    check_identity(spec)
    with evidence_file_lock(records):
        rated = current_ratings(records, index.experiment_id)
        pending: list[tuple[SittingItem, int, str]] = []
        for item in index.items:
            answer = answers[(item.item_id, item.clip_id)]
            score = int(answer["values"][OVERALL])
            before = rated.get(item.image_ref)
            if before is not None:
                if before != score:
                    raise RatingConflict("already_rated")
                continue
            pending.append((item, score, str(answer["notes"])))
        if not pending:
            return
        controller = _controller(index, records)
        planned = {ref for variant in controller.learning_state.plan for ref in variant.image_refs}
        if any(item.image_ref not in planned for item, _score, _notes in pending):
            raise RatingConflict("write_failed", "a picture is not in the experiment's plan")
        for item, score, notes in pending:
            try:
                warning = controller.record_rating(item.image_ref, score, notes)
            except (OSError, RuntimeError) as error:
                # A partial write is completed by the retry: ratings already written are recognised and skipped.
                raise OSError("a rating could not be written") from error
            if warning:
                log.info(
                    "A phone Learning rating was saved; a display did not refresh (%s)", warning
                )


def index_document(
    task_id: str,
    experiment_id: str,
    store_root: Path,
    stored_snapshot: str,
    items: Sequence[SittingItem],
) -> dict[str, Any]:
    return {
        "schema": INDEX_SCHEMA,
        "task_id": task_id,
        "experiment_id": experiment_id,
        "store_root": str(store_root),
        "stored_snapshot": stored_snapshot,
        "items": {
            item.item_id: {"sha256": item.sha256, "image_ref": item.image_ref} for item in items
        },
    }


def write_json(path: Path, document: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(path, (json.dumps(dict(document), indent=1) + "\n").encode("utf-8"))


__all__ = [
    "ADAPTER",
    "INDEX_SCHEMA",
    "OVERALL",
    "RESULT_PATHS",
    "SittingIndex",
    "SittingItem",
    "apply",
    "check_identity",
    "check_registration",
    "current_ratings",
    "index_document",
    "is_rated",
    "write_json",
]
