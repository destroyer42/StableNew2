"""REVIEW-LANES: what the sync worker publishes about lanes: the ``review_lists`` and ``lanes`` catalog sections.

``review_lists`` is the PC's lists as they are now (``src/review/review_lists.py``). ``lanes`` is built from the lane
index (``src/review/review_lanes.py``), brought up to the evidence first, with each item's state derived from the sync
ledger (publish rows, rework lineage, Immich receipts) and, for clips, the outputs of the jobs admitted from the item.
Only items the gateway has are listed, by library id and SHA-256; no path crosses. Nothing here queues anything.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from threading import Event
from typing import Any

from src.app.phone_control.plan import Section, SectionSource
from src.app.phone_control.sections import MAX_SECTION_BYTES, SectionPublisher
from src.app.review_gateway_deleted import DeletedCopies
from src.app.review_gateway_protocol import scrub_text, utc_now
from src.pipeline.reprocess_config import extract_reprocess_baseline
from src.review.clip_review import FEATURE as CLIP_RATINGS_FEATURE
from src.review.correction_advice import unavailable_rework
from src.review.deleted_lane import shown_deleted
from src.review.review_lanes import (
    DELETED_LANE_ITEMS,
    DONE,
    FINISHED_FOR,
    LaneEntry,
    LaneIndex,
    lane_documents,
    lane_state,
)
from src.review.review_lists import CLIP, DELETED_LANE, IMAGE, MAX_NOTE, ReviewLists
from src.utils import review_gateway_flags as gateway_flags
from src.video.storyboard_cuts import read_job
from src.video.storyboard_import import recorded_output_paths

log = logging.getLogger(__name__)

#: The gateway feature that takes ``unavailable`` on a lane item.
UNAVAILABLE_FEATURE = gateway_flags.LANE_ITEM_UNAVAILABLE
#: LANE-FREE: the gateway takes verdict ``hold`` and ``held`` on a lane item.
LANE_HOLD_FEATURE = gateway_flags.LANE_HOLD
#: PHONE-MOTION: the gateway takes the ``motion_harvest`` control, and ``review_lists`` may say this PC does too.
MOTION_HARVEST_FEATURE = gateway_flags.MOTION_HARVEST
#: CLIP-REVIEW CR-4: the gateway takes the ``use_frame`` control, and ``review_lists`` may say this PC does too.
USE_FRAME_FEATURE = gateway_flags.USE_FRAME
#: MORE-INFO-2: the gateway takes the ``item_settings`` control, and ``review_lists`` may say this PC does too.
ITEM_SETTINGS_FEATURE = gateway_flags.ITEM_SETTINGS
#: CLIP-OPEN-SOURCE: the gateway takes ``start_picture`` on that control, and the list may say this PC does too.
START_PICTURE_FEATURE = gateway_flags.START_PICTURE
#: DELETE-OWN-LANE: the gateway takes the "Deleted" lane and ``note`` on its items.
DELETED_FEATURE = gateway_flags.LANE_ITEM_NOTE
#: PHONE-REDO-ENGINE: the gateway takes ``again`` on that control, and the list may say this PC does too.
AGAIN_ENGINE_FEATURE = gateway_flags.CLIP_AGAIN_ENGINE
#: REWORK-FAILED-STUCK: the gateway takes ``rework_ended`` on a lane item.
REWORK_ENDED_FEATURE = gateway_flags.REWORK_ENDED
#: Lanes are rebuilt at most this often (design 4.5), the lists less often.
LANES_BUILD_SECONDS = 5.0
LISTS_BUILD_SECONDS = 15.0
#: Lanes built from the same inputs are kept this long; then they are built again whatever the inputs say (a finished
#: item leaves the 7-day list by the clock alone, and a change nothing here sees is not kept for long).
LANES_MAX_AGE_SECONDS = 600.0
#: The most keys the facts ask the ledger to watch (a longer list starts over).
MAX_WATCHED = 200_000
_ENVELOPE_ROOM = 1024


def job_outputs_reader(repository: Callable[[], Any]) -> Callable[[str], Sequence[str]]:
    """The output files of a job id, read from the repository. A finished job's answer is remembered."""

    known: dict[str, tuple[str, ...]] = {}

    def read(job_id: str) -> Sequence[str]:
        if job_id in known:
            return known[job_id]
        found = repository()
        if found is None:
            return ()
        entry = found.get_job(job_id)
        result = getattr(entry, "result", None) or getattr(read_job(found, job_id), "result", None)
        paths = tuple(recorded_output_paths(result))
        if paths:
            known[job_id] = paths
        return paths

    return read


