"""REVIEW-LANES: the lane index (a projection of the review decisions), each lane's state and the ``lanes`` section.

A lane is metadata on the current decision: the latest disposition row for the bytes. LANE-FREE: that row may be a
``hold``, which decides nothing; the item is then *held* in its lane until a Keep or a Delete. A lane is not a queue and
queues nothing. So that counts can be published without reading the whole evidence file, a small table of current
lanes is kept in the review gateway sync ledger's SQLite file. **The evidence is the authority.** The index only ever
replays it, from the recorded offset, or from the start when the file was rewritten, so a rebuilt index equals the
live one. ``note_decision`` is what a writer calls after appending a disposition row.

Two more tables hold what the evidence cannot say, for the derived state: the jobs admitted from an item, and the
rating sittings that list it. Lane state (waiting, started, done) is derived when asked for and never stored.

No Tk, no queue, no evidence writes.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import RLock
from typing import Any, Protocol

from src.review.review_evidence import (
    DISPOSITION_CLEARED,
    DISPOSITION_HOLD,
    DISPOSITION_SOURCE,
    REVIEW_GATEWAY_RECEIPT,
    REVIEW_LANE,
    REVIEW_PAIR,
    REVIEW_REASON_NOTE,
    REVIEW_REASONS,
    REVIEW_TAGS,
    disposition_favorite,
    normalize_digest,
)
from src.review.review_lists import (
    AGAIN_LANE,
    CLIP,
    CONTINUE_LANE,
    DELETED_LANE,
    DESK_ACTION,
    DONE_LANE,
    ENTRY_ID,
    GALLERY_LANE,
    IMAGE,
    RATE_LANE,
    REWORK_LANE,
    TAG_REASONS,
    clean_note,
)
from src.review.review_lists import CLIP_LANE as MAKE_CLIP_LANE

log = logging.getLogger(__name__)

WAITING = "waiting"
STARTED = "started"
DONE = "done"
_STATE_ORDER = {WAITING: 0, STARTED: 1, DONE: 2}
#: Finished items are listed this long (design 3.5).
FINISHED_FOR = timedelta(days=7)
#: Transport bounds of the published documents, not quotas.
PAGE_ITEMS = 200
MAX_PAGE_NUMBER = 999
MAX_SECTION_LANES = 32
IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp"})
#: The media a lane's result has, for the lanes that finish when their result is decided.
_RESULT_MEDIA = {
    REWORK_LANE: IMAGE,
    MAKE_CLIP_LANE: CLIP,
    CONTINUE_LANE: CLIP,
    AGAIN_LANE: CLIP,  # CLIP-REVIEW CR-4: done when a re-run of the clip has been decided
}
_TAIL = 4096
#: Raised when the index records something more from the same rows, so an existing index is replayed once.
_REPLAY = "3"
#: DELETE-OWN-LANE: the newest deleted items the "Deleted" lane shows.
DELETED_LANE_ITEMS = 60

_SCHEMA = """
CREATE TABLE IF NOT EXISTS review_lane (
    digest TEXT PRIMARY KEY, library_id TEXT NOT NULL, media TEXT NOT NULL, lane TEXT NOT NULL,
    action TEXT NOT NULL, album TEXT NOT NULL, since TEXT NOT NULL, evidence_id TEXT NOT NULL,
    source TEXT NOT NULL, record_id TEXT NOT NULL, reasons TEXT NOT NULL, image_path TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS review_lane_decided (digest TEXT PRIMARY KEY, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS review_lane_held (digest TEXT PRIMARY KEY, evidence_id TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS review_lane_favorite (digest TEXT PRIMARY KEY, evidence_id TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS review_lane_deleted (
    digest TEXT PRIMARY KEY, library_id TEXT NOT NULL, media TEXT NOT NULL, since TEXT NOT NULL,
    evidence_id TEXT NOT NULL, source TEXT NOT NULL, record_id TEXT NOT NULL, reasons TEXT NOT NULL,
    note TEXT NOT NULL, image_path TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS review_lane_deleted_newest ON review_lane_deleted (since, digest);
CREATE TABLE IF NOT EXISTS review_lane_state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS review_lane_job (
    digest TEXT NOT NULL, job_id TEXT NOT NULL, at TEXT NOT NULL, PRIMARY KEY (digest, job_id)
);
CREATE TABLE IF NOT EXISTS review_lane_job_end (
    job_id TEXT PRIMARY KEY, outcome TEXT NOT NULL, reason TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS review_lane_sitting (
    task_id TEXT NOT NULL, digest TEXT NOT NULL, at TEXT NOT NULL, done_at TEXT NOT NULL,
    PRIMARY KEY (task_id, digest)
);
"""


#: The tables ``LaneIndex.fingerprint`` digests and their columns (all text).
_FINGERPRINTED: dict[str, tuple[str, ...]] = {
    "review_lane": (
        "digest",
        "library_id",
        "media",
        "lane",
        "action",
        "album",
        "since",
        "evidence_id",
        "source",
        "record_id",
        "reasons",
        "image_path",
    ),
    "review_lane_decided": ("digest", "at"),
    "review_lane_held": ("digest", "evidence_id"),
    "review_lane_favorite": ("digest", "evidence_id"),
    "review_lane_job": ("digest", "job_id", "at"),
    "review_lane_job_end": ("job_id", "outcome", "reason"),
    "review_lane_sitting": ("task_id", "digest", "at", "done_at"),
}


@dataclass(frozen=True)
class LaneEntry:
    """One item's current lane. ``digest`` is the PC file's SHA-256; ``image_path`` never leaves the PC."""

    digest: str
    library_id: str
    media: str
    lane: str
    action: str
    album: Mapping[str, Any] | None
    since: str
    evidence_id: str
    source: str
    record_id: str
    reasons: tuple[str, ...]
    image_path: str
    #: LANE-FREE: the item is in its lane without a Keep or a Delete.
    held: bool = False
    #: LANE-FREE: the Keep that put it here was a Favourite, so a move must not lose that.
    favorite: bool = False
    #: DELETE-OWN-LANE: the owner's words on a deleted item (private: never logged).
    note: str = ""


class LaneFacts(Protocol):
    """What the derived state needs beside the index. Every method answers ``None`` or nothing when unknown."""

    def published(self, entry: LaneEntry) -> tuple[str, str] | None:
        """``(library_id, SHA-256 the gateway knows)`` when the item is on the phone."""

    def results(self, entry: LaneEntry, job_ids: Sequence[str]) -> Iterable[tuple[str, str]]:
        """``(file SHA-256, media)`` of the outputs made from the item (rework lineage and admitted jobs)."""

    def uploaded(self, entry: LaneEntry) -> tuple[str, str] | None:
        """``(time, lane album name)`` of a successful Immich upload for the entry's decision."""


def default_index_path() -> Path:
    """The review gateway sync ledger, where the index lives whether or not a gateway is configured."""

    local = Path(os.environ.get("LOCALAPPDATA", ""))
    if not local.is_absolute():
        raise OSError("Windows local application data is unavailable")
    return local / "StableNew" / "review-gateway" / "ledger.sqlite3"


def _moment(text: Any) -> datetime | None:
    try:
        found = datetime.fromisoformat(str(text or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return found.replace(tzinfo=UTC) if found.tzinfo is None else found.astimezone(UTC)


def _stamp(moment: datetime) -> str:
    """One sortable form: UTC with microseconds."""

    return moment.astimezone(UTC).isoformat(timespec="microseconds")


def _shown_time(text: str) -> str:
    found = _moment(text) or datetime.fromtimestamp(0, UTC)
    return found.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def media_of(path: str) -> str:
    return IMAGE if Path(path).suffix.lower() in IMAGE_SUFFIXES else CLIP


def _reasons(metadata: Mapping[str, Any]) -> list[str]:
    """The row's reason ids; a row from an older phone has only its tags."""

    found = metadata.get(REVIEW_REASONS)
    if not isinstance(found, list):
        tags = metadata.get(REVIEW_TAGS)
        found = [TAG_REASONS.get(str(tag), "") for tag in tags] if isinstance(tags, list) else []
    return [str(entry) for entry in found if ENTRY_ID.fullmatch(str(entry))]


class LaneIndex:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = RLock()
        self._db: sqlite3.Connection | None = None
        self._writes = 0
        self._digested: tuple[tuple[int, int], str] | None = None

    def _connection(self) -> sqlite3.Connection:
        if self._db is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(
                self.path, timeout=5, check_same_thread=False, isolation_level=None
            )
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(_SCHEMA)
            self._db = db
        return self._db

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            db = self._connection()
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
            except BaseException:
                db.execute("ROLLBACK")
                raise
            db.execute("COMMIT")
            self._writes += 1

    def _read(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return list(self._connection().execute(sql, params))

    def close(self) -> None:
        with self._lock:
            if self._db is not None:
                self._db.close()
                self._db = None

    # -- replaying the evidence --------------------------------------------------------------------------------

    def catch_up(self, records_path: Path) -> bool:
        """Apply the rows added since last time. Returns ``True`` when it had to start again from the beginning."""

        with self._transaction() as db:
            state = dict(db.execute("SELECT key, value FROM review_lane_state").fetchall())
            offset = int(state.get("offset", "0"))
            try:
                stream = open(records_path, "rb")  # noqa: SIM115 - closed below
            except FileNotFoundError:
                stream = None
            try:
                rebuilt = (
                    state.get("records") != str(records_path)
                    or state.get("replay") != _REPLAY
                    or stream is None
                    or os.fstat(stream.fileno()).st_size < offset
                    or _tail(stream, offset) != state.get("tail")
                )
                if rebuilt:
                    db.execute("DELETE FROM review_lane")
                    db.execute("DELETE FROM review_lane_decided")
                    db.execute("DELETE FROM review_lane_held")
                    db.execute("DELETE FROM review_lane_favorite")
                    db.execute("DELETE FROM review_lane_deleted")
                    offset = 0
                tail = ""
                if stream is not None:
                    stream.seek(offset)
                    for line in stream:
                        if not line.endswith(b"\n"):
                            break  # still being written: read it next time
                        offset += len(line)
                        _apply_line(db, line)
                    tail = _tail(stream, offset)
            finally:
                if stream is not None:
                    stream.close()
            db.executemany(
                "INSERT OR REPLACE INTO review_lane_state VALUES (?, ?)",
                [
                    ("records", str(records_path)),
                    ("offset", str(offset)),
                    ("tail", tail),
                    ("replay", _REPLAY),
                ],
            )
        return rebuilt

    def rebuild(self, records_path: Path) -> None:
        with self._transaction() as db:
            db.execute("DELETE FROM review_lane_state")
        self.catch_up(records_path)

    # -- reading -----------------------------------------------------------------------------------------------

    def entries(self) -> list[LaneEntry]:
        return [
            LaneEntry(
                row["digest"],
                row["library_id"],
                row["media"],
                row["lane"],
                row["action"],
                json.loads(row["album"]),
                row["since"],
                row["evidence_id"],
                row["source"],
                row["record_id"],
                tuple(json.loads(row["reasons"])),
                row["image_path"],
                bool(row["held"]),
                bool(row["favorite"]),
            )
            # Matched on the row too, so a note left behind (an older build replayed later rows) says nothing.
            for row in self._read(
                "SELECT l.*, h.digest IS NOT NULL AS held, f.digest IS NOT NULL AS favorite"
                " FROM review_lane l"
                " LEFT JOIN review_lane_held h ON h.digest = l.digest AND h.evidence_id = l.evidence_id"
                " LEFT JOIN review_lane_favorite f"
                " ON f.digest = l.digest AND f.evidence_id = l.evidence_id"
                " ORDER BY l.since, l.digest"
            )
        ]

    def deleted(self, limit: int = DELETED_LANE_ITEMS) -> list[LaneEntry]:
        """DELETE-OWN-LANE: the newest deleted items, newest first. Whether their files are still in the archive is
        not asked here (``deleted_lane.shown_deleted``)."""

        return [
            LaneEntry(
                row["digest"],
                row["library_id"],
                row["media"],
                DELETED_LANE,
                "",
                None,
                row["since"],
                row["evidence_id"],
                row["source"],
                row["record_id"],
                tuple(json.loads(row["reasons"])),
                row["image_path"],
                note=row["note"],
            )
            for row in self._read(
                "SELECT * FROM review_lane_deleted ORDER BY since DESC, digest LIMIT ?", (limit,)
            )
        ]

    def fingerprint(self) -> str:
        """A digest of everything ``entries`` and ``lane_state`` are read from here (cheap: a few thousand short rows).

        Equal digests mean the same lanes, so a caller that built something from them can keep it. The rows
        themselves are digested, not their row ids or a count: a replaced row is a new row, but the newest row's id
        is the one its replacement can take again.
        """

        digest = hashlib.blake2b(digest_size=16)
        with self._lock:
            db = self._connection()
            # Nothing was committed here or by another connection since the last digest: it still holds. The
            # token is read first, so a commit while the rows are read makes the next call read them again.
            token = (int(db.execute("PRAGMA data_version").fetchone()[0]), self._writes)
            if self._digested is not None and self._digested[0] == token:
                return self._digested[1]
            for table, columns in _FINGERPRINTED.items():
                joined = " || char(31) || ".join(columns)
                text = db.execute(
                    "SELECT group_concat(line, char(30)) FROM"  # noqa: S608 - names are the constants above
                    f" (SELECT {joined} AS line FROM {table} ORDER BY {', '.join(columns)})"
                ).fetchone()[0]
                digest.update(f"{table}\x1d{text or ''}\x1d".encode())
            digest.update(repr(self.deleted(2 * DELETED_LANE_ITEMS)).encode())
            self._digested = (token, digest.hexdigest())
        return self._digested[1]

    def decided_at(self, digest: str) -> str:
        rows = self._read("SELECT at FROM review_lane_decided WHERE digest = ?", (digest,))
        return str(rows[0]["at"]) if rows else ""

    # -- what the evidence cannot say --------------------------------------------------------------------------

    def note_jobs(self, digest: str, job_ids: Sequence[str], at: datetime) -> None:
        """Jobs admitted from this item (a phone action, or a desk action from its lane)."""

        with self._transaction() as db:
            db.executemany(
                "INSERT OR IGNORE INTO review_lane_job VALUES (?, ?, ?)",
                [(digest, str(job_id), _stamp(at)) for job_id in job_ids],
            )

    def note_job_ends(self, ends: Mapping[str, Mapping[str, str]]) -> None:
        """REWORK-FAILED-STUCK: ``{job id: {outcome, reason?}}`` of jobs that failed or were cancelled."""

        with self._transaction() as db:
            db.executemany(
                "INSERT OR IGNORE INTO review_lane_job_end VALUES (?, ?, ?)",
                [(job, end["outcome"], end.get("reason", "")) for job, end in ends.items()],
            )

    def job_end(self, digest: str, since: str) -> dict[str, str] | None:
        """How the item's last job since then ended without a result (asked of an item that waits)."""

        rows = self._read(
            "SELECT outcome, reason FROM review_lane_job JOIN review_lane_job_end USING (job_id)"
            " WHERE digest = ? AND at >= ? ORDER BY at DESC, job_id DESC LIMIT 1",
            (digest, since),
        )
        return (
            {name: str(rows[0][name]) for name in ("outcome", "reason") if rows[0][name]}
            if rows
            else None
        )

    def jobs_since(self, digest: str, since: str) -> list[str]:
        """The item's jobs since then, without those that failed or were cancelled."""

        rows = self._read(
            "SELECT job_id FROM review_lane_job WHERE digest = ? AND at >= ?"
            " AND job_id NOT IN (SELECT job_id FROM review_lane_job_end) ORDER BY at, job_id",
            (digest, since),
        )
        return [str(row["job_id"]) for row in rows]

    def note_sitting(self, task_id: str, digests: Collection[str], at: datetime) -> None:
        """A rating sitting that lists these items (LANES-F)."""

        with self._transaction() as db:
            db.executemany(
                "INSERT OR IGNORE INTO review_lane_sitting VALUES (?, ?, ?, '')",
                [(task_id, digest, _stamp(at)) for digest in digests],
            )

    def finish_sitting(self, task_id: str, at: datetime) -> None:
        with self._transaction() as db:
            db.execute(
                "UPDATE review_lane_sitting SET done_at = ? WHERE task_id = ? AND done_at = ''",
                (_stamp(at), task_id),
            )

    def sittings_since(self, digest: str, since: str) -> list[str]:
        """The ``done_at`` of each sitting made for the item since then (empty while it is open)."""

        rows = self._read(
            "SELECT done_at FROM review_lane_sitting WHERE digest = ? AND at >= ?", (digest, since)
        )
        return [str(row["done_at"]) for row in rows]


def _tail(stream: Any, offset: int) -> str:
    """What the bytes just before ``offset`` are now: a rewritten file does not keep them."""

    start = max(0, offset - _TAIL)
    stream.seek(start)
    return hashlib.sha256(stream.read(offset - start)).hexdigest()


def _apply_line(db: sqlite3.Connection, line: bytes) -> None:
    if DISPOSITION_SOURCE.encode() not in line:
        return
    try:
        row = json.loads(line)
    except (ValueError, RecursionError):
        return
    metadata = row.get("metadata") if isinstance(row, dict) else None
    if not isinstance(metadata, dict) or metadata.get("source") != DISPOSITION_SOURCE:
        return
    digest = normalize_digest(metadata.get("artifact_sha256"))
    if not digest:
        return
    disposition = str(metadata.get("review_disposition") or "")
    moment = _moment(metadata.get("decided_at")) or _moment(row.get("timestamp"))
    decided = _stamp(moment or datetime.fromtimestamp(0, UTC))
    if disposition in (DISPOSITION_CLEARED, DISPOSITION_HOLD):  # neither decides anything
        db.execute("DELETE FROM review_lane_decided WHERE digest = ?", (digest,))
    else:
        db.execute("INSERT OR REPLACE INTO review_lane_decided VALUES (?, ?)", (digest, decided))
    db.execute("DELETE FROM review_lane_held WHERE digest = ?", (digest,))
    db.execute("DELETE FROM review_lane_favorite WHERE digest = ?", (digest,))
    path = str(metadata.get("image_path") or "")
    _note_deleted(db, digest, disposition, decided, path, row, metadata)
    lane: Any = None
    if disposition in ("retain", DISPOSITION_HOLD):
        lane = metadata.get(REVIEW_LANE)
    elif disposition == "rework" and media_of(path) == IMAGE:
        lane = {"id": REWORK_LANE, "action": DESK_ACTION}  # the desktop's Re-work (design 6.1)
    if not isinstance(lane, dict) or not ENTRY_ID.fullmatch(str(lane.get("id") or "")):
        db.execute("DELETE FROM review_lane WHERE digest = ?", (digest,))
        return
    before = db.execute(
        "SELECT lane, since FROM review_lane WHERE digest = ?", (digest,)
    ).fetchone()
    since = decided
    if before is not None and before["lane"] == lane["id"]:
        since = min(str(before["since"]), decided)  # when it entered the lane
    receipt = metadata.get(REVIEW_GATEWAY_RECEIPT)
    receipt = receipt if isinstance(receipt, dict) else {}
    album = lane.get("album")
    db.execute(
        "INSERT OR REPLACE INTO review_lane VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            digest,
            str(receipt.get("library_id") or ""),
            media_of(path),
            str(lane["id"]),
            str(lane.get("action") or ""),
            json.dumps(album if isinstance(album, dict) else None),
            since,
            str(row.get("run_id") or "")[:128],
            "phone" if receipt else "desktop",
            str(receipt.get("record_id") or ""),
            json.dumps(_reasons(metadata)),
            path,
        ),
    )
    note = ""
    if disposition == DISPOSITION_HOLD:
        note = "review_lane_held"
    elif disposition_favorite(row):
        note = "review_lane_favorite"
    if note:
        db.execute(
            f"INSERT OR REPLACE INTO {note} VALUES (?, ?)",  # noqa: S608 - one of two names above
            (digest, str(row.get("run_id") or "")[:128]),
        )


def _note_deleted(
    db: sqlite3.Connection,
    digest: str,
    disposition: str,
    decided: str,
    path: str,
    row: Mapping[str, Any],
    metadata: Mapping[str, Any],
) -> None:
    """DELETE-OWN-LANE: the item is in the "Deleted" lane while its current decision is a Delete. A stage version set
    aside for another one is not: that was a pick, not a dislike. A later Delete of the same item (its reasons or note
    were changed) leaves it where it was in the lane."""

    pair = metadata.get(REVIEW_PAIR)
    set_aside = isinstance(pair, dict) and pair.get("role") == "superseded"
    before = db.execute(
        "SELECT since, library_id FROM review_lane_deleted WHERE digest = ?", (digest,)
    ).fetchone()
    if disposition != "discard" or set_aside:
        if before is not None:
            db.execute("DELETE FROM review_lane_deleted WHERE digest = ?", (digest,))
        return
    receipt = metadata.get(REVIEW_GATEWAY_RECEIPT)
    receipt = receipt if isinstance(receipt, dict) else {}
    library_id = str(receipt.get("library_id") or (before["library_id"] if before else ""))
    db.execute(
        "INSERT OR REPLACE INTO review_lane_deleted VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            digest,
            library_id,
            media_of(path),
            min(str(before["since"]), decided) if before else decided,
            str(row.get("run_id") or "")[:128],
            "phone" if receipt else "desktop",
            str(receipt.get("record_id") or ""),
            json.dumps(_reasons(metadata)),
            clean_note(str(metadata.get(REVIEW_REASON_NOTE) or "")),
            path,
        ),
    )


def note_decision(
    records_path: Path, *, index: LaneIndex | None = None, index_path: Path | None = None
) -> bool:
    """Bring the index up to the evidence after a disposition row was appended.

    Never raises: the index is a projection, repaired by the next call, and must never refuse or undo a decision.
    """

    own = None
    try:
        if index is None:
            own = index = LaneIndex(index_path or default_index_path())
        index.catch_up(Path(records_path))
        return True
    except (OSError, sqlite3.Error, ValueError) as error:
        log.warning("The review lane index was not updated (%s)", type(error).__name__)
        return False
    finally:
        if own is not None:
            own.close()


# -- derived state and the section --------------------------------------------------------------------------------


def lane_state(entry: LaneEntry, index: LaneIndex, facts: LaneFacts) -> tuple[str, str]:
    """``(waiting | started | done, when it was done)``."""

    if entry.lane == DONE_LANE:
        return DONE, entry.since
    if entry.lane == DELETED_LANE:
        return WAITING, ""
    jobs = index.jobs_since(entry.digest, entry.since)
    sittings = index.sittings_since(entry.digest, entry.since)
    if entry.held:  # LANE-FREE: it waits for a Keep or a Delete, whatever was made from it
        return (STARTED if jobs or sittings else WAITING), ""
    finished: list[str] = []
    if wanted := _RESULT_MEDIA.get(entry.lane):
        # Its result has been decided since the item entered the lane (D5).
        for digest, media in facts.results(entry, jobs):
            decided = index.decided_at(digest)
            if media == wanted and digest != entry.digest and decided > entry.since:
                finished.append(decided)
    elif entry.lane == GALLERY_LANE:
        uploaded = facts.uploaded(entry)
        if uploaded is not None:
            name = str((entry.album or {}).get("name") or "")
            if not name or uploaded[1] == name:
                finished.append(uploaded[0])
    elif entry.lane == RATE_LANE:
        finished.extend(done for done in sittings if done)
    if finished:
        return DONE, min(finished)
    return (STARTED if jobs or sittings else WAITING), ""


def _size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=True, separators=(",", ":"))) + 1


def _take(items: list[dict[str, Any]], budget: int) -> list[dict[str, Any]]:
    """Remove and return the first items that fit one page (at least one, so paging always ends)."""

    used = count = 0
    for item in items[:PAGE_ITEMS]:
        used += _size(item)
        if used > budget:
            break
        count += 1
    count = max(count, min(1, len(items)))
    taken = items[:count]
    del items[:count]
    return taken


def lane_documents(
    entries: Iterable[LaneEntry],
    *,
    lane_ids: Sequence[str],
    state_of: Callable[[LaneEntry], tuple[str, str]],
    published_of: Callable[[LaneEntry], tuple[str, str] | None],
    now: datetime,
    budget: int,
    unavailable_of: Callable[[LaneEntry, tuple[str, str]], Mapping[str, Any] | None] = (
        lambda _entry, _ref: None
    ),
    ended_of: Callable[[LaneEntry], Mapping[str, str] | None] = lambda _entry: None,
) -> list[tuple[str, dict[str, Any], bool]]:
    """``(section name, body, truncated)``: the ``lanes`` overview and each ``lanes/{id}/{page}`` after it.

    Every lane in ``lane_ids`` is listed, empty ones too. ``count`` is what is not finished; an item the phone does
    not have is counted and named in ``not_on_phone`` instead of listed.
    """

    found: dict[str, dict[str, Any]] = {
        lane: {WAITING: 0, STARTED: 0, DONE: 0, "items": []} for lane in lane_ids
    }
    away: dict[str, int] = {}
    for entry in entries:
        state, done_at = state_of(entry)
        if state == DONE:
            finished = _moment(done_at)
            if finished is None or now - finished > FINISHED_FOR:
                continue
        lane = found.setdefault(entry.lane, {WAITING: 0, STARTED: 0, DONE: 0, "items": []})
        lane[state] += 1
        ref = published_of(entry)
        if ref is None:
            if state != DONE:
                away[entry.lane] = away.get(entry.lane, 0) + 1
            continue
        item: dict[str, Any] = {
            "library_id": ref[0],
            "sha256": ref[1],
            "media": entry.media,
            "state": state,
            "since": _shown_time(entry.since),
        }
        if entry.held:
            item["held"] = True
        if entry.favorite:
            item["favorite"] = True
        if entry.action:
            item["action"] = entry.action
        if entry.reasons:
            item["reasons"] = list(entry.reasons[:8])
        if (
            entry.note
        ):  # only a deleted item has one, and only a gateway that takes it gets that lane
            item["note"] = entry.note
        if name := str((entry.album or {}).get("name") or "")[:80]:
            item["album"] = name
        if entry.lane == "rework" and entry.media == "image":
            if blocked := unavailable_of(entry, ref):
                item["unavailable"] = dict(blocked)
        if state == WAITING and (ended := ended_of(entry)):
            item["rework_ended"] = dict(ended)
        lane["items"].append(item)
    lanes = list(found.items())[:MAX_SECTION_LANES]
    overview: dict[str, Any] = {
        "lanes": [
            {
                "id": lane,
                "count": data[WAITING] + data[STARTED],
                "waiting": data[WAITING],
                "started": data[STARTED],
                "done_7d": data[DONE],
                "pages": MAX_PAGE_NUMBER,
                "items": [],
            }
            for lane, data in lanes
        ],
        "not_on_phone": away,
    }
    for _lane_id, data in lanes:
        # Waiting first, newest first within each state.
        data["items"].sort(key=lambda item: item["since"], reverse=True)
        data["items"].sort(key=lambda item: _STATE_ORDER[item["state"]])
    filled = sum(1 for _lane_id, data in lanes if data["items"]) or 1
    share = max(0, budget - _size(overview)) // filled
    pages: list[tuple[str, dict[str, Any], bool]] = []
    truncated = len(found) > MAX_SECTION_LANES
    for listed, (lane_id, data) in zip(overview["lanes"], lanes, strict=True):
        rest = data["items"]
        listed["items"] = _take(rest, share)
        number = 1
        while rest and number < MAX_PAGE_NUMBER:
            number += 1
            items = _take(rest, budget - 128)
            pages.append(
                (
                    f"lanes/{lane_id}/{number}",
                    {"lane": lane_id, "page": number, "items": items},
                    False,
                )
            )
        listed["pages"] = number
        truncated = truncated or bool(rest)
    return [("lanes", overview, truncated), *pages]


__all__ = [
    "DELETED_LANE_ITEMS",
    "DONE",
    "FINISHED_FOR",
    "PAGE_ITEMS",
    "STARTED",
    "WAITING",
    "LaneEntry",
    "LaneFacts",
    "LaneIndex",
    "default_index_path",
    "lane_documents",
    "lane_state",
    "media_of",
    "note_decision",
]
