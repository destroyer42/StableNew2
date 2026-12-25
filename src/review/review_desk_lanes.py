"""REVIEW-LANES on the desktop (design 6.1, 6.2): what a Review decision says about reasons and lanes, and the lanes.

A desktop decision is an ordinary disposition row through ``save_disposition`` (the one writer). Its reasons and lane
are additive metadata, chosen against the PC's lists exactly as a phone decision is (``ReviewLists.choose``), so an
unknown or retired id is dropped and recorded, never refused. The lanes shown on the desktop are read from the lane
index (a projection of the evidence, ``review_lanes``); nothing here is an authority and nothing here queues anything.

No Tk. The lane read opens the index, catches it up and closes it, so it runs on a worker.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.review import review_lanes
from src.review.clip_job import clip_decision_job
from src.review.deleted_lane import shown_deleted
from src.review.review_evidence import (
    DISPOSITION_HOLD,
    DISPOSITION_SOURCE,
    REVIEW_ALBUM_DROPPED,
    REVIEW_FAVORITE,
    REVIEW_LANE,
    REVIEW_LANE_DROPPED,
    REVIEW_REASON_NOTE,
    REVIEW_REASONS,
    REVIEW_REASONS_DROPPED,
    image_source_job,
    lookup_disposition,
    normalize_digest,
    save_disposition,
)
from src.review.review_lanes import (
    DELETED_LANE_ITEMS,
    DONE,
    FINISHED_FOR,
    WAITING,
    LaneEntry,
    LaneIndex,
    lane_state,
    media_of,
)
from src.review.review_lists import (
    DELETE,
    DELETED_LANE,
    DONE_LANE,
    IMAGE,
    KEEP,
    Lane,
    LaneRequest,
    Reason,
    ReviewLists,
)

#: What each lane action is called on the desktop (the ids are the PC's ``action_name`` values).
ACTION_LABELS: Mapping[str, str] = {
    "fix_face": "Fix face",
    "fix_hands": "Fix hands",
    "fix_both": "Fix both",
    "another_model": "Another model",
    "aspect_ratio": "Make it larger",
    "desk": "On the desk",
    "make_video": "Make Video",
    "rate_sitting": "Rate",
    "continue_clip": "Continue",
    "rerun_clip": "Again with changes",
    "album": "Album",
    "prompt_edit": "Edit prompt",
}
#: The state of an item of the Deleted lane: it waits for nothing.
DELETED = "deleted"
STORYBOARD_LANE = "storyboard"
HARVEST_LANE = "harvest"
#: The desktop lists at most this many items of one lane (newest first); the count is still the whole lane.
MAX_LISTED = 500


def action_label(action: str) -> str:
    return ACTION_LABELS.get(action, action.replace("_", " ").capitalize())


def offered_lanes(lists: ReviewLists, media: str) -> list[Lane]:
    """The lanes a decision for this media can choose (not hidden, retired or the system lane), in order."""

    return sorted(
        (
            lane
            for lane in lists.lanes
            if media in lane.media and not (lane.hidden or lane.retired or lane.system)
        ),
        key=lambda lane: (lane.order, lane.id),
    )


def listed_lanes(lists: ReviewLists) -> list[Lane]:
    """Every lane the filter offers: not retired or the system lane, in order (hidden ones still hold items)."""

    return sorted(
        (lane for lane in lists.lanes if not (lane.retired or lane.system)),
        key=lambda lane: (lane.order, lane.id),
    )


def offered_reasons(lists: ReviewLists, *, verdict: str, media: str) -> list[Reason]:
    return sorted(
        (
            reason
            for reason in lists.reasons
            if reason.verdict == verdict
            and media in reason.media
            and not (reason.hidden or reason.retired)
        ),
        key=lambda reason: (reason.order, reason.id),
    )


def decision_metadata(
    lists: ReviewLists,
    *,
    verdict: str,
    media: str,
    reasons: Sequence[str] = (),
    note: str = "",
    lane_id: str = "",
    action: str = "",
    album_id: str = "",
) -> dict[str, Any]:
    """The REVIEW-LANES members of a desktop disposition row (design 4.2); only what there is to say.

    A Keep always names a lane: the chosen one when the lists offer it for the media, else the default lane.
    """

    lane = LaneRequest(lane_id, action, album_id) if lane_id else None
    choices = lists.choose(verdict=verdict, media=media, reasons=reasons, note=note, lane=lane)
    found = {
        REVIEW_REASONS: list(choices.reasons),
        REVIEW_REASON_NOTE: choices.note,
        REVIEW_LANE: dict(choices.lane) if choices.lane else None,
        REVIEW_REASONS_DROPPED: list(choices.reasons_dropped),
        REVIEW_LANE_DROPPED: choices.lane_dropped,
        REVIEW_ALBUM_DROPPED: choices.album_dropped,
    }
    return {key: value for key, value in found.items() if value}


def keep_metadata(
    lists: ReviewLists, path: str | Path, *, lane_id: str = "", action: str = "", album_id: str = ""
) -> dict[str, Any]:
    return decision_metadata(
        lists,
        verdict=KEEP,
        media=media_of(str(path)),
        lane_id=lane_id,
        action=action,
        album_id=album_id,
    )


def delete_metadata(
    lists: ReviewLists, path: str | Path, *, reasons: Sequence[str], note: str = ""
) -> dict[str, Any]:
    return decision_metadata(
        lists, verdict=DELETE, media=media_of(str(path)), reasons=reasons, note=note
    )


# -- the lanes, read from the index -------------------------------------------------------------------------------


class NoLaneFacts:
    """``LaneFacts`` that know nothing beyond the index: no phone ledger is read on the desktop.

    So the desktop shows *waiting*, *started* (a job admitted from the item, a rating sitting) and *done* (Mark done, a
    finished sitting); a Gallery upload or a decided rework result is shown as done only on the phone.
    """

    def published(self, entry: LaneEntry) -> tuple[str, str] | None:
        return None

    def results(self, entry: LaneEntry, job_ids: Sequence[str]) -> Iterable[tuple[str, str]]:
        return ()

    def uploaded(self, entry: LaneEntry) -> tuple[str, str] | None:
        return None


@dataclass(frozen=True)
class DeskLaneItem:
    entry: LaneEntry
    state: str
    done_at: str = ""
    #: REWORK-FAILED-STUCK: how its last job ended without a result, ``{outcome, reason?}``, while it waits.
    ended: Mapping[str, str] | None = None

    @property
    def path(self) -> Path:
        return Path(self.entry.image_path)

    @property
    def name(self) -> str:
        return self.path.name or self.entry.digest[:12]


@dataclass(frozen=True)
class DeskLanes:
    """Each lane's unfinished items (newest first), and what finished in the last 7 days."""

    lanes: Mapping[str, tuple[DeskLaneItem, ...]] = field(default_factory=dict)
    finished: tuple[DeskLaneItem, ...] = ()
    available: bool = True
    error: str = ""

    def count(self, lane_id: str) -> int:
        return len(self.lanes.get(lane_id, ()))

    def items(self, lane_id: str) -> tuple[DeskLaneItem, ...]:
        if lane_id == DONE_LANE:
            return self.finished
        return self.lanes.get(lane_id, ())