class LedgerLaneFacts:
    """``review_lanes.LaneFacts`` over the sync ledger."""

    def __init__(
        self,
        ledger: Any,
        output_root: Path,
        outputs_of_job: Callable[[str], Sequence[str]] | None = None,
    ) -> None:
        self._ledger = ledger
        self._root = output_root
        self._outputs_of_job = outputs_of_job
        #: The gateway takes ``unavailable`` on a lane item (an older one's schema refuses the whole section).
        self.list_unavailable = False
        #: CLIP-REVIEW: the gateway takes ``clip_ratings``, so ``review_lists`` may say this PC takes them.
        self.clip_ratings = False
        #: LANE-FREE: the gateway takes ``lane_hold``.
        self.lane_hold = False
        #: PHONE-MOTION: this PC can harvest (it has its Video Workflow controller), and the gateway takes it.
        self.can_harvest = False
        self.motion_harvest = False
        #: CLIP-REVIEW CR-4: this PC can keep a frame of a clip (it has its job repository), and the gateway takes it.
        self.can_frame = False
        self.use_frame = False
        #: MORE-INFO-2: this PC can read an item's job (the same repository), and the gateway takes it.
        self.item_settings = False
        self.start_picture = False
        self.deleted_lane = False  # DELETE-OWN-LANE: the gateway takes it
        #: The deleted items the last build listed, each with the reference the gateway knows it by.
        self.deleted: tuple[tuple[LaneEntry, tuple[str, str]], ...] = ()
        self.again_engine = False
        self.rework_ended = False  # REWORK-FAILED-STUCK: the gateway takes it
        self._unavailable: dict[str, dict[str, Any] | None] = {}  # by the picture's digest
        self._rel_paths: dict[str, str] = {}  # by the path a job recorded

    @property
    def ledger(self) -> Any:
        return self._ledger

    @property
    def output_root(self) -> Path:
        return self._root

    def revision(self) -> Any:
        """Changes when the ledger is written in a way that can change what these facts say (``None``: this ledger
        cannot tell, so nothing built from it is kept)."""

        revision = getattr(self._ledger, "lane_revision", None)
        return revision() if callable(revision) else None

    def _watch(self, *keys: str) -> None:
        """Have the ledger count its writes of these keys (library ids, digests, paths, receipt ids)."""

        watch = getattr(self._ledger, "lane_watch", None)
        if isinstance(watch, set):
            if len(watch) > MAX_WATCHED:
                watch.clear()  # looked up again by the build that follows (``revision`` moves on)
            watch.update(key for key in keys if key)

    def unavailable(self, entry: LaneEntry, ref: tuple[str, str]) -> Mapping[str, Any] | None:
        """The phone Rework actions this picture's own model cannot run (REVIEW_GATEWAY section 30), or ``None``."""

        if not self.list_unavailable:
            return None
        if entry.digest not in self._unavailable:
            self._watch(ref[0])
            row = self._ledger.published(ref[0])
            if row is None:
                return None
            try:
                baseline = extract_reprocess_baseline(
                    self._root / str(row["rel_path"]), parent_model=lambda _job_id: None
                )
                family, actions = unavailable_rework(baseline)
            except Exception as error:  # noqa: BLE001 - unknown: the PC still refuses when asked
                log.debug("A lane picture's model could not be judged (%s)", type(error).__name__)
                return None
            self._unavailable[entry.digest] = (
                {"family": family, "actions": list(actions)} if actions else None
            )
        return self._unavailable[entry.digest]

    def published(self, entry: LaneEntry) -> tuple[str, str] | None:
        self._watch(entry.library_id, entry.digest)
        row = self._ledger.published(entry.library_id) if entry.library_id else None
        if row is None or row["state"] != "published":
            row = self._ledger.published_by_file(entry.digest)
        if row is None or self._file_digest(row) != entry.digest:
            return None
        return str(row["library_id"]), str(row["sha256"])

    def in_archive(self, entries: Sequence[LaneEntry]) -> list[LaneEntry]:
        """The deleted items to list, with their notes free of PC paths."""

        found = shown_deleted(entries, self._root)
        listed = [replace(entry, note=scrub_text(entry.note, MAX_NOTE)) for entry in found]
        refs = [(entry, self.published(entry)) for entry in listed]
        self.deleted = tuple((entry, ref) for entry, ref in refs if ref is not None)
        return listed

    def results(self, entry: LaneEntry, job_ids: Sequence[str]) -> Iterable[tuple[str, str]]:
        found = self.published(entry)
        rows = []
        if found is not None:
            self._watch(found[0])
            keys = self._ledger.rework_results(found[0])
            self._watch(*keys)
            rows = [self._ledger.published(key) for key in keys]
        for job_id in job_ids:
            rows.extend(self._published_outputs(job_id))
        return [
            (self._file_digest(row), IMAGE if row["kind"] == "image" else CLIP)
            for row in rows
            if row is not None and row["state"] == "published"
        ]

    def uploaded(self, entry: LaneEntry) -> tuple[str, str] | None:
        self._watch(entry.record_id)
        row = self._ledger.immich_receipt(entry.record_id) if entry.record_id else None
        if row is None or row["status"] not in ("uploaded", "duplicate"):
            return None
        return str(row["at"]), self._ledger.immich_lane_album(entry.record_id)

    def _file_digest(self, row: Any) -> str:
        self._watch(str(row["library_id"]), str(row["sha256"]))
        return str(self._ledger.file_digest(row["library_id"], row["sha256"]))

    def _rel_path(self, text: str) -> str:
        """The path a job recorded, below the output folder. Kept: it does not move, and resolving thousands of them
        was most of a build's time."""

        if text not in self._rel_paths:
            path = Path(text)
            if path.is_absolute():
                path = path.resolve().relative_to(self._root)
            self._rel_paths[text] = path.as_posix()
        return self._rel_paths[text]

    def _published_outputs(self, job_id: str) -> list[Any]:
        if self._outputs_of_job is None:
            return []
        rows = []
        try:
            for text in self._outputs_of_job(job_id):
                rel_path = self._rel_path(text)
                self._watch(rel_path)
                rows.append(self._ledger.published_by_path(rel_path))
        except Exception as error:  # noqa: BLE001 - an unreadable job leaves its item "started"
            log.debug("A lane job's outputs could not be read (%s)", type(error).__name__)
        return rows


