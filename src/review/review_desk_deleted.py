"""DELETE-OWN-LANE on the desktop: what the Review tab does with an item of the "Deleted" lane.

Say why it was deleted (or change that later), or bring it back. Both are ordinary disposition rows through
``save_disposition``, the one writer: a reason is one more Discard, a restore is the file move home and then a plain
Retain, as the phone's Keep is. An item somebody decided differently meanwhile is left alone.

No Tk. Everything here reads and writes files, so it runs on a worker.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from src.review.archive import archived_file, archived_location, restore_file
from src.review.clip_job import clip_decision_job
from src.review.review_desk_lanes import DeskLaneItem, delete_metadata, save_lane_move
from src.review.review_evidence import (
    IDENTITY_DIGEST,
    REVIEW_BATCH,
    REVIEW_PAIR,
    REVIEW_REASON_NOTE,
    REVIEW_REASONS,
    EvidenceIndex,
    file_sha256,
    image_source_job,
    save_disposition,
)
from src.review.review_lists import IMAGE, ReviewLists

BatchOfJob = Callable[[str], Mapping[str, Any] | None] | None


def deleted_groups(
    items: Sequence[DeskLaneItem],
) -> tuple[tuple[DeskLaneItem, ...], tuple[DeskLaneItem, ...]]:
    """``(no reason yet, with a reason)``, each in the order given. A note is a reason by itself."""

    said = [bool(item.entry.reasons or item.entry.note) for item in items]
    return (
        tuple(item for item, has in zip(items, said, strict=True) if not has),
        tuple(item for item, has in zip(items, said, strict=True) if has),
    )


def _current_discard(index: EvidenceIndex, item: DeskLaneItem) -> Mapping[str, Any] | None:
    """The metadata of the Discard that is the item's current decision; ``None`` when it is no longer deleted."""

    found = index.disposition_evidence(item.path, item.entry.digest)
    if found.row is None or found.identity != IDENTITY_DIGEST:
        return None
    metadata: Mapping[str, Any] = found.row["metadata"]
    return metadata if metadata.get("review_disposition") == "discard" else None


def save_deleted_reasons(
    writer: Any,
    items: Sequence[DeskLaneItem],
    lists: ReviewLists,
    *,
    reasons: Sequence[str],
    note: str | None,
    output_root: Path,
    batch_of_job: BatchOfJob = None,
    repository: Any = None,
) -> tuple[int, list[str]]:
    """Put these reasons on deleted items: ``(how many now say so, what went wrong)``.

    ``note=None`` keeps each item's own note; ``""`` clears it. An item that says the same already gets no new row.
    """

    index = EvidenceIndex.read(Path(writer.records_path), strict_io=True)
    saved, problems = 0, []
    for item in items:
        before = _current_discard(index, item)
        if before is None:
            problems.append(f"{item.name} is no longer deleted.")
            continue
        path, kept = item.path, str(before.get(REVIEW_REASON_NOTE) or "")
        said = delete_metadata(lists, path, reasons=reasons, note=kept if note is None else note)
        same_reasons = set(said.get(REVIEW_REASONS) or ()) == set(before.get(REVIEW_REASONS) or ())
        if same_reasons and said.get(REVIEW_REASON_NOTE, "") == kept:
            saved += 1
            continue
        for member in (
            REVIEW_BATCH,
            REVIEW_PAIR,
        ):  # what the earlier row knew about the item itself
            if before.get(member):
                said[member] = before[member]
        job = str(before.get("source_job_id") or "")
        if not job and item.entry.media == IMAGE:
            archived = archived_location(path, output_root=output_root, digest=item.entry.digest)
            job = image_source_job(archived) if archived is not None else ""
        try:
            save_disposition(
                writer,
                image_path=path,
                disposition="discard",
                artifact_sha256=item.entry.digest,
                source_job_id=job,
                batch_of_job=batch_of_job,
                job_of_clip=lambda clip: clip_decision_job(clip, repository=repository),
                metadata=said,
            )
        except OSError as error:
            problems.append(f"{item.name}: {error}")
            continue
        saved += 1
    return saved, problems


def restore_deleted(
    writer: Any,
    items: Sequence[DeskLaneItem],
    lists: ReviewLists,
    *,
    output_root: Path,
    batch_of_job: BatchOfJob = None,
    repository: Any = None,
) -> tuple[int, list[str]]:
    """Bring deleted items back and keep them in the default lane: ``(how many came back, what went wrong)``.

    The file is put back before anything is recorded, so a refused restore leaves the item deleted.
    """

    index = EvidenceIndex.read(Path(writer.records_path), strict_io=True)
    restored, problems = 0, []
    for item in items:
        if _current_discard(index, item) is None:
            problems.append(f"{item.name} is no longer deleted.")
            continue
        try:
            outcome = restore_file(item.path, output_root=output_root, digest=item.entry.digest)
            if outcome.status not in ("moved", "noop", "duplicate"):
                why = outcome.message or "the file could not be put back"
                problems.append(f"{item.name} was not restored: {why}")
                continue
            if file_sha256(item.path) != item.entry.digest:
                problems.append(f"{item.name} was not restored: another file is in its place.")
                continue
            save_lane_move(
                writer,
                item,
                lists,
                lane_id="",
                batch_of_job=batch_of_job,
                repository=repository,
            )
        except OSError as error:
            problems.append(f"{item.name}: {error}")
            continue
        restored += 1
    return restored, problems


def deleted_copy(item: DeskLaneItem, output_root: Path) -> Path | None:
    """The item's file in the archive, to look at; ``None`` when it is not there."""

    return archived_file(item.path, item.entry.digest, output_root)


__all__ = [
    "deleted_copy",
    "deleted_groups",
    "restore_deleted",
    "save_deleted_reasons",
]