def _moment(text: str) -> datetime | None:
    try:
        found = datetime.fromisoformat(str(text or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return found if found.tzinfo else found.replace(tzinfo=UTC)


def read_desk_lanes(
    records_path: Path,
    *,
    facts: review_lanes.LaneFacts | None = None,
    index_path: Path | None = None,
    now: datetime | None = None,
    output_root: Path | None = None,
) -> DeskLanes:
    """Bring the index up to the evidence and read every lane (blocking; run it on a worker).

    With ``output_root``, whose archive is looked at, also the Deleted lane: what is discarded now and still there.
    """

    index = LaneIndex(index_path or review_lanes.default_index_path())
    known = facts or NoLaneFacts()
    moment = now or datetime.now(UTC)
    lanes: dict[str, list[DeskLaneItem]] = {}
    finished: list[DeskLaneItem] = []
    try:
        index.catch_up(Path(records_path))
        for entry in index.entries():
            state, done_at = lane_state(entry, index, known)
            if state == DONE:
                when = _moment(done_at)
                if when is None or moment - when <= FINISHED_FOR:
                    finished.append(DeskLaneItem(entry, state, done_at))
                continue
            ended = index.job_end(entry.digest, entry.since) if state == WAITING else None
            lanes.setdefault(entry.lane, []).append(DeskLaneItem(entry, state, ended=ended))
        if output_root is not None:
            gone = shown_deleted(index.deleted(2 * DELETED_LANE_ITEMS), output_root)
            lanes[DELETED_LANE] = [DeskLaneItem(entry, DELETED) for entry in gone]
    finally:
        index.close()

    def newest_first(items: list[DeskLaneItem]) -> tuple[DeskLaneItem, ...]:
        return tuple(sorted(items, key=lambda item: item.entry.since, reverse=True))

    return DeskLanes(
        {lane: newest_first(items) for lane, items in lanes.items()}, newest_first(finished)
    )


#: Lanes read from the same evidence and index rows are kept this long; then they are read again (a finished item
#: leaves the 7-day list by the clock alone).
SEEN_FOR_SECONDS = 600.0


@dataclass(frozen=True)
class LanesSeen:
    """What a ``DeskLanes`` was read from: the evidence file, the lane index's rows, and when."""

    stamp: tuple[int, int] | None
    index: str
    at: float


def read_desk_lanes_if_changed(
    records_path: Path,
    seen: LanesSeen | None,
    *,
    facts: review_lanes.LaneFacts | None = None,
    index_path: Path | None = None,
    now: datetime | None = None,
    timer: Callable[[], float] = time.monotonic,
    output_root: Path | None = None,
) -> tuple[DeskLanes | None, LanesSeen]:
    """``read_desk_lanes``, unless the evidence and the lane index are as they were when ``seen`` was taken.

    Returns ``(lanes, seen)``; ``lanes`` is ``None`` when nothing changed (so nothing need be shown again). Blocking;
    run it on a worker. The lane index is a few thousand rows, so asking is much cheaper than reading the lanes.
    """

    try:
        info = Path(records_path).stat()
        stamp: tuple[int, int] | None = (info.st_size, info.st_mtime_ns)
    except OSError:
        stamp = None
    index = LaneIndex(index_path or review_lanes.default_index_path())
    try:
        if seen is not None and timer() - seen.at < SEEN_FOR_SECONDS and seen.stamp == stamp:
            if seen.index == index.fingerprint():
                return None, seen
        # The stamp is taken before the evidence is replayed, the digest after it and before the rows are read, so
        # that whatever changes meanwhile is read next time.
        index.catch_up(Path(records_path))
        taken = LanesSeen(stamp, index.fingerprint(), timer())
    finally:
        index.close()
    lanes = read_desk_lanes(
        records_path, facts=facts, index_path=index_path, now=now, output_root=output_root
    )
    return lanes, taken


def usage_counts(records_path: Path) -> tuple[dict[str, int], dict[str, int]]:
    """How many current decisions name each reason id and each lane id ("used by N decisions", design 5.3).

    Read-only over the evidence file: the latest disposition row per image is its current decision, as LEARN-JOIN
    counts it. Returns ``(reasons, lanes)``; an unreadable file gives empty counts.
    """

    current: dict[str, Mapping[str, Any]] = {}
    marker = DISPOSITION_SOURCE.encode()
    try:
        with open(records_path, "rb") as stream:
            for line in stream:
                if marker not in line:
                    continue
                try:
                    row = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                metadata = row.get("metadata") if isinstance(row, dict) else None
                if not isinstance(metadata, dict) or metadata.get("source") != DISPOSITION_SOURCE:
                    continue
                digest = normalize_digest(metadata.get("artifact_sha256"))
                if digest:
                    current[digest] = metadata
    except OSError:
        return {}, {}
    reasons: dict[str, int] = {}
    lanes: dict[str, int] = {}
    for metadata in current.values():
        for reason in dict.fromkeys(map(str, metadata.get(REVIEW_REASONS) or ())):
            reasons[reason] = reasons.get(reason, 0) + 1
        lane = metadata.get(REVIEW_LANE)
        if metadata.get("review_disposition") in ("retain", "hold") and isinstance(lane, dict):
            name = str(lane.get("id") or "")
            if name:
                lanes[name] = lanes.get(name, 0) + 1
    return reasons, lanes


def save_lane_move(
    writer: Any,
    item: DeskLaneItem,
    lists: ReviewLists,
    *,
    lane_id: str,
    action: str = "",
    album_id: str = "",
    batch_of_job: Callable[[str], Mapping[str, Any] | None] | None = None,
    repository: Any = None,
) -> Any:
    """A move (or Mark done) from the desktop lane view: one new Retain row with the new lane (design 4.3).

    LANE-FREE: moving a held item decides nothing, so it stays a ``hold`` row unless a decision has arrived since the
    lanes were read.

    Blocking; raises ``OSError`` when the row was not confirmed saved (``save_disposition``). A clip's row names the
    job that made it (DATA-HOLES), looked up in ``repository`` when there is one.
    """

    path = item.path
    job = image_source_job(path) if media_of(str(path)) == IMAGE and path.is_file() else ""
    disposition = "retain"
    if item.entry.held:
        if not lookup_disposition(writer.records_path, path, item.entry.digest).disposition:
            disposition = DISPOSITION_HOLD
    metadata = keep_metadata(lists, path, lane_id=lane_id, action=action, album_id=album_id)
    if item.entry.favorite and disposition == "retain":
        metadata[REVIEW_FAVORITE] = True  # a move does not take the Favourite back
    return save_disposition(
        writer,
        image_path=path,
        disposition=disposition,
        artifact_sha256=item.entry.digest,
        source_job_id=job,
        batch_of_job=batch_of_job,
        job_of_clip=lambda clip: clip_decision_job(clip, repository=repository),
        metadata=metadata,
    )


__all__ = [
    "ACTION_LABELS",
    "DELETED",
    "HARVEST_LANE",
    "MAX_LISTED",
    "SEEN_FOR_SECONDS",
    "STORYBOARD_LANE",
    "DeskLaneItem",
    "DeskLanes",
    "LanesSeen",
    "NoLaneFacts",
    "action_label",
    "decision_metadata",
    "delete_metadata",
    "keep_metadata",
    "listed_lanes",
    "offered_lanes",
    "offered_reasons",
    "read_desk_lanes",
    "read_desk_lanes_if_changed",
    "save_lane_move",
    "usage_counts",
]