def lane_section_sources(
    index: LaneIndex,
    records_path: Path,
    facts: LedgerLaneFacts,
    lists: Callable[[], ReviewLists],
    *,
    clock: Callable[[], datetime] = utc_now,
    timer: Callable[[], float] = time.monotonic,
) -> tuple[SectionSource, ...]:
    """The two section sources the sync worker steps for a gateway that lists ``review_lanes``."""

    #: Finished too long ago to be listed: not looked at again while the entry is unchanged.
    expired: dict[tuple[str, str, str, str], str] = {}

    def state_of(entry: LaneEntry) -> tuple[str, str]:
        key = (entry.digest, entry.lane, entry.since, entry.record_id)
        if key in expired:
            return DONE, expired[key]
        state, done_at = lane_state(entry, index, facts)
        if state == DONE and _older(done_at, clock()):
            expired[key] = done_at
        return state, done_at

    def review_lists_section() -> tuple[Section, ...]:
        body, truncated = lists().body()
        if not facts.deleted_lane:
            body["lanes"] = [lane for lane in body["lanes"] if lane["id"] != DELETED_LANE]
        if facts.clip_ratings:
            body["clip_ratings"] = True
        if facts.lane_hold:
            body["lane_hold"] = True
        if facts.motion_harvest:
            body["motion_harvest"] = True
        if facts.use_frame:
            body["use_frame"] = True
        if facts.item_settings:
            body["item_settings"] = True
        if facts.start_picture:
            body["start_picture"] = True
        if facts.again_engine:
            body["again_engine"] = True
        return (Section("review_lists", body, truncated),)

    #: ``(what the build was made from, when, the sections)`` of the last build.
    last: list[tuple[tuple[Any, ...], float, tuple[Section, ...]]] = []

    def evidence_stamp() -> tuple[int, int] | None:
        try:
            stamp = records_path.stat()
        except OSError:
            return None
        return stamp.st_size, stamp.st_mtime_ns

    def inputs(lane_ids: Sequence[str], stamp: Any, revision: Any) -> tuple[Any, ...]:
        """What a build is made from: the evidence file, the lists' lanes, what the gateway takes, the lane index's
        rows and the ledger's writes of what the lane items look up."""

        return (
            stamp,
            tuple(lane_ids),
            facts.lane_hold,
            facts.list_unavailable,
            facts.deleted_lane,
            facts.rework_ended,
            index.fingerprint(),
            revision,
        )

    def lanes_sections() -> tuple[Section, ...]:
        # The lanes change when a decision, a job, a sitting or a publish row for a lane item does. A cycle that
        # finds all of that as it was gives back the last build (the publisher still compares and re-sends it), so
        # the ledger is not asked about every lane item every few seconds. It is built again at least this often.
        lane_ids = [lane.id for lane in lists().lanes if not lane.retired]
        stamp = evidence_stamp()
        revision = facts.revision()
        if last and revision is not None and timer() - last[0][1] < LANES_MAX_AGE_SECONDS:
            if inputs(lane_ids, stamp, revision) == last[0][0]:
                return last[0][2]
        index.catch_up(records_path)
        # Taken before anything is read (the stamp before the evidence is replayed), so that what changes while the
        # lanes are built shows next time.
        made_from = inputs(lane_ids, stamp, revision)
        sections = build_lanes(lane_ids)
        last[:] = [(made_from, timer(), sections)]
        return sections

    def build_lanes(lane_ids: Sequence[str]) -> tuple[Section, ...]:
        entries = index.entries()
        if not facts.lane_hold:
            # A gateway without the feature (older, or rolled back) refuses ``held`` and ``favorite`` on a lane item,
            # and its phone would show a held item as kept: such items are left out for it, and the flag is not sent.
            entries = [replace(entry, favorite=False) for entry in entries if not entry.held]
        facts.deleted = ()
        if facts.deleted_lane:
            entries += facts.in_archive(index.deleted(2 * DELETED_LANE_ITEMS))
        else:
            lane_ids = [lane for lane in lane_ids if lane != DELETED_LANE]
        documents = lane_documents(
            entries,
            lane_ids=lane_ids,
            state_of=state_of,
            published_of=facts.published,
            now=clock(),
            budget=MAX_SECTION_BYTES - _ENVELOPE_ROOM,
            unavailable_of=facts.unavailable,
            ended_of=lambda entry: (
                index.job_end(entry.digest, entry.since) if facts.rework_ended else None
            ),
        )
        return tuple(Section(name, body, truncated) for name, body, truncated in documents)

    return (
        SectionSource(review_lists_section, build_every=LISTS_BUILD_SECONDS),
        SectionSource(lanes_sections, build_every=LANES_BUILD_SECONDS),
    )


class LaneSections(SectionPublisher):
    """The lane sources' publisher: it tells ``facts`` what the connected gateway takes before each step."""

    def __init__(self, sources: Sequence[SectionSource], facts: LedgerLaneFacts) -> None:
        super().__init__(sources)
        self._facts = facts
        self._copies = DeletedCopies(facts.ledger, facts.output_root)

    def step(self, client: Any, now: float, cancel: Any = None) -> None:
        self._facts.list_unavailable = UNAVAILABLE_FEATURE in client.features
        self._facts.clip_ratings = CLIP_RATINGS_FEATURE in client.features
        self._facts.lane_hold = LANE_HOLD_FEATURE in client.features
        self._facts.deleted_lane = DELETED_FEATURE in client.features
        self._facts.rework_ended = REWORK_ENDED_FEATURE in client.features
        self._facts.motion_harvest = (
            self._facts.can_harvest and MOTION_HARVEST_FEATURE in client.features
        )
        self._facts.use_frame = self._facts.can_frame and USE_FRAME_FEATURE in client.features
        self._facts.item_settings = (
            self._facts.can_frame and ITEM_SETTINGS_FEATURE in client.features
        )
        self._facts.start_picture = (
            self._facts.item_settings and START_PICTURE_FEATURE in client.features
        )
        self._facts.again_engine = (
            self._facts.item_settings and AGAIN_ENGINE_FEATURE in client.features
        )
        super().step(client, now, cancel)

    def send_deleted_copy(self, client: Any, publisher: Any, cancel: Event) -> None:
        """DELETE-OWN-LANE: one listed deleted item's copy, once the gateway has the lane that lists it."""

        if self._facts.deleted_lane and "lanes" in self._sent:
            self._copies.step(client, publisher, self._facts.deleted, cancel)


def _older(done_at: str, now: datetime) -> bool:
    try:
        found = datetime.fromisoformat(done_at.replace("Z", "+00:00"))
    except ValueError:
        return False
    if found.tzinfo is None:
        found = found.replace(tzinfo=now.tzinfo)
    return now - found > FINISHED_FOR


__all__ = [
    "LANES_BUILD_SECONDS",
    "LedgerLaneFacts",
    "job_outputs_reader",
    "lane_section_sources",
]
